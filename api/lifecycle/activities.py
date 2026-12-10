from typing import Any

from temporalio import activity

from agent.postgres import PostgresAuditLog
from api.lifecycle import services
from api.lifecycle.postgres import (
    PostgresBirthrights,
    PostgresLifecycleApprovals,
    PostgresLifecycleEvents,
    PostgresLiveGrants,
    PostgresOwnedResources,
    PostgresPeopleStore,
)
from common.db import pool
from common.models import LifecyclePlan, LifecycleProgress, LifecycleRequest, LifecycleResult, PlannedRevoke
from common.names import Activities
from common.notifications import PostgresNotifier
from common.resources import PostgresResources


@activity.defn(name=Activities.PLAN_LIFECYCLE)
async def plan_lifecycle(request: LifecycleRequest) -> LifecyclePlan:
    db = await pool()
    return await services.plan(
        request,
        PostgresPeopleStore(db),
        PostgresBirthrights(db),
        PostgresResources(db),
        PostgresLiveGrants(db),
        PostgresLifecycleApprovals(db),
        PostgresLifecycleEvents(db),
    )


@activity.defn(name=Activities.DISABLE_ACCOUNT)
async def disable_account(request: LifecycleRequest) -> bool:
    db = await pool()
    return await services.disable_account(
        request, PostgresPeopleStore(db), PostgresLifecycleEvents(db), PostgresAuditLog(db)
    )


@activity.defn(name=Activities.CANCEL_REQUESTS)
async def cancel_requests(request: LifecycleRequest) -> list[str]:
    db = await pool()
    return await services.cancel_requests(
        request,
        PostgresPeopleStore(db),
        PostgresLifecycleApprovals(db),
        PostgresLifecycleEvents(db),
        PostgresNotifier(db),
    )


@activity.defn(name=Activities.REROUTE_APPROVALS)
async def reroute_approvals(request: LifecycleRequest) -> int:
    db = await pool()
    return await services.reroute_approvals(
        request,
        PostgresPeopleStore(db),
        PostgresLifecycleApprovals(db),
        PostgresLifecycleEvents(db),
        PostgresNotifier(db),
    )


@activity.defn(name=Activities.CONFIRM_REVOKES)
async def confirm_revokes(request: LifecycleRequest, plan: LifecyclePlan) -> list[PlannedRevoke]:
    db = await pool()
    return await services.confirm_revokes(
        request, plan, PostgresPeopleStore(db), PostgresBirthrights(db), PostgresResources(db), PostgresLiveGrants(db)
    )


@activity.defn(name=Activities.HAND_OVER)
async def hand_over(request: LifecycleRequest) -> dict[str, Any]:
    db = await pool()
    return await services.hand_over(
        request,
        PostgresPeopleStore(db),
        PostgresLifecycleApprovals(db),
        PostgresOwnedResources(db),
        PostgresLifecycleEvents(db),
        PostgresNotifier(db),
    )


@activity.defn(name=Activities.RECORD_PROGRESS)
async def record_lifecycle_progress(progress: LifecycleProgress) -> None:
    await services.record_progress(progress, PostgresLifecycleEvents(await pool()))


@activity.defn(name=Activities.FINISH_LIFECYCLE)
async def finish_lifecycle(result: LifecycleResult) -> dict[str, Any]:
    db = await pool()
    return await services.finish(
        result,
        PostgresPeopleStore(db),
        PostgresLiveGrants(db),
        PostgresLifecycleEvents(db),
        PostgresNotifier(db),
        PostgresAuditLog(db),
    )


ACTIVITIES = [
    plan_lifecycle,
    disable_account,
    cancel_requests,
    reroute_approvals,
    confirm_revokes,
    hand_over,
    record_lifecycle_progress,
    finish_lifecycle,
]
