from common.models import ApprovalRoute, DirectoryEntry, Resource
from common.names import POLICY_APPROVER

MANAGERS = "managers"
SECURITY_LEADS = "security-leads"
POLICY = POLICY_APPROVER


def match_resource(system: str, catalog: tuple[Resource, ...] | list[Resource]) -> Resource | None:
    text = system.lower().strip()
    if not text:
        return None
    best: tuple[int, Resource] | None = None
    for resource in catalog:
        for alias in (resource.resource_id, resource.name, *resource.aliases):
            alias = alias.lower()
            if alias and alias in text and (best is None or len(alias) > best[0]):
                best = (len(alias), resource)
    return best[1] if best else None


def _name(entry: DirectoryEntry | None) -> str:
    return entry.display_name if entry else "the requester"


def _may_approve(requester: DirectoryEntry | None, manager: DirectoryEntry | None) -> bool:
    return (
        manager is not None
        and manager.active
        and MANAGERS in manager.groups
        and (requester is None or manager.user_id != requester.user_id)
    )


def route_access(
    requester: DirectoryEntry | None, manager: DirectoryEntry | None, resource: Resource | None, role: str
) -> ApprovalRoute:
    risk = resource.risk if resource else "medium"
    resource_id = resource.resource_id if resource else None
    target = resource.name if resource else ""
    if resource and resource.auto_approve_read and role == "read" and risk == "low":
        note = f"Read access to {resource.name} is pre-approved by policy for low-risk systems."
        return ApprovalRoute(None, POLICY, risk, resource_id, target, True, note)
    if risk == "high":
        note = f"{target or 'This system'} is high risk, so a security lead must approve."
        return ApprovalRoute(None, SECURITY_LEADS, risk, resource_id, target, False, note)
    if requester is not None and _may_approve(requester, manager):
        note = f"Routed to {manager.display_name}, {_name(requester)}'s manager."
        return ApprovalRoute(manager.user_id, MANAGERS, risk, resource_id, target, False, note)
    note = f"{_name(requester)} has no manager who can approve, so any manager may decide."
    return ApprovalRoute(None, MANAGERS, risk, resource_id, target, False, note)
