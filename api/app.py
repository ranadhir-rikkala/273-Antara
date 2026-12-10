import asyncio
import mimetypes
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated

from fastapi import Cookie, Depends, FastAPI, Form, HTTPException, Request, Response, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from opentelemetry import trace
from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
from prometheus_client import make_asgi_app
from pydantic import BaseModel, Field
from temporalio.client import Client
from temporalio.exceptions import WorkflowAlreadyStartedError

from api import services
from api.access.router import router as access_router
from api.admission import BacklogGate, InflightLimit, LoadGate, Overloaded
from api.alerts.router import router as alerts_router
from api.approvals import services as approval_services
from api.approvals.postgres import PostgresDelegationBook
from api.approvals.router import router as approvals_router
from api.auth import SESSION_COOKIE, current_user, directory_lookup, issue_session, login, tool_access
from api.catalog.router import router as catalog_router
from api.directory.ports import Directory
from api.directory.postgres import PostgresDirectory
from api.directory.router import router as directory_router
from api.governance.router import router as governance_router
from api.insights.router import router as insights_router
from api.integrations.router import router as integrations_router
from api.lifecycle.router import router as lifecycle_router
from api.mcp.router import router as mcp_router
from api.metrics import PrometheusAdmissionMetrics, PrometheusLoadGauges
from api.ops import services as ops_services
from api.ops.adapters import PostgresOpsStore
from api.ops.router import router as ops_router
from api.postgres import (
    PostgresAccessHoldings,
    PostgresApprovalInbox,
    PostgresDocumentCatalog,
    PostgresIncidentDesk,
    PostgresRequestLog,
    PostgresTicketDesk,
)
from api.runs import RunNotFoundError, RunUnavailableError, read_run_state
from api.scim.router import router as scim_router
from api.scim.router import scim_error
from api.scim.services import ScimError
from api.signoz import SignozClient, SignozDashboards, SignozTraces
from api.surfaces import find_request, request_surface
from common import storage
from common.config import settings
from common.db import pool
from common.models import AgentRunRequest, AgentRunState, ApprovalDecision, ConversationTurn, UserContext
from common.names import Signals, Workflows
from common.notifications import PostgresNotificationFeed, PostgresNotifier
from common.queue_stats import TemporalBacklogReader
from common.queues import AGENT, INGEST_CPU
from common.storage import S3ObjectStore
from common.temporal_client import connect
from reconciler.services import ingest_workflow_id

mimetypes.add_type("font/woff2", ".woff2")

STATIC_DIR = Path(__file__).parent / "static"
# The React helpdesk (web/), built by `npm run build` into api/static/app.
APP_DIR = STATIC_DIR / "app"
LOAD_SAMPLE_SECONDS = 5
OPS_DASHBOARD = "Antara operations"
K8S_DASHBOARD = "Antara Kubernetes"


class AppState:
    temporal: Client | None = None


app_state = AppState()
admission_metrics = PrometheusAdmissionMetrics()
signoz = SignozClient(settings.signoz_url, settings.signoz_email, settings.signoz_password)
inflight = InflightLimit(settings.max_inflight_requests, admission_metrics)
ingest_gate = BacklogGate(INGEST_CPU, settings.max_ingest_backlog, admission_metrics)
agent_gate = BacklogGate(AGENT, settings.max_agent_backlog, admission_metrics)


async def _documents_in_flight() -> int:
    return await PostgresDocumentCatalog(await pool()).count_in_flight()


documents_gate = LoadGate(
    "documents-in-flight", settings.max_documents_in_flight, _documents_in_flight, admission_metrics
)


async def _sample_load(client: Client) -> None:
    reader, documents, gauges = TemporalBacklogReader(client), PostgresOpsStore(await pool()), PrometheusLoadGauges()
    while True:
        await services.sample_load(ops_services.QUEUES, reader, documents, gauges)
        await asyncio.sleep(LOAD_SAMPLE_SECONDS)


