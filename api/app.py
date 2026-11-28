import mimetypes
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated

from fastapi import Cookie, Depends, FastAPI, Form, HTTPException, Request, Response, UploadFile
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from opentelemetry import trace
from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
from prometheus_client import make_asgi_app
from pydantic import BaseModel, Field
from temporalio.client import Client
from temporalio.exceptions import WorkflowAlreadyStartedError

from api import accounts, services
from api.admission import BacklogGate, InflightLimit, LoadGate, Overloaded
from api.auth import SESSION_COOKIE, current_user, issue_session, tool_access
from api.metrics import PrometheusAdmissionMetrics
from api.ops import services as ops_services
from api.ops.adapters import PostgresOpsStore
from api.ops.router import router as ops_router
from api.postgres import (
    PostgresAccountStore,
    PostgresApprovalInbox,
    PostgresDocumentCatalog,
    PostgresIncidentDesk,
    PostgresRequestLog,
    PostgresTicketDesk,
)
from api.runs import RunNotFoundError, RunUnavailableError, read_run_state
from api.signoz import SignozClient, SignozTraces
from api.surfaces import find_request, request_surface
from common import storage
from common.config import settings
from common.db import pool
from common.models import AgentRunRequest, AgentRunState, ApprovalDecision, ConversationTurn, UserContext
from common.names import Signals, Workflows
from common.queue_stats import TemporalBacklogReader
from common.queues import AGENT, INGEST_CPU
from common.storage import S3ObjectStore
from common.temporal_client import connect
from reconciler.services import ingest_workflow_id

mimetypes.add_type("font/woff2", ".woff2")

STATIC_DIR = Path(__file__).parent / "static"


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


@asynccontextmanager
async def lifespan(app: FastAPI):
    app_state.temporal = await connect()
    app.state.temporal = app_state.temporal
    await storage.ensure_bucket()
    yield


app = FastAPI(title="Antara API", lifespan=lifespan)
app.mount("/metrics", make_asgi_app())
app.mount("/fonts", StaticFiles(directory=STATIC_DIR / "fonts"), name="fonts")
app.mount("/a2ui", StaticFiles(directory=STATIC_DIR / "a2ui"), name="a2ui")
app.include_router(ops_router)
FastAPIInstrumentor.instrument_app(app, excluded_urls="healthz,metrics")


@app.exception_handler(Overloaded)
async def overloaded(_: Request, error: Overloaded) -> JSONResponse:
    return JSONResponse({"detail": error.detail}, status_code=429, headers={"Retry-After": str(error.retry_after)})


class HistoryTurn(BaseModel):
    question: str = Field(max_length=4000)
    answer: str = Field(max_length=4000)


class AskRequest(BaseModel):
    question: str
    history: list[HistoryTurn] = Field(default_factory=list, max_length=10)


class ApprovalRequest(BaseModel):
    approved: bool
    comment: str = Field(default="", max_length=500)
    days: int | None = Field(default=None, ge=1, le=90)


def temporal() -> Client:
    if app_state.temporal is None:
        raise HTTPException(status_code=503, detail="Temporal is not connected")
    return app_state.temporal


async def catalog() -> PostgresDocumentCatalog:
    return PostgresDocumentCatalog(await pool())


async def inbox() -> PostgresApprovalInbox:
    return PostgresApprovalInbox(await pool())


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


@app.get("/", include_in_schema=False)
async def index() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html", headers=REVALIDATE)


@app.get("/ops", include_in_schema=False)
async def ops_console() -> FileResponse:
    return FileResponse(STATIC_DIR / "ops.html", headers=REVALIDATE)


@app.get("/login.js", include_in_schema=False)
async def login_script() -> FileResponse:
    return FileResponse(STATIC_DIR / "login.js", media_type="text/javascript", headers=REVALIDATE)


@app.get("/shell.css", include_in_schema=False)
async def shell_stylesheet() -> FileResponse:
    return FileResponse(STATIC_DIR / "shell.css", media_type="text/css", headers=REVALIDATE)


