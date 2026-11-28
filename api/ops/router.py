import asyncio
import socket
from dataclasses import asdict
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from temporalio.client import Client

from api.auth import current_user
from api.ops import services
from api.ops.adapters import (
    ClusterUnavailableError,
    GatewayModelControl,
    KubernetesCluster,
    PostgresOpsStore,
    SocketEgressProbe,
    TemporalReconcilerTrigger,
    TemporalWorkflows,
)
from api.ops.flood import run_flood
from api.postgres import PostgresIncidentDesk
from api.runs import RunNotFoundError, RunUnavailableError, read_run_state
from api.signoz import SignozClient, SignozMetrics
from common.config import settings
from common.db import pool
from common.llm import LLMProvider
from common.models import AgentRunState, UserContext
from common.queue_stats import TemporalQueueInspector

router = APIRouter(prefix="/ops")
signoz = SignozClient(settings.signoz_url, settings.signoz_email, settings.signoz_password)
background: set[asyncio.Task] = set()


class KillRequest(BaseModel):
    target: str


class OutageRequest(BaseModel):
    seconds: float


class GpuLaneRequest(BaseModel):
    down: bool


class EgressWindowRequest(BaseModel):
    open: bool


class EgressRequest(BaseModel):
    target: str | None = Field(default=None, max_length=300)


class IncidentUpdateRequest(BaseModel):
    text: str = Field(max_length=4000)
    resolve: bool = False


class FloodRequest(BaseModel):
    documents: int = 200
    questions: int = 50


def operator(user: UserContext = Depends(current_user)) -> UserContext:
    if not services.can_operate(user):
        raise HTTPException(status_code=403, detail="Only operators can use the operations console")
    return user


def chaos_operator(user: UserContext = Depends(operator)) -> UserContext:
    if not settings.chaos_enabled:
        raise HTTPException(status_code=403, detail="Chaos controls are disabled in this environment")
    return user


def temporal(request: Request) -> Client:
    client = getattr(request.app.state, "temporal", None)
    if client is None:
        raise HTTPException(status_code=503, detail="Temporal is not connected")
    return client


async def store() -> PostgresOpsStore:
    return PostgresOpsStore(await pool())


def cluster() -> KubernetesCluster:
    return KubernetesCluster(settings.k8s_namespace)


async def _act(call: Any) -> Any:
    try:
        return await call
    except services.ChaosError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    except services.NothingToBreakError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    except ClusterUnavailableError as error:
        raise HTTPException(status_code=503, detail=str(error)) from error


@router.get("/state", dependencies=[Depends(operator)])
async def state(client: Client = Depends(temporal), ops: PostgresOpsStore = Depends(store)) -> dict[str, Any]:
    snapshot = await services.snapshot(
        TemporalQueueInspector(client),
        TemporalWorkflows(client),
        cluster(),
        GatewayModelControl(settings.gateway_pods_url),
        SignozMetrics(signoz),
        ops,
    )
    return {**snapshot, "chaos_enabled": settings.chaos_enabled}


@router.post("/chaos/kill-worker", status_code=202)
async def kill_worker(
    body: KillRequest, user: UserContext = Depends(chaos_operator), ops: PostgresOpsStore = Depends(store)
) -> dict[str, str]:
    pod = await _act(services.kill_worker(body.target, cluster(), ops, user.user_id))
    return {"killed": pod}


@router.post("/chaos/model-outage", status_code=202)
async def model_outage(
    body: OutageRequest, user: UserContext = Depends(chaos_operator), ops: PostgresOpsStore = Depends(store)
) -> dict[str, float]:
    await _act(services.model_outage(body.seconds, GatewayModelControl(settings.gateway_pods_url), ops, user.user_id))
    return {"failing_for_seconds": body.seconds}


@router.post("/chaos/agent-workers", status_code=202)
async def agent_workers(
    body: GpuLaneRequest, user: UserContext = Depends(chaos_operator), ops: PostgresOpsStore = Depends(store)
) -> dict[str, bool]:
    await _act(services.agent_workers(body.down, cluster(), ops, user.user_id))
    return {"agent_workers_stopped": body.down}


@router.post("/chaos/worker-node", status_code=202)
async def worker_node(
    body: GpuLaneRequest, user: UserContext = Depends(chaos_operator), ops: PostgresOpsStore = Depends(store)
) -> dict[str, object]:
    result = await _act(services.worker_node(body.down, cluster(), ops, user.user_id))
    return {"worker_node_drained": body.down, **result}


@router.post("/chaos/gpu-lane", status_code=202)
async def gpu_lane(
    body: GpuLaneRequest, user: UserContext = Depends(chaos_operator), ops: PostgresOpsStore = Depends(store)
) -> dict[str, bool]:
    await _act(services.gpu_lane(body.down, cluster(), ops, user.user_id))
    return {"gpu_lane_down": body.down}


@router.post("/chaos/corrupt-index", status_code=202)
async def corrupt_index(
    user: UserContext = Depends(chaos_operator), ops: PostgresOpsStore = Depends(store)
) -> dict[str, Any]:
    return await _act(services.corrupt_index(ops, user.user_id))


@router.post("/chaos/flood", status_code=202)
async def flood(
    body: FloodRequest, user: UserContext = Depends(chaos_operator), ops: PostgresOpsStore = Depends(store)
) -> dict[str, int]:
    documents, questions = await _act(_validated(body))
    task = asyncio.create_task(run_flood(settings.ops_target_url, documents, questions, ops, user.user_id))
    background.add(task)
    task.add_done_callback(background.discard)
    return {"documents": documents, "questions": questions}