@asynccontextmanager
async def lifespan(app: FastAPI):
    app_state.temporal = await connect()
    app.state.temporal = app_state.temporal
    await storage.ensure_bucket()
    sampler = asyncio.create_task(_sample_load(app_state.temporal))
    yield
    sampler.cancel()
    with suppress(asyncio.CancelledError):
        await sampler


app = FastAPI(title="Antara API", lifespan=lifespan)
app.mount("/metrics", make_asgi_app())
app.mount("/a2ui", StaticFiles(directory=STATIC_DIR / "a2ui"), name="a2ui")
app.include_router(ops_router)
app.include_router(directory_router)
app.include_router(catalog_router)
app.include_router(insights_router)
app.include_router(integrations_router)
app.include_router(access_router)
app.include_router(mcp_router)
app.include_router(alerts_router)
app.include_router(lifecycle_router)
app.include_router(scim_router)
app.include_router(approvals_router)
app.include_router(governance_router)
FastAPIInstrumentor.instrument_app(app, excluded_urls="healthz,metrics")


@app.exception_handler(ScimError)
async def scim_failed(_: Request, error: ScimError) -> JSONResponse:
    return scim_error(error)


@app.exception_handler(Overloaded)
async def overloaded(_: Request, error: Overloaded) -> JSONResponse:
    return JSONResponse({"detail": error.detail}, status_code=429, headers={"Retry-After": str(error.retry_after)})


class HistoryTurn(BaseModel):
    question: str = Field(max_length=4000)
    answer: str = Field(max_length=4000)


class AskRequest(BaseModel):
    question: str
    history: list[HistoryTurn] = Field(default_factory=list, max_length=10)
    reply_to: str | None = Field(default=None, max_length=100)


class ApprovalRequest(BaseModel):
    approved: bool
    comment: str = Field(default="", max_length=500)
    days: int | None = Field(default=None, ge=1, le=90)
    hours: int | None = Field(default=None, ge=1, le=24 * 90)


def temporal() -> Client:
    if app_state.temporal is None:
        raise HTTPException(status_code=503, detail="Temporal is not connected")
    return app_state.temporal


async def catalog() -> PostgresDocumentCatalog:
    return PostgresDocumentCatalog(await pool())


async def inbox() -> PostgresApprovalInbox:
    return PostgresApprovalInbox(await pool())


async def notifier() -> PostgresNotifier:
    return PostgresNotifier(await pool())


async def notification_feed() -> PostgresNotificationFeed:
    return PostgresNotificationFeed(await pool())


def objects() -> S3ObjectStore:
    return S3ObjectStore()


async def admission() -> AsyncIterator[None]:
    async for _ in inflight.hold():
        yield


async def admit_ingest(client: Client = Depends(temporal)) -> None:
    await ingest_gate.admit(TemporalBacklogReader(client))
    await documents_gate.admit()


async def admit_agent(client: Client = Depends(temporal)) -> None:
    await agent_gate.admit(TemporalBacklogReader(client))


REVALIDATE = {"Cache-Control": "no-cache"}


NOT_BUILT = (
    "<!doctype html><title>Antara</title><p>The web app is not built. "
    "Run <code>npm ci && npm run build</code> in <code>web/</code>, or use <code>scripts/lite.sh up</code>.</p>"
)


@app.get("/", include_in_schema=False)
async def index() -> Response:
    page = APP_DIR / "index.html"
    if not page.is_file():
        return HTMLResponse(NOT_BUILT, status_code=503, headers=REVALIDATE)
    return FileResponse(page, headers=REVALIDATE)


@app.get("/assets/{name}", include_in_schema=False)
async def app_asset(name: str) -> FileResponse:
    # Vite names every asset by its content hash, so a cached copy never goes stale.
    path = APP_DIR / "assets" / name
    if "/" in name or name.startswith(".") or not path.is_file():
        raise HTTPException(status_code=404)
    media_type = "text/javascript" if name.endswith(".js") else None
    return FileResponse(path, media_type=media_type, headers={"Cache-Control": "public, max-age=31536000, immutable"})


def dashboards() -> SignozDashboards:
    return SignozDashboards(signoz)


