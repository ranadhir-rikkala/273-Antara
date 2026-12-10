import csv
import io
import json
from collections.abc import Mapping, Sequence
from dataclasses import asdict
from datetime import datetime, timedelta
from typing import Any

from agent.summary import describe_duration
from api.access.services import managers_of
from common.models import DirectoryEntry, UserContext
from common.names import GOVERNANCE_AGENT, POLICY_APPROVER, event_name
from governance.ports import AuditLog, AuditTrail, Directory, Inbox, Row, Usage

ADMINS = frozenset({"security-leads"})
AUDITORS = frozenset({"auditors"})
MANAGERS = "managers"
USAGE_REPORTERS = frozenset({"security-leads", "operators"})
MIN_REASON = 5
LIMIT = 200
OPEN = ("OPEN",)
DECIDED = ("ACCEPTED", "DISMISSED", "AUTO_APPLIED", "RESOLVED", "FAILED")
STATUSES = {"open": OPEN, "decided": DECIDED}
CATEGORIES = ("access", "drift")
SEVERITIES = ("high", "medium", "low")
TRAIL_KINDS = {
    "governance": ("governance.",),
    "reviews": ("review.",),
    "access": ("access.",),
    "approvals": ("approval.",),
    "people": ("lifecycle.", "directory.", "scim."),
}
TRAIL_PREFIXES = tuple(prefix for prefixes in TRAIL_KINDS.values() for prefix in prefixes)
ACTOR_NAMES = {
    "system": "Antara",
    POLICY_APPROVER: "Policy",
    "agent": "Assistant",
    GOVERNANCE_AGENT: "Governance agent",
    "lifecycle": "Lifecycle automation",
    "scim": "SCIM sync",
}
FACT_LABELS = {
    "request_id": "Request",
    "approval_id": "Approval",
    "recommendation_id": "Recommendation",
    "review_id": "Access review",
    "item_id": "Review item",
    "grant_id": "Grant",
    "user_id": "Person",
    "change_id": "Role change",
    "event_id": "Lifecycle event",
    "step": "Approval step",
    "steps": "Approval steps",
    "approver": "Approver",
    "to": "Handed to",
    "on_behalf_of": "On behalf of",
    "requester_id": "Requested by",
    "request_kind": "Request type",
    "summary": "Request",
    "workflow_id": "Workflow",
    "principal": "Identity",
    "locator": "Where",
    "holder_id": "Holder",
    "reviewer_id": "Reviewer",
    "decided_by": "Decided by",
    "still_needed_by": "Still needed by",
    "resource_id": "Resource id",
    "run_id": "Conversation run",
}
PERSON_KEYS = frozenset(
    {"requester_id", "holder_id", "reviewer_id", "user_id", "approver", "to", "on_behalf_of", "decided_by", "user"}
)
MAX_TRAIL_DAYS = 365
ACTION_LABELS = {
    "revoke": "Revoke access",
    "downgrade": "Change to read",
    "remind": "Remind the holder",
    "acknowledge": "Acknowledge",
    "remove-binding": "Remove binding",
    "cleanup": "Removed expired access",
    "reapply": "Put approved access back",
    "close": "Closed the grant record",
}
HUMAN_ACTIONS = frozenset({"revoke", "downgrade", "remind", "acknowledge", "remove-binding"})
CSV_COLUMNS = ("time", "actor", "who", "event", "action", "about", "subject", "detail")
SUBJECT_KEYS = ("recommendation_id", "review_id", "item_id", "grant_id", "request_id", "approval_id", "user_id")


class GovernanceError(Exception):
    pass


class GovernanceForbiddenError(GovernanceError):
    pass


class GovernanceNotFoundError(GovernanceError):
    pass


class GovernanceConflictError(GovernanceError):
    pass


def can_view(user: UserContext) -> bool:
    return bool((ADMINS | AUDITORS).intersection(user.groups)) or MANAGERS in user.groups


