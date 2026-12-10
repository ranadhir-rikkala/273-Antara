import asyncio
import re
import string
import uuid
from collections.abc import Awaitable, Collection, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from textwrap import shorten
from typing import Any
from urllib.parse import urlsplit

from agent import chain
from agent.clarify import DURATION_CHOICES
from api.ports import (
    AccessHoldings,
    ApprovalInbox,
    BacklogReader,
    DocumentCatalog,
    IncidentFeed,
    LoadGauges,
    NotificationFeed,
    Notifier,
    ObjectStore,
    ProcessingDocuments,
    RequestLog,
    Roster,
    TicketDesk,
    TraceStore,
)
from common.models import (
    AgentRunState,
    ApprovalStep,
    Clarification,
    DirectoryEntry,
    IngestRequest,
    UserContext,
    VersionStatus,
)
from common.names import is_test_account, ticket_reference

APPROVER_GROUP = "managers"
CLOSING_WORDS = frozenset({"resolved", "fixed", "done", "closed", "solved", "complete", "completed", "sorted"})
ESCALATION_GROUP = "security-leads"
DEFAULT_TITLE = "document"
DEFAULT_CONTENT_TYPE = "application/octet-stream"
MAX_QUESTION_LENGTH = 2000
MY_INCIDENTS = 5
MY_REQUESTS = 20
DESK_GROUP = "service-desk"
CONTRACTOR_GROUP = "contractors"
DESK_QUEUE = 100
TICKET_MATCHES = 20
DESK_VIEWS = {"open": (True, False), "mine": (True, True), "all": (False, False)}
SLA = {"high": timedelta(hours=4), "medium": timedelta(hours=24), "low": timedelta(hours=72)}
HANDOFF_PRIORITY = "medium"
HANDOFF_TITLE_CHARS = 80
MAX_UPLOAD_BYTES = 5 * 1024 * 1024
PUBLISHER_GROUPS = frozenset({"security-leads", "operators"})
UPLOADER_GROUPS = PUBLISHER_GROUPS | {"service-desk", "managers", "people-ops", "loadtest"}
TRACE_ID = re.compile(r"[0-9a-f]{32}")
PRIVATE_PREFIXES = ("10.", "127.", "192.168.") + tuple(f"172.{n}." for n in range(16, 32))


class NotFoundError(Exception):
    pass


class ForbiddenError(Exception):
    pass


class ConflictError(Exception):
    pass


class InvalidQuestionError(Exception):
    pass


class TooLargeError(Exception):
    pass


@dataclass(frozen=True)
class DecisionOutcome:
    approval_id: str
    run_id: str
    approved: bool
    requester_id: str = ""
    target: str = ""
    role: str = ""
    final: bool = True
    step: int = 1
    total: int = 1
    requested_seconds: int | None = None


def parse_groups(raw: str) -> list[str]:
    return [group.strip() for group in raw.split(",") if group.strip()]


def clean_question(text: str) -> str:
    question = text.strip()
    if not question:
        raise InvalidQuestionError("Ask a question or describe what you need")
    if len(question) > MAX_QUESTION_LENGTH:
        raise InvalidQuestionError(f"Keep questions under {MAX_QUESTION_LENGTH} characters")
    return question


def can_view_architecture(user: UserContext) -> bool:
    return bool(user.groups) and CONTRACTOR_GROUP not in user.groups


def can_view_inbox(user: UserContext) -> bool:
    return APPROVER_GROUP in user.groups or ESCALATION_GROUP in user.groups


def can_decide(user: UserContext, approval: Mapping[str, Any]) -> bool:
    if ESCALATION_GROUP in user.groups and (
        approval.get("escalated") or approval.get("approver_group") == ESCALATION_GROUP
    ):
        return True
    group = approval.get("approver_group") or APPROVER_GROUP
    return group in user.groups and approval.get("approver_id") in (None, user.user_id)


def can_upload(user: UserContext) -> bool:
    return bool(UPLOADER_GROUPS.intersection(user.groups))


