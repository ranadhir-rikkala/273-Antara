import re
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from textwrap import shorten
from typing import Any
from urllib.parse import urlsplit

from api.ports import (
    ApprovalInbox,
    DocumentCatalog,
    IncidentFeed,
    ObjectStore,
    RequestLog,
    TicketDesk,
    TraceStore,
)
from common.models import AgentRunState, IngestRequest, UserContext

APPROVER_GROUP = "managers"
ESCALATION_GROUP = "security-leads"
DEFAULT_TITLE = "document"
DEFAULT_CONTENT_TYPE = "application/octet-stream"
MAX_QUESTION_LENGTH = 2000
MY_INCIDENTS = 5
MY_REQUESTS = 20
DESK_GROUP = "service-desk"
DESK_QUEUE = 100
DESK_VIEWS = {"open": (True, False), "mine": (True, True), "all": (False, False)}
SLA = {"high": timedelta(hours=4), "medium": timedelta(hours=24), "low": timedelta(hours=72)}
HANDOFF_PRIORITY = "medium"
HANDOFF_TITLE_CHARS = 80
MAX_UPLOAD_BYTES = 5 * 1024 * 1024
PUBLISHER_GROUPS = frozenset({"security-leads", "operators"})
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


def parse_groups(raw: str) -> list[str]:
    return [group.strip() for group in raw.split(",") if group.strip()]


def clean_question(text: str) -> str:
    question = text.strip()
    if not question:
        raise InvalidQuestionError("Ask a question or describe what you need")
    if len(question) > MAX_QUESTION_LENGTH:
        raise InvalidQuestionError(f"Keep questions under {MAX_QUESTION_LENGTH} characters")
    return question


def can_view_inbox(user: UserContext) -> bool:
    return APPROVER_GROUP in user.groups or ESCALATION_GROUP in user.groups


def sees_only_escalated(user: UserContext) -> bool:
    return APPROVER_GROUP not in user.groups


def can_decide(user: UserContext, escalated: bool) -> bool:
    return APPROVER_GROUP in user.groups or (escalated and ESCALATION_GROUP in user.groups)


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


async def readable_document(document_id: str, user: UserContext, catalog: DocumentCatalog) -> dict[str, object]:
    document = await catalog.get(document_id)
    if document is None or document["deleted"] or not may_read_document(user, document["groups"]):
        raise NotFoundError("Document not found")
    return document


def may_delete(user: UserContext, document: dict[str, Any]) -> bool:
    return bool(PUBLISHER_GROUPS.intersection(user.groups)) or document.get("owner_id") == user.user_id