def is_admin(user: UserContext) -> bool:
    return bool(ADMINS.intersection(user.groups))


def sees_all(user: UserContext) -> bool:
    return bool((ADMINS | AUDITORS).intersection(user.groups))


def can_export(user: UserContext) -> bool:
    return sees_all(user)


def manages(user: UserContext, person_id: str | None, people: Mapping[str, DirectoryEntry]) -> bool:
    return MANAGERS in user.groups and bool(person_id) and user.user_id in managers_of(str(person_id), people)


def visible(user: UserContext, row: Row, people: Mapping[str, DirectoryEntry]) -> bool:
    return sees_all(user) or (row["category"] == "access" and manages(user, row.get("holder_id"), people))


def blocker(user: UserContext, row: Row, people: Mapping[str, DirectoryEntry]) -> str | None:
    if row["status"] != "OPEN":
        return "This recommendation has already been decided"
    if row["action"] not in HUMAN_ACTIONS:
        return "The agent already handled this one"
    if row.get("holder_id") == user.user_id:
        return "Someone else must decide on your own access"
    if is_admin(user) or (row["category"] == "access" and manages(user, row.get("holder_id"), people)):
        return None
    return "Auditors can read recommendations but not act on them"


def _iso(value: Any) -> Any:
    return value.isoformat() if isinstance(value, datetime) else value


def _name(people: Mapping[str, DirectoryEntry], user_id: str | None) -> str | None:
    person = people.get(user_id or "")
    return person.display_name if person else user_id


def present(row: Row, user: UserContext, people: Mapping[str, DirectoryEntry]) -> Row:
    keys = (
        "recommendation_id",
        "kind",
        "category",
        "severity",
        "action",
        "status",
        "title",
        "summary",
        "explained_by",
        "evidence",
        "grant_id",
        "holder_id",
        "resource_id",
        "system",
        "role",
        "decided_by",
        "decision_note",
        "outcome",
    )
    return {
        **{key: row.get(key) for key in keys},
        "explanation": row.get("explanation") or row["summary"],
        "action_label": ACTION_LABELS.get(row["action"], row["action"]),
        "holder_name": _name(people, row.get("holder_id")),
        "decided_by_name": _name(people, row.get("decided_by")),
        "created_at": _iso(row.get("created_at")),
        "decided_at": _iso(row.get("decided_at")),
        "can_act": blocker(user, row, people) is None,
    }


async def _directory(people: Directory) -> dict[str, DirectoryEntry]:
    return {entry.user_id: entry for entry in await people.all()}


def _viewer(user: UserContext) -> None:
    if not can_view(user):
        raise GovernanceForbiddenError("Governance is for security leads, managers and auditors")


async def recommendations(
    user: UserContext, store: Inbox, people: Directory, status: str = "open", category: str | None = None
) -> list[Row]:
    _viewer(user)
    if status not in STATUSES or (category is not None and category not in CATEGORIES):
        raise GovernanceError("Choose open or decided, and access or drift")
    directory = await _directory(people)
    rows = await store.recommendations(STATUSES[status], category, LIMIT)
    return [present(row, user, directory) for row in rows if visible(user, row, directory)]


def _tally(user: UserContext, rows: list[Row], directory: Mapping[str, DirectoryEntry]) -> Row:
    return {
        "open": len(rows),
        "actionable": sum(blocker(user, row, directory) is None for row in rows),
        "by_severity": {level: sum(row["severity"] == level for row in rows) for level in SEVERITIES},
    }


async def overview(user: UserContext, store: Inbox, people: Directory) -> Row:
    _viewer(user)
    directory = await _directory(people)
    tabs = {}
    for name in CATEGORIES:
        rows = [row for row in await store.recommendations(OPEN, name, LIMIT) if visible(user, row, directory)]
        tabs[name] = _tally(user, rows, directory)
    scan = await store.last_scan()
    return {
        "open": sum(tab["open"] for tab in tabs.values()),
        **tabs,
        "last_scan": {key: _iso(value) for key, value in scan.items()} if scan else None,
        "permissions": {
            "act": is_admin(user) or MANAGERS in user.groups,
            "scan": is_admin(user),
            "start_review": is_admin(user),
            "export": can_export(user),
        },
    }


