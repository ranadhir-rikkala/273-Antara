import re
from collections.abc import Mapping, Sequence
from dataclasses import asdict, replace
from datetime import UTC, date, datetime, time, timedelta
from typing import Any

from agent import routing
from agent.tools import may_use
from api.access.services import managers_of
from api.lifecycle.ports import (
    Approvals,
    AuditLog,
    Birthrights,
    Events,
    Grants,
    Notifier,
    OwnedResources,
    People,
    PeopleStore,
    Resources,
    Row,
)
from common.models import (
    AgentRunRequest,
    BirthrightPolicy,
    DirectoryEntry,
    LifecycleAsk,
    LifecyclePlan,
    LifecycleProgress,
    LifecycleRequest,
    LifecycleResult,
    PlannedGrant,
    PlannedRevoke,
    Resource,
    ToolCall,
    UserContext,
)

JOINER, MOVER, LEAVER = "joiner", "mover", "leaver"
KINDS = (JOINER, MOVER, LEAVER)
ADMINS = frozenset({"people-ops", "security-leads"})
MANAGERS = "managers"
SECURITY_LEADS = "security-leads"
STARTING_GROUPS = ("employees", "contractors")
REQUEST_TOOL = "request_access"
LIFECYCLE_ACTOR = "lifecycle"
USER_ID = re.compile(r"^[a-z][a-z0-9._-]{1,31}$")
MIN_REASON = 10
MAX_TEXT = 80
RECENT = 40
PEOPLE_LINK = "#people"
CATALOG_LINK = "#catalog"
PERSON_NOTICE = "access"
TEAM_NOTICE = "role"
GRANTED, PENDING, REMOVED = "COMPLETED", "PENDING", ("REVOKED", "ENDED")
COMPLETED, PARTIAL = "COMPLETED", "PARTIAL"
SCHEDULE_DAYS = 365
CONTRACT_ENDS = "The contract ends"


class LifecycleError(Exception):
    pass


class LifecycleForbiddenError(LifecycleError):
    pass


class LifecycleNotFoundError(LifecycleError):
    pass


def _directory(people: Sequence[DirectoryEntry]) -> dict[str, DirectoryEntry]:
    return {person.user_id: person for person in people}


def is_admin(actor: UserContext) -> bool:
    return bool(ADMINS.intersection(actor.groups))


def may_manage(actor: UserContext, person_id: str, people: Mapping[str, DirectoryEntry]) -> bool:
    if actor.user_id == person_id:
        return False
    return is_admin(actor) or (MANAGERS in actor.groups and actor.user_id in managers_of(person_id, people))


def may_onboard(actor: UserContext, manager_id: str | None = None) -> bool:
    return is_admin(actor) or (MANAGERS in actor.groups and manager_id in (None, actor.user_id))


def principal_for(user_id: str, template: str) -> str:
    return template.format(user_id=user_id) if template else ""


def _held(grants: Sequence[Row]) -> set[tuple[str, str]]:
    held = {(grant["system"], grant["role"]) for grant in grants}
    return held | {(system, "read") for system, role in held if role == "write"}


def _entitled_keys(person: DirectoryEntry | None, policies: Sequence[BirthrightPolicy]) -> set[tuple[str, str]]:
    return {(policy.resource_id, policy.role) for policy in routing.birthrights_for(person, policies)}