def check_sharing(user: UserContext, groups: list[str]) -> None:
    if not groups:
        raise ForbiddenError("Share the document with at least one group")
    if PUBLISHER_GROUPS.intersection(user.groups):
        return
    outside = [group for group in groups if group not in user.groups]
    if outside:
        raise ForbiddenError(
            f"You can only share with your own groups ({', '.join(user.groups)}), not {', '.join(outside)}"
        )


def check_upload_size(size: int) -> None:
    if size > MAX_UPLOAD_BYTES:
        raise TooLargeError(f"Documents must be {MAX_UPLOAD_BYTES // (1024 * 1024)} MB or smaller")


def may_read_document(user: UserContext, groups: list[str]) -> bool:
    return bool(set(user.groups).intersection(groups))


MAX_VERSION_NOTE = 500
BUSY_VERSION_STATES = frozenset({VersionStatus.UPLOADED, VersionStatus.PROCESSING})


async def readable_document(document_id: str, user: UserContext, catalog: DocumentCatalog) -> dict[str, object]:
    document = await catalog.get(document_id)
    if document is None or document["deleted"] or not may_read_document(user, document["groups"]):
        raise NotFoundError("Document not found")
    return document


PREVIEW_CHARS = 200_000


def _active_version(document: dict[str, Any]) -> dict[str, Any] | None:
    return next(
        (v for v in document.get("versions") or [] if v["version_id"] == document.get("active_version_id")), None
    )


def _pick_version(document: dict[str, Any], version_id: str | None) -> dict[str, Any] | None:
    if version_id is None:
        return _active_version(document)
    version = next((v for v in document.get("versions") or [] if v["version_id"] == version_id), None)
    if version is None:
        raise NotFoundError("No such version")
    return version


async def document_detail(document_id: str, user: UserContext, catalog: DocumentCatalog) -> dict[str, object]:
    """A document with its version history, minus where the files are stored."""
    document = await readable_document(document_id, user, catalog)
    hidden = {"object_key", "text_key"}
    versions = [{k: v for k, v in version.items() if k not in hidden} for version in document.get("versions") or []]
    return {**document, "versions": versions, "can_edit": may_delete(user, document)}


async def register_version(
    document_id: str,
    user: UserContext,
    filename: str | None,
    content_type: str | None,
    data: bytes,
    note: str,
    objects: ObjectStore,
    catalog: DocumentCatalog,
) -> IngestRequest:
    """A new version of an existing document. It replaces the current one in search once it is indexed."""
    document = await readable_document(document_id, user, catalog)
    if not may_delete(user, document):
        raise ForbiddenError("Only the owner, security leads and SREs can add a version")
    check_upload_size(len(data))
    note = note.strip()
    if len(note) > MAX_VERSION_NOTE:
        raise InvalidQuestionError(f"Keep the note under {MAX_VERSION_NOTE} characters")
    if any(v["status"] in BUSY_VERSION_STATES for v in document.get("versions") or []):
        raise ConflictError("The last version is still being indexed; try again when it is ready")
    version_id = str(uuid.uuid4())
    content_type = content_type or DEFAULT_CONTENT_TYPE
    object_key = f"originals/{document_id}/{version_id}/{filename or document['title']}"
    await objects.put(object_key, data, content_type)
    await catalog.add_version(document_id, version_id, user.user_id, object_key, content_type, note)
    return IngestRequest(
        document_id=document_id, version_id=version_id, object_key=object_key, content_type=content_type
    )


async def restore_version(document_id: str, version_id: str, user: UserContext, catalog: DocumentCatalog) -> bool:
    """Make an earlier version the one search uses. Answers cached from the other version stop being served."""
    document = await readable_document(document_id, user, catalog)
    if not may_delete(user, document):
        raise ForbiddenError("Only the owner, security leads and SREs can change the current version")
    version = _pick_version(document, version_id)
    if version["version_id"] == document.get("active_version_id"):
        return False
    if version["status"] != VersionStatus.READY:
        raise ConflictError(f"Version {version['version_number']} is {version['status']} and cannot be made current")
    await catalog.set_active(document_id, version_id)
    return True