async def _dashboard(board: SignozDashboards, title: str) -> RedirectResponse:
    base = settings.signoz_public_url.rstrip("/")
    try:
        found = await board.find(title)
    except Exception:  # SigNoz down or not provisioned yet: its dashboard list still helps.
        found = None
    return RedirectResponse(f"{base}/dashboard/{found}" if found else f"{base}/dashboard", status_code=302)


@app.get("/ops", include_in_schema=False)
async def ops_console(board: SignozDashboards = Depends(dashboards)) -> RedirectResponse:
    """The operations dashboards live in SigNoz; the controls are on the helpdesk's Operations page."""
    return await _dashboard(board, OPS_DASHBOARD)


@app.get("/ops/kubernetes", include_in_schema=False)
async def kubernetes_console(board: SignozDashboards = Depends(dashboards)) -> RedirectResponse:
    """Nodes, pods and containers, on the Kubernetes deployments."""
    return await _dashboard(board, K8S_DASHBOARD)


@app.get("/auth/config")
async def auth_config() -> dict[str, object]:
    users = sorted(settings.login_users) if settings.auth_mode == "password" else []
    return {
        "mode": settings.auth_mode,
        "issuer": settings.oidc_issuer,
        "client_id": settings.oidc_client_id,
        "users": users,
        "environment": settings.environment_label,
        "signoz_url": settings.signoz_public_url.rstrip("/"),
        "temporal_url": settings.temporal_ui_url.rstrip("/"),
        "model": settings.llm_model,
        "deployment": settings.deployment_name,
        "peer": {"name": settings.peer_name, "url": settings.peer_url.rstrip("/")} if settings.peer_url else None,
    }


@app.get("/architecture")
async def architecture(user: UserContext = Depends(current_user)) -> dict[str, str]:
    if not services.can_view_architecture(user):
        raise HTTPException(status_code=403, detail="The architecture is for staff, not contractors")
    return {"deployment": settings.deployment_name, "cloud_project": settings.cloud_project}


class LoginRequest(BaseModel):
    username: str = Field(max_length=64)
    password: str = Field(max_length=256)


@app.post("/auth/login")
async def sign_in(body: LoginRequest, request: Request) -> JSONResponse:
    user = await asyncio.to_thread(login, body.username, body.password)
    if user is None:
        raise HTTPException(status_code=401, detail="Wrong username or password")
    response = JSONResponse({"user_id": user.user_id, "groups": user.groups})
    response.set_cookie(
        SESSION_COOKIE,
        issue_session(user),
        max_age=settings.session_hours * 3600,
        httponly=True,
        samesite="lax",
        secure=request.headers.get("x-forwarded-proto") == "https",
    )
    return response


@app.post("/auth/logout", status_code=204)
async def sign_out() -> Response:
    response = Response(status_code=204)
    response.delete_cookie(SESSION_COOKIE)
    return response


@app.get("/auth/me")
async def who_am_i(
    user: UserContext = Depends(current_user), directory: Directory = Depends(directory_lookup)
) -> dict[str, object]:
    entry = await directory.get(user.user_id)
    profile = (
        {"display_name": entry.display_name, "title": entry.title, "manager_id": entry.manager_id} if entry else {}
    )
    return {"user_id": user.user_id, "groups": user.groups, **profile}


@app.get("/auth/check/{group}", include_in_schema=False)
async def check_tool_access(group: str, antara_session: Annotated[str, Cookie()] = "") -> Response:
    status = tool_access(group, antara_session)
    return Response(status_code=status, headers={"Location": "/#operations"} if status == 302 else None)


@app.get("/healthz")
async def healthz() -> JSONResponse:
    return JSONResponse({"ok": True}, headers={"Access-Control-Allow-Origin": "*"})