def _birthright_grants(
    person: DirectoryEntry,
    policies: Sequence[BirthrightPolicy],
    catalog: Mapping[str, Resource],
    held: set[tuple[str, str]],
) -> tuple[list[PlannedGrant], list[str]]:
    if not may_use(REQUEST_TOOL, person.groups):
        return [], [f"{person.display_name} is a contractor, so their sponsor asks for each access; none is automatic"]
    grants: list[PlannedGrant] = []
    notes: list[str] = []
    for policy in routing.birthrights_for(person, policies):
        resource = catalog.get(policy.resource_id)
        if resource is None:
            notes.append(f"Policy {policy.policy_id} names {policy.resource_id}, which is not in the catalog")
            continue
        if (resource.name, policy.role) in held or any(g.resource_id == resource.resource_id for g in grants):
            continue
        if not routing.eligible(person, resource, policy.role):
            notes.append(f"{resource.name} {policy.role} is not open to {person.department}, so it is skipped")
            continue
        grants.append(
            PlannedGrant(
                resource.resource_id,
                resource.name,
                policy.role,
                routing.birthright_reason(policy),
                resource.risk,
                resource.connector != "simulated",
                policy.policy_id,
            )
        )
    return grants, notes


def birthright_runs(person: DirectoryEntry, grants: Sequence[PlannedGrant]) -> list[AgentRunRequest]:
    user = UserContext(person.user_id, sorted(person.groups))
    return [
        AgentRunRequest(
            question=f"Birthright: {grant.role} access to {grant.name}",
            user=user,
            preset=ToolCall(
                REQUEST_TOOL,
                {"system": grant.name, "role": grant.role, "reason": grant.why, "birthright": grant.policy_id},
                requires_approval=True,
            ),
        )
        for grant in grants
    ]


def _revoke(grant: Row, why: str) -> PlannedRevoke:
    return PlannedRevoke(grant["grant_id"], grant["system"], grant["role"], why, bool(grant.get("connector")))


async def _catalog(resources: Resources) -> dict[str, Resource]:
    return {resource.resource_id: resource for resource in await resources.all()}


async def plan_joiner(
    person: DirectoryEntry, policies: Birthrights, resources: Resources, grants: Grants
) -> LifecyclePlan:
    held = _held(await grants.live_for(person.user_id))
    planned, notes = _birthright_grants(person, await policies.all(), await _catalog(resources), held)
    return LifecyclePlan(
        JOINER,
        person.user_id,
        person.display_name,
        grants=planned,
        runs=birthright_runs(person, planned),
        handover_to=person.manager_id,
        notes=notes,
    )


async def plan_mover(
    before: DirectoryEntry,
    after: DirectoryEntry,
    policies: Birthrights,
    resources: Resources,
    grants: Grants,
    approvals: Approvals,
    overlap_seconds: int,
) -> LifecyclePlan:
    rules, catalog = await policies.all(), await _catalog(resources)
    live = await grants.live_for(after.user_id)
    planned, notes = _birthright_grants(after, rules, catalog, _held(live))
    old, new = _entitled_keys(before, rules), _entitled_keys(after, rules)
    names = {resource.name: resource.resource_id for resource in catalog.values()}
    revokes: list[PlannedRevoke] = []
    keeps: list[PlannedRevoke] = []
    for grant in live:
        key = (names.get(grant["system"], ""), grant["role"])
        if key in new:
            continue
        if key in old:
            revokes.append(_revoke(grant, f"Only the {before.department} baseline justified it"))
        elif before.department != after.department:
            keeps.append(_revoke(grant, f"Asked for in {before.department}; the new manager should review it"))
    reroutes = 0
    if before.manager_id != after.manager_id:
        reroutes = sum(
            1 for row in await approvals.requested_by(after.user_id) if row["approver_id"] == before.manager_id
        )
    return LifecyclePlan(
        MOVER,
        after.user_id,
        after.display_name,
        grants=planned,
        revokes=revokes,
        keeps=keeps,
        runs=birthright_runs(after, planned),
        reroutes=reroutes,
        handover_to=after.manager_id,
        overlap_seconds=overlap_seconds if revokes else 0,
        notes=notes,
    )


def _successor(person: DirectoryEntry, people: Mapping[str, DirectoryEntry]) -> DirectoryEntry | None:
    manager = people.get(person.manager_id or "")
    return manager if manager and manager.active and manager.user_id != person.user_id else None


