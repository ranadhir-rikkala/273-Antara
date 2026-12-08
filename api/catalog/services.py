from dataclasses import asdict
from typing import Any

from agent import routing
from agent.tools import may_use
from api.catalog.ports import Grants, People, Resources
from common.models import AgentRunRequest, ApprovalRoute, DirectoryEntry, Resource, ToolCall, UserContext

ROLES = ("read", "write")
MIN_REASON = 10
ACCESS_TOOL = "request_access"
OVERSEERS = frozenset({"managers", "security-leads", "auditors"})


class CatalogError(Exception):
    pass


class CatalogForbiddenError(CatalogError):
    pass


class CatalogNotFoundError(CatalogError):
    pass


def approval_path(route: ApprovalRoute, manager: DirectoryEntry | None) -> str:
    if route.auto_approve:
        return "Approved at once by policy"
    if route.approver_group == routing.SECURITY_LEADS:
        return "A security lead approves"
    if route.approver_id and manager:
        return f"{manager.display_name}, your manager, approves"
    return "Any manager approves"


async def _owner_name(people: People, resource: Resource) -> str | None:
    owner = await people.get(resource.owner_id) if resource.owner_id else None
    return owner.display_name if owner else None


async def catalog_view(user: UserContext, people: People, resources: Resources) -> dict[str, Any]:
    me = await people.get(user.user_id)
    manager = await people.get(me.manager_id) if me and me.manager_id else None
    items = [
        {
            **asdict(resource),
            "aliases": list(resource.aliases),
            "eligible_roles": routing.eligible_roles(me, resource),
            "audience": {role: routing.audience(resource, role) for role in ROLES},
            "owner": await _owner_name(people, resource),
            "paths": {
                role: approval_path(routing.route_access(me, manager, resource, role), manager) for role in ROLES
            },
        }
        for resource in await resources.all()
        if routing.eligible_roles(me, resource)
    ]
    return {"resources": items, "can_request": may_use(ACCESS_TOOL, user.groups)}


async def access_request(
    user: UserContext, people: People, resources: Resources, resource_id: str, role: str, reason: str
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
    arguments = {"system": resource.name, "role": role, "reason": reason.strip()}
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
        raise CatalogForbiddenError("Only the person, a manager, a security lead or an auditor can check a grant")
