from datetime import UTC, datetime
from typing import Any

from temporalio import activity

from agent.activities import live_connectors
from agent.postgres import PostgresAuditLog
from api.directory.postgres import PostgresDirectory
from common.config import settings
from common.db import pool
from common.llm import model_session
from common.models import AccessScanOutcome, BindingRemoval, DriftOutcome, GovernanceScanReport
from common.names import Activities
from common.notifications import PostgresNotifier
from common.resources import PostgresResources
from governance import reviews, services
from governance.postgres import PostgresGovernance, PostgresReviews


def policy() -> services.Policy:
    return services.Policy(unused_days=settings.governance_unused_days, expiring_days=settings.governance_expiring_days)


@activity.defn(name=Activities.SCAN_DRIFT)
async def scan_drift() -> DriftOutcome:
    db = await pool()
    return await services.detect_drift(
        PostgresGovernance(db),
        PostgresDirectory(db),
        PostgresResources(db),
        live_connectors(),
        PostgresAuditLog(db),
        datetime.now(UTC),
        policy(),
    )


@activity.defn(name=Activities.SCAN_ACCESS)
async def scan_access(trigger: str) -> AccessScanOutcome:
    db = await pool()
    return await services.scan_access(
        PostgresGovernance(db),
        PostgresDirectory(db),
        PostgresResources(db),
        PostgresAuditLog(db),
        trigger,
        datetime.now(UTC),
        policy(),
    )


@activity.defn(name=Activities.EXPLAIN_FINDINGS)
async def explain_findings() -> int:
    store = PostgresGovernance(await pool())
    async with model_session() as model:
        return await services.explain(store, model, settings.governance_explain_limit)


@activity.defn(name=Activities.FINISH_SCAN)
async def finish_scan(report: GovernanceScanReport) -> None:
    db = await pool()
    await services.finish(PostgresGovernance(db), PostgresNotifier(db), report)


@activity.defn(name=Activities.CLOSE_REVIEW)
async def close_review(review_id: str, closed_by: str) -> list[str]:
    db = await pool()
    return await reviews.close(review_id, closed_by, PostgresReviews(db), PostgresAuditLog(db), PostgresNotifier(db))


@activity.defn(name=Activities.REMOVE_BINDING)
async def remove_binding(removal: BindingRemoval) -> dict[str, Any]:
    db = await pool()
    return await services.remove_flagged(
        removal.recommendation_id,
        PostgresGovernance(db),
        PostgresResources(db),
        live_connectors(),
        PostgresAuditLog(db),
        removal.actor_id,
    )
