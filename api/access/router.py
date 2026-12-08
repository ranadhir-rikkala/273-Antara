from collections.abc import Awaitable
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from api.access import services
from api.access.operations import AccessOperations
from api.auth import current_user
from api.catalog.router import temporal
from common.db import pool
from common.models import UserContext

router = APIRouter(prefix="/access")


class OnBehalf(BaseModel):
    resource_id: str = Field(max_length=100)
    role: str = Field(max_length=20)
    reason: str = Field(max_length=1000)


class RoleChange(BaseModel):
    role: str = Field(max_length=20)
    reason: str = Field(max_length=1000)


class Removal(BaseModel):
    reason: str = Field(max_length=1000)


async def operations(request: Request) -> AccessOperations:
    return AccessOperations(await pool(), temporal(request))


async def answered[T](work: Awaitable[T]) -> T:
    try:
        return await work
    except services.AccessNotFoundError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    except services.AccessForbiddenError as error:
        raise HTTPException(status_code=403, detail=str(error)) from error
    except services.AccessError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error


@router.get("/people/{person_id}")
async def person_access(
    person_id: str, user: UserContext = Depends(current_user), ops: AccessOperations = Depends(operations)
) -> dict[str, Any]:
    return await answered(ops.person_access(user, person_id))


@router.get("/resources/{resource_id}")
async def resource_access(
    resource_id: str, user: UserContext = Depends(current_user), ops: AccessOperations = Depends(operations)
) -> dict[str, Any]:
    return await answered(ops.resource_access(user, resource_id))


@router.post("/people/{person_id}/requests")
async def request_for(
    person_id: str,
    body: OnBehalf,
    user: UserContext = Depends(current_user),
    ops: AccessOperations = Depends(operations),
) -> dict[str, Any]:
    return await answered(ops.request(user, person_id, body.resource_id, body.role, body.reason))


@router.post("/grants/{grant_id}/change")
async def change_role(
    grant_id: str,
    body: RoleChange,
    user: UserContext = Depends(current_user),
    ops: AccessOperations = Depends(operations),
) -> dict[str, Any]:
    return await answered(ops.change(user, grant_id, body.role, body.reason))


@router.post("/grants/{grant_id}/revoke")
async def remove(
    grant_id: str,
    body: Removal,
    user: UserContext = Depends(current_user),
    ops: AccessOperations = Depends(operations),
) -> dict[str, Any]:
    return await answered(ops.revoke(user, grant_id, body.reason))


@router.post("/grants/{grant_id}/verify")
async def verify(
    grant_id: str, user: UserContext = Depends(current_user), ops: AccessOperations = Depends(operations)
) -> dict[str, Any]:
    return await answered(ops.verify(user, grant_id))