def mark_deletable(user: UserContext, documents: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [{**document, "can_delete": may_delete(user, document)} for document in documents]


async def register_version(
    user: UserContext,
    document_id: str,
    filename: str | None,
    content_type: str | None,
    data: bytes,
    objects: ObjectStore,
    catalog: DocumentCatalog,
) -> IngestRequest:
    await authorize_delete(document_id, user, catalog)
    check_upload_size(len(data))
    version_id = str(uuid.uuid4())
    content_type = content_type or DEFAULT_CONTENT_TYPE
    object_key = f"originals/{document_id}/{version_id}/{filename or DEFAULT_TITLE}"
    await objects.put(object_key, data, content_type)
    await catalog.add_version(document_id, version_id, object_key, content_type)
    return IngestRequest(
        document_id=document_id, version_id=version_id, object_key=object_key, content_type=content_type
    )


async def change_audience(user: UserContext, document_id: str, groups: list[str], catalog: DocumentCatalog) -> None:
    await authorize_delete(document_id, user, catalog)
    check_sharing(user, groups)
    await catalog.set_groups(document_id, groups)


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


async def approvals_for(
    user: UserContext, inbox: ApprovalInbox, lease_seconds: Mapping[str, int] | None = None
) -> list[dict[str, object]]:
    if not can_view_inbox(user):
        raise ForbiddenError("Only approvers can see the approvals inbox")
    items = await inbox.pending(sees_only_escalated(user))
    if not lease_seconds:
        return items
    shortest = min(lease_seconds.values())
    return [{**item, "lasts_seconds": lease_seconds.get(str(item["role"]), shortest)} for item in items]


async def decide(
    approval_id: str, user: UserContext, approved: bool, inbox: ApprovalInbox, note: str = ""
) -> DecisionOutcome:
    async with inbox.begin() as workspace:
        row = await workspace.lock(approval_id)
        if row is None:
            raise NotFoundError("Approval not found")
        run_id, status, escalated, requester_id = row
        if status != "PENDING":
            raise ConflictError(f"Approval is already {status}")
        if requester_id == user.user_id:
            raise ForbiddenError("You cannot approve your own request")
        if not can_decide(user, escalated):
            raise ForbiddenError("You cannot decide this approval")
        await workspace.record(approval_id, user.user_id, approved, note.strip())
    return DecisionOutcome(approval_id=approval_id, run_id=run_id, approved=approved)


async def incidents_for(user: UserContext, feed: IncidentFeed) -> list[dict[str, Any]]:
    return await feed.reported_by(user.user_id, MY_INCIDENTS)


def _access_status(row: dict[str, Any], now: datetime) -> tuple[str, bool]:
    status, by = row["status"], row.get("decided_by")
    if status == "PENDING":
        return ("Waiting on a security lead" if row["escalated"] else "Waiting on a manager"), True
    if status == "APPROVED":
        return f"Approved by {by}", True
    if status == "DENIED":
        return f"Denied by {by}", False
    if status == "EXPIRED":
        return "Expired: nobody decided in time", False
    if row.get("revoked_at"):
        return "Revoked", False
    if row.get("expires_at") and row["expires_at"] <= now:
        return "Ended", False
    return "Active", True


def _access_item(row: dict[str, Any], now: datetime) -> dict[str, Any]:
    status, still_open = _access_status(row, now)
    expires = row.get("expires_at")
    return {
        "kind": "access",
        "id": row["approval_id"],
        "title": f"{row['role'].capitalize()} access to {row['system']}",
        "status": status,
        "open": still_open,
        "detail": row.get("reason") or None,
        "note": row.get("decision_note") or None,
        "updated_at": (row.get("decided_at") or row["created_at"]).isoformat(),
        "expires_at": expires.isoformat() if expires and status == "Active" else None,
    }


def _ticket_status(row: dict[str, Any]) -> str:
    if row["status"] == "OPEN":
        return "Waiting on the service desk"
    if row["status"] == "IN_PROGRESS":
        return f"With {row['assignee_id']}"
    return row["status"].capitalize()


def _ticket_item(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "kind": "ticket",
        "id": f"TKT-{row['ticket_id'][:8]}",
        "ticket_id": row["ticket_id"],
        "title": row["title"],
        "status": _ticket_status(row),
        "open": row["status"] not in {"RESOLVED", "CLOSED"},
        "detail": row.get("latest_reply"),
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
        + [_access_item(row, now) for row in access]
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
        "reference": f"TKT-{str(row['ticket_id'])[:8]}",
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


async def assign_ticket(user: UserContext, desk: TicketDesk, ticket_id: str) -> None:
    _require_desk(user)
    if (await _open_ticket(desk, ticket_id))["status"] == "RESOLVED":
        raise ConflictError("This ticket is already resolved")
    await desk.assign(ticket_id, user.user_id)


async def reply_to_ticket(user: UserContext, desk: TicketDesk, ticket_id: str, text: str, resolve: bool) -> None:
    _require_desk(user)
    reply = clean_question(text)
    if (await _open_ticket(desk, ticket_id))["status"] == "RESOLVED":
        raise ConflictError("This ticket is already resolved")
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
    return {"ticket_id": ticket_id, "reference": f"TKT-{ticket_id[:8]}"}


TICKET_TITLE_CHARS = 120


def _priority(priority: str) -> str:
    if priority not in SLA:
        raise InvalidQuestionError(f"Priority must be one of {', '.join(SLA)}")
    return priority


async def open_ticket(
    user: UserContext, desk: TicketDesk, title: str, description: str, priority: str
) -> dict[str, str]:
    heading = clean_question(title)
    if len(heading) > TICKET_TITLE_CHARS:
        raise InvalidQuestionError(f"Keep the title under {TICKET_TITLE_CHARS} characters")
    ticket_id = await desk.open(user.user_id, heading, clean_question(description), _priority(priority))
    return {"ticket_id": ticket_id, "reference": f"TKT-{ticket_id[:8]}"}


async def _own_ticket(user: UserContext, desk: TicketDesk, ticket_id: str) -> dict[str, Any]:
    ticket = await desk.ticket(ticket_id)
    if ticket is None or ticket["requester_id"] != user.user_id:
        raise NotFoundError("Ticket not found")
    return ticket


def _reopened(ticket: dict[str, Any]) -> str:
    return "IN_PROGRESS" if ticket["assignee_id"] else "OPEN"


async def my_ticket(user: UserContext, desk: TicketDesk, ticket_id: str, now: datetime) -> dict[str, Any]:
    ticket = await _own_ticket(user, desk, ticket_id)
    comments = [{**comment, "created_at": comment["created_at"].isoformat()} for comment in ticket["comments"]]
    return {**_desk_item(ticket, now), "comments": comments}


async def requester_reply(user: UserContext, desk: TicketDesk, ticket_id: str, text: str) -> None:
    ticket = await _own_ticket(user, desk, ticket_id)
    reply = clean_question(text)
    status = _reopened(ticket) if ticket["status"] == "RESOLVED" else None
    await desk.comment(ticket_id, user.user_id, reply, status)


async def change_ticket(
    user: UserContext, desk: TicketDesk, ticket_id: str, priority: str | None, reopen: bool
) -> None:
    _require_desk(user)
    ticket = await _open_ticket(desk, ticket_id)
    if reopen and ticket["status"] != "RESOLVED":
        raise ConflictError("Only a resolved ticket can be reopened")
    status = _reopened(ticket) if reopen else None
    await desk.set_fields(ticket_id, _priority(priority) if priority else None, status)