async def plan_leaver(
    person: DirectoryEntry, people: People, grants: Grants, approvals: Approvals, resources: Resources
) -> LifecyclePlan:
    directory = _directory(await people.all())
    successor = _successor(person, directory)
    return LifecyclePlan(
        LEAVER,
        person.user_id,
        person.display_name,
        revokes=[_revoke(grant, "Leaving the company") for grant in await grants.live_for(person.user_id)],
        cancels=len(await approvals.requested_by(person.user_id)),
        owed=len(await approvals.owed_by(person.user_id)),
        owned=[resource.name for resource in await resources.all() if resource.owner_id == person.user_id],
        reports=[
            entry.display_name for entry in directory.values() if entry.manager_id == person.user_id and entry.active
        ],
        handover_to=successor.user_id if successor else None,
        handover_name=successor.display_name if successor else "the security leads",
        disable=True,
    )


def describe(plan: LifecyclePlan) -> dict[str, Any]:
    view = asdict(plan)
    view.pop("runs")
    return view


def _text(value: str, label: str, limit: int = MAX_TEXT) -> str:
    value = value.strip()
    if not value:
        raise LifecycleError(f"Give a {label}")
    if len(value) > limit:
        raise LifecycleError(f"The {label} is too long")
    return value


def _check_manager(user_id: str, manager_id: str | None, people: Mapping[str, DirectoryEntry]) -> None:
    if not manager_id:
        return
    manager = people.get(manager_id)
    if manager is None or not manager.active:
        raise LifecycleError(f"{manager_id} is not an active person in the directory")
    if manager_id == user_id or user_id in managers_of(manager_id, people):
        raise LifecycleError("Someone cannot report to themselves or to one of their own reports")


def effective_at(day: str, today: date, *, end_of_day: bool) -> str:
    if not day:
        return ""
    try:
        chosen = date.fromisoformat(day)
    except ValueError as error:
        raise LifecycleError("Give the date as YYYY-MM-DD") from error
    if chosen < today:
        raise LifecycleError("The date is in the past")
    if chosen > today + timedelta(days=SCHEDULE_DAYS):
        raise LifecycleError(f"Choose a date within {SCHEDULE_DAYS} days")
    if chosen == today and not end_of_day:
        return ""
    moment = chosen + timedelta(days=1) if end_of_day else chosen
    return datetime.combine(moment, time(), UTC).isoformat()


def joiner_dates(group: str, start_date: str, end_date: str, today: date) -> tuple[str, str]:
    starts = effective_at(start_date, today, end_of_day=False)
    if group != "contractors":
        if end_date:
            raise LifecycleError("Only a contractor has an end date")
        return starts, ""
    if not end_date:
        raise LifecycleError("A contractor needs an end date")
    ends = effective_at(end_date, today, end_of_day=True)
    if date.fromisoformat(end_date) < date.fromisoformat(start_date or today.isoformat()):
        raise LifecycleError("The end date must come after the start date")
    return starts, ends


def when(moment: str) -> str:
    stamp = datetime.fromisoformat(moment)
    return f"{stamp.day} {stamp:%b %Y, %H:%M} UTC"


def _check_reason(reason: str) -> str:
    if len(reason.strip()) < MIN_REASON:
        raise LifecycleError("Give a reason of at least a few words; it goes in the audit log")
    return reason.strip()