@app.get("/auth/config")
async def auth_config() -> dict[str, object]:
    return {
        "mode": settings.auth_mode,
        "issuer": settings.oidc_issuer,
        "client_id": settings.oidc_client_id,
        "users": [],
        "environment": settings.environment_label,
        "links": {"signoz": settings.signoz_ui_url, "temporal": settings.temporal_ui_url},
        "roles": accounts.ROLES,
    }


async def account_store() -> PostgresAccountStore:
    return PostgresAccountStore(await pool())


class AccountRequest(BaseModel):
    username: str = Field(max_length=64)
    password: str = Field(max_length=256)
    groups: list[str] = Field(max_length=10)


class AccountChange(BaseModel):
    groups: list[str] | None = Field(default=None, max_length=10)
    password: str | None = Field(default=None, max_length=256)
    disabled: bool | None = None


@app.get("/admin/accounts")
async def list_accounts(
    user: UserContext = Depends(current_user), store: PostgresAccountStore = Depends(account_store)
) -> list[dict[str, object]]:
    try:
        return await accounts.list_accounts(user, store, settings.login_users)
    except accounts.AccountError as error:
        raise HTTPException(status_code=error.status, detail=str(error)) from error


@app.post("/admin/accounts", status_code=201)
async def create_account(
    body: AccountRequest,
    user: UserContext = Depends(current_user),
    store: PostgresAccountStore = Depends(account_store),
) -> dict[str, object]:
    try:
        return await accounts.create_account(
            user, store, body.username, body.password, body.groups, settings.login_users
        )
    except accounts.AccountError as error:
        raise HTTPException(status_code=error.status, detail=str(error)) from error


@app.patch("/admin/accounts/{username}")
async def change_account(
    username: str,
    body: AccountChange,
    user: UserContext = Depends(current_user),
    store: PostgresAccountStore = Depends(account_store),
) -> dict[str, object]:
    try:
        return await accounts.update_account(user, store, username, body.groups, body.password, body.disabled)
    except accounts.AccountError as error:
        raise HTTPException(status_code=error.status, detail=str(error)) from error


class LoginRequest(BaseModel):
    username: str = Field(max_length=64)
    password: str = Field(max_length=256)


@app.post("/auth/login")
async def sign_in(
    body: LoginRequest, request: Request, store: PostgresAccountStore = Depends(account_store)
) -> JSONResponse:
    user = (
        await accounts.authenticate(store, body.username, body.password, settings.login_users)
        if settings.auth_mode == "password"
        else None
    )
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
async def who_am_i(user: UserContext = Depends(current_user)) -> dict[str, object]:
    return {"user_id": user.user_id, "groups": user.groups}


@app.get("/auth/check/{group}", include_in_schema=False)
async def check_tool_access(group: str, antara_session: Annotated[str, Cookie()] = "") -> Response:
    status = tool_access(group, antara_session)
    return Response(status_code=status, headers={"Location": "/ops"} if status == 302 else None)


@app.get("/healthz")
async def healthz() -> dict[str, bool]:
    return {"ok": True}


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
        return await services.readable_document(document_id, user, documents)
    except services.NotFoundError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error


class AudienceChange(BaseModel):
    groups: list[str] = Field(min_length=1, max_length=10)


@app.post(
    "/documents/{document_id}/versions", status_code=202, dependencies=[Depends(admission), Depends(admit_ingest)]
)
async def upload_version(
    document_id: str,
    file: UploadFile,
    user: UserContext = Depends(current_user),
    client: Client = Depends(temporal),
    documents: PostgresDocumentCatalog = Depends(catalog),
    store: S3ObjectStore = Depends(objects),
) -> dict[str, str]:
    try:
        request = await services.register_version(
            user, document_id, file.filename, file.content_type, await file.read(), store, documents
        )
    except services.TooLargeError as error:
        raise HTTPException(status_code=413, detail=str(error)) from error
    except services.NotFoundError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    except services.ForbiddenError as error:
        raise HTTPException(status_code=403, detail=str(error)) from error
    workflow_id = ingest_workflow_id(request.version_id)
    await client.start_workflow(Workflows.INGEST, request, id=workflow_id, task_queue=INGEST_CPU)
    return {"document_id": document_id, "version_id": request.version_id, "workflow_id": workflow_id}


