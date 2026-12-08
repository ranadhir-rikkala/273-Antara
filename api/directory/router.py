from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from api.auth import current_user
from api.directory import services
from api.directory.ports import Directory, Notifier, RoleChanges
from api.directory.postgres import PostgresDirectory, PostgresRoleChanges
from common.db import pool
from common.models import UserContext
from common.notifications import PostgresNotifier

router = APIRouter(prefix="/directory")


class RoleChangeRequest(BaseModel):
    add: list[str] = Field(default_factory=list, max_length=6)
    remove: list[str] = Field(default_factory=list, max_length=6)
    reason: str = Field(max_length=1000)


class RoleDecision(BaseModel):
    approve: bool


async def people() -> Directory:
    return PostgresDirectory(await pool())


async def role_changes() -> RoleChanges:
    return PostgresRoleChanges(await pool())


async def notifier() -> Notifier:
    return PostgresNotifier(await pool())


async def _act(call: Any) -> Any:
    try:
        return await call
    except services.RoleChangeForbiddenError as error:
        raise HTTPException(status_code=403, detail=str(error)) from error
    except services.RoleChangeNotFoundError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    except services.RoleChangeError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error


@router.get("")
async def directory(
    user: UserContext = Depends(current_user),
    directory: Directory = Depends(people),
    changes: RoleChanges = Depends(role_changes),
) -> dict[str, Any]:
    return await services.people_view(user, directory, changes)


@router.post("/users/{user_id}/role-changes", status_code=201)
async def request_role_change(
    user_id: str,
    body: RoleChangeRequest,
    user: UserContext = Depends(current_user),
    directory: Directory = Depends(people),
    changes: RoleChanges = Depends(role_changes),
    notices: Notifier = Depends(notifier),
) -> dict[str, str]:
    change_id = await _act(
        services.request_role_change(user, directory, changes, notices, user_id, body.add, body.remove, body.reason)
    )
    return {"change_id": change_id}


@router.post("/role-changes/{change_id}/decision")
async def decide_role_change(
    change_id: str,
    body: RoleDecision,
    user: UserContext = Depends(current_user),
    directory: Directory = Depends(people),
    changes: RoleChanges = Depends(role_changes),
    notices: Notifier = Depends(notifier),
) -> dict[str, str]:
    return {
        "status": await _act(services.decide_role_change(user, directory, changes, notices, change_id, body.approve))
    }
