import asyncio
import uuid
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from typing import Any

from psycopg_pool import AsyncConnectionPool
from temporalio.client import Client, WorkflowFailureError
from temporalio.exceptions import WorkflowAlreadyStartedError
from temporalio.service import RPCError

from agent.postgres import PostgresAuditLog
from api import services as desk
from api.access import services
from api.access.postgres import PostgresAccessGrants
from api.approvals import services as delegations
from api.approvals.postgres import PostgresDelegationBook
from api.catalog import services as catalog
from api.directory.postgres import PostgresDirectory
from api.postgres import PostgresApprovalInbox
from common.models import AgentRunRequest, ApprovalDecision, DirectoryEntry, Resource, UserContext
from common.names import POLICY_APPROVER, Signals, Workflows
from common.notifications import PostgresNotifier
from common.queues import AGENT, TOOLS
from common.resources import PostgresResources

SETTLE_POLLS = 20
SETTLE_PAUSE = 0.5
WAIT_SECONDS = 25
APPROVED_NOTE = "Approved when requested"


@contextmanager
def translated() -> Iterator[None]:
    try:
        yield
    except (catalog.CatalogForbiddenError, desk.ForbiddenError) as error:
        raise services.AccessForbiddenError(str(error)) from error
    except (catalog.CatalogNotFoundError, desk.NotFoundError) as error:
        raise services.AccessNotFoundError(str(error)) from error
    except (catalog.CatalogError, desk.ConflictError) as error:
        raise services.AccessError(str(error)) from error


