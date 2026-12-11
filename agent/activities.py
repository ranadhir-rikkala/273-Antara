from dataclasses import replace
from functools import lru_cache
from typing import Any

from opentelemetry import trace
from psycopg_pool import AsyncConnectionPool
from temporalio import activity
from temporalio.exceptions import ApplicationError

from agent import approvals, services
from agent.ports import AccessConnector
from agent.postgres import (
    PostgresAnswerCache,
    PostgresApprovalChains,
    PostgresApprovalStore,
    PostgresAuditLog,
    PostgresDelegations,
    PostgresGrantRecords,
    PostgresIncidentUnitOfWork,
    PostgresPendingRequests,
    PostgresToolUnitOfWork,
)
from agent.tools import genai_tool
from api.directory.postgres import PostgresDirectory
from api.lifecycle.postgres import PostgresBirthrights
from common import gcp
from common.config import settings
from common.connectors import KubernetesRbacConnector
from common.db import pool
from common.llm import model_session
from common.models import (
    ApprovalOpenRequest,
    CachedAnswer,
    CacheLookupRequest,
    CacheStoreRequest,
    ChunkResult,
    ClarificationReply,
    GenerateRequest,
    IncidentReport,
    IncidentResult,
    ModelTurn,
    RetrieveRequest,
    StepRef,
    StepTicket,
    ToolRequest,
    ToolResult,
)
from common.names import Activities, Errors
from common.notifications import PostgresNotifier
from common.resources import PostgresResources
from ingest.retrieval import search_index


@activity.defn(name=Activities.CLASSIFY)
async def classify_request(question: str) -> str:
    async with model_session() as model:
        return await services.classify(question, model)


@activity.defn(name=Activities.RETRIEVE)
async def retrieve_documents(request: RetrieveRequest) -> list[ChunkResult]:
    db = await pool()
    async with model_session() as model:
        return await services.retrieve(
            request, search_index(db, model), PostgresAuditLog(db), activity.info().workflow_id
        )


def lease_caps() -> dict[str, int]:
    return {"read": settings.access_read_seconds, "write": settings.access_write_seconds}


@activity.defn(name=Activities.GENERATE)
async def generate_answer(request: GenerateRequest) -> ModelTurn:
    async with model_session() as model:
        turn = await services.generate(request, model, settings.answer_min_score)
    db = await pool()
    turn = await services.settle(
        turn, request, PostgresDirectory(db), PostgresResources(db), lease_caps(), PostgresPendingRequests(db)
    )
    asker = request.user.user_id if request.user else None
    await services.record_harness(turn, activity.info().workflow_id, PostgresAuditLog(db), asker)
    return turn


@activity.defn(name=Activities.ANSWER_CLARIFICATION)
async def answer_clarification(reply: ClarificationReply) -> ModelTurn:
    db = await pool()
    return await services.answer_clarification(
        reply, PostgresDirectory(db), PostgresResources(db), lease_caps(), PostgresPendingRequests(db)
    )


tracer = trace.get_tracer("antara.tools")


@activity.defn(name=Activities.EXECUTE_TOOL)
async def execute_tool(request: ToolRequest) -> ToolResult:
    attributes = genai_tool(request.call.name, request.idempotency_key)
    try:
        with tracer.start_as_current_span(f"execute_tool {request.call.name}", attributes=attributes):
            db = await pool()
            result = await services.execute_tool(request, tool_unit_of_work(db))
            output = await services.provision_access(
                result.output,
                request.user.user_id,
                PostgresResources(db),
                PostgresDirectory(db),
                live_connectors(),
                PostgresGrantRecords(db),
                PostgresAuditLog(db),
            )
            return replace(result, output=output)
    except services.UnknownToolError as error:
        raise ApplicationError(str(error), type=Errors.UNKNOWN_TOOL, non_retryable=True) from error
    except services.PermissionDeniedError as error:
        raise ApplicationError(str(error), type=Errors.PERMISSION_DENIED, non_retryable=True) from error


@activity.defn(name=Activities.REVOKE_ACCESS)
async def revoke_access(grant_id: str) -> bool:
    db = await pool()
    revoked = await services.revoke_access(grant_id, tool_unit_of_work(db))
    await services.deprovision_access(grant_id, live_connectors(), PostgresGrantRecords(db), PostgresAuditLog(db))
    return revoked


@activity.defn(name=Activities.CHECK_ELIGIBILITY)
async def check_eligibility(request: ApprovalOpenRequest) -> str:
    db = await pool()
    return await services.check_eligibility(request, PostgresDirectory(db), PostgresResources(db))