async def _decidable(user: UserContext, recommendation_id: str, store: Inbox, people: Directory) -> Row:
    _viewer(user)
    directory = await _directory(people)
    row = await store.find(recommendation_id)
    if row is None or not visible(user, row, directory):
        raise GovernanceNotFoundError("That recommendation does not exist")
    reason = blocker(user, row, directory)
    if reason and row["status"] != "OPEN":
        raise GovernanceConflictError(reason)
    if reason:
        raise GovernanceForbiddenError(reason)
    return row


async def accept(
    user: UserContext, recommendation_id: str, note: str, store: Inbox, people: Directory, audit: AuditLog
) -> Row:
    row = await _decidable(user, recommendation_id, store, people)
    if not await store.decide(recommendation_id, "ACCEPTED", user.user_id, note.strip(), None):
        raise GovernanceConflictError("Someone decided this recommendation a moment ago")
    detail = {"recommendation_id": recommendation_id, "kind": row["kind"], "action": row["action"]}
    await audit.record(user.user_id, "governance.accepted", {**detail, "grant_id": row.get("grant_id"), "note": note})
    return row


async def settle(
    actor_id: str, row: Row, applied: bool, outcome: dict[str, Any], store: Inbox, audit: AuditLog
) -> None:
    recommendation_id = row["recommendation_id"]
    await store.settle(recommendation_id, "ACCEPTED" if applied else "FAILED", outcome)
    action = "governance.applied" if applied else "governance.failed"
    await audit.record(actor_id, action, {"recommendation_id": recommendation_id, **outcome})


async def dismiss(
    user: UserContext, recommendation_id: str, reason: str, store: Inbox, people: Directory, audit: AuditLog
) -> None:
    if len(reason.strip()) < MIN_REASON:
        raise GovernanceError("Say why you are dismissing it; the reason is kept in the audit log")
    row = await _decidable(user, recommendation_id, store, people)
    if not await store.decide(recommendation_id, "DISMISSED", user.user_id, reason.strip(), None):
        raise GovernanceConflictError("Someone decided this recommendation a moment ago")
    detail = {"recommendation_id": recommendation_id, "kind": row["kind"], "grant_id": row.get("grant_id")}
    await audit.record(user.user_id, "governance.dismissed", {**detail, "reason": reason.strip()})


async def rules(user: UserContext, store: Inbox) -> list[Row]:
    _viewer(user)
    return [asdict(rule) for rule in await store.sod_rules()]


async def record_use(
    user: UserContext, grant_id: str, source: str, used_at: datetime | None, store: Usage, now: datetime
) -> None:
    if not USAGE_REPORTERS.intersection(user.groups):
        raise GovernanceForbiddenError("Only operators and security leads report access use")
    when = min(used_at or now, now)
    if not await store.record_use(grant_id, source.strip() or "manual", when):
        raise GovernanceNotFoundError("That grant is not live")


def trail_days(days: int) -> int:
    return max(1, min(days, MAX_TRAIL_DAYS))


def trail_kind(action: str) -> str:
    return next((kind for kind, prefixes in TRAIL_KINDS.items() if action.startswith(prefixes)), "")


async def trail(
    user: UserContext,
    store: AuditTrail,
    days: int,
    now: datetime,
    limit: int,
    actor: str | None = None,
    kind: str | None = None,
    people: Directory | None = None,
) -> list[Row]:
    if not can_export(user):
        raise GovernanceForbiddenError("The audit trail is for security leads and auditors")
    if kind and kind not in TRAIL_KINDS:
        raise GovernanceError(f"Choose a kind: {', '.join(TRAIL_KINDS)}")
    since = now - timedelta(days=trail_days(days))
    prefixes = TRAIL_KINDS[kind] if kind else TRAIL_PREFIXES
    rows = await store.trail(prefixes, since, limit, (actor or "").strip() or None)
    names = {entry.user_id: entry.display_name for entry in await people.all()} if people else {}
    return [_trail_row(row, names) for row in rows]


