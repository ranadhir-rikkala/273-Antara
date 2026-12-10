from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from api.approvals import services
from api.approvals.ports import DelegationBook, Notifier, People
from api.approvals.postgres import PostgresDelegationBook
from api.auth import current_user
from api.directory.postgres import PostgresDirectory
from common.config import settings
from common.db import pool
from common.models import UserContext
from common.notifications import PostgresNotifier

router = APIRouter(prefix="/approvals")


class HandOver(BaseModel):
    delegate_id: str = Field(max_length=100)
    days: int = Field(ge=1, le=services.MAX_DAYS)
    reason: str = Field(default="", max_length=500)


async def book() -> DelegationBook:
    return PostgresDelegationBook(await pool())


async def people() -> People:
    return PostgresDirectory(await pool())


async def notifier() -> Notifier:
    return PostgresNotifier(await pool())


@router.get("/policy")
async def policy(user: UserContext = Depends(current_user)) -> dict[str, int]:
    return {"step_sla_seconds": settings.approval_step_sla_seconds}


@router.get("/delegation")
async def delegation(
    user: UserContext = Depends(current_user),
    delegations: DelegationBook = Depends(book),
    directory: People = Depends(people),
) -> dict[str, Any]:
    return await services.delegation_view(user, delegations, directory)


@router.put("/delegation")
async def hand_over(
    body: HandOver,
    user: UserContext = Depends(current_user),
    delegations: DelegationBook = Depends(book),
    directory: People = Depends(people),
    notices: Notifier = Depends(notifier),
) -> dict[str, Any]:
    try:
        return await services.hand_over(user, delegations, directory, notices, body.delegate_id, body.days, body.reason)
    except services.DelegationError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error


@router.delete("/delegation")
async def end_hand_over(
    user: UserContext = Depends(current_user), delegations: DelegationBook = Depends(book)
) -> dict[str, bool]:
    return {"ended": await services.end_hand_over(user, delegations)}
