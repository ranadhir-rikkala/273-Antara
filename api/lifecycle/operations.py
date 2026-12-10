from contextlib import suppress
from datetime import UTC, datetime
from typing import Any

from psycopg_pool import AsyncConnectionPool
from temporalio.client import Client
from temporalio.exceptions import WorkflowAlreadyStartedError

from agent.postgres import PostgresAuditLog
from api.lifecycle import services
from api.lifecycle.postgres import (
    PostgresBirthrights,
    PostgresLifecycleApprovals,
    PostgresLifecycleEvents,
    PostgresLiveGrants,
    PostgresPeopleStore,
)
from common.config import settings
from common.models import DirectoryEntry, LifecycleAsk, LifecycleRequest, UserContext
from common.names import Workflows
from common.queues import TOOLS
from common.resources import PostgresResources

WORKFLOWS = {services.JOINER: Workflows.JOINER, services.MOVER: Workflows.MOVER, services.LEAVER: Workflows.LEAVER}


def workflow_id(event_id: str) -> str:
    return f"lifecycle-{event_id}"


class LifecycleOperations:
    def __init__(self, db: AsyncConnectionPool, client: Client | None) -> None:
        self._client = client
        self._people = PostgresPeopleStore(db)
        self._policies = PostgresBirthrights(db)
        self._resources = PostgresResources(db)
        self._grants = PostgresLiveGrants(db)
        self._approvals = PostgresLifecycleApprovals(db)
        self._events = PostgresLifecycleEvents(db)
        self._audit = PostgresAuditLog(db)

    async def view(self, actor: UserContext) -> dict[str, Any]:
        return await services.lifecycle_view(actor, self._people, self._events, self._policies, self._resources)

    async def timeline(self, actor: UserContext, user_id: str) -> list[dict[str, Any]]:
        return await services.timeline(actor, user_id, self._people, self._events)

    async def _prepare(self, actor: UserContext, ask: LifecycleAsk) -> tuple:
        return await services.prepare(
            ask,
            actor,
            self._people,
            self._policies,
            self._resources,
            self._grants,
            self._approvals,
            settings.lifecycle_principal_template,
            settings.lifecycle_overlap_seconds,
            datetime.now(UTC).date(),
        )

    async def preview(self, actor: UserContext, ask: LifecycleAsk) -> dict[str, Any]:
        _, after, plan = await self._prepare(actor, ask)
        return {"person": after.user_id, "plan": services.describe(plan)}

    async def start(self, actor: UserContext, ask: LifecycleAsk) -> dict[str, Any]:
        before, after, plan = await self._prepare(actor, ask)
        request = await services.commit(
            ask,
            actor,
            before,
            after,
            self._people,
            self._events,
            self._audit,
            settings.lifecycle_overlap_seconds,
            plan.effective_at,
        )
        started = await self.launch(request)
        ending = await services.schedule_contract_end(after, actor, plan.ends_at, self._events, self._audit)
        if ending is not None:
            await self.launch(ending)
        return {**started, "plan": services.describe(plan)}

    async def begin(
        self, kind: str, before: DirectoryEntry | None, after: DirectoryEntry, actor_id: str, source: str
    ) -> dict[str, Any]:
        request = await services.begin(
            kind, before, after, actor_id, source, "", self._events, self._audit, settings.lifecycle_overlap_seconds
        )
        return await self.launch(request)

    async def launch(self, request: LifecycleRequest) -> dict[str, Any]:
        if self._client is None:
            raise services.LifecycleError("Temporal is not connected, so the lifecycle cannot start")
        run_id = workflow_id(request.event_id)
        with suppress(WorkflowAlreadyStartedError):
            await self._client.start_workflow(WORKFLOWS[request.kind], request, id=run_id, task_queue=TOOLS)
        return {"event_id": request.event_id, "workflow_id": run_id, "kind": request.kind, "user_id": request.user_id}
