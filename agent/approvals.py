from dataclasses import replace

from agent import chain, routing
from agent.ports import (
    ApprovalChains,
    ApprovalStore,
    AuditLog,
    Delegations,
    Notifier,
    PendingRequests,
    People,
    Resources,
)
from common.models import (
    ApprovalChain,
    ApprovalOpenRequest,
    ApprovalStep,
    DirectoryEntry,
    PendingAccess,
    Resource,
    StepRef,
    StepTicket,
)

APPROVAL_NOTICE = "approval"
APPROVALS_LINK = "#approvals"
REQUESTER_LINKS = {"access": "#requests", "role": "#people"}
SYSTEM = "system"
MAX_LINE = 8
REFERENCE_LENGTH = 8
UNITS = (("day", 86400), ("hour", 3600), ("minute", 60))


class ChainError(Exception):
    pass


def sla_text(seconds: int) -> str:
    for unit, size in UNITS:
        if seconds >= size:
            count = seconds // size
            return f"{count} {unit}{'' if count == 1 else 's'}"
    return f"{seconds} seconds"


async def reporting_line(people: People, person: DirectoryEntry | None) -> list[DirectoryEntry]:
    line: list[DirectoryEntry] = []
    seen = {person.user_id} if person else set()
    manager_id = person.manager_id if person else None
    while manager_id and manager_id not in seen and len(line) < MAX_LINE:
        seen.add(manager_id)
        manager = await people.get(manager_id)
        if manager is None:
            break
        line.append(manager)
        manager_id = manager.manager_id
    return line


async def open_access_chain(
    request: ApprovalOpenRequest,
    store: ApprovalStore,
    chains: ApprovalChains,
    audit: AuditLog,
    people: People,
    resources: Resources,
) -> str:
    user_id = request.user.user_id
    system = str(request.call.arguments.get("system") or "").strip()
    role = str(request.call.arguments.get("role") or "read")
    requester = await people.get(user_id)
    line = await reporting_line(people, requester)
    resource = routing.match_resource(system, await resources.all())
    owner = await people.get(resource.owner_id) if resource and resource.owner_id else None
    plans = chain.plan_access(user_id, requester, line, resource, owner, role)
    route = routing.route_access(requester, line[0] if line else None, resource, role)
    route = replace(route, target=route.target or system or "a system")
    if plans:
        first = plans[0]
        route = replace(route, approver_id=first.approver_id, approver_group=first.approver_group, note=first.reason)
    approval_id, _ = await store.open(request.approval_key, request.run_id, user_id, request.call, route)
    if plans:
        summary = f"for {role} access to {route.target}"
        await chains.create(ApprovalChain(approval_id, "access", user_id, user_id, summary), plans)
    await audit.record(
        user_id,
        "approval.opened",
        {
            "approval_id": approval_id,
            "run_id": request.run_id,
            "tool": request.call.name,
            "risk": route.risk,
            "resource_id": route.resource_id,
            "steps": len(plans),
        },
    )
    return approval_id


async def _name(people: People, user_id: str) -> str:
    person = await people.get(user_id)
    return person.display_name if person else user_id


async def _names(people: People, step: ApprovalStep) -> dict[str, str]:
    ids = {person for person in (step.approver_id, step.escalated_to) if person}
    return {user_id: await _name(people, user_id) for user_id in ids}


async def _tell(
    notifier: Notifier, user_id: str | None, group: str, title: str, body: str, link: str, subject: str
) -> None:
    if user_id:
        await notifier.notify((user_id,), APPROVAL_NOTICE, title, body, link, subject=subject)
    else:
        await notifier.notify_group(group, APPROVAL_NOTICE, title, body, link, subject=subject)


async def already_asked(
    requester_id: str, resource: Resource, role: str, pending: PendingRequests, people: People
) -> str | None:
    found = await pending.pending_access(requester_id, resource, role)
    if found is None:
        return None
    notice = await waiting_notice(found, resource, role, people)
    return f"{notice} [Open My requests]({REQUESTER_LINKS['access']})"


async def waiting_notice(found: PendingAccess, resource: Resource, role: str, people: People) -> str:
    step = ApprovalStep(
        found.approval_id,
        1,
        1,
        "",
        found.approver_id,
        found.approver_group,
        "",
        chain.PENDING,
        found.escalation_level,
        found.escalated_to,
    )
    holder = chain.holder(step, await _names(people, step))
    reference = found.approval_id[:REFERENCE_LENGTH]
    return f"You already asked for {role} access to {resource.name}; it's waiting on {holder} (request {reference})."


def _numbered(step: ApprovalStep) -> str:
    return f" (step {step.position} of {step.total})" if step.total > 1 else ""


