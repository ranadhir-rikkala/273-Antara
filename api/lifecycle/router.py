from collections.abc import Awaitable
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from api.auth import current_user
from api.lifecycle import services
from api.lifecycle.operations import LifecycleOperations
from common.db import pool
from common.models import LifecycleAsk, UserContext

router = APIRouter(prefix="/lifecycle")


class Ask(BaseModel):
    kind: Literal["joiner", "mover", "leaver"]
    user_id: str = Field(max_length=32)
    display_name: str = Field(default="", max_length=80)
    title: str = Field(default="", max_length=80)
    department: str = Field(default="", max_length=60)
    manager_id: str = Field(default="", max_length=32)
    group: str = Field(default="employees", max_length=20)
    reason: str = Field(default="", max_length=1000)
    start_date: str = Field(default="", max_length=10)
    end_date: str = Field(default="", max_length=10)
    effective_date: str = Field(default="", max_length=10)


async def operations(request: Request) -> LifecycleOperations:
    return LifecycleOperations(await pool(), getattr(request.app.state, "temporal", None))


async def answered[T](work: Awaitable[T]) -> T:
    try:
        return await work
    except services.LifecycleForbiddenError as error:
        raise HTTPException(status_code=403, detail=str(error)) from error
    except services.LifecycleNotFoundError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    except services.LifecycleError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error


@router.get("")
async def overview(
    user: UserContext = Depends(current_user), ops: LifecycleOperations = Depends(operations)
) -> dict[str, Any]:
    return await answered(ops.view(user))


@router.post("/preview")
async def preview(
    body: Ask, user: UserContext = Depends(current_user), ops: LifecycleOperations = Depends(operations)
) -> dict[str, Any]:
    return await answered(ops.preview(user, LifecycleAsk(**body.model_dump())))


@router.post("/events", status_code=202)
async def start(
    body: Ask, user: UserContext = Depends(current_user), ops: LifecycleOperations = Depends(operations)
) -> dict[str, Any]:
    return await answered(ops.start(user, LifecycleAsk(**body.model_dump())))


@router.get("/people/{user_id}")
async def history(
    user_id: str, user: UserContext = Depends(current_user), ops: LifecycleOperations = Depends(operations)
) -> list[dict[str, Any]]:
    return await answered(ops.timeline(user, user_id))
