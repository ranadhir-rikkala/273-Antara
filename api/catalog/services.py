from collections.abc import Mapping
from dataclasses import asdict
from typing import Any

from agent import chain, clarify, routing
from agent.approvals import reporting_line, waiting_notice
from agent.tools import may_use
from api.catalog.ports import Grants, PendingRequests, People, Resources
from common.models import AgentRunRequest, DirectoryEntry, Resource, StepPlan, ToolCall, UserContext

ROLES = ("read", "write")
MIN_REASON = 10
ACCESS_TOOL = "request_access"
OVERSEERS = frozenset({"security-leads", "auditors"})


class CatalogError(Exception):
    pass


class CatalogForbiddenError(CatalogError):
    pass


class CatalogNotFoundError(CatalogError):
    pass


class CatalogDuplicateError(CatalogError):
    def __init__(self, message: str, approval_id: str) -> None:
        super().__init__(message)
        self.approval_id = approval_id


def _who(plan: StepPlan, index: int, line: list[DirectoryEntry], names: dict[str, str]) -> str:
    if plan.approver_id is None:
        return "a security lead"
    name = names.get(plan.approver_id, plan.approver_id)
    if plan.kind == chain.OWNER:
        return f"{name}, the owner"
    if index == 0 and line and line[0].user_id == plan.approver_id:
        return f"{name}, your manager"
    return name


def chain_path(plans: list[StepPlan], line: list[DirectoryEntry], names: dict[str, str]) -> str:
    if not plans:
        return "Approved at once by policy"
    steps = [_who(plan, index, line, names) for index, plan in enumerate(plans)]
    text = ", then ".join(steps) + ("," if ", " in steps[-1] else "")
    return f"{text[0].upper()}{text[1:]} {'approves' if len(steps) == 1 else 'approve in that order'}"


async def _path(
    user_id: str, me: DirectoryEntry | None, line: list[DirectoryEntry], resource: Resource, role: str, people: People
) -> str:
    owner = await people.get(resource.owner_id) if resource.owner_id else None
    plans = chain.plan_access(user_id, me, line, resource, owner, role)
    names = {person.user_id: person.display_name for person in [*line, *([owner] if owner else [])]}
    return chain_path(plans, line, names)


async def _owner_name(people: People, resource: Resource) -> str | None:
    owner = await people.get(resource.owner_id) if resource.owner_id else None
    return owner.display_name if owner else None


def durations(caps: Mapping[str, int]) -> dict[str, list[dict[str, Any]]]:
    return {
        role: [{"label": option.label, "seconds": int(option.value)} for option in clarify.duration_options(cap)]
        for role, cap in caps.items()
    }


async def catalog_view(
    user: UserContext, people: People, resources: Resources, caps: Mapping[str, int] | None = None
) -> dict[str, Any]:
    me = await people.get(user.user_id)
    line = await reporting_line(people, me)
    choices = durations(caps) if caps else None
    items = [
        {
            **asdict(resource),
            "aliases": list(resource.aliases),
            "eligible_roles": routing.eligible_roles(me, resource),
            "audience": {role: routing.audience(resource, role) for role in ROLES},
            "owner": await _owner_name(people, resource),
            "paths": {role: await _path(user.user_id, me, line, resource, role, people) for role in ROLES},
            **({"durations": choices} if choices else {}),
        }
        for resource in await resources.all()
        if routing.eligible_roles(me, resource)
    ]
    return {"resources": items, "can_request": may_use(ACCESS_TOOL, user.groups)}


async def access_request(
    user: UserContext,
    people: People,
    resources: Resources,
    resource_id: str,
    role: str,
    reason: str,
    lease_seconds: int | None = None,
    open_requests: PendingRequests | None = None,
) -> AgentRunRequest:
    if not may_use(ACCESS_TOOL, user.groups):
        raise CatalogForbiddenError("Contractors ask their sponsor or the service desk for access")
    resource = next((item for item in await resources.all() if item.resource_id == resource_id), None)
    if resource is None:
        raise CatalogNotFoundError("That resource is not in the catalog")
    if role not in ROLES:
        raise CatalogError("Choose read or write access")
    if not routing.eligible(await people.get(user.user_id), resource, role):
        owner = await people.get(resource.owner_id) if resource.owner_id else None
        raise CatalogForbiddenError(routing.refusal(resource, role, owner))
    if len(reason.strip()) < MIN_REASON:
        raise CatalogError("Say in a few words why you need it; your approver reads it")
    if lease_seconds is not None and lease_seconds <= 0:
        raise CatalogError("Choose how long you need the access; the lease must be at least a minute")
    waiting = await open_requests.pending_access(user.user_id, resource, role) if open_requests else None
    if waiting is not None:
        raise CatalogDuplicateError(await waiting_notice(waiting, resource, role, people), waiting.approval_id)
    arguments: dict[str, Any] = {"system": resource.name, "role": role, "reason": reason.strip()}
    if lease_seconds:
        arguments["lease_seconds"] = lease_seconds
    return AgentRunRequest(
        question=f"Request {role} access to {resource.name}",
        user=user,
        preset=ToolCall(ACCESS_TOOL, arguments, requires_approval=True),
    )


async def my_grants(user: UserContext, grants: Grants) -> list[dict[str, Any]]:
    return await grants.live_for(user.user_id)


async def check_verify(user: UserContext, grants: Grants, grant_id: str) -> None:
    owner = await grants.owner_of(grant_id)
    if owner is None:
        raise CatalogNotFoundError("That grant does not exist")
    if owner != user.user_id and not OVERSEERS.intersection(user.groups):
        raise CatalogForbiddenError("Only the person, a security lead or an auditor can check a grant here")
