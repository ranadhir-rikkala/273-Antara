import asyncio
from datetime import UTC, datetime
from typing import Any

from psycopg_pool import AsyncConnectionPool
from temporalio.client import Client, WorkflowFailureError
from temporalio.exceptions import WorkflowAlreadyStartedError

from agent.postgres import PostgresAuditLog
from api.access.operations import AccessOperations
from api.access.services import AccessError
from api.directory.postgres import PostgresDirectory
from common.config import settings
from common.models import BindingRemoval, ReviewCampaign, UserContext
from common.names import Signals, Workflows
from common.notifications import PostgresNotifier
from common.queues import TOOLS
from common.resources import PostgresResources
from governance import inbox, reviews
from governance.inbox import GovernanceError, GovernanceForbiddenError
from governance.postgres import PostgresGovernance, PostgresReviews

WAIT_SECONDS = 25
PARALLEL_CHANGES = 4
MANUAL_SCAN = "governance-scan-now"
TRAIL_LIMIT = 5000
FAILURES = (AccessError, GovernanceError, TimeoutError, WorkflowFailureError)


def review_workflow_id(review_id: str) -> str:
    return f"review-{review_id}"


class GovernanceOperations:
    def __init__(self, db: AsyncConnectionPool, client: Client) -> None:
        self._client = client
        self._store = PostgresGovernance(db)
        self._reviews = PostgresReviews(db)
        self._people = PostgresDirectory(db)
        self._resources = PostgresResources(db)
        self._audit = PostgresAuditLog(db)
        self._notifier = PostgresNotifier(db)
        self._access = AccessOperations(db, client)

    async def overview(self, user: UserContext) -> dict[str, Any]:
        return await inbox.overview(user, self._store, self._people)

    async def recommendations(self, user: UserContext, status: str, category: str | None) -> list[dict[str, Any]]:
        return await inbox.recommendations(user, self._store, self._people, status, category)

    async def rules(self, user: UserContext) -> list[dict[str, Any]]:
        return await inbox.rules(user, self._store)

    async def scan(self, user: UserContext) -> dict[str, Any]:
        if not inbox.is_admin(user):
            raise GovernanceForbiddenError("Only security leads run the governance agent on demand")
        try:
            await self._client.start_workflow(Workflows.GOVERNANCE_SCAN, "manual", id=MANUAL_SCAN, task_queue=TOOLS)
        except WorkflowAlreadyStartedError:
            return {"status": "running"}
        await self._audit.record(user.user_id, "governance.scan-started", {"workflow_id": MANUAL_SCAN})
        return {"status": "started"}

    async def accept(self, user: UserContext, recommendation_id: str, note: str) -> dict[str, Any]:
        row = await inbox.accept(user, recommendation_id, note, self._store, self._people, self._audit)
        try:
            outcome = await self._apply(user, row, note.strip() or f"Governance: {row['title']}")
            applied = outcome.pop("applied", True)
        except FAILURES as error:
            outcome, applied = {"error": str(error) or type(error).__name__}, False
        await inbox.settle(user.user_id, row, applied, outcome, self._store, self._audit)
        return {"recommendation_id": recommendation_id, "status": "ACCEPTED" if applied else "FAILED", **outcome}

    async def _apply(self, user: UserContext, row: dict[str, Any], reason: str) -> dict[str, Any]:
        action = row["action"]
        if action == "revoke":
            return await self._access.revoke(user, row["grant_id"], reason)
        if action == "downgrade":
            return await self._access.change(user, row["grant_id"], "read", reason)
        if action == "remind":
            await self._notifier.notify(
                [row["holder_id"]],
                "access",
                f"Your {row['role']} access to {row['system']} ends soon",
                f"{row.get('explanation') or row['summary']} Ask again from the Access catalog if you still need it.",
                "#catalog",
            )
            return {"reminded": row["holder_id"]}
        if action == "remove-binding":
            removal = BindingRemoval(row["recommendation_id"], user.user_id)
            result = await asyncio.wait_for(
                self._client.execute_workflow(
                    Workflows.REMOVE_BINDING,
                    removal,
                    id=f"remove-binding-{row['recommendation_id']}",
                    task_queue=TOOLS,
                ),
                timeout=WAIT_SECONDS,
            )
            return {**result, "applied": bool(result.get("removed"))}
        return {"acknowledged": True}

    async def dismiss(self, user: UserContext, recommendation_id: str, reason: str) -> dict[str, Any]:
        await inbox.dismiss(user, recommendation_id, reason, self._store, self._people, self._audit)
        return {"recommendation_id": recommendation_id, "status": "DISMISSED"}

    async def record_use(self, user: UserContext, grant_id: str, source: str, used_at: datetime | None) -> None:
        await inbox.record_use(user, grant_id, source, used_at, self._store, datetime.now(UTC))

    async def trail(
        self, user: UserContext, days: int, actor: str | None = None, kind: str | None = None
    ) -> list[dict[str, Any]]:
        return await inbox.trail(user, self._store, days, datetime.now(UTC), TRAIL_LIMIT, actor, kind, self._people)

    async def reviews(self, user: UserContext) -> list[dict[str, Any]]:
        return await reviews.campaigns(user, self._reviews, self._people)

    async def start_review(
        self, user: UserContext, name: str, department: str | None, days: int | None, auto_revoke: bool
    ) -> dict[str, Any]:
        started = await reviews.start(
            user,
            name,
            department,
            days or settings.governance_review_days,
            auto_revoke,
            self._people,
            self._resources,
            self._store,
            self._reviews,
            self._audit,
            self._notifier,
            datetime.now(UTC),
        )
        campaign = ReviewCampaign(started["review_id"], started["deadline"])
        await self._client.start_workflow(
            Workflows.ACCESS_REVIEW, campaign, id=review_workflow_id(campaign.review_id), task_queue=TOOLS
        )
        return started

    async def review(self, user: UserContext, review_id: str) -> dict[str, Any]:
        return await reviews.campaign(user, review_id, self._reviews, self._people)

    async def decide(
        self, user: UserContext, review_id: str, item_ids: list[str], decision: str, note: str
    ) -> dict[str, Any]:
        recorded = await reviews.decide(
            user, review_id, item_ids, decision, note, self._reviews, self._people, self._audit
        )
        review = await self._reviews.review(review_id)
        reason = f"Access review '{review['name'] if review else review_id}': {note.strip()}"
        gate = asyncio.Semaphore(PARALLEL_CHANGES)

        async def apply(item: dict[str, Any]) -> dict[str, Any]:
            async with gate:
                try:
                    if item["decision"] == "revoke":
                        await self._access.revoke(user, item["grant_id"], reason)
                        outcome = "revoked"
                    else:
                        changed = await self._access.change(user, item["grant_id"], "read", reason)
                        outcome = f"changed to read ({changed['status']})"
                except FAILURES as error:
                    outcome = f"not applied: {error}"
            await reviews.applied(item, outcome, self._reviews)
            return {"item_id": item["item_id"], "outcome": outcome}

        changes = [item for item in recorded if item["decision"] != "keep"]
        results = await asyncio.gather(*[apply(item) for item in changes])
        return {"decided": len(recorded), "results": list(results)}

    async def close_review(self, user: UserContext, review_id: str) -> dict[str, Any]:
        review = await reviews.request_close(user, review_id, self._reviews)
        await self._client.start_workflow(
            Workflows.ACCESS_REVIEW,
            ReviewCampaign(review_id, review["deadline"].isoformat()),
            id=review_workflow_id(review_id),
            task_queue=TOOLS,
            start_signal=Signals.CLOSE_REVIEW,
            start_signal_args=[user.user_id],
        )
        return {"review_id": review_id, "status": "closing"}
