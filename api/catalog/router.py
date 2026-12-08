import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from temporalio.client import Client

from api.auth import current_user
from api.catalog import services
from api.catalog.ports import People, Resources
from api.directory.postgres import PostgresDirectory
from common.db import pool
from common.models import UserContext
from common.names import Workflows
from common.queues import AGENT
from common.resources import PostgresResources

router = APIRouter(prefix="/catalog")


class AccessAsk(BaseModel):
    role: str = Field(max_length=20)
    reason: str = Field(max_length=1000)


async def resources() -> Resources:
    return PostgresResources(await pool())


async def people() -> People:
    return PostgresDirectory(await pool())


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
    return await services.catalog_view(user, directory, catalog)


@router.post("/resources/{resource_id}/requests", status_code=202)
async def request_access(
    resource_id: str,
    body: AccessAsk,
    user: UserContext = Depends(current_user),
    catalog: Resources = Depends(resources),
    client: Client = Depends(temporal),
) -> dict[str, str]:
    try:
        run = await services.access_request(user, catalog, resource_id, body.role, body.reason)
    except services.CatalogForbiddenError as error:
        raise HTTPException(status_code=403, detail=str(error)) from error
    except services.CatalogNotFoundError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    except services.CatalogError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    run_id = f"agent-{uuid.uuid4()}"
    await client.start_workflow(Workflows.AGENT_RUN, run, id=run_id, task_queue=AGENT)
    return {"run_id": run_id}