async def activate_next_step(
    request_id: str,
    chains: ApprovalChains,
    people: People,
    delegations: Delegations,
    notifier: Notifier,
    audit: AuditLog,
    sla_seconds: int,
) -> StepTicket | None:
    header = await chains.get(request_id)
    if header is None:
        raise ChainError(f"No approval chain for {request_id}")
    steps = await chains.steps(request_id)
    pending = chain.current(steps)
    if pending is not None:
        return StepTicket(pending.position, pending.total, sla_seconds)
    if any(step.status in chain.CLOSED for step in steps):
        raise ChainError(f"The approval chain for {request_id} is already closed")
    step = chain.next_waiting(steps)
    if step is None:
        return None
    excluded = chain.excluded(step, steps, header.requester_id, header.subject_id)
    approver = await people.get(step.approver_id) if step.approver_id else None
    delegate_id = await delegations.active_for(step.approver_id) if step.approver_id else None
    delegate = await people.get(delegate_id) if delegate_id else None
    assigned = chain.assign(step, approver, delegate, excluded)
    activated = await chains.activate(
        request_id,
        step.position,
        assigned.approver_id,
        assigned.approver_group,
        assigned.reason,
        assigned.delegated_from,
        sla_seconds,
    )
    ticket = StepTicket(step.position, step.total, sla_seconds)
    if not activated:
        return ticket
    target = assigned.approver_id or assigned.approver_group
    await chains.event(request_id, step.position, "routed", SYSTEM, target, assigned.reason)
    if assigned.delegated_from:
        await chains.event(request_id, step.position, "delegated", assigned.delegated_from, assigned.approver_id, "")
    routed = replace(step, approver_id=assigned.approver_id, approver_group=assigned.approver_group)
    holder = chain.holder(routed, await _names(people, routed))
    requester = await _name(people, header.requester_id)
    numbered = _numbered(step)
    await _tell(
        notifier,
        assigned.approver_id,
        assigned.approver_group,
        f"{requester} asks {header.summary}{numbered}",
        assigned.reason,
        APPROVALS_LINK,
        request_id,
    )
    body = assigned.reason
    if step.position > 1:
        previous = steps[step.position - 2]
        body = f"{await _name(people, previous.decided_by or '')} approved step {previous.position}. {body}"
    await notifier.notify(
        (header.requester_id,),
        APPROVAL_NOTICE,
        f"Your request {header.summary} is with {holder}{numbered}",
        body,
        REQUESTER_LINKS.get(header.request_kind, APPROVALS_LINK),
    )
    detail = {"request_id": request_id, "step": step.position, "approver": target}
    await audit.record(SYSTEM, "approval.step-routed", detail)
    return ticket


async def escalate_step(
    ref: StepRef,
    chains: ApprovalChains,
    people: People,
    notifier: Notifier,
    audit: AuditLog,
    sla_seconds: int,
) -> StepTicket:
    header = await chains.get(ref.request_id)
    steps = await chains.steps(ref.request_id)
    step = next((step for step in steps if step.position == ref.position), None)
    if header is None or step is None or step.status != chain.PENDING:
        return StepTicket(ref.position, step.total if step else 0, 0)
    approver = await people.get(step.approver_id) if step.approver_id else None
    manager = await people.get(approver.manager_id) if approver and approver.manager_id else None
    excluded = chain.excluded(step, steps, header.requester_id, header.subject_id)
    move = chain.escalation(step, manager, excluded)
    if move is None:
        return StepTicket(step.position, step.total, 0)
    level, person = move
    wait = sla_seconds if level == chain.TO_PERSON else 0
    before = chain.holder(step, await _names(people, step))
    if not await chains.escalate(ref.request_id, step.position, level, person, sla_seconds):
        return StepTicket(step.position, step.total, wait)
    target = person or chain.SECURITY_LEADS
    late = f"{before} did not decide within {sla_text(sla_seconds)}"
    await chains.event(ref.request_id, step.position, "escalated", SYSTEM, target, f"{late}.")
    requester = await _name(people, header.requester_id)
    await _tell(
        notifier,
        person,
        chain.SECURITY_LEADS,
        f"Escalated: {requester} asks {header.summary}",
        f"{late}, so you may decide it now.",
        APPROVALS_LINK,
        ref.request_id,
    )
    now_with = await _name(people, person) if person else "the security leads"
    await notifier.notify(
        (header.requester_id,),
        APPROVAL_NOTICE,
        f"Your request {header.summary} was escalated to {now_with}",
        f"{late}.",
        REQUESTER_LINKS.get(header.request_kind, APPROVALS_LINK),
    )
    await audit.record(
        SYSTEM, "approval.escalated", {"request_id": ref.request_id, "step": step.position, "to": target}
    )
    return StepTicket(step.position, step.total, wait)


async def expire_chain(request_id: str, chains: ApprovalChains, notifier: Notifier, audit: AuditLog) -> None:
    header = await chains.get(request_id)
    if header is None or not await chains.expire(request_id):
        return
    await chains.event(request_id, None, "expired", SYSTEM, None, "Nobody decided in time.")
    await audit.record(SYSTEM, "approval.expired", {"request_id": request_id})
    await notifier.notify(
        (header.requester_id,),
        APPROVAL_NOTICE,
        f"Your request {header.summary} expired",
        "Nobody decided within 24 hours. Ask again if you still need it.",
        REQUESTER_LINKS.get(header.request_kind, APPROVALS_LINK),
    )