@activity.defn(name=Activities.VERIFY_ACCESS)
async def verify_access(grant_id: str) -> dict[str, Any] | None:
    return await services.verify_access(grant_id, live_connectors(), PostgresGrantRecords(await pool()))


@lru_cache(maxsize=1)
def live_connectors() -> dict[str, AccessConnector]:
    kubernetes = KubernetesRbacConnector.in_cluster()
    return {**({"kubernetes": kubernetes} if kubernetes else {}), **gcp.from_key_file()}


def tool_unit_of_work(db: AsyncConnectionPool) -> PostgresToolUnitOfWork:
    return PostgresToolUnitOfWork(db, lease_caps())


@activity.defn(name=Activities.OPEN_APPROVAL)
async def open_approval(request: ApprovalOpenRequest) -> str:
    db = await pool()
    return await services.open_approval(
        request,
        PostgresApprovalStore(db),
        PostgresAuditLog(db),
        PostgresDirectory(db),
        PostgresResources(db),
        PostgresNotifier(db),
        PostgresBirthrights(db),
    )


@activity.defn(name=Activities.APPLY_POLICY)
async def apply_policy(approval_id: str) -> bool:
    db = await pool()
    return await services.apply_policy(
        approval_id, PostgresApprovalStore(db), PostgresAuditLog(db), PostgresNotifier(db)
    )


@activity.defn(name=Activities.ESCALATE_APPROVAL)
async def escalate_approval(approval_id: str) -> None:
    db = await pool()
    await services.escalate_approval(approval_id, PostgresApprovalStore(db), PostgresAuditLog(db), PostgresNotifier(db))


@activity.defn(name=Activities.EXPIRE_APPROVAL)
async def expire_approval(approval_id: str) -> None:
    db = await pool()
    await services.expire_approval(approval_id, PostgresApprovalStore(db), PostgresAuditLog(db), PostgresNotifier(db))


@activity.defn(name=Activities.OPEN_APPROVAL_CHAIN)
async def open_approval_chain(request: ApprovalOpenRequest) -> str:
    db = await pool()
    return await approvals.open_access_chain(
        request,
        PostgresApprovalStore(db),
        PostgresApprovalChains(db),
        PostgresAuditLog(db),
        PostgresDirectory(db),
        PostgresResources(db),
    )


@activity.defn(name=Activities.ACTIVATE_STEP)
async def activate_approval_step(request_id: str) -> StepTicket | None:
    db = await pool()
    try:
        return await approvals.activate_next_step(
            request_id,
            PostgresApprovalChains(db),
            PostgresDirectory(db),
            PostgresDelegations(db),
            PostgresNotifier(db),
            PostgresAuditLog(db),
            settings.approval_step_sla_seconds,
        )
    except approvals.ChainError as error:
        raise ApplicationError(str(error), type=Errors.APPROVAL_CHAIN, non_retryable=True) from error


@activity.defn(name=Activities.ESCALATE_STEP)
async def escalate_approval_step(ref: StepRef) -> StepTicket:
    db = await pool()
    return await approvals.escalate_step(
        ref,
        PostgresApprovalChains(db),
        PostgresDirectory(db),
        PostgresNotifier(db),
        PostgresAuditLog(db),
        settings.approval_step_sla_seconds,
    )


@activity.defn(name=Activities.EXPIRE_CHAIN)
async def expire_approval_chain(request_id: str) -> None:
    db = await pool()
    await approvals.expire_chain(request_id, PostgresApprovalChains(db), PostgresNotifier(db), PostgresAuditLog(db))


@activity.defn(name=Activities.REPORT_INCIDENT)
async def report_incident(report: IncidentReport) -> IncidentResult:
    async with model_session() as model:
        result = await services.report_incident(
            report,
            model,
            PostgresIncidentUnitOfWork(await pool()),
            settings.incident_window_minutes,
            settings.incident_similarity,
        )
    await services.announce_incident(result, PostgresNotifier(await pool()))
    return result


@activity.defn(name=Activities.CACHE_LOOKUP)
async def lookup_cached_answer(request: CacheLookupRequest) -> CachedAnswer | None:
    async with model_session() as model:
        cached = await services.lookup_cached_answer(
            request, model, PostgresAnswerCache(await pool()), settings.cache_ttl_hours, settings.cache_similarity
        )
    if cached is not None:
        await services.record_cached_harness(
            cached, activity.info().workflow_id, PostgresAuditLog(await pool()), request.user.user_id
        )
    return cached


@activity.defn(name=Activities.CACHE_STORE)
async def store_cached_answer(request: CacheStoreRequest) -> None:
    async with model_session() as model:
        await services.store_cached_answer(request, model, PostgresAnswerCache(await pool()))