@app.post("/documents", status_code=202, dependencies=[Depends(admission), Depends(admit_ingest)])
async def upload_document(
    file: UploadFile,
    groups: str = Form("employees"),
    user: UserContext = Depends(current_user),
    client: Client = Depends(temporal),
    documents: PostgresDocumentCatalog = Depends(catalog),
    store: S3ObjectStore = Depends(objects),
) -> dict[str, str]:
    try:
        request = await services.register_upload(
            user,
            file.filename,
            file.content_type,
            await file.read(),
            services.parse_groups(groups),
            store,
            documents,
        )
    except services.TooLargeError as error:
        raise HTTPException(status_code=413, detail=str(error)) from error
    except services.ForbiddenError as error:
        raise HTTPException(status_code=403, detail=str(error)) from error
    workflow_id = ingest_workflow_id(request.version_id)
    await client.start_workflow(Workflows.INGEST, request, id=workflow_id, task_queue=INGEST_CPU)
    return {"document_id": request.document_id, "version_id": request.version_id, "workflow_id": workflow_id}


@app.get("/documents")
async def list_documents(
    title: str | None = None,
    user: UserContext = Depends(current_user),
    documents: PostgresDocumentCatalog = Depends(catalog),
) -> list[dict[str, object]]:
    return services.mark_deletable(user, await documents.list_for_groups(user.groups, title))


@app.get("/documents/{document_id}")
async def get_document(
    document_id: str, user: UserContext = Depends(current_user), documents: PostgresDocumentCatalog = Depends(catalog)
) -> dict[str, object]:
    try:
        return await services.document_detail(document_id, user, documents)
    except services.NotFoundError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error


@app.get("/documents/{document_id}/content")
async def preview_document(
    document_id: str,
    version: str | None = None,
    user: UserContext = Depends(current_user),
    documents: PostgresDocumentCatalog = Depends(catalog),
    store: S3ObjectStore = Depends(objects),
) -> dict[str, object]:
    try:
        return await services.document_preview(document_id, user, documents, store, version)
    except services.NotFoundError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error


@app.get("/documents/{document_id}/file")
async def document_file(
    document_id: str,
    version: str | None = None,
    user: UserContext = Depends(current_user),
    documents: PostgresDocumentCatalog = Depends(catalog),
    store: S3ObjectStore = Depends(objects),
) -> Response:
    try:
        data, content_type, title = await services.document_file(document_id, user, documents, store, version)
    except services.NotFoundError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    # Shown inline (PDFs in the preview); never cached, since access can be revoked.
    safe = title.replace('"', "")
    headers = {"Content-Disposition": f'inline; filename="{safe}"', "Cache-Control": "private, no-store"}
    return Response(data, media_type=content_type, headers=headers)


VERSION_ERRORS = {
    services.NotFoundError: 404,
    services.ForbiddenError: 403,
    services.ConflictError: 409,
    services.TooLargeError: 413,
    services.InvalidQuestionError: 422,
}


@app.post(
    "/documents/{document_id}/versions", status_code=202, dependencies=[Depends(admission), Depends(admit_ingest)]
)
async def upload_version(
    document_id: str,
    file: UploadFile,
    note: str = Form(""),
    user: UserContext = Depends(current_user),
    client: Client = Depends(temporal),
    documents: PostgresDocumentCatalog = Depends(catalog),
    store: S3ObjectStore = Depends(objects),
) -> dict[str, str]:
    try:
        request = await services.register_version(
            document_id, user, file.filename, file.content_type, await file.read(), note, store, documents
        )
    except tuple(VERSION_ERRORS) as error:
        raise HTTPException(status_code=VERSION_ERRORS[type(error)], detail=str(error)) from error
    workflow_id = ingest_workflow_id(request.version_id)
    await client.start_workflow(Workflows.INGEST, request, id=workflow_id, task_queue=INGEST_CPU)
    return {"document_id": document_id, "version_id": request.version_id, "workflow_id": workflow_id}


@app.post("/documents/{document_id}/versions/{version_id}/restore")
async def restore_version(
    document_id: str,
    version_id: str,
    user: UserContext = Depends(current_user),
    documents: PostgresDocumentCatalog = Depends(catalog),
) -> dict[str, object]:
    try:
        changed = await services.restore_version(document_id, version_id, user, documents)
        return {**await services.document_detail(document_id, user, documents), "changed": changed}
    except tuple(VERSION_ERRORS) as error:
        raise HTTPException(status_code=VERSION_ERRORS[type(error)], detail=str(error)) from error


