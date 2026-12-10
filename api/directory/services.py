from collections.abc import Collection
from dataclasses import asdict
from typing import Any

from agent import chain
from agent.approvals import reporting_line
from api.directory.ports import Directory, Notifier, RoleChains, RoleChanges
from common.models import ApprovalChain, ApprovalStep, DirectoryEntry, RoleChange, UserContext

KNOWN_GROUPS = (
    "employees",
    "contractors",
    "service-desk",
    "managers",
    "security-leads",
    "operators",
    "people-ops",
    "executives",
    "auditors",
)
IDENTITY_ADMINS = "security-leads"
SECURITY_LEAD_ONLY = frozenset({"security-leads", "executives", "auditors"})
MANAGERS = "managers"
MIN_REASON = 10
RECENT_CHANGES = 50
STEP_APPROVED = "STEP_APPROVED"
ROLE_NOTICE = "role"
PEOPLE_LINK = "#people"
ROLE_LABELS = {
    "employees": "Employee",
    "contractors": "Contractor",
    "service-desk": "Service desk",
    "managers": "Manager",
    "security-leads": "Security lead",
    "operators": "Operator",
    "people-ops": "People ops",
    "executives": "Executive",
    "auditors": "Auditor",
}


def _labels(groups: list[str]) -> str:
    return ", ".join(ROLE_LABELS.get(group, group) for group in groups)


def _asks_to(name: str, add: list[str], remove: list[str]) -> str:
    parts = [f"make {name} {_labels(add)}"] if add else []
    parts += [f"remove {_labels(remove)} from {name}"] if remove else []
    return " and ".join(parts)


def _summary(add: list[str], remove: list[str]) -> str:
    parts = [f"make {_labels(add)}"] if add else []
    parts += [f"remove {_labels(remove)}"] if remove else []
    return " and ".join(parts)


class AccountDisabledError(Exception):
    pass


class RoleChangeError(Exception):
    pass


class RoleChangeForbiddenError(RoleChangeError):
    pass


class RoleChangeNotFoundError(RoleChangeError):
    pass


def effective_user(claimed: UserContext, entry: DirectoryEntry | None) -> UserContext:
    if entry is None:
        return claimed
    if not entry.active:
        raise AccountDisabledError(f"{entry.user_id}'s account is disabled")
    return UserContext(entry.user_id, sorted(entry.groups))


def may_request(actor: UserContext, target: DirectoryEntry) -> bool:
    return IDENTITY_ADMINS in actor.groups or (MANAGERS in actor.groups and target.manager_id == actor.user_id)


def grantable_roles(actor: UserContext) -> list[str]:
    if IDENTITY_ADMINS in actor.groups:
        return list(KNOWN_GROUPS)
    return [role for role in KNOWN_GROUPS if role not in SECURITY_LEAD_ONLY]


def may_decide(actor: UserContext, change: RoleChange) -> bool:
    return IDENTITY_ADMINS in actor.groups and actor.user_id not in (change.requested_by, change.user_id)


def _check(target: DirectoryEntry, add: list[str], remove: list[str], reason: str) -> None:
    unknown = [group for group in add + remove if group not in KNOWN_GROUPS]
    if unknown:
        raise RoleChangeError(f"Unknown role: {', '.join(unknown)}")
    if not add and not remove:
        raise RoleChangeError("Choose a role to add or remove")
    if set(add) & set(remove):
        raise RoleChangeError("A role cannot be in both add and remove")
    held = [group for group in add if group in target.groups]
    if held:
        raise RoleChangeError(f"{target.display_name} already has {', '.join(held)}")
    absent = [group for group in remove if group not in target.groups]
    if absent:
        raise RoleChangeError(f"{target.display_name} does not have {', '.join(absent)}")
    if len(reason.strip()) < MIN_REASON:
        raise RoleChangeError("Give a reason of at least a few words; it goes in the audit log")


async def request_role_change(
    actor: UserContext,
    directory: Directory,
    changes: RoleChanges,
    notifier: Notifier,
    user_id: str,
    add: list[str],
    remove: list[str],
    reason: str,
    chains: RoleChains | None = None,
) -> str:
    target = await directory.get(user_id)
    if target is None:
        raise RoleChangeNotFoundError(f"No one called {user_id} is in the directory")
    if not may_request(actor, target):
        raise RoleChangeForbiddenError("Only a security lead, or the person's own manager, can ask for a role change")
    add, remove = sorted(set(add)), sorted(set(remove))
    _check(target, add, remove, reason)
    reserved = [group for group in add if group not in grantable_roles(actor)]
    if reserved:
        raise RoleChangeForbiddenError(f"Only a security lead can make someone {_labels(reserved)}")
    if await changes.pending_for(user_id):
        raise RoleChangeError(f"A role change for {target.display_name} is already waiting for a decision")
    change_id = await changes.create(user_id, add, remove, reason.strip(), actor.user_id)
    if chains is not None:
        line = await reporting_line(directory, target)
        plans = chain.plan_role_change(target, line, actor.user_id)
        summary = f"to {_asks_to(target.display_name, add, remove)}"
        await chains.create(ApprovalChain(change_id, "role", actor.user_id, user_id, summary), plans)
        return change_id
    await notifier.notify_group(
        IDENTITY_ADMINS,
        ROLE_NOTICE,
        f"{await _name(directory, actor.user_id)} asks to {_asks_to(target.display_name, add, remove)}",
        reason.strip(),
        PEOPLE_LINK,
    )
    return change_id


