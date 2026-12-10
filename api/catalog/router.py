import asyncio
import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from temporalio.client import Client

from agent.postgres import PostgresPendingRequests
from api.auth import current_user
from api.catalog import services
from api.catalog.ports import Grants, PendingRequests, People, Resources
from api.catalog.postgres import PostgresGrants
from api.directory.postgres import PostgresDirectory
from common.config import settings
from common.db import pool
from common.models import UserContext
from common.names import Workflows
from common.queues import AGENT, TOOLS
from common.resources import PostgresResources

router = APIRouter(prefix="/catalog")
VERIFY_TIMEOUT = 25


class AccessAsk(BaseModel):
    role: str = Field(max_length=20)
    reason: str = Field(max_length=1000)
    lease_seconds: int | None = Field(default=None, ge=60, le=90 * 86400)


async def resources() -> Resources:
    return PostgresResources(await pool())


async def grants() -> Grants:
    return PostgresGrants(await pool())


async def people() -> People:
    return PostgresDirectory(await pool())


async def pending() -> PendingRequests:
    return PostgresPendingRequests(await pool())


def temporal(request: Request) -> Client:
    client = getattr(request.app.state, "temporal", None)
    if client is None:
        raise HTTPException(status_code=503, detail="Temporal is not connected")
    return client


@router.get("")
async def catalog(
    user: UserContext = Depends(current_user),
    directory: People = Depends(people),
    catalog: Resources = Depends(resources),
) -> dict[str, Any]:
    caps = {"read": settings.access_read_seconds, "write": settings.access_write_seconds}
    return await services.catalog_view(user, directory, catalog, caps)


@router.post("/resources/{resource_id}/requests", status_code=202)
async def request_access(
    resource_id: str,
    body: AccessAsk,
    user: UserContext = Depends(current_user),
    catalog: Resources = Depends(resources),
    directory: People = Depends(people),
    client: Client = Depends(temporal),
    waiting: PendingRequests = Depends(pending),
) -> dict[str, str]:
    try:
        run = await services.access_request(
            user, directory, catalog, resource_id, body.role, body.reason, body.lease_seconds, waiting
        )
    except services.CatalogDuplicateError as error:
        raise HTTPException(status_code=409, detail=str(error), headers={"X-Approval-Id": error.approval_id}) from error
    except services.CatalogForbiddenError as error:
        raise HTTPException(status_code=403, detail=str(error)) from error
    except services.CatalogNotFoundError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    except services.CatalogError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    run_id = f"agent-{uuid.uuid4()}"
    await client.start_workflow(Workflows.AGENT_RUN, run, id=run_id, task_queue=AGENT)
    return {"run_id": run_id}


@router.get("/grants")
async def my_grants(user: UserContext = Depends(current_user), live: Grants = Depends(grants)) -> list[dict[str, Any]]:
    return await services.my_grants(user, live)


@router.post("/grants/{grant_id}/verify")
async def verify_grant(
    grant_id: str,
    user: UserContext = Depends(current_user),
    live: Grants = Depends(grants),
    client: Client = Depends(temporal),
) -> dict[str, Any]:
    try:
        await services.check_verify(user, live, grant_id)
    except services.CatalogForbiddenError as error:
        raise HTTPException(status_code=403, detail=str(error)) from error
    except services.CatalogNotFoundError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    handle = await client.start_workflow(
        Workflows.VERIFY_ACCESS, grant_id, id=f"verify-{grant_id}-{uuid.uuid4().hex[:8]}", task_queue=TOOLS
    )
    result = await asyncio.wait_for(handle.result(), timeout=VERIFY_TIMEOUT)
    if result is None:
        raise HTTPException(status_code=404, detail="This grant is simulated, so there is no live system to ask")
    return result
