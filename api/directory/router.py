from contextlib import suppress
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from temporalio.client import Client
from temporalio.service import RPCError

from api.approvals import services as approval_services
from api.approvals.postgres import PostgresDelegationBook
from api.auth import current_user
from api.directory import services
from api.directory.ports import Directory, Notifier, RoleChains, RoleChanges
from api.directory.postgres import PostgresDirectory, PostgresRoleChains, PostgresRoleChanges
from common.db import pool
from common.models import ApprovalDecision, UserContext
from common.names import ROLE_CHANGE_WORKFLOW_PREFIX, Signals, Workflows
from common.notifications import PostgresNotifier
from common.queues import TOOLS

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


async def role_chains() -> RoleChains:
    return PostgresRoleChains(await pool())


async def acting_for(user: UserContext = Depends(current_user)) -> list[str]:
    return await approval_services.acting_for(user, PostgresDelegationBook(await pool()))


def temporal(request: Request) -> Client:
    client = getattr(request.app.state, "temporal", None)
    if client is None:
        raise HTTPException(status_code=503, detail="Temporal is not connected")
    return client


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
    chains: RoleChains = Depends(role_chains),
    delegated: list[str] = Depends(acting_for),
) -> dict[str, Any]:
    return await services.people_view(user, directory, changes, chains, delegated)


@router.post("/users/{user_id}/role-changes", status_code=201)
async def request_role_change(
    user_id: str,
    body: RoleChangeRequest,
    user: UserContext = Depends(current_user),
    directory: Directory = Depends(people),
    changes: RoleChanges = Depends(role_changes),
    notices: Notifier = Depends(notifier),
    chains: RoleChains = Depends(role_chains),
    client: Client = Depends(temporal),
) -> dict[str, str]:
    change_id = await _act(
        services.request_role_change(
            user, directory, changes, notices, user_id, body.add, body.remove, body.reason, chains
        )
    )
    await client.start_workflow(
        Workflows.APPROVAL_CHAIN, change_id, id=f"{ROLE_CHANGE_WORKFLOW_PREFIX}{change_id}", task_queue=TOOLS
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
    chains: RoleChains = Depends(role_chains),
    delegated: list[str] = Depends(acting_for),
    client: Client = Depends(temporal),
) -> dict[str, str]:
    status = await _act(
        services.decide_role_change(user, directory, changes, notices, change_id, body.approve, chains, delegated)
    )
    decision = ApprovalDecision(approved=body.approve, approver_id=user.user_id)
    with suppress(RPCError):
        await client.get_workflow_handle(f"{ROLE_CHANGE_WORKFLOW_PREFIX}{change_id}").signal(Signals.APPROVAL, decision)
    return {"status": status}
