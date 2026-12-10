from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query

from api.auth import current_user
from api.insights import impact, services
from api.insights.postgres import PostgresInsights
from common.config import settings
from common.db import pool
from common.models import UserContext

router = APIRouter(prefix="/insights")


def viewer(page: str) -> Callable[[UserContext], UserContext]:
    def check(user: UserContext = Depends(current_user)) -> UserContext:
        if not services.can_view(user, page):
            raise HTTPException(
                status_code=403, detail="Insights are for managers, operators, security leads and the service desk"
            )
        return user

    return check


def chosen(window: str = "24h") -> services.Window:
    try:
        return services.window(window)
    except services.UnknownWindowError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error


async def store() -> PostgresInsights:
    return PostgresInsights(await pool())


def _stale_after() -> timedelta:
    return timedelta(minutes=settings.reconcile_stale_minutes)


def _dated(win: services.Window, now: datetime, view: dict[str, Any]) -> dict[str, Any]:
    return {"window": win.name, "generated_at": now.isoformat(), **view}


@router.get("/overview", dependencies=[Depends(viewer("overview"))])
async def overview(win: services.Window = Depends(chosen), stats: PostgresInsights = Depends(store)) -> dict[str, Any]:
    now = datetime.now(UTC)
    return _dated(win, now, await services.overview(stats, win, now, _stale_after()))


@router.get("/assistant", dependencies=[Depends(viewer("assistant"))])
async def assistant(win: services.Window = Depends(chosen), stats: PostgresInsights = Depends(store)) -> dict[str, Any]:
    now = datetime.now(UTC)
    return _dated(win, now, await services.assistant(stats, win, now))


@router.get("/desk", dependencies=[Depends(viewer("desk"))])
async def desk(win: services.Window = Depends(chosen), stats: PostgresInsights = Depends(store)) -> dict[str, Any]:
    now = datetime.now(UTC)
    return _dated(win, now, await services.desk(stats, win, now))


@router.get("/approvals", dependencies=[Depends(viewer("approvals"))])
async def approvals(win: services.Window = Depends(chosen), stats: PostgresInsights = Depends(store)) -> dict[str, Any]:
    now = datetime.now(UTC)
    return _dated(win, now, await services.approvals(stats, win, now))


@router.get("/access", dependencies=[Depends(viewer("access"))])
async def access(win: services.Window = Depends(chosen), stats: PostgresInsights = Depends(store)) -> dict[str, Any]:
    now = datetime.now(UTC)
    return _dated(win, now, await services.access(stats, win, now))


@router.get("/incidents", dependencies=[Depends(viewer("incidents"))])
async def incidents(win: services.Window = Depends(chosen), stats: PostgresInsights = Depends(store)) -> dict[str, Any]:
    now = datetime.now(UTC)
    return _dated(win, now, await services.incidents(stats, win, now))


@router.get("/knowledge", dependencies=[Depends(viewer("knowledge"))])
async def knowledge(win: services.Window = Depends(chosen), stats: PostgresInsights = Depends(store)) -> dict[str, Any]:
    now = datetime.now(UTC)
    return _dated(win, now, await services.knowledge(stats, win, now, _stale_after()))


@router.get("/activity", dependencies=[Depends(viewer("activity"))])
async def activity(
    win: services.Window = Depends(chosen),
    stats: PostgresInsights = Depends(store),
    tz: int = Query(default=0, ge=-840, le=840),
) -> dict[str, Any]:
    now = datetime.now(UTC)
    return _dated(win, now, await services.activity(stats, win, now, tz))


def leader(user: UserContext = Depends(current_user)) -> UserContext:
    if not impact.can_view(user):
        raise HTTPException(status_code=403, detail="Business impact is for leaders, operators and auditors")
    return user


def impact_window(window: str = "90d") -> impact.ImpactWindow:
    try:
        return impact.window(window)
    except services.UnknownWindowError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error


def assumptions(
    minutes_per_ticket: float = Query(default=impact.DEFAULTS.minutes_per_ticket, ge=0, le=480),
    minutes_per_approval: float = Query(default=impact.DEFAULTS.minutes_per_approval, ge=0, le=480),
    minutes_per_provision: float = Query(default=impact.DEFAULTS.minutes_per_provision, ge=0, le=480),
    hourly_cost: float = Query(default=impact.DEFAULTS.hourly_cost, ge=0, le=1000),
    approval_sla_hours: float = Query(default=impact.DEFAULTS.approval_sla_hours, gt=0, le=168),
) -> impact.Assumptions:
    return impact.Assumptions(
        minutes_per_ticket, minutes_per_approval, minutes_per_provision, hourly_cost, approval_sla_hours
    )


def headline_viewer(user: UserContext = Depends(current_user)) -> UserContext:
    if not (services.can_view(user) or impact.can_view(user)):
        raise HTTPException(status_code=403, detail="Headline numbers are for the desk, leaders and auditors")
    return user


@router.get("/now", dependencies=[Depends(headline_viewer)])
async def headline_now(stats: PostgresInsights = Depends(store)) -> dict[str, Any]:
    now = datetime.now(UTC)
    return {"generated_at": now.isoformat(), **await impact.current(stats, now)}


@router.get("/impact", dependencies=[Depends(leader)])
async def business_impact(
    win: impact.ImpactWindow = Depends(impact_window),
    assume: impact.Assumptions = Depends(assumptions),
    stats: PostgresInsights = Depends(store),
) -> dict[str, Any]:
    now = datetime.now(UTC)
    return {"window": win.name, "generated_at": now.isoformat(), **await impact.impact(stats, win, now, assume)}