async def new_person(
    actor: UserContext,
    people: People,
    user_id: str,
    display_name: str,
    title: str,
    department: str,
    manager_id: str | None,
    group: str,
    principal_template: str,
) -> DirectoryEntry:
    if not may_onboard(actor, manager_id or ""):
        raise LifecycleForbiddenError("People ops, a security lead, or the new person's own manager can onboard")
    user_id = user_id.strip().lower()
    if not USER_ID.match(user_id):
        raise LifecycleError("A user id is 2 to 32 lowercase letters, digits, dots, dashes or underscores")
    if group not in STARTING_GROUPS:
        raise LifecycleError("A new person starts as an employee or a contractor; other roles need a role change")
    directory = _directory(await people.all())
    if user_id in directory:
        raise LifecycleError(f"{user_id} is already in the directory")
    if not manager_id:
        raise LifecycleError("Choose who the new person reports to")
    _check_manager(user_id, manager_id, directory)
    if department.strip() and department.strip() not in {person.department for person in directory.values()}:
        raise LifecycleError("Choose a department from the directory")
    return DirectoryEntry(
        user_id,
        _text(display_name, "name"),
        title.strip()[:MAX_TEXT],
        _text(department, "department"),
        manager_id or None,
        [group],
        "local",
        True,
        principal_for(user_id, principal_template),
    )


async def _subject(
    actor: UserContext, people: People, user_id: str
) -> tuple[DirectoryEntry, dict[str, DirectoryEntry]]:
    directory = _directory(await people.all())
    person = directory.get(user_id)
    if person is None:
        raise LifecycleNotFoundError(f"No one called {user_id} is in the directory")
    if not may_manage(actor, user_id, directory):
        raise LifecycleForbiddenError(
            "People ops, a security lead, or the person's manager can do this, never you alone"
        )
    if not person.active:
        raise LifecycleError(f"{person.display_name} has already left")
    return person, directory


async def moved_person(
    actor: UserContext,
    people: People,
    user_id: str,
    department: str,
    title: str,
    manager_id: str | None,
) -> tuple[DirectoryEntry, DirectoryEntry]:
    before, directory = await _subject(actor, people, user_id)
    after = replace(
        before,
        department=_text(department, "department") if department.strip() else before.department,
        title=title.strip()[:MAX_TEXT] or before.title,
        manager_id=manager_id or before.manager_id,
    )
    _check_manager(user_id, after.manager_id, directory)
    if (after.department, after.title, after.manager_id) == (before.department, before.title, before.manager_id):
        raise LifecycleError("Nothing changes; choose a new department, title or manager")
    return before, after


async def leaving_person(actor: UserContext, people: People, user_id: str) -> DirectoryEntry:
    person, _ = await _subject(actor, people, user_id)
    return person


def lifecycle_kind(before: DirectoryEntry | None, after: DirectoryEntry) -> str | None:
    if before is None or not before.active:
        return JOINER if after.active else None
    if not after.active:
        return LEAVER
    moved = (before.department, before.manager_id, sorted(before.groups)) != (
        after.department,
        after.manager_id,
        sorted(after.groups),
    )
    return MOVER if moved else None


async def begin(
    kind: str,
    before: DirectoryEntry | None,
    after: DirectoryEntry,
    actor_id: str,
    source: str,
    reason: str,
    events: Events,
    audit: AuditLog,
    overlap_seconds: int,
    starts_at: str = "",
) -> LifecycleRequest:
    summary = {"before": asdict(before) if before else None, "after": asdict(after), "effective_at": starts_at}
    event_id = await events.open(after.user_id, kind, actor_id, source, reason, summary)
    await audit.record(actor_id, f"lifecycle.{kind}-started", {"event_id": event_id, "user_id": after.user_id})
    if starts_at:
        what = "access starts" if kind == JOINER else "sign-in and access end"
        await events.step(event_id, "scheduled", f"Scheduled: {what} {when(starts_at)}", {"at": starts_at})
    overlap = overlap_seconds if kind == MOVER else 0
    return LifecycleRequest(event_id, kind, after.user_id, actor_id, before, overlap, starts_at)


async def onboard(
    entry: DirectoryEntry,
    actor: UserContext,
    reason: str,
    store: PeopleStore,
    events: Events,
    audit: AuditLog,
    starts_at: str = "",
) -> LifecycleRequest:
    if not await store.add(entry):
        raise LifecycleError(f"{entry.user_id} is already in the directory")
    return await begin(JOINER, None, entry, actor.user_id, "people", reason.strip(), events, audit, 0, starts_at)


