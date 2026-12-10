import uuid
from collections.abc import Awaitable
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, Body, Depends, Header, HTTPException, Query
from pydantic import BaseModel, Field

from api.alerts import services
from api.alerts.ports import AlertReader, AlertUnitOfWork, OnCallBook, Pager
from api.alerts.postgres import PostgresAlertDesk, PostgresOnCallBook
from api.auth import current_user
from api.integrations.ports import Dispatchers
from api.integrations.postgres import PostgresDispatchers
from common.config import settings
from common.db import pool
from common.models import UserContext
from notify.config import NotifierSettings

router = APIRouter()


class Assignment(BaseModel):
    assignee: str = Field(default="", max_length=200)


class Silence(BaseModel):
    minutes: int = Field(ge=0, le=1440)


class NewContact(BaseModel):
    channel: str = Field(max_length=10)
    target: str = Field(max_length=254)
    label: str = Field(default="", max_length=200)
    min_severity: str = Field(default="critical", max_length=10)


class ContactChange(BaseModel):
    min_severity: str | None = Field(default=None, max_length=10)
    enabled: bool | None = None


async def alert_desk() -> PostgresAlertDesk:
    return PostgresAlertDesk(await pool())


async def oncall_book() -> PostgresOnCallBook:
    return PostgresOnCallBook(await pool())


async def dispatchers() -> Dispatchers:
    return PostgresDispatchers(await pool())


def webhook_secret() -> str:
    return settings.alert_webhook_secret


def public_url() -> str:
    return NotifierSettings().antara_public_url


def now() -> datetime:
    return datetime.now(UTC)


async def _act[Result](call: Awaitable[Result]) -> Result:
    try:
        return await call
    except services.AlertsForbiddenError as error:
        raise HTTPException(status_code=403, detail=str(error)) from error
    except services.AlertsNotFoundError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    except services.AlertsError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error


@router.post("/alerts/signoz", status_code=202)
async def signoz_webhook(
    payload: Any = Body(...),
    authorization: str = Header(default=""),
    x_antara_alert_token: str = Header(default=""),
    secret: str = Depends(webhook_secret),
    desk: AlertUnitOfWork = Depends(alert_desk),
    book: OnCallBook = Depends(oncall_book),
    replicas: Dispatchers = Depends(dispatchers),
    base_url: str = Depends(public_url),
    moment: datetime = Depends(now),
) -> dict[str, Any]:
    try:
        services.check_webhook(secret, authorization, x_antara_alert_token)
    except services.AlertsNotConfiguredError as error:
        raise HTTPException(status_code=503, detail=str(error)) from error
    except services.AlertsUnauthorizedError as error:
        raise HTTPException(status_code=401, detail=str(error)) from error
    try:
        signals = services.parse(payload, moment)
    except services.AlertsError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    status = await services.channel_status(replicas)
    outcomes = await services.receive(signals, desk, book, status, base_url, moment)
    return {"received": len(signals), "outcomes": outcomes}


@router.get("/alerts")
async def alerts(
    show: str = Query(default="all", max_length=10),
    user: UserContext = Depends(current_user),
    reader: AlertReader = Depends(alert_desk),
    moment: datetime = Depends(now),
) -> dict[str, Any]:
    return await _act(services.listing(user, reader, moment, show))


@router.get("/alerts/summary")
async def alerts_summary(
    user: UserContext = Depends(current_user),
    reader: AlertReader = Depends(alert_desk),
    moment: datetime = Depends(now),
) -> dict[str, Any]:
    return await _act(services.summary(user, reader, moment))


@router.get("/alerts/oncall")
async def oncall(
    user: UserContext = Depends(current_user),
    book: OnCallBook = Depends(oncall_book),
    replicas: Dispatchers = Depends(dispatchers),
) -> dict[str, Any]:
    return await _act(services.oncall(user, book, await services.channel_status(replicas)))


@router.post("/alerts/oncall", status_code=201)
async def add_contact(
    body: NewContact, user: UserContext = Depends(current_user), book: OnCallBook = Depends(oncall_book)
) -> dict[str, Any]:
    return await _act(services.add_contact(user, book, body.channel, body.target, body.label, body.min_severity))


@router.post("/alerts/oncall/test", status_code=202)
async def test_page(
    user: UserContext = Depends(current_user),
    book: OnCallBook = Depends(oncall_book),
    pager: Pager = Depends(oncall_book),
    replicas: Dispatchers = Depends(dispatchers),
    base_url: str = Depends(public_url),
    moment: datetime = Depends(now),
) -> dict[str, Any]:
    status = await services.channel_status(replicas)
    key = f"test:{uuid.uuid4().hex}"
    return await _act(services.test_page(user, book, pager, status, base_url, moment, key))


@router.patch("/alerts/oncall/{contact_id}")
async def change_contact(
    contact_id: int,
    body: ContactChange,
    user: UserContext = Depends(current_user),
    book: OnCallBook = Depends(oncall_book),
) -> dict[str, Any]:
    return await _act(services.change_contact(user, book, contact_id, body.min_severity, body.enabled))


@router.delete("/alerts/oncall/{contact_id}", status_code=204)
async def remove_contact(
    contact_id: int, user: UserContext = Depends(current_user), book: OnCallBook = Depends(oncall_book)
) -> None:
    await _act(services.remove_contact(user, book, contact_id))


@router.get("/alerts/{alert_id}")
async def alert_detail(
    alert_id: int,
    user: UserContext = Depends(current_user),
    reader: AlertReader = Depends(alert_desk),
    moment: datetime = Depends(now),
) -> dict[str, Any]:
    return await _act(services.detail(user, reader, alert_id, moment))


@router.post("/alerts/{alert_id}/ack")
async def acknowledge(
    alert_id: int,
    user: UserContext = Depends(current_user),
    desk: AlertUnitOfWork = Depends(alert_desk),
    moment: datetime = Depends(now),
) -> dict[str, Any]:
    return await _act(services.acknowledge(user, desk, alert_id, moment))


@router.post("/alerts/{alert_id}/assign")
async def assign(
    alert_id: int,
    body: Assignment,
    user: UserContext = Depends(current_user),
    desk: AlertUnitOfWork = Depends(alert_desk),
    moment: datetime = Depends(now),
) -> dict[str, Any]:
    return await _act(services.assign(user, desk, alert_id, body.assignee, moment))


@router.post("/alerts/{alert_id}/silence")
async def silence(
    alert_id: int,
    body: Silence,
    user: UserContext = Depends(current_user),
    desk: AlertUnitOfWork = Depends(alert_desk),
    moment: datetime = Depends(now),
) -> dict[str, Any]:
    return await _act(services.silence(user, desk, alert_id, body.minutes, moment))


@router.post("/alerts/{alert_id}/incident")
async def open_incident(
    alert_id: int,
    user: UserContext = Depends(current_user),
    desk: AlertUnitOfWork = Depends(alert_desk),
    moment: datetime = Depends(now),
) -> dict[str, Any]:
    return await _act(services.open_incident(user, desk, alert_id, moment))