@app.delete("/documents/{document_id}", status_code=202)
async def delete_document(
    document_id: str,
    user: UserContext = Depends(current_user),
    documents: PostgresDocumentCatalog = Depends(catalog),
    client: Client = Depends(temporal),
) -> dict[str, str]:
    try:
        await services.authorize_delete(document_id, user, documents)
    except services.NotFoundError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    except services.ForbiddenError as error:
        raise HTTPException(status_code=403, detail=str(error)) from error
    workflow_id = f"delete-{document_id}"
    with suppress(WorkflowAlreadyStartedError):
        await client.start_workflow(Workflows.DELETE_DOCUMENT, document_id, id=workflow_id, task_queue=INGEST_CPU)
    return {"document_id": document_id, "workflow_id": workflow_id}


async def asked_run(client: Client, run_id: str | None) -> AgentRunState | None:
    if not run_id:
        return None
    try:
        return await read_run_state(client.get_workflow_handle(run_id, result_type=AgentRunState))
    except (RunNotFoundError, RunUnavailableError):
        return None


@app.post("/agent/runs", status_code=202, dependencies=[Depends(admission), Depends(admit_agent)])
async def start_run(
    body: AskRequest, user: UserContext = Depends(current_user), client: Client = Depends(temporal)
) -> dict[str, str]:
    try:
        question = services.clean_question(body.question)
    except services.InvalidQuestionError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    run_id = f"agent-{uuid.uuid4()}"
    await client.start_workflow(
        Workflows.AGENT_RUN,
        AgentRunRequest(
            question=question,
            user=user,
            history=[ConversationTurn(turn.question, turn.answer) for turn in body.history],
            pending=services.pending_clarification(user, await asked_run(client, body.reply_to)),
        ),
        id=run_id,
        task_queue=AGENT,
    )
    trace_id = trace.get_current_span().get_span_context().trace_id
    return {"run_id": run_id, "trace_id": format(trace_id, "032x") if trace_id else ""}


@app.get("/agent/runs/{run_id}")
async def get_run(
    run_id: str, user: UserContext = Depends(current_user), client: Client = Depends(temporal)
) -> dict[str, object]:
    try:
        state = await read_run_state(client.get_workflow_handle(run_id, result_type=AgentRunState))
    except RunNotFoundError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    except RunUnavailableError as error:
        raise HTTPException(status_code=503, detail=str(error), headers={"Retry-After": "5"}) from error
    if not services.may_read_run(user, state):
        raise HTTPException(status_code=404, detail="Run not found")
    return {"run_id": run_id, **asdict(state)}


@app.get("/traces/{trace_id}")
async def trace_summary(trace_id: str, user: UserContext = Depends(current_user)) -> dict[str, object]:
    try:
        return await services.trace_summary(trace_id, SignozTraces(signoz))
    except services.NotFoundError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error


async def boundary_log() -> PostgresOpsStore:
    return PostgresOpsStore(await pool())


@app.get("/boundary", dependencies=[Depends(current_user)])
async def boundary(log: PostgresOpsStore = Depends(boundary_log)) -> dict[str, object]:
    return await ops_services.boundary_status(log, datetime.now(UTC))


async def request_log() -> PostgresRequestLog:
    return PostgresRequestLog(await pool())


async def incident_feed() -> PostgresIncidentDesk:
    return PostgresIncidentDesk(await pool())


@app.get("/me/requests")
async def my_requests(
    user: UserContext = Depends(current_user),
    log: PostgresRequestLog = Depends(request_log),
    feed: PostgresIncidentDesk = Depends(incident_feed),
) -> list[dict[str, object]]:
    return await services.requests_for(user, log, feed, datetime.now(UTC))


async def ticket_desk() -> PostgresTicketDesk:
    return PostgresTicketDesk(await pool())


class HandoffRequest(BaseModel):
    question: str = Field(max_length=4000)


class DeskReply(BaseModel):
    text: str = Field(max_length=4000)
    resolve: bool = False


def desk_error(error: Exception) -> HTTPException:
    status = {
        services.ForbiddenError: 403,
        services.NotFoundError: 404,
        services.ConflictError: 409,
        services.InvalidQuestionError: 422,
    }[type(error)]
    return HTTPException(status_code=status, detail=str(error))