@app.patch("/documents/{document_id}")
async def change_audience(
    document_id: str,
    body: AudienceChange,
    user: UserContext = Depends(current_user),
    documents: PostgresDocumentCatalog = Depends(catalog),
) -> dict[str, object]:
    try:
        await services.change_audience(user, document_id, body.groups, documents)
    except services.NotFoundError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    except services.ForbiddenError as error:
        raise HTTPException(status_code=403, detail=str(error)) from error
    return {"document_id": document_id, "groups": body.groups}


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


class NewTicket(BaseModel):
    title: str = Field(max_length=200)
    description: str = Field(max_length=4000)
    priority: str = "medium"


class TicketReply(BaseModel):
    text: str = Field(max_length=4000)


class TicketChange(BaseModel):
    priority: str | None = None
    reopen: bool = False


@app.post("/me/tickets", status_code=201)
async def open_ticket(
    body: NewTicket, user: UserContext = Depends(current_user), desk: PostgresTicketDesk = Depends(ticket_desk)
) -> dict[str, str]:
    try:
        return await services.open_ticket(user, desk, body.title, body.description, body.priority)
    except DESK_ERRORS as error:
        raise desk_error(error) from error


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
    body: TicketReply,
    user: UserContext = Depends(current_user),
    desk: PostgresTicketDesk = Depends(ticket_desk),
) -> dict[str, object]:
    try:
        await services.requester_reply(user, desk, ticket_id, body.text)
        return await services.my_ticket(user, desk, ticket_id, datetime.now(UTC))
    except DESK_ERRORS as error:
        raise desk_error(error) from error


@app.patch("/desk/tickets/{ticket_id}")
async def change_ticket(
    ticket_id: str,
    body: TicketChange,
    user: UserContext = Depends(current_user),
    desk: PostgresTicketDesk = Depends(ticket_desk),
) -> dict[str, object]:
    try:
        await services.change_ticket(user, desk, ticket_id, body.priority, body.reopen)
        return await services.desk_ticket(user, desk, ticket_id, datetime.now(UTC))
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


@app.post("/desk/tickets/{ticket_id}/assign")
async def assign_ticket(
    ticket_id: str, user: UserContext = Depends(current_user), desk: PostgresTicketDesk = Depends(ticket_desk)
) -> dict[str, object]:
    try:
        await services.assign_ticket(user, desk, ticket_id)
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


@app.get("/incidents/mine")
async def my_incidents(user: UserContext = Depends(current_user)) -> list[dict[str, object]]:
    return await services.incidents_for(user, PostgresIncidentDesk(await pool()))


@app.get("/approvals")
async def list_approvals(
    user: UserContext = Depends(current_user), approvals: PostgresApprovalInbox = Depends(inbox)
) -> list[dict[str, object]]:
    try:
        leases = {"read": settings.access_read_seconds, "write": settings.access_write_seconds}
        return await services.approvals_for(user, approvals, leases)
    except services.ForbiddenError as error:
        raise HTTPException(status_code=403, detail=str(error)) from error


@app.post("/approvals/{approval_id}/decision", status_code=202)
async def decide(
    approval_id: str,
    body: ApprovalRequest,
    user: UserContext = Depends(current_user),
    client: Client = Depends(temporal),
    approvals: PostgresApprovalInbox = Depends(inbox),
) -> dict[str, str]:
    try:
        outcome = await services.decide(approval_id, user, body.approved, approvals, body.comment)
    except services.NotFoundError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    except services.ConflictError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    except services.ForbiddenError as error:
        raise HTTPException(status_code=403, detail=str(error)) from error
    lease = body.days * 86400 if body.approved and body.days else None
    decision = ApprovalDecision(
        approved=body.approved, approver_id=user.user_id, comment=body.comment, lease_seconds=lease
    )
    await client.get_workflow_handle(outcome.run_id).signal(Signals.APPROVAL, decision)
    return {
        "approval_id": approval_id,
        "run_id": outcome.run_id,
        "decision": "approved" if outcome.approved else "denied",
    }