def _trail_row(row: Row, names: Mapping[str, str]) -> Row:
    detail = row.get("detail") or {}
    context = row.get("context") or {}
    rest = {key: value for key, value in row.items() if key != "context"}
    return {
        **rest,
        "created_at": _iso(row["created_at"]),
        "actor_name": actor_name(row["actor_id"], names),
        "event": event_name(row["action"]),
        "kind": trail_kind(row["action"]),
        "subject": subject(detail),
        "about": about(detail, context, names),
        "facts": facts(detail, context, names),
    }


def actor_name(actor_id: str, names: Mapping[str, str]) -> str:
    return ACTOR_NAMES.get(actor_id) or names.get(actor_id) or actor_id


def _person(value: Any, names: Mapping[str, str]) -> str:
    return names.get(str(value), str(value))


def _requester(detail: Mapping[str, Any], context: Mapping[str, Any]) -> str | None:
    return context.get("requester_id") or detail.get("requester_id")


def _what(detail: Mapping[str, Any], context: Mapping[str, Any]) -> str | None:
    if context.get("resource") and context.get("role"):
        return f"{context['role']} access to {context['resource']}"
    summary = str(detail.get("summary") or "").strip()
    return summary.removeprefix("for ") or None


def _shown(key: str, value: Any, names: Mapping[str, str]) -> str:
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, list):
        return ", ".join(_shown(key, item, names) for item in value)
    if isinstance(value, dict):
        return json.dumps(value, sort_keys=True)
    return _person(value, names) if key in PERSON_KEYS or key == "still_needed_by" else str(value)


def fact_label(key: str) -> str:
    words = key.replace("_", " ")
    return FACT_LABELS.get(key) or words[:1].upper() + words[1:]


def about(detail: Mapping[str, Any], context: Mapping[str, Any], names: Mapping[str, str]) -> str:
    requester = _requester(detail, context)
    seconds = context.get("seconds")
    parts = [
        _person(requester, names) if requester else None,
        _what(detail, context),
        describe_duration(int(seconds)) if seconds else None,
    ]
    if requester or parts[1]:
        return " · ".join(part for part in parts if part)
    key = next((key for key in SUBJECT_KEYS if detail.get(key)), None)
    if key is None:
        return ""
    return _person(detail[key], names) if key in PERSON_KEYS else f"{fact_label(key)} {detail[key]}"


def facts(detail: Mapping[str, Any], context: Mapping[str, Any], names: Mapping[str, str]) -> list[Row]:
    requester = _requester(detail, context)
    seconds = context.get("seconds")
    head = [
        ("Requested by", _person(requester, names) if requester else None),
        ("Resource", context.get("resource")),
        ("Role", context.get("role")),
        ("Duration", describe_duration(int(seconds)) if seconds else None),
    ]
    body = [
        (fact_label(key), _shown(key, value, names))
        for key, value in detail.items()
        if value not in (None, "") and key != "requester_id"
    ]
    return [{"label": label, "value": str(value)} for label, value in [*head, *body] if value]


def subject(detail: Mapping[str, Any]) -> str:
    return next((f"{key}={detail[key]}" for key in SUBJECT_KEYS if detail.get(key)), "")


def trail_csv(rows: Sequence[Row]) -> str:
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(CSV_COLUMNS)
    for row in rows:
        detail = row.get("detail") or {}
        writer.writerow(
            (
                row["created_at"],
                row["actor_id"],
                row.get("actor_name") or row["actor_id"],
                row.get("event") or event_name(row["action"]),
                row["action"],
                row.get("about", ""),
                subject(detail),
                json.dumps(detail, sort_keys=True),
            )
        )
    return out.getvalue()