DESK_ERRORS = (services.ForbiddenError, services.NotFoundError, services.ConflictError, services.InvalidQuestionError)


@app.get("/agent/runs/{run_id}/surface")
async def run_surface(
    run_id: str,
    user: UserContext = Depends(current_user),
    client: Client = Depends(temporal),
    log: PostgresRequestLog = Depends(request_log),
    feed: PostgresIncidentDesk = Depends(incident_feed),
) -> list[dict[str, object]]:
    try:
        state = await read_run_state(client.get_workflow_handle(run_id, result_type=AgentRunState))
    except RunNotFoundError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    except RunUnavailableError as error:
        raise HTTPException(status_code=503, detail=str(error), headers={"Retry-After": "5"}) from error
    if not services.may_read_run(user, state):
        raise HTTPException(status_code=404, detail="Run not found")
    item = find_request(await services.requests_for(user, log, feed, datetime.now(UTC)), state.approval_id)
    if item is None:
        raise HTTPException(status_code=404, detail="This answer has no request card")
    return request_surface(item)


@app.post("/agent/runs/{run_id}/handoff", status_code=201)
async def hand_off(
    run_id: str,
    body: HandoffRequest,
    user: UserContext = Depends(current_user),
    client: Client = Depends(temporal),
    desk: PostgresTicketDesk = Depends(ticket_desk),
) -> dict[str, str]:
    try:
        state = await read_run_state(client.get_workflow_handle(run_id, result_type=AgentRunState))
    except RunNotFoundError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    except RunUnavailableError as error:
        raise HTTPException(status_code=503, detail=str(error), headers={"Retry-After": "5"}) from error
    try:
        return await services.hand_off(user, run_id, state, body.question, desk)
    except DESK_ERRORS as error:
        raise desk_error(error) from error


@app.get("/desk/tickets")
async def desk_queue(
    show: str = "open", user: UserContext = Depends(current_user), desk: PostgresTicketDesk = Depends(ticket_desk)
) -> list[dict[str, object]]:
    try:
        return await services.desk_queue(user, desk, show, datetime.now(UTC))
    except DESK_ERRORS as error:
        raise desk_error(error) from error


@app.get("/desk/tickets/{ticket_id}")
async def desk_ticket(
    ticket_id: str, user: UserContext = Depends(current_user), desk: PostgresTicketDesk = Depends(ticket_desk)
) -> dict[str, object]:
    try:
        return await services.desk_ticket(user, desk, ticket_id, datetime.now(UTC))
    except DESK_ERRORS as error:
        raise desk_error(error) from error


class Assignment(BaseModel):
    # Leave it out to take the ticket yourself; null puts it back in the queue.
    assignee: str | None = ""


@app.get("/desk/agents")
async def desk_agents(user: UserContext = Depends(current_user)) -> list[str]:
    try:
        return services.desk_agents(user, settings.desk_agents, settings.login_users)
    except DESK_ERRORS as error:
        raise desk_error(error) from error


@app.post("/desk/tickets/{ticket_id}/assign")
async def assign_ticket(
    ticket_id: str,
    body: Assignment | None = None,
    user: UserContext = Depends(current_user),
    desk: PostgresTicketDesk = Depends(ticket_desk),
) -> dict[str, object]:
    try:
        agents = services.desk_agents(user, settings.desk_agents, settings.login_users)
        await services.assign_ticket(user, desk, ticket_id, (body or Assignment()).assignee, agents)
        return await services.desk_ticket(user, desk, ticket_id, datetime.now(UTC))
    except DESK_ERRORS as error:
        raise desk_error(error) from error


@app.post("/desk/tickets/{ticket_id}/replies")
async def reply_to_ticket(
    ticket_id: str,
    body: DeskReply,
    user: UserContext = Depends(current_user),
    desk: PostgresTicketDesk = Depends(ticket_desk),
) -> dict[str, object]:
    try:
        await services.reply_to_ticket(user, desk, ticket_id, body.text, body.resolve)
        return await services.desk_ticket(user, desk, ticket_id, datetime.now(UTC))
    except DESK_ERRORS as error:
        raise desk_error(error) from error


