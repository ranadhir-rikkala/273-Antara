from collections.abc import Sequence

from common.models import ApprovalRoute, BirthrightPolicy, DirectoryEntry, Resource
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


EVERYONE = "everyone"
ROLES = ("read", "write")
GROUP_LABELS = {"security-leads": "security leads", "service-desk": "the service desk", "people-ops": "people ops"}


def _audience(resource: Resource, role: str) -> tuple[str, ...]:
    return resource.read_audience if role == "read" else resource.write_audience


def _member(person: DirectoryEntry | None, token: str) -> bool:
    if token == EVERYONE:
        return True
    if person is None:
        return False
    kind, _, value = token.partition(":")
    return person.department == value if kind == "dept" else value in person.groups


def eligible(person: DirectoryEntry | None, resource: Resource, role: str) -> bool:
    return any(_member(person, token) for token in _audience(resource, role))


def eligible_roles(person: DirectoryEntry | None, resource: Resource) -> list[str]:
    return [role for role in ROLES if eligible(person, resource, role)]


def _label(token: str) -> str:
    kind, _, value = token.partition(":")
    if kind == "dept":
        return f"the {value} department"
    return GROUP_LABELS.get(value, value) if value else token


def audience(resource: Resource, role: str) -> str:
    labels = [_label(token) for token in _audience(resource, role)]
    if not labels:
        return "nobody by request"
    return labels[0] if len(labels) == 1 else ", ".join(labels[:-1]) + " and " + labels[-1]


def refusal(resource: Resource, role: str, owner: DirectoryEntry | None) -> str:
    asked = owner.display_name if owner else "its owner"
    return f"{resource.name} {role} access is for {audience(resource, role)}. Ask {asked} if you need an exception."


def _name(entry: DirectoryEntry | None) -> str:
    return entry.display_name if entry else "the requester"


def _may_approve(requester: DirectoryEntry | None, manager: DirectoryEntry | None) -> bool:
    return (
        manager is not None
        and manager.active
        and MANAGERS in manager.groups
        and (requester is None or manager.user_id != requester.user_id)
    )


BIRTHRIGHT = "Birthright"


def birthrights_for(person: DirectoryEntry | None, policies: Sequence[BirthrightPolicy]) -> list[BirthrightPolicy]:
    if person is None or not person.active:
        return []
    return [
        policy
        for policy in policies
        if (not policy.department or policy.department == person.department)
        and (not policy.group or policy.group in person.groups)
    ]


def birthright(
    person: DirectoryEntry | None, resource: Resource | None, role: str, policies: Sequence[BirthrightPolicy]
) -> BirthrightPolicy | None:
    if resource is None:
        return None
    return next(
        (
            policy
            for policy in birthrights_for(person, policies)
            if policy.resource_id == resource.resource_id and policy.role == role
        ),
        None,
    )


def _entitled(policy: BirthrightPolicy) -> str:
    group = GROUP_LABELS.get(policy.group, policy.group)
    if policy.department and policy.group:
        return f"the {policy.department} department's {group}"
    return f"the {policy.department} department" if policy.department else group


def birthright_reason(policy: BirthrightPolicy) -> str:
    reason = f"{BIRTHRIGHT} access for {_entitled(policy)}"
    return f"{reason}: {policy.description}" if policy.description else reason


def route_access(
    requester: DirectoryEntry | None,
    manager: DirectoryEntry | None,
    resource: Resource | None,
    role: str,
    entitlement: BirthrightPolicy | None = None,
) -> ApprovalRoute:
    risk = resource.risk if resource else "medium"
    resource_id = resource.resource_id if resource else None
    target = resource.name if resource else ""
    if resource and entitlement:
        note = f"{BIRTHRIGHT} access for {_entitled(entitlement)}, granted by policy."
        return ApprovalRoute(None, POLICY, risk, resource_id, target, True, note)
    if resource and resource.auto_approve_read and role == "read" and risk == "low":
        note = f"Read access to {resource.name} is pre-approved by policy for low-risk systems."
        return ApprovalRoute(None, POLICY, risk, resource_id, target, True, note)
    if risk == "high":
        note = f"{target or 'This system'} is high risk, so a security lead must approve."
        return ApprovalRoute(None, SECURITY_LEADS, risk, resource_id, target, False, note)
    if requester is not None and _may_approve(requester, manager):
        note = f"Routed to {manager.display_name}, {_name(requester)}'s manager."
        return ApprovalRoute(manager.user_id, MANAGERS, risk, resource_id, target, False, note)
    note = f"{_name(requester)} has no manager who can approve, so a security lead decides."
    return ApprovalRoute(None, SECURITY_LEADS, risk, resource_id, target, False, note)
