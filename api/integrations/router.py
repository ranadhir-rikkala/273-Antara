import uuid
from collections.abc import Awaitable
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from api.alerts.ports import OnCallBook
from api.alerts.postgres import PostgresOnCallBook
from api.alerts.services import first_phone
from api.auth import current_user
from api.integrations import services
from api.integrations.ports import Contacts, DeliveryLog, Dispatchers, PreferenceStore
from api.integrations.postgres import PostgresContacts, PostgresDeliveryLog, PostgresDispatchers, PostgresPreferences
from common.db import pool
from common.models import UserContext
from notify.config import NotifierSettings
from notify.models import SMS

router = APIRouter()


class PreferenceChange(BaseModel):
    category: str = Field(max_length=40)
    channel: str = Field(max_length=10)
    enabled: bool


class PreferenceUpdate(BaseModel):
    changes: list[PreferenceChange] = Field(max_length=20)


async def delivery_log() -> DeliveryLog:
    return PostgresDeliveryLog(await pool())


async def dispatchers() -> Dispatchers:
    return PostgresDispatchers(await pool())


async def preference_store() -> PreferenceStore:
    return PostgresPreferences(await pool())


async def contacts() -> Contacts:
    return PostgresContacts(await pool())


async def oncall_book() -> OnCallBook:
    return PostgresOnCallBook(await pool())


def public_url() -> str:
    return NotifierSettings().antara_public_url


async def _act[Result](call: Awaitable[Result]) -> Result:
    try:
        return await call
    except services.IntegrationsForbiddenError as error:
        raise HTTPException(status_code=403, detail=str(error)) from error
    except services.IntegrationsNotFoundError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    except services.IntegrationsError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error


@router.get("/integrations")
async def integrations(
    user: UserContext = Depends(current_user),
    replicas: Dispatchers = Depends(dispatchers),
    log: DeliveryLog = Depends(delivery_log),
) -> dict[str, Any]:
    return await _act(services.overview(user, replicas, log))


@router.post("/integrations/{channel}/test", status_code=202)
async def send_test(
    channel: str,
    user: UserContext = Depends(current_user),
    replicas: Dispatchers = Depends(dispatchers),
    people: Contacts = Depends(contacts),
    log: DeliveryLog = Depends(delivery_log),
    book: OnCallBook = Depends(oncall_book),
    base_url: str = Depends(public_url),
) -> dict[str, Any]:
    phone = await first_phone(book) if channel == SMS else ""
    probe = services.Probe(channel, base_url, datetime.now(UTC), f"test:{uuid.uuid4().hex}", phone)
    return await _act(services.send_test(user, probe, replicas, people, log))


@router.get("/integrations/deliveries")
async def deliveries(
    status: str | None = Query(default=None, max_length=10),
    channel: str | None = Query(default=None, max_length=10),
    limit: int = Query(default=100, ge=1, le=services.LOG_LIMIT),
    user: UserContext = Depends(current_user),
    log: DeliveryLog = Depends(delivery_log),
) -> list[dict[str, Any]]:
    return await _act(services.deliveries(user, log, status, channel, limit))


@router.post("/integrations/deliveries/{delivery_id}/retry", status_code=202)
async def retry_delivery(
    delivery_id: int, user: UserContext = Depends(current_user), log: DeliveryLog = Depends(delivery_log)
) -> dict[str, int]:
    await _act(services.redrive(user, log, delivery_id))
    return {"delivery_id": delivery_id}


@router.get("/integrations/preview")
async def preview(
    limit: int = Query(default=24, ge=1, le=services.PREVIEW_LIMIT),
    user: UserContext = Depends(current_user),
    log: DeliveryLog = Depends(delivery_log),
) -> list[dict[str, Any]]:
    return await _act(services.previews(user, log, limit))


@router.get("/me/notification-preferences")
async def my_preferences(
    user: UserContext = Depends(current_user),
    store: PreferenceStore = Depends(preference_store),
    people: Contacts = Depends(contacts),
) -> dict[str, Any]:
    return await services.preferences_view(user, store, people)


@router.put("/me/notification-preferences")
async def change_preferences(
    body: PreferenceUpdate,
    user: UserContext = Depends(current_user),
    store: PreferenceStore = Depends(preference_store),
    people: Contacts = Depends(contacts),
) -> dict[str, Any]:
    changes = [(change.category, change.channel, change.enabled) for change in body.changes]
    return await _act(services.update_preferences(user, store, people, changes))
