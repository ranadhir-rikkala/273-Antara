from collections.abc import Awaitable
from datetime import datetime
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field

from api.auth import current_user
from api.catalog.router import temporal
from api.governance.operations import GovernanceOperations
from common.db import pool
from common.models import UserContext
from governance import inbox

router = APIRouter(prefix="/governance")


class Decision(BaseModel):
    note: str = Field(default="", max_length=1000)


class Dismissal(BaseModel):
    reason: str = Field(max_length=1000)


class Use(BaseModel):
    grant_id: str = Field(max_length=100)
    source: str = Field(default="manual", max_length=60)
    used_at: datetime | None = None


class NewReview(BaseModel):
    name: str = Field(max_length=120)
    department: str | None = Field(default=None, max_length=60)
    days: int | None = Field(default=None, ge=1, le=90)
    auto_revoke: bool = True


class Certification(BaseModel):
    item_ids: list[str] = Field(min_length=1, max_length=500)
    decision: Literal["keep", "revoke", "read"]
    note: str = Field(default="", max_length=1000)


async def operations(request: Request) -> GovernanceOperations:
    return GovernanceOperations(await pool(), temporal(request))


async def answered[T](work: Awaitable[T]) -> T:
    try:
        return await work
    except inbox.GovernanceNotFoundError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    except inbox.GovernanceForbiddenError as error:
        raise HTTPException(status_code=403, detail=str(error)) from error
    except inbox.GovernanceConflictError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    except inbox.GovernanceError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error


@router.get("/overview")
async def overview(
    user: UserContext = Depends(current_user), ops: GovernanceOperations = Depends(operations)
) -> dict[str, Any]:
    return await answered(ops.overview(user))


@router.get("/recommendations")
async def recommendations(
    status: str = "open",
    category: str | None = None,
    user: UserContext = Depends(current_user),
    ops: GovernanceOperations = Depends(operations),
) -> list[dict[str, Any]]:
    return await answered(ops.recommendations(user, status, category))


@router.post("/recommendations/{recommendation_id}/accept")
async def accept(
    recommendation_id: str,
    body: Decision,
    user: UserContext = Depends(current_user),
    ops: GovernanceOperations = Depends(operations),
) -> dict[str, Any]:
    return await answered(ops.accept(user, recommendation_id, body.note))


@router.post("/recommendations/{recommendation_id}/dismiss")
async def dismiss(
    recommendation_id: str,
    body: Dismissal,
    user: UserContext = Depends(current_user),
    ops: GovernanceOperations = Depends(operations),
) -> dict[str, Any]:
    return await answered(ops.dismiss(user, recommendation_id, body.reason))


@router.get("/rules")
async def rules(
    user: UserContext = Depends(current_user), ops: GovernanceOperations = Depends(operations)
) -> list[dict[str, Any]]:
    return await answered(ops.rules(user))


@router.post("/scan", status_code=202)
async def scan(
    user: UserContext = Depends(current_user), ops: GovernanceOperations = Depends(operations)
) -> dict[str, Any]:
    return await answered(ops.scan(user))


@router.post("/usage", status_code=204)
async def usage(
    body: Use, user: UserContext = Depends(current_user), ops: GovernanceOperations = Depends(operations)
) -> Response:
    await answered(ops.record_use(user, body.grant_id, body.source, body.used_at))
    return Response(status_code=204)


@router.get("/audit")
async def audit(
    days: int = Query(default=30, ge=1, le=365),
    actor: str | None = Query(default=None, max_length=100),
    kind: str | None = Query(default=None, max_length=30),
    user: UserContext = Depends(current_user),
    ops: GovernanceOperations = Depends(operations),
) -> list[dict[str, Any]]:
    return await answered(ops.trail(user, days, actor, kind))


@router.get("/audit.csv")
async def audit_csv(
    days: int = Query(default=30, ge=1, le=365),
    actor: str | None = Query(default=None, max_length=100),
    kind: str | None = Query(default=None, max_length=30),
    user: UserContext = Depends(current_user),
    ops: GovernanceOperations = Depends(operations),
) -> Response:
    rows = await answered(ops.trail(user, days, actor, kind))
    headers = {"Content-Disposition": f'attachment; filename="antara-governance-audit-{days}d.csv"'}
    return Response(inbox.trail_csv(rows), media_type="text/csv", headers=headers)


@router.get("/reviews")
async def reviews(
    user: UserContext = Depends(current_user), ops: GovernanceOperations = Depends(operations)
) -> list[dict[str, Any]]:
    return await answered(ops.reviews(user))


@router.post("/reviews", status_code=201)
async def start_review(
    body: NewReview, user: UserContext = Depends(current_user), ops: GovernanceOperations = Depends(operations)
) -> dict[str, Any]:
    return await answered(ops.start_review(user, body.name, body.department, body.days, body.auto_revoke))


@router.get("/reviews/{review_id}")
async def review(
    review_id: str, user: UserContext = Depends(current_user), ops: GovernanceOperations = Depends(operations)
) -> dict[str, Any]:
    return await answered(ops.review(user, review_id))


@router.post("/reviews/{review_id}/decisions")
async def decide(
    review_id: str,
    body: Certification,
    user: UserContext = Depends(current_user),
    ops: GovernanceOperations = Depends(operations),
) -> dict[str, Any]:
    return await answered(ops.decide(user, review_id, body.item_ids, body.decision, body.note))


@router.post("/reviews/{review_id}/close", status_code=202)
async def close_review(
    review_id: str, user: UserContext = Depends(current_user), ops: GovernanceOperations = Depends(operations)
) -> dict[str, Any]:
    return await answered(ops.close_review(user, review_id))
