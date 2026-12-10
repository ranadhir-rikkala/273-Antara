from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, fields
from typing import Any

from common.models import ApprovalStep, DirectoryEntry, Resource, StepPlan
from common.names import TestAccounts, is_test_account

MANAGER, OWNER, SECURITY = "manager", "owner", "security-lead"
MANAGERS, OWNERS, SECURITY_LEADS = "managers", "owners", "security-leads"
APPROVER_GROUPS = frozenset({MANAGERS, SECURITY_LEADS})
WAITING, PENDING, APPROVED, DENIED, EXPIRED, CANCELLED = (
    "WAITING",
    "PENDING",
    "APPROVED",
    "DENIED",
    "EXPIRED",
    "CANCELLED",
)
CLOSED = frozenset({DENIED, EXPIRED, CANCELLED})
TO_PERSON, TO_SECURITY_LEADS = 1, 2
OWN_REQUEST = "You cannot approve your own request"
OTHER_STEP = "You already approve another step of this request, so someone else must decide this one"
ROUTED_ELSEWHERE = "This step was routed to someone else"
TEST_REASON = f"Test accounts are approved by {TestAccounts.APPROVER}, never by real people."
STEP_FIELDS = tuple(field.name for field in fields(ApprovalStep))


@dataclass(frozen=True)
class Assignment:
    approver_id: str | None
    approver_group: str
    reason: str
    delegated_from: str | None


def steps_of(view: Mapping[str, Any] | None) -> list[ApprovalStep]:
    return [ApprovalStep(**{name: step[name] for name in STEP_FIELDS}) for step in (view or {}).get("steps", [])]


def can_approve(person: DirectoryEntry | None, excluded: Collection[str]) -> bool:
    return (
        person is not None
        and person.active
        and bool(APPROVER_GROUPS.intersection(person.groups))
        and person.user_id not in excluded
    )


def _security(reason: str) -> StepPlan:
    return StepPlan(SECURITY, None, SECURITY_LEADS, reason)


def _test_step() -> StepPlan:
    return StepPlan(MANAGER, TestAccounts.APPROVER, MANAGERS, TEST_REASON)


def manager_step(subject: str, line: Sequence[DirectoryEntry], excluded: Collection[str]) -> StepPlan:
    for index, person in enumerate(line):
        if not can_approve(person, excluded):
            continue
        if index == 0:
            return StepPlan(MANAGER, person.user_id, MANAGERS, f"{person.display_name} is {subject}'s manager.")
        first = line[0]
        why = "asked for this" if first.user_id in excluded else "is not available"
        reason = f"{first.display_name} {why}, so {person.display_name}, next up the reporting line, approves."
        return StepPlan(MANAGER, person.user_id, MANAGERS, reason)
    return _security(f"{subject} has no manager who can approve, so a security lead decides.")


def owner_step(resource: Resource, owner: DirectoryEntry | None, excluded: Collection[str]) -> StepPlan:
    if can_approve(owner, excluded):
        return StepPlan(OWNER, owner.user_id, OWNERS, f"{owner.display_name} owns {resource.name}.")
    if owner is None:
        why = f"{resource.name} has no owner who approves requests"
    elif owner.user_id in excluded:
        why = f"{owner.display_name} owns {resource.name} but is already part of this request"
    else:
        why = f"{owner.display_name} owns {resource.name} but cannot approve requests"
    return _security(f"{why}, so a security lead decides.")


def _one_security_step(plans: list[StepPlan]) -> list[StepPlan]:
    kept: list[StepPlan] = []
    for plan in plans:
        if plan.kind == SECURITY and any(earlier.kind == SECURITY for earlier in kept):
            continue
        kept.append(plan)
    return kept


def plan_access(
    requester_id: str,
    requester: DirectoryEntry | None,
    line: Sequence[DirectoryEntry],
    resource: Resource | None,
    owner: DirectoryEntry | None,
    role: str,
) -> list[StepPlan]:
    if resource and resource.auto_approve_read and role == "read" and resource.risk == "low":
        return []
    if is_test_account(requester_id):
        return [_test_step()]
    name = requester.display_name if requester else requester_id
    first = manager_step(name, line, {requester_id})
    if resource is None or resource.risk != "high":
        return [first]
    second = owner_step(resource, owner, {requester_id, *([first.approver_id] if first.approver_id else [])})
    return _one_security_step([first, second])