async def schedule_contract_end(
    entry: DirectoryEntry, actor: UserContext, ends_at: str, events: Events, audit: AuditLog
) -> LifecycleRequest | None:
    if not ends_at:
        return None
    after = replace(entry, active=False)
    return await begin(LEAVER, entry, after, actor.user_id, "people", CONTRACT_ENDS, events, audit, 0, ends_at)


async def move(
    before: DirectoryEntry,
    after: DirectoryEntry,
    actor: UserContext,
    reason: str,
    store: PeopleStore,
    events: Events,
    audit: AuditLog,
    overlap_seconds: int,
) -> LifecycleRequest:
    reason = _check_reason(reason)
    await store.save(after)
    return await begin(MOVER, before, after, actor.user_id, "people", reason, events, audit, overlap_seconds)


async def offboard(
    person: DirectoryEntry,
    actor: UserContext,
    reason: str,
    store: PeopleStore,
    events: Events,
    audit: AuditLog,
    ends_at: str = "",
) -> LifecycleRequest:
    reason = _check_reason(reason)
    if not ends_at:
        await store.deactivate(person.user_id)
    after = replace(person, active=False)
    return await begin(LEAVER, person, after, actor.user_id, "people", reason, events, audit, 0, ends_at)


async def _person(people: People, user_id: str) -> DirectoryEntry:
    person = await people.get(user_id)
    if person is None:
        raise LifecycleNotFoundError(f"{user_id} is not in the directory")
    return person


def _counts(plan: LifecyclePlan) -> Row:
    return {
        "grants": len(plan.grants),
        "revokes": len(plan.revokes),
        "keeps": len(plan.keeps),
        "cancels": plan.cancels,
        "reroutes": plan.reroutes,
        "owed": plan.owed,
        "owned": len(plan.owned),
        "reports": len(plan.reports),
    }


def _planned_title(plan: LifecyclePlan) -> str:
    if plan.kind == JOINER:
        return f"Planned {_plural(len(plan.grants), 'birthright grant')}"
    if plan.kind == MOVER:
        return f"Planned {_plural(len(plan.grants), 'new grant')} and {_plural(len(plan.revokes), 'removal')}"
    return f"Planned {_plural(len(plan.revokes), 'removal')} and a handover to {plan.handover_name}"


def _plural(count: int, word: str) -> str:
    return f"{count} {word}" if count == 1 else f"{count} {word}s"


async def plan(
    request: LifecycleRequest,
    people: People,
    policies: Birthrights,
    resources: Resources,
    grants: Grants,
    approvals: Approvals,
    events: Events,
) -> LifecyclePlan:
    person = await _person(people, request.user_id)
    if request.kind == JOINER:
        result = await plan_joiner(person, policies, resources, grants)
    elif request.kind == MOVER:
        before = request.before or person
        result = await plan_mover(before, person, policies, resources, grants, approvals, request.overlap_seconds)
    else:
        result = await plan_leaver(person, people, grants, approvals, resources)
    await events.step(request.event_id, "planned", _planned_title(result), _counts(result))
    return result


async def disable_account(request: LifecycleRequest, store: PeopleStore, events: Events, audit: AuditLog) -> bool:
    changed = await store.deactivate(request.user_id)
    if changed:
        await audit.record(LIFECYCLE_ACTOR, "lifecycle.account-disabled", {"user_id": request.user_id})
    await events.step(request.event_id, "disabled", "Sign-in disabled", {"changed": changed})
    return changed


async def cancel_requests(
    request: LifecycleRequest, people: People, approvals: Approvals, events: Events, notifier: Notifier
) -> list[str]:
    person = await _person(people, request.user_id)
    pending = await approvals.requested_by(request.user_id)
    runs = await approvals.cancel(request.user_id, f"Cancelled because {person.display_name} left the company")
    for approver in sorted({row["approver_id"] for row in pending if row["approver_id"]}):
        await notifier.notify(
            [approver],
            TEAM_NOTICE,
            f"{person.display_name}'s access request was cancelled",
            f"{person.display_name} left the company, so nothing is waiting for you.",
            "#approvals",
        )
    await events.step(request.event_id, "cancelled", f"Cancelled {_plural(len(runs), 'pending request')}", {})
    return runs