async def _name(directory: Directory, user_id: str) -> str:
    person = await directory.get(user_id)
    return person.display_name if person else user_id


async def _steps(chains: RoleChains | None, change_id: str) -> list[ApprovalStep]:
    if chains is None:
        return []
    return chain.steps_of((await chains.views([change_id])).get(change_id))


async def _decide_step(
    actor: UserContext,
    change: RoleChange,
    steps: list[ApprovalStep],
    chains: RoleChains,
    approve: bool,
    acting_for: Collection[str],
) -> bool:
    current = chain.current(steps)
    if current is None:
        raise RoleChangeError("The next step is still being routed. Try again in a moment.")
    problem = chain.refusal(
        actor.user_id, actor.groups, current, steps, change.requested_by, change.user_id, acting_for
    )
    if problem:
        raise RoleChangeForbiddenError(problem)
    on_behalf = current.approver_id if current.approver_id in acting_for else None
    if not await chains.decide(change.change_id, current.position, actor.user_id, approve, on_behalf):
        raise RoleChangeError("That step was already decided")
    return not approve or current.position == current.total


async def decide_role_change(
    actor: UserContext,
    directory: Directory,
    changes: RoleChanges,
    notifier: Notifier,
    change_id: str,
    approve: bool,
    chains: RoleChains | None = None,
    acting_for: Collection[str] = (),
) -> str:
    change = await changes.get(change_id)
    if change is None:
        raise RoleChangeNotFoundError("That role change does not exist")
    if change.status != "PENDING":
        raise RoleChangeError(f"That role change was already {change.status.lower()}")
    steps = await _steps(chains, change_id)
    if steps:
        if not await _decide_step(actor, change, steps, chains, approve, acting_for):
            return STEP_APPROVED
    elif not may_decide(actor, change):
        raise RoleChangeForbiddenError(
            "A security lead who neither asked for this change nor is its subject must decide it"
        )
    target = await directory.get(change.user_id)
    groups = sorted((set(target.groups) | set(change.add)) - set(change.remove)) if approve else None
    if not await changes.complete(change_id, actor.user_id, approve, groups):
        raise RoleChangeError("That role change was already decided")
    verdict = "approved" if approve else "rejected"
    await notifier.notify(
        tuple(dict.fromkeys((change.user_id, change.requested_by))),
        ROLE_NOTICE,
        f"{target.display_name}: {_summary(change.add, change.remove)} was {verdict}",
        f"{await _name(directory, actor.user_id)} {verdict} it.",
        PEOPLE_LINK,
    )
    return verdict.upper()


def _sees(actor: UserContext, change: RoleChange) -> bool:
    return IDENTITY_ADMINS in actor.groups or actor.user_id in (change.requested_by, change.user_id)


def _change_view(
    actor: UserContext, change: RoleChange, view: dict[str, Any] | None, acting_for: Collection[str]
) -> dict[str, Any]:
    steps = chain.steps_of(view)
    if not steps:
        decides = change.status == "PENDING" and may_decide(actor, change)
        return {**asdict(change), "can_decide": decides, "chain": None, "step": None, "total": None}
    current = chain.current(steps) if change.status == "PENDING" else None
    decides = current is not None and (
        chain.refusal(actor.user_id, actor.groups, current, steps, change.requested_by, change.user_id, acting_for)
        is None
    )
    return {
        **asdict(change),
        "can_decide": decides,
        "chain": view,
        "step": current.position if current else None,
        "total": steps[0].total,
    }


async def people_view(
    actor: UserContext,
    directory: Directory,
    changes: RoleChanges,
    chains: RoleChains | None = None,
    acting_for: Collection[str] = (),
) -> dict[str, Any]:
    people = await directory.all()
    recent = await changes.recent(RECENT_CHANGES)
    views = await chains.views([change.change_id for change in recent]) if chains is not None else {}
    shown = [_change_view(actor, change, views.get(change.change_id), acting_for) for change in recent]
    return {
        "people": [{**asdict(person), "can_change": may_request(actor, person)} for person in people],
        "changes": [
            view for change, view in zip(recent, shown, strict=True) if _sees(actor, change) or view["can_decide"]
        ],
        "roles": list(KNOWN_GROUPS),
        "grantable": grantable_roles(actor),
    }