def plan_role_change(subject: DirectoryEntry, line: Sequence[DirectoryEntry], requested_by: str) -> list[StepPlan]:
    if is_test_account(subject.user_id) or is_test_account(requested_by):
        return [_test_step()]
    first = manager_step(subject.display_name, line, {requested_by, subject.user_id})
    return _one_security_step([first, _security("Role changes also need a security lead.")])


def current(steps: Sequence[ApprovalStep]) -> ApprovalStep | None:
    return next((step for step in steps if step.status == PENDING), None)


def next_waiting(steps: Sequence[ApprovalStep]) -> ApprovalStep | None:
    if any(step.status in CLOSED for step in steps):
        return None
    return next((step for step in steps if step.status == WAITING), None)


def excluded(step: ApprovalStep, steps: Sequence[ApprovalStep], requester_id: str, subject_id: str) -> set[str]:
    people = {requester_id, subject_id}
    for other in steps:
        if other.position != step.position:
            people |= {person for person in (other.approver_id, other.decided_by) if person}
    return people


def assign(
    step: ApprovalStep, approver: DirectoryEntry | None, delegate: DirectoryEntry | None, excluded: Collection[str]
) -> Assignment:
    if step.approver_id is None:
        return Assignment(None, step.approver_group, step.reason, None)
    if is_test_account(step.approver_id):
        return Assignment(step.approver_id, step.approver_group, step.reason, None)
    if not can_approve(approver, excluded):
        name = approver.display_name if approver else step.approver_id
        reason = f"{name} can no longer approve this step, so a security lead decides."
        return Assignment(None, SECURITY_LEADS, reason, None)
    if can_approve(delegate, excluded):
        reason = f"{step.reason} {approver.display_name} is away, so {delegate.display_name} decides for them."
        return Assignment(delegate.user_id, step.approver_group, reason, approver.user_id)
    return Assignment(step.approver_id, step.approver_group, step.reason, None)


def escalation(
    step: ApprovalStep, approver_manager: DirectoryEntry | None, excluded: Collection[str]
) -> tuple[int, str | None] | None:
    if is_test_account(step.approver_id):
        return None
    if step.escalation_level == 0 and step.approver_id and can_approve(approver_manager, excluded):
        return TO_PERSON, approver_manager.user_id
    if step.escalation_level < TO_SECURITY_LEADS and step.approver_id is not None:
        return TO_SECURITY_LEADS, None
    return None


def refusal(
    user_id: str,
    groups: Collection[str],
    step: ApprovalStep,
    steps: Sequence[ApprovalStep],
    requester_id: str,
    subject_id: str,
    acting_for: Collection[str] = (),
) -> str | None:
    if user_id in (requester_id, subject_id):
        return OWN_REQUEST
    if any(user_id in (other.decided_by, other.approver_id) for other in steps if other.position != step.position):
        return OTHER_STEP
    if user_id in (step.approver_id, step.delegated_from) or step.approver_id in acting_for:
        return None
    if step.escalation_level >= TO_PERSON and user_id == step.escalated_to:
        return None
    if step.approver_id is None and step.approver_group in groups:
        return None
    if step.escalation_level >= TO_SECURITY_LEADS and SECURITY_LEADS in groups:
        return None
    return ROUTED_ELSEWHERE


def _group(group: str) -> str:
    return "the security leads" if group == SECURITY_LEADS else f"the {group}"


def holder(step: ApprovalStep, names: Mapping[str, str]) -> str:
    first = names.get(step.approver_id, step.approver_id) if step.approver_id else _group(step.approver_group)
    if step.escalation_level >= TO_SECURITY_LEADS and step.approver_id:
        return f"{first} or {_group(SECURITY_LEADS)}"
    if step.escalation_level == TO_PERSON and step.escalated_to:
        return f"{first} or {names.get(step.escalated_to, step.escalated_to)}"
    return first