def _approver(manager: DirectoryEntry | None) -> tuple[str | None, str]:
    if manager is not None and manager.active and MANAGERS in manager.groups:
        return manager.user_id, MANAGERS
    return None, SECURITY_LEADS


async def _tell_approver(notifier: Notifier, approver: tuple[str | None, str], title: str, body: str) -> None:
    approver_id, group = approver
    if approver_id:
        await notifier.notify([approver_id], TEAM_NOTICE, title, body, "#approvals")
    else:
        await notifier.notify_group(group, TEAM_NOTICE, title, body, "#approvals")


async def reroute_approvals(
    request: LifecycleRequest, people: People, approvals: Approvals, events: Events, notifier: Notifier
) -> int:
    person = await _person(people, request.user_id)
    if request.before is None or request.before.manager_id == person.manager_id:
        return 0
    old = request.before.manager_id
    moving = [row["approval_id"] for row in await approvals.requested_by(person.user_id) if row["approver_id"] == old]
    approver = _approver(await people.get(person.manager_id) if person.manager_id else None)
    count = await approvals.reroute(moving, *approver) if moving else 0
    if count:
        await _tell_approver(
            notifier,
            approver,
            f"{_plural(count, 'access request')} from {person.display_name} now wait for you",
            f"{person.display_name} moved to your team, so their open requests moved with them.",
        )
    await events.step(request.event_id, "rerouted", f"Sent {_plural(count, 'open request')} to the new manager", {})
    return count


async def confirm_revokes(
    request: LifecycleRequest,
    planned: LifecyclePlan,
    people: People,
    policies: Birthrights,
    resources: Resources,
    grants: Grants,
) -> list[PlannedRevoke]:
    person = await _person(people, request.user_id)
    rules, catalog = await policies.all(), await _catalog(resources)
    justified = _entitled_keys(person, rules)
    names = {resource.name: resource.resource_id for resource in catalog.values()}
    live = {grant["grant_id"] for grant in await grants.live_for(person.user_id)}
    return [
        revoke
        for revoke in planned.revokes
        if revoke.grant_id in live and (names.get(revoke.system, ""), revoke.role) not in justified
    ]


async def hand_over(
    request: LifecycleRequest,
    store: PeopleStore,
    approvals: Approvals,
    resources: OwnedResources,
    events: Events,
    notifier: Notifier,
) -> Row:
    person = await _person(store, request.user_id)
    successor = _successor(person, _directory(await store.all()))
    approver = _approver(successor)
    owed = [row["approval_id"] for row in await approvals.owed_by(person.user_id)]
    moved = await approvals.reroute(owed, *approver) if owed else 0
    owned = await resources.reassign_owner(person.user_id, successor.user_id if successor else "")
    reports = await store.reassign_reports(person.user_id, successor.user_id if successor else None)
    handed = {
        "approvals": moved,
        "resources": owned,
        "reports": reports,
        "to": successor.user_id if successor else None,
    }
    if moved or owned or reports:
        parts = [_plural(moved, "approval")] if moved else []
        parts += [f"ownership of {', '.join(owned)}"] if owned else []
        parts += [_plural(len(reports), "direct report")] if reports else []
        await _tell_approver(
            notifier,
            approver,
            f"{person.display_name} left; you now have {', '.join(parts)}",
            f"Everything {person.display_name} looked after moved to you so nothing waits on a disabled account.",
        )
    name = successor.display_name if successor else "the security leads"
    await events.step(request.event_id, "handed-over", f"Handed over to {name}", handed)
    return handed