class RequesterReply(BaseModel):
    text: str = Field(max_length=4000)


@app.get("/me/tickets/{ticket_id}")
async def my_ticket(
    ticket_id: str, user: UserContext = Depends(current_user), desk: PostgresTicketDesk = Depends(ticket_desk)
) -> dict[str, object]:
    try:
        return await services.my_ticket(user, desk, ticket_id, datetime.now(UTC))
    except DESK_ERRORS as error:
        raise desk_error(error) from error


@app.post("/me/tickets/{ticket_id}/replies")
async def reply_to_my_ticket(
    ticket_id: str,
    body: RequesterReply,
    user: UserContext = Depends(current_user),
    desk: PostgresTicketDesk = Depends(ticket_desk),
) -> dict[str, object]:
    try:
        await services.reply_as_requester(user, desk, ticket_id, body.text)
        return await services.my_ticket(user, desk, ticket_id, datetime.now(UTC))
    except DESK_ERRORS as error:
        raise desk_error(error) from error


@app.get("/incidents/mine")
async def my_incidents(user: UserContext = Depends(current_user)) -> list[dict[str, object]]:
    return await services.incidents_for(user, PostgresIncidentDesk(await pool()))


@app.get("/approvals")
async def list_approvals(
    user: UserContext = Depends(current_user), approvals: PostgresApprovalInbox = Depends(inbox)
) -> list[dict[str, object]]:
    try:
        leases = {"read": settings.access_read_seconds, "write": settings.access_write_seconds}
        acting_for = await approval_services.acting_for(user, PostgresDelegationBook(await pool()))
        db = await pool()
        context = {"people": PostgresDirectory(db), "holdings": PostgresAccessHoldings(db)}
        return await services.approvals_for(user, approvals, leases, acting_for, **context)
    except services.ForbiddenError as error:
        raise HTTPException(status_code=403, detail=str(error)) from error


class NotificationsRead(BaseModel):
    ids: list[int] | None = Field(default=None, max_length=200)


@app.get("/notifications")
async def list_notifications(
    user: UserContext = Depends(current_user), feed: PostgresNotificationFeed = Depends(notification_feed)
) -> dict[str, object]:
    return await services.notifications_for(user, feed)


@app.post("/notifications/read")
async def read_notifications(
    body: NotificationsRead,
    user: UserContext = Depends(current_user),
    feed: PostgresNotificationFeed = Depends(notification_feed),
) -> dict[str, int]:
    return {"marked": await services.mark_notifications_read(user, feed, body.ids)}


@app.post("/approvals/{approval_id}/decision", status_code=202)
async def decide(
    approval_id: str,
    body: ApprovalRequest,
    user: UserContext = Depends(current_user),
    client: Client = Depends(temporal),
    approvals: PostgresApprovalInbox = Depends(inbox),
    notices: PostgresNotifier = Depends(notifier),
) -> dict[str, str | bool | int]:
    try:
        acting_for = await approval_services.acting_for(user, PostgresDelegationBook(await pool()))
        outcome = await services.decide(approval_id, user, body.approved, approvals, body.comment, acting_for)
    except services.NotFoundError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    except services.ConflictError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    except services.ForbiddenError as error:
        raise HTTPException(status_code=403, detail=str(error)) from error
    chosen = body.hours * 3600 if body.hours else body.days * 86400 if body.days else None
    lease = services.approved_lease(outcome, chosen)
    decision = ApprovalDecision(
        approved=body.approved, approver_id=user.user_id, comment=body.comment, lease_seconds=lease
    )
    await client.get_workflow_handle(outcome.run_id).signal(Signals.APPROVAL, decision)
    await services.announce_decision(outcome, user, body.comment, notices)
    return {
        "approval_id": approval_id,
        "run_id": outcome.run_id,
        "decision": "approved" if outcome.approved else "denied",
        "final": outcome.final,
        "step": outcome.step,
        "total": outcome.total,
    }