async def document_preview(
    document_id: str,
    user: UserContext,
    catalog: DocumentCatalog,
    store: ObjectStore,
    version_id: str | None = None,
) -> dict[str, object]:
    """The text the assistant searches, or an older version's. None until extraction has finished."""
    document = await readable_document(document_id, user, catalog)
    version = _pick_version(document, version_id)
    if version is None or not version.get("text_key"):
        return {
            "title": document["title"],
            "status": version["status"] if version else "UPLOADED",
            "text": None,
            "truncated": False,
        }
    text = (await store.get(version["text_key"])).decode("utf-8", "replace")
    return {
        "title": document["title"],
        "status": version["status"],
        "text": text[:PREVIEW_CHARS],
        "truncated": len(text) > PREVIEW_CHARS,
    }


async def document_file(
    document_id: str,
    user: UserContext,
    catalog: DocumentCatalog,
    store: ObjectStore,
    version_id: str | None = None,
) -> tuple[bytes, str, str]:
    document = await readable_document(document_id, user, catalog)
    version = _pick_version(document, version_id)
    if version is None:
        raise NotFoundError("This document has no file yet")
    return await store.get(version["object_key"]), version["content_type"], document["title"]


def may_delete(user: UserContext, document: dict[str, Any]) -> bool:
    return bool(PUBLISHER_GROUPS.intersection(user.groups)) or document.get("owner_id") == user.user_id