class AccessOperations:
    def __init__(self, db: AsyncConnectionPool, client: Client) -> None:
        self._client = client
        self._people = PostgresDirectory(db)
        self._resources = PostgresResources(db)
        self._grants = PostgresAccessGrants(db)
        self._inbox = PostgresApprovalInbox(db)
        self._notifier = PostgresNotifier(db)
        self._audit = PostgresAuditLog(db)
        self._delegations = PostgresDelegationBook(db)

    async def people(self) -> list[DirectoryEntry]:
        return await self._people.all()

    async def resources(self) -> list[Resource]:
        return await self._resources.all()

    async def person_access(self, actor: UserContext, person_id: str) -> dict[str, Any]:
        return await services.person_access(actor, person_id, self._people, self._resources, self._grants)

    async def resource_access(self, actor: UserContext, resource_id: str) -> dict[str, Any]:
        return await services.resource_access(actor, resource_id, self._people, self._resources, self._grants)

    async def request(self, actor: UserContext, person_id: str, resource_id: str, role: str, reason: str) -> dict:
        with translated():
            run = await services.on_behalf(actor, person_id, resource_id, role, reason, self._people, self._resources)
            return await self._start(actor, run)

    async def change(self, actor: UserContext, grant_id: str, role: str, reason: str) -> dict[str, Any]:
        with translated():
            run, old = await services.change(actor, grant_id, role, reason, self._people, self._resources, self._grants)
            outcome = await self._start(actor, run)
            removed = False
            if outcome["status"] == "approved" and await self._finished(outcome["run_id"]):
                ended = await self._end(actor, old, f"Changed to {role}: {reason.strip()}")
                removed = ended["status"] == "revoked"
            held = {"system": old["system"], "display_name": old["display_name"]}
            return {**outcome, **held, "replaces": old["grant_id"], "old_removed": removed}

    async def revoke(self, actor: UserContext, grant_id: str, reason: str) -> dict[str, Any]:
        grant = await services.revocation(actor, grant_id, reason, self._people, self._resources, self._grants)
        return await self._end(actor, grant, reason.strip())

    async def verify(self, actor: UserContext, grant_id: str) -> dict[str, Any]:
        await services.verification(actor, grant_id, self._people, self._resources, self._grants)
        handle = await self._client.start_workflow(
            Workflows.VERIFY_ACCESS, grant_id, id=f"verify-{grant_id}-{uuid.uuid4().hex[:8]}", task_queue=TOOLS
        )
        result = await asyncio.wait_for(handle.result(), timeout=WAIT_SECONDS)
        if result is None:
            raise services.AccessError("This grant is simulated, so there is no live system to ask")
        return result

    async def approvals(self, actor: UserContext) -> list[dict[str, Any]]:
        with translated():
            acting_for = await delegations.acting_for(actor, self._delegations)
            return await desk.approvals_for(actor, self._inbox, acting_for=acting_for)

    async def decide(self, actor: UserContext, approval_id: str, approve: bool, note: str) -> dict[str, Any]:
        with translated():
            acting_for = await delegations.acting_for(actor, self._delegations)
            outcome = await desk.decide(approval_id, actor, approve, self._inbox, note, acting_for)
        await self._signal(outcome, actor, note)
        status = ("approved" if outcome.final else "step approved") if approve else "denied"
        return {"approval_id": approval_id, "status": status}

    async def _signal(self, outcome: desk.DecisionOutcome, actor: UserContext, note: str) -> None:
        decision = ApprovalDecision(approved=outcome.approved, approver_id=actor.user_id, comment=note)
        await self._client.get_workflow_handle(outcome.run_id).signal(Signals.APPROVAL, decision)
        await desk.announce_decision(outcome, actor, note, self._notifier, self._people)

    async def _start(self, actor: UserContext, run: AgentRunRequest) -> dict[str, Any]:
        run_id = f"agent-{uuid.uuid4()}"
        await self._client.start_workflow(Workflows.AGENT_RUN, run, id=run_id, task_queue=AGENT)
        approval = await self._routed(run_id)
        status = services.settlement(actor, approval)
        if status == "decide":
            status = await self._approve(actor, approval)
        return {
            "run_id": run_id,
            "status": status,
            "approval_id": approval["approval_id"] if approval else None,
            "approver_id": approval["approver_id"] if approval else None,
            "approver_group": approval["approver_group"] if approval else None,
        }

    async def _routed(self, run_id: str) -> dict[str, Any] | None:
        approval = None
        for _ in range(SETTLE_POLLS):
            approval = await self._inbox.for_run(run_id)
            if approval and not (approval["status"] == "PENDING" and approval["approver_id"] == POLICY_APPROVER):
                return approval
            await asyncio.sleep(SETTLE_PAUSE)
        return approval

    async def _approve(self, actor: UserContext, approval: dict[str, Any]) -> str:
        try:
            outcome = await desk.decide(approval["approval_id"], actor, True, self._inbox, APPROVED_NOTE)
        except desk.ConflictError:
            return services.settlement(actor, await self._inbox.for_run(approval["run_id"]))
        await self._signal(outcome, actor, APPROVED_NOTE)
        return "approved" if outcome.final else "pending"

    async def _finished(self, run_id: str) -> bool:
        try:
            await asyncio.wait_for(self._client.get_workflow_handle(run_id).result(), timeout=WAIT_SECONDS)
        except (TimeoutError, WorkflowFailureError):
            return False
        return True

    async def _end(self, actor: UserContext, grant: dict[str, Any], reason: str) -> dict[str, Any]:
        grant_id = grant["grant_id"]
        await self._audit.record(actor.user_id, "access.removed-early", {"grant_id": grant_id, "reason": reason})
        try:
            handle = await self._client.start_workflow(
                Workflows.REVOKE_ACCESS, grant_id, id=f"revoke-{grant_id}", task_queue=TOOLS
            )
        except WorkflowAlreadyStartedError:
            handle = self._client.get_workflow_handle(f"revoke-{grant_id}")
        await asyncio.wait_for(handle.result(), timeout=WAIT_SECONDS)
        with suppress(RPCError):
            await self._client.get_workflow_handle(f"lease-{grant_id}").cancel()
        if grant["requester_id"] != actor.user_id:
            people = {entry.user_id: entry.display_name for entry in await self._people.all()}
            await self._notifier.notify(
                [grant["requester_id"]],
                "access",
                f"Your {grant['role']} access to {grant['system']} was removed",
                f"{people.get(actor.user_id, actor.user_id)} removed it: {reason}",
                "#catalog",
            )
        return {
            "grant_id": grant_id,
            "status": "revoked",
            "system": grant["system"],
            "requester_id": grant["requester_id"],
        }