def _granted(results: Mapping[str, str]) -> list[str]:
    return [label for label, status in results.items() if status == GRANTED]


def _waiting(results: Mapping[str, str]) -> list[str]:
    return [label for label, status in results.items() if status == PENDING]


def _failed(results: Mapping[str, str], ok: Sequence[str]) -> list[str]:
    return [label for label, status in results.items() if status not in ok]


async def record_progress(progress: LifecycleProgress, events: Events) -> None:
    results = progress.results
    if progress.stage == "granted":
        title = f"Granted {len(_granted(results))} of {_plural(len(results), 'birthright')}"
    else:
        title = (
            f"Removed {sum(1 for status in results.values() if status in REMOVED)} of {_plural(len(results), 'grant')}"
        )
    await events.step(progress.request.event_id, progress.stage, title, dict(results))


def _lines(labels: Sequence[str]) -> str:
    return "; ".join(labels) if labels else "nothing"


async def finish(
    result: LifecycleResult, people: People, grants: Grants, events: Events, notifier: Notifier, audit: AuditLog
) -> Row:
    request, planned = result.request, result.plan
    person = await _person(people, request.user_id)
    left = len(await grants.live_for(request.user_id)) if request.kind == LEAVER else None
    granted, waiting = _granted(result.granted), _waiting(result.granted)
    failed = _failed(result.granted, (GRANTED, PENDING)) + _failed(result.removed, REMOVED)
    removed = sum(1 for status in result.removed.values() if status in REMOVED)
    summary = {
        "granted": granted,
        "waiting": waiting,
        "failed": failed,
        "removed": removed,
        "left": left,
        "seconds": round(result.seconds, 1),
    }
    status = COMPLETED if not failed and not left else PARTIAL
    first = person.display_name.split()[0]
    team = [user for user in dict.fromkeys((request.actor_id, person.manager_id)) if user and user != LIFECYCLE_ACTOR]
    if request.kind == JOINER:
        await notifier.notify(
            [person.user_id],
            PERSON_NOTICE,
            f"Welcome, {first}: your access is ready",
            f"You have {_lines([f'{label} ({why})' for label, why in _reasons(planned, granted)])}."
            + (f" Still on the way: {_lines(waiting)}." if waiting else ""),
            CATALOG_LINK,
        )
        title = f"{person.display_name} is set up with {_plural(len(granted), 'birthright grant')}"
    elif request.kind == MOVER:
        await notifier.notify(
            [person.user_id],
            PERSON_NOTICE,
            f"Your access changed for your move to {person.department}",
            f"Added: {_lines(granted)}. Removed: {_lines(list(result.removed))}.",
            CATALOG_LINK,
        )
        if planned.keeps and person.manager_id:
            await notifier.notify(
                [person.manager_id],
                TEAM_NOTICE,
                f"Review {first}'s access from their old team",
                f"{first} still holds {_lines([keep.label for keep in planned.keeps])}. Keep or remove each one.",
                PEOPLE_LINK,
            )
        title = f"{person.display_name} moved: {len(granted)} added, {removed} removed"
    else:
        took = f"{_plural(removed, 'grant')} removed in {summary['seconds']} s, {left} left"
        title = f"{person.display_name} offboarded: {took}"
        await notifier.notify_group(SECURITY_LEADS, TEAM_NOTICE, title, _leaver_body(planned, failed), PEOPLE_LINK)
    if team:
        await notifier.notify(team, TEAM_NOTICE, title, "Every step is in the lifecycle timeline.", PEOPLE_LINK)
    await events.step(request.event_id, "finished", title, summary)
    await events.finish(request.event_id, status, summary)
    await audit.record(LIFECYCLE_ACTOR, f"lifecycle.{request.kind}-finished", {"event_id": request.event_id, **summary})
    return {"status": status, **summary}


def _reasons(planned: LifecyclePlan, labels: Sequence[str]) -> list[tuple[str, str]]:
    why = {grant.label: grant.why for grant in planned.grants}
    return [(label, why.get(label, "birthright")) for label in labels]