def mark_deletable(user: UserContext, documents: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [{**document, "can_delete": may_delete(user, document)} for document in documents]


async def authorize_delete(document_id: str, user: UserContext, catalog: DocumentCatalog) -> None:
    document = await catalog.get(document_id)
    if document is None or document["deleted"]:
        raise NotFoundError("Document not found")
    if PUBLISHER_GROUPS.intersection(user.groups):
        return
    if not may_read_document(user, document["groups"]):
        raise NotFoundError("Document not found")
    if not may_delete(user, document):
        raise ForbiddenError("Only the owner, operators or security leads can delete this document")


def may_read_run(user: UserContext, state: AgentRunState) -> bool:
    return bool(state.requester_id) and state.requester_id == user.user_id


def pending_clarification(user: UserContext, state: AgentRunState | None) -> Clarification | None:
    return state.clarify if state is not None and may_read_run(user, state) else None


def inside_cluster(host: str) -> bool:
    return "." not in host or host.endswith((".svc", ".svc.cluster.local")) or host.startswith(PRIVATE_PREFIXES)


def summarize_trace(spans: list[dict[str, Any]]) -> dict[str, object]:
    services: list[str] = []
    hosts: list[str] = []
    for span in sorted(spans, key=lambda item: item["start"]):
        if span["service"] not in services:
            services.append(span["service"])
        host = urlsplit(span["url"]).hostname
        if span["kind"] == "client" and host and host not in hosts:
            hosts.append(host)
    return {
        "services": services,
        "hosts": hosts,
        "outside": [host for host in hosts if not inside_cluster(host)],
        "spans": len(spans),
    }


async def trace_summary(trace_id: str, traces: TraceStore) -> dict[str, object]:
    if not TRACE_ID.fullmatch(trace_id):
        raise NotFoundError("Trace not found")
    spans = await traces.get(trace_id)
    if spans is None:
        raise NotFoundError("Trace not found")
    return summarize_trace(spans)


async def register_upload(
    user: UserContext,
    filename: str | None,
    content_type: str | None,
    data: bytes,
    groups: list[str],
    objects: ObjectStore,
    catalog: DocumentCatalog,
) -> IngestRequest:
    if not can_upload(user):
        raise ForbiddenError("Only the service desk, managers, SREs and security leads add documents")
    check_upload_size(len(data))
    check_sharing(user, groups)
    document_id = str(uuid.uuid4())
    version_id = str(uuid.uuid4())
    title = filename or DEFAULT_TITLE
    content_type = content_type or DEFAULT_CONTENT_TYPE
    object_key = f"originals/{document_id}/{version_id}/{title}"
    await objects.put(object_key, data, content_type)
    await catalog.create_upload(document_id, version_id, user.user_id, title, object_key, content_type, groups)
    return IngestRequest(
        document_id=document_id, version_id=version_id, object_key=object_key, content_type=content_type
    )


BETWEEN_STEPS = "The next step is still being routed. Try again in a moment."


def chain_steps(item: Mapping[str, Any]) -> list[ApprovalStep]:
    return chain.steps_of(item.get("chain"))


def may_decide(user: UserContext, item: Mapping[str, Any], acting_for: Collection[str] = ()) -> bool:
    steps = chain_steps(item)
    if not steps:
        return item.get("requester_id") != user.user_id and can_decide(user, item)
    current = chain.current(steps)
    requester = str(item["requester_id"])
    return (
        current is not None
        and chain.refusal(user.user_id, user.groups, current, steps, requester, requester, acting_for) is None
    )


def _with_step(item: dict[str, Any]) -> dict[str, Any]:
    current = chain.current(chain_steps(item))
    if current is None:
        return item
    return {**item, "step": current.position, "total": current.total, "escalated": current.escalation_level > 0}


async def approvals_for(
    user: UserContext,
    inbox: ApprovalInbox,
    lease_seconds: Mapping[str, int] | None = None,
    acting_for: Collection[str] = (),
    people: Roster | None = None,
    holdings: AccessHoldings | None = None,
) -> list[dict[str, object]]:
    if not can_view_inbox(user):
        raise ForbiddenError("Only approvers can see the approvals inbox")
    testing = is_test_account(user.user_id)
    items = [
        _with_step(item)
        for item in await inbox.pending()
        if is_test_account(item.get("requester_id")) == testing and may_decide(user, item, acting_for)
    ]
    if people is not None and holdings is not None:
        items = await _with_context(items, people, holdings)
    if not lease_seconds:
        return items
    shortest = min(lease_seconds.values())
    return [_with_lease(item, lease_seconds.get(str(item["role"]), shortest)) for item in items]


def _systems(item: Mapping[str, Any]) -> set[str]:
    return {str(item.get(key) or "").lower() for key in ("system", "target")} - {""}


async def _with_context(items: list[dict[str, Any]], people: Roster, holdings: AccessHoldings) -> list[dict[str, Any]]:
    if not items:
        return items
    everyone = {person.user_id: person for person in await people.all()}
    systems = list(dict.fromkeys(system for item in items for system in sorted(_systems(item))))
    grants = await holdings.live_on(systems)
    return [{**item, **_context(item, everyone, grants)} for item in items]


def _context(
    item: Mapping[str, Any], everyone: Mapping[str, DirectoryEntry], grants: Sequence[Mapping[str, Any]]
) -> dict[str, Any]:
    on = [grant for grant in grants if str(grant["system"]).lower() in _systems(item)]
    requester_id = str(item.get("requester_id") or "")
    person = everyone.get(requester_id)
    holds = [
        {"role": grant["role"], "expires_at": grant["expires_at"]} for grant in on if grant["user_id"] == requester_id
    ]
    if person is None:
        return {"requester": None, "holds": holds, "peers": None}
    peers = {
        entry.user_id
        for entry in everyone.values()
        if entry.active and entry.department == person.department and entry.user_id != requester_id
    }
    held = {role: {grant["user_id"] for grant in on if grant["role"] == role} & peers for role in ("read", "write")}
    return {
        "requester": {"name": person.display_name, "title": person.title, "department": person.department},
        "holds": holds,
        "peers": {"department": person.department, "size": len(peers), **{k: len(v) for k, v in held.items()}},
    }


def lease_choices(lasts: int) -> list[int]:
    return sorted({*(seconds for seconds in DURATION_CHOICES if seconds < lasts), lasts})


def _with_lease(item: dict[str, Any], cap: int) -> dict[str, Any]:
    requested = item.get("requested_seconds")
    lasts = min(requested, cap) if requested else cap
    return {**item, "lasts_seconds": lasts, "cap_seconds": cap, "lease_choices": lease_choices(lasts)}


def approved_lease(outcome: DecisionOutcome, chosen: int | None) -> int | None:
    if not outcome.approved or not chosen:
        return None
    return min(chosen, outcome.requested_seconds) if outcome.requested_seconds else chosen


def _on_behalf(user: UserContext, step: ApprovalStep, acting_for: Collection[str]) -> str | None:
    if step.approver_id and step.approver_id != user.user_id and step.approver_id in acting_for:
        return step.approver_id
    return None


async def decide(
    approval_id: str,
    user: UserContext,
    approved: bool,
    inbox: ApprovalInbox,
    note: str = "",
    acting_for: Collection[str] = (),
) -> DecisionOutcome:
    async with inbox.begin() as workspace:
        row = await workspace.lock(approval_id)
        if row is None:
            raise NotFoundError("Approval not found")
        if row["status"] != "PENDING":
            raise ConflictError(f"Approval is already {row['status']}")
        if row["requester_id"] == user.user_id:
            raise ForbiddenError("You cannot approve your own request")
        steps = await workspace.steps(approval_id)
        current = chain.current(steps)
        if steps and current is None:
            raise ConflictError(BETWEEN_STEPS)
        if current is None:
            if not can_decide(user, row):
                raise ForbiddenError("This approval was routed to someone else")
            await workspace.record(approval_id, user.user_id, approved, note.strip())
            final, position, total = True, 1, 1
        else:
            requester = row["requester_id"]
            problem = chain.refusal(user.user_id, user.groups, current, steps, requester, requester, acting_for)
            if problem:
                raise ForbiddenError(problem)
            final, position, total = not approved or current.position == current.total, current.position, current.total
            on_behalf = _on_behalf(user, current, acting_for)
            await workspace.record_step(approval_id, position, user.user_id, approved, note.strip(), final, on_behalf)
    return DecisionOutcome(
        approval_id,
        row["run_id"],
        approved,
        row["requester_id"],
        str(row["target"] or ""),
        str(row["role"] or ""),
        final,
        position,
        total,
        row.get("requested_seconds"),
    )


OUTCOMES = {
    "APPROVED": "approved",
    "GRANTED": "approved",
    "DENIED": "denied",
    "REJECTED": "denied",
    "EXPIRED": "expired",
    "CANCELLED": "withdrawn",
}
NOTICE_EXTRAS = ("subject_status", "escalation_level", "escalated_to", "decided_by")
ALL_LEADS = "the security leads"


def _with_outcome(item: Mapping[str, Any]) -> dict[str, Any]:
    rest = {key: value for key, value in item.items() if key not in NOTICE_EXTRAS}
    outcome = OUTCOMES.get(str(item.get("subject_status") or ""))
    level = int(item.get("escalation_level") or 0)
    if outcome:
        detail = item.get("decided_by") if outcome in ("approved", "denied") else None
        return {**rest, "outcome": outcome, "outcome_detail": detail}
    if level:
        return {**rest, "outcome": "escalated", "outcome_detail": item.get("escalated_to") if level == 1 else ALL_LEADS}
    return {**rest, "outcome": None, "outcome_detail": None}


async def notifications_for(user: UserContext, feed: NotificationFeed) -> dict[str, Any]:
    items = [_with_outcome(item) for item in await feed.recent(user.user_id)]
    return {"items": items, "unread": sum(1 for item in items if not item["read"] and not item["outcome"])}


async def mark_notifications_read(user: UserContext, feed: NotificationFeed, ids: Sequence[int] | None) -> int:
    return await feed.mark_read(user.user_id, ids)


async def announce_decision(
    outcome: DecisionOutcome, user: UserContext, note: str, notifier: Notifier, people: Roster
) -> None:
    if not outcome.final:
        return
    verdict = "approved" if outcome.approved else "denied"
    reason = note.strip()
    name = next((entry.display_name for entry in await people.all() if entry.user_id == user.user_id), user.user_id)
    await notifier.notify(
        (outcome.requester_id,),
        "approval",
        f"Your {outcome.role} access to {outcome.target} was {verdict}",
        f"{name} {verdict} it: {reason}" if reason else f"{name} {verdict} it.",
        "#requests",
    )


async def incidents_for(user: UserContext, feed: IncidentFeed) -> list[dict[str, Any]]:
    return await feed.reported_by(user.user_id, MY_INCIDENTS)


def _step_names(steps: Sequence[Mapping[str, Any]]) -> dict[str, str]:
    names: dict[str, str] = {}
    for step in steps:
        for key in ("approver", "escalated_to", "decided_by", "delegated_from"):
            person = step.get(f"{key}_id" if key == "approver" else key)
            if person:
                names[person] = step.get(f"{key}_name") or person
    return names


def _chain_status(row: dict[str, Any]) -> str | None:
    views = (row.get("chain") or {}).get("steps") or []
    steps = chain_steps(row)
    if not steps:
        return None
    names = _step_names(views)
    if row["status"] == "PENDING":
        current = chain.current(steps)
        if current is None:
            return "Moving to the next approver"
        holder = chain.holder(current, names)
        if current.total > 1:
            return f"Step {current.position} of {current.total}: waiting on {holder}"
        return f"Waiting on {holder}"
    if row["status"] == "APPROVED":
        approvers = [names.get(step.decided_by, step.decided_by) for step in steps if step.decided_by]
        return "Approved by " + " and ".join(approvers)
    return None


def _access_status(row: dict[str, Any], now: datetime) -> tuple[str, bool]:
    status = row["status"]
    by = _step_names((row.get("chain") or {}).get("steps") or []).get(row.get("decided_by"), row.get("decided_by"))
    chained = _chain_status(row)
    if chained:
        return chained, True
    if status == "PENDING":
        return ("Waiting on a security lead" if row["escalated"] else "Waiting on a manager"), True
    if status == "APPROVED":
        return f"Approved by {by}", True
    if status == "DENIED":
        return f"Denied by {by}", False
    if status == "EXPIRED":
        return "Expired: nobody decided in time", False
    if row.get("revoked_at") and (not row.get("expires_at") or row["revoked_at"] < row["expires_at"]):
        return "Revoked", False
    if row.get("expires_at") and row["expires_at"] <= now:
        return "Ended", False
    return "Active", True


def access_item(row: dict[str, Any], now: datetime) -> dict[str, Any]:
    status, still_open = _access_status(row, now)
    expires = row.get("expires_at")
    current = chain.current(chain_steps(row)) if row["status"] == "PENDING" else None
    views = (row.get("chain") or {}).get("steps") or []
    return {
        "kind": "access",
        "id": row["approval_id"],
        "title": f"{row['role'].capitalize()} access to {row['system']}",
        "system": row["system"],
        "role": row["role"],
        "resource_id": row.get("resource_id"),
        "pending": row["status"] == "PENDING",
        "status": status,
        "open": still_open,
        "detail": row.get("reason") or None,
        "note": row.get("decision_note") or None,
        "updated_at": (row.get("decided_at") or row["created_at"]).isoformat(),
        "expires_at": expires.isoformat() if expires and status == "Active" else None,
        "chain": row.get("chain"),
        "due_at": views[current.position - 1].get("due_at") if current else None,
        "requested_seconds": row.get("requested_seconds"),
    }


def _ticket_status(row: dict[str, Any]) -> str:
    if row["status"] == "OPEN":
        return "Waiting on the service desk"
    if row["status"] == "IN_PROGRESS":
        return f"With {row.get('assignee_name') or row['assignee_id']}"
    return row["status"].capitalize()


def _ticket_item(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "kind": "ticket",
        "id": ticket_reference(row["ticket_id"]),
        "ticket_id": row["ticket_id"],
        "title": row["title"],
        "status": _ticket_status(row),
        "open": row["status"] not in {"RESOLVED", "CLOSED"},
        "detail": row.get("latest_reply"),
        "detail_by": row.get("latest_reply_by"),
        "updated_at": row["updated_at"].isoformat(),
        "expires_at": None,
    }


def _incident_item(row: dict[str, Any]) -> dict[str, Any]:
    latest = row.get("latest") or {}
    return {
        "kind": "incident",
        "id": row["incident_id"],
        "title": row["title"],
        "status": row["status"].capitalize(),
        "open": row["status"] == "OPEN",
        "detail": latest.get("text"),
        "updated_at": latest.get("at") or row.get("reported_at"),
        "expires_at": None,
    }


async def requests_for(user: UserContext, log: RequestLog, feed: IncidentFeed, now: datetime) -> list[dict[str, Any]]:
    tickets = await log.tickets_of(user.user_id, MY_REQUESTS)
    access = await log.access_of(user.user_id, MY_REQUESTS)
    incidents = await feed.reported_by(user.user_id, MY_REQUESTS)
    items = (
        [_ticket_item(row) for row in tickets]
        + [access_item(row, now) for row in access]
        + [_incident_item(row) for row in incidents]
    )
    items.sort(key=lambda item: item["updated_at"] or "", reverse=True)
    items.sort(key=lambda item: not item["open"])
    return items


def _require_desk(user: UserContext) -> None:
    if DESK_GROUP not in user.groups:
        raise ForbiddenError("Only the service desk can work tickets")


def _desk_item(row: dict[str, Any], now: datetime) -> dict[str, Any]:
    due = row["created_at"] + SLA.get(str(row["priority"]), SLA[HANDOFF_PRIORITY])
    return {
        **{key: value for key, value in row.items() if key not in {"created_at", "updated_at", "comments"}},
        "reference": ticket_reference(row["ticket_id"]),
        "created_at": row["created_at"].isoformat(),
        "updated_at": row["updated_at"].isoformat(),
        "due_at": due.isoformat(),
        "overdue": row["status"] != "RESOLVED" and due < now,
    }


async def desk_queue(user: UserContext, desk: TicketDesk, show: str, now: datetime) -> list[dict[str, Any]]:
    _require_desk(user)
    if show not in DESK_VIEWS:
        raise InvalidQuestionError(f"Show one of {', '.join(DESK_VIEWS)}")
    open_only, mine = DESK_VIEWS[show]
    rows = await desk.tickets(open_only, user.user_id if mine else None, DESK_QUEUE)
    return [_desk_item(row, now) for row in rows]


async def _open_ticket(desk: TicketDesk, ticket_id: str) -> dict[str, Any]:
    ticket = await desk.ticket(ticket_id)
    if ticket is None:
        raise NotFoundError("Ticket not found")
    return ticket


async def desk_ticket(user: UserContext, desk: TicketDesk, ticket_id: str, now: datetime) -> dict[str, Any]:
    _require_desk(user)
    ticket = await _open_ticket(desk, ticket_id)
    comments = [{**comment, "created_at": comment["created_at"].isoformat()} for comment in ticket["comments"]]
    return {**_desk_item(ticket, now), "comments": comments}


async def tickets_matching(user: UserContext, desk: TicketDesk, key: str) -> list[str]:
    requester = None if DESK_GROUP in user.groups else user.user_id
    return await desk.matching(key.strip().lower(), requester, TICKET_MATCHES)


async def _requesters_ticket(user: UserContext, desk: TicketDesk, ticket_id: str) -> dict[str, Any]:
    ticket = await desk.ticket(ticket_id)
    if ticket is None or (ticket["requester_id"] != user.user_id and DESK_GROUP not in user.groups):
        raise NotFoundError("Ticket not found")
    return ticket


async def my_ticket(user: UserContext, desk: TicketDesk, ticket_id: str, now: datetime) -> dict[str, Any]:
    """A ticket as the person who raised it sees it: the description and every reply."""
    ticket = await _requesters_ticket(user, desk, ticket_id)
    comments = [
        {**comment, "created_at": comment["created_at"].isoformat()} for comment in ticket.get("comments") or []
    ]
    return {**_desk_item(ticket, now), "comments": comments}


async def reply_as_requester(user: UserContext, desk: TicketDesk, ticket_id: str, text: str) -> None:
    reply = clean_question(text)
    if (await _requesters_ticket(user, desk, ticket_id))["status"] == "RESOLVED":
        raise ConflictError("This ticket is resolved; ask the assistant to open a new request")
    await desk.comment(ticket_id, user.user_id, reply, None)


def desk_agents(
    user: UserContext, configured: Sequence[str], login_users: Mapping[str, Mapping[str, Any]]
) -> list[str]:
    """Who a ticket can be assigned to: the configured agents, desk accounts that sign in, and the caller."""
    _require_desk(user)
    signed_in = [name for name, account in login_users.items() if DESK_GROUP in (account.get("groups") or [])]
    return sorted({*configured, *signed_in, user.user_id})


async def assign_ticket(
    user: UserContext, desk: TicketDesk, ticket_id: str, assignee_id: str | None = "", agents: Sequence[str] = ()
) -> None:
    """Give a ticket to someone on the desk. Empty means the caller takes it; None puts it back in the queue."""
    _require_desk(user)
    if (await _open_ticket(desk, ticket_id))["status"] == "RESOLVED":
        raise ConflictError("This ticket is already resolved")
    if assignee_id == "":
        assignee_id = user.user_id
    elif assignee_id is not None and assignee_id not in agents:
        raise InvalidQuestionError(f"{assignee_id} is not on the service desk")
    await desk.assign(ticket_id, assignee_id)


def _only_says_closed(reply: str) -> bool:
    return reply.strip(string.punctuation + string.whitespace).lower() in CLOSING_WORDS


async def reply_to_ticket(user: UserContext, desk: TicketDesk, ticket_id: str, text: str, resolve: bool) -> None:
    _require_desk(user)
    reply = clean_question(text)
    ticket = await _open_ticket(desk, ticket_id)
    if ticket["status"] == "RESOLVED":
        raise ConflictError("This ticket is already resolved")
    if not resolve and _only_says_closed(reply):
        raise InvalidQuestionError("A reply keeps the ticket open. Use Reply and resolve to close it")
    if ticket.get("assignee_id") is None:
        await desk.assign(ticket_id, user.user_id)
    await desk.comment(ticket_id, user.user_id, reply, "RESOLVED" if resolve else None)


async def hand_off(
    user: UserContext, run_id: str, state: AgentRunState, question: str, desk: TicketDesk
) -> dict[str, str]:
    if not may_read_run(user, state):
        raise NotFoundError("Run not found")
    asked = clean_question(question)
    title = f"Help with: {shorten(asked, HANDOFF_TITLE_CHARS, placeholder='…')}"
    description = f"{user.user_id} asked: {asked}\n\nThe assistant answered: {state.answer or '(no answer)'}"
    ticket_id = await desk.handoff(run_id, user.user_id, title, description, HANDOFF_PRIORITY)
    return {"ticket_id": ticket_id, "reference": ticket_reference(ticket_id)}


async def _read_or_none[T](call: Awaitable[T]) -> T | None:
    try:
        return await call
    except Exception:
        return None


async def sample_load(
    queues: Sequence[str], reader: BacklogReader, documents: ProcessingDocuments, gauges: LoadGauges
) -> None:
    backlogs = await asyncio.gather(*(_read_or_none(reader.backlog(queue)) for queue in queues))
    for queue, backlog in zip(queues, backlogs, strict=True):
        if backlog is not None:
            gauges.backlog(queue, backlog)
    processing = await _read_or_none(documents.documents_processing())
    if processing is not None:
        gauges.documents_processing(processing)