async def _validated(body: FloodRequest) -> tuple[int, int]:
    return services.validate_flood(body.documents, body.questions)


@router.post("/reconcile", status_code=202)
async def reconcile(
    user: UserContext = Depends(operator),
    client: Client = Depends(temporal),
    ops: PostgresOpsStore = Depends(store),
) -> dict[str, str]:
    await services.run_reconciler(TemporalReconcilerTrigger(client), ops, user.user_id)
    return {"reconciler": "triggered"}


@router.post("/egress-check")
async def egress_check(
    body: EgressRequest | None = None,
    user: UserContext = Depends(operator),
    ops: PostgresOpsStore = Depends(store),
) -> dict[str, Any]:
    origin = {"pod": socket.gethostname(), "node": settings.node_name}
    try:
        return await services.check_egress(SocketEgressProbe(), ops, user.user_id, origin, body and body.target)
    except services.EgressTargetError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error


@router.get("/egress-policy", dependencies=[Depends(operator)])
async def egress_policy(ops: PostgresOpsStore = Depends(store)) -> dict[str, Any]:
    items = await _act(cluster().network_policies())
    if services.egress_window_expired(items, datetime.now(UTC)):
        await services.seal_egress_window(cluster(), ops, "auto-seal")
        items = await _act(cluster().network_policies())
    return services.explain_egress_policies(items)


async def _seal_later(ops: PostgresOpsStore) -> None:
    await asyncio.sleep(services.EGRESS_WINDOW_SECONDS)
    items = await cluster().network_policies()
    if services.egress_window_expired(items, datetime.now(UTC)):
        await services.seal_egress_window(cluster(), ops, "auto-seal")


@router.post("/chaos/egress-window", status_code=202)
async def egress_window(
    body: EgressWindowRequest, user: UserContext = Depends(chaos_operator), ops: PostgresOpsStore = Depends(store)
) -> dict[str, Any]:
    if not body.open:
        return await _act(services.seal_egress_window(cluster(), ops, user.user_id))
    result = await _act(services.open_egress_window(cluster(), ops, user.user_id, datetime.now(UTC)))
    task = asyncio.create_task(_seal_later(ops))
    background.add(task)
    task.add_done_callback(background.discard)
    return result


def _incident_errors(error: Exception) -> HTTPException:
    status = 404 if isinstance(error, services.IncidentNotFoundError) else 422
    return HTTPException(status_code=status, detail=str(error))


@router.get("/runs/{run_id}", dependencies=[Depends(operator)])
async def run_lookup(run_id: str, client: Client = Depends(temporal)) -> dict[str, Any]:
    try:
        state = await read_run_state(client.get_workflow_handle(run_id.strip(), result_type=AgentRunState))
    except RunNotFoundError as error:
        raise HTTPException(status_code=404, detail="No request with that ID") from error
    except RunUnavailableError as error:
        raise HTTPException(status_code=503, detail=str(error)) from error
    return {"run_id": run_id.strip(), **asdict(state)}


@router.get("/incidents/{incident_id}", dependencies=[Depends(operator)])
async def incident(incident_id: str) -> dict[str, Any]:
    try:
        return await services.incident_detail(incident_id, PostgresIncidentDesk(await pool()))
    except services.IncidentNotFoundError as error:
        raise _incident_errors(error) from error


class IncidentFields(BaseModel):
    title: str = Field(max_length=400)
    system: str | None = Field(default=None, max_length=40)


def embedder() -> LLMProvider:
    return LLMProvider()


@router.get("/incident-systems", dependencies=[Depends(operator)])
async def incident_systems() -> list[str]:
    return list(services.INCIDENT_SYSTEMS)


@router.post("/incidents", status_code=201)
async def open_incident(
    body: IncidentFields,
    user: UserContext = Depends(operator),
    ops: PostgresOpsStore = Depends(store),
    text_embedder: LLMProvider = Depends(embedder),
) -> dict[str, Any]:
    desk = PostgresIncidentDesk(await pool())
    try:
        return await services.open_incident(body.title, body.system, desk, text_embedder, ops, user.user_id)
    except services.IncidentUpdateError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error


@router.patch("/incidents/{incident_id}")
async def edit_incident(
    incident_id: str,
    body: IncidentFields,
    user: UserContext = Depends(operator),
    ops: PostgresOpsStore = Depends(store),
    text_embedder: LLMProvider = Depends(embedder),
) -> dict[str, Any]:
    desk = PostgresIncidentDesk(await pool())
    try:
        return await services.edit_incident(
            incident_id, body.title, body.system, desk, text_embedder, ops, user.user_id
        )
    except (services.IncidentNotFoundError, services.IncidentUpdateError) as error:
        raise _incident_errors(error) from error


@router.post("/incidents/{incident_id}/updates")
async def incident_update(
    incident_id: str,
    body: IncidentUpdateRequest,
    user: UserContext = Depends(operator),
    ops: PostgresOpsStore = Depends(store),
) -> dict[str, Any]:
    desk = PostgresIncidentDesk(await pool())
    try:
        return await services.update_incident(incident_id, body.text, body.resolve, desk, ops, user.user_id)
    except (services.IncidentNotFoundError, services.IncidentUpdateError) as error:
        raise _incident_errors(error) from error