def _leaver_body(planned: LifecyclePlan, failed: Sequence[str]) -> str:
    body = (
        f"Sign-in is off, {_plural(planned.cancels, 'open request')} cancelled, handed over to {planned.handover_name}."
    )
    return body + (f" Still retrying: {_lines(failed)}." if failed else "")


def _sees(actor: UserContext, event: Row, people: Mapping[str, DirectoryEntry]) -> bool:
    subject = event["user_id"]
    return (
        is_admin(actor)
        or actor.user_id in (subject, event["actor_id"])
        or actor.user_id in managers_of(subject, people)
    )


async def lifecycle_view(
    actor: UserContext, people: People, events: Events, policies: Birthrights, resources: Resources
) -> Row:
    directory = _directory(await people.all())
    catalog = await _catalog(resources)
    return {
        "events": [event for event in await events.recent(RECENT) if _sees(actor, event, directory)],
        "policies": [
            {**asdict(policy), "resource": catalog[policy.resource_id].name if policy.resource_id in catalog else None}
            for policy in await policies.all()
        ],
        "departments": sorted({person.department for person in directory.values() if person.department}),
        "can_onboard": may_onboard(actor),
        "manageable": sorted(
            user_id for user_id in directory if directory[user_id].active and may_manage(actor, user_id, directory)
        ),
    }


async def timeline(actor: UserContext, user_id: str, people: People, events: Events) -> list[Row]:
    directory = _directory(await people.all())
    if user_id not in directory:
        raise LifecycleNotFoundError(f"No one called {user_id} is in the directory")
    if not _sees(actor, {"user_id": user_id, "actor_id": ""}, directory):
        raise LifecycleForbiddenError("You can see your own history and the history of the people you manage")
    return await events.of(user_id)


async def prepare(
    ask: LifecycleAsk,
    actor: UserContext,
    people: People,
    policies: Birthrights,
    resources: Resources,
    grants: Grants,
    approvals: Approvals,
    principal_template: str,
    overlap_seconds: int,
    today: date,
) -> tuple[DirectoryEntry | None, DirectoryEntry, LifecyclePlan]:
    if ask.kind == JOINER:
        entry = await new_person(
            actor,
            people,
            ask.user_id,
            ask.display_name,
            ask.title,
            ask.department,
            ask.manager_id or None,
            ask.group,
            principal_template,
        )
        starts, ends = joiner_dates(ask.group, ask.start_date, ask.end_date, today)
        planned = await plan_joiner(entry, policies, resources, grants)
        return None, entry, replace(planned, effective_at=starts, ends_at=ends)
    if ask.kind == MOVER:
        before, after = await moved_person(
            actor, people, ask.user_id, ask.department, ask.title, ask.manager_id or None
        )
        planned = await plan_mover(before, after, policies, resources, grants, approvals, overlap_seconds)
        return before, after, planned
    if ask.kind == LEAVER:
        person = await leaving_person(actor, people, ask.user_id)
        ends = effective_at(ask.effective_date, today, end_of_day=True)
        planned = await plan_leaver(person, people, grants, approvals, resources)
        return person, replace(person, active=False), replace(planned, effective_at=ends)
    raise LifecycleError("Choose onboard, move or offboard")


async def commit(
    ask: LifecycleAsk,
    actor: UserContext,
    before: DirectoryEntry | None,
    after: DirectoryEntry,
    store: PeopleStore,
    events: Events,
    audit: AuditLog,
    overlap_seconds: int,
    starts_at: str = "",
) -> LifecycleRequest:
    if before is None:
        return await onboard(after, actor, ask.reason, store, events, audit, starts_at)
    if ask.kind == MOVER:
        return await move(before, after, actor, ask.reason, store, events, audit, overlap_seconds)
    return await offboard(before, actor, ask.reason, store, events, audit, starts_at)
