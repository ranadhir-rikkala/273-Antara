import copy
import math
import uuid
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from dataclasses import asdict, replace
from datetime import UTC, datetime
from typing import Any

from api.alerts.models import Alert, Contact, Event, Signal
from common.models import (
    ApprovalChain,
    ApprovalRoute,
    ApprovalStep,
    ApprovalSummary,
    BirthrightPolicy,
    CachedAnswer,
    ChunkResult,
    DirectoryAccount,
    DirectoryEntry,
    GovernanceFinding,
    IncidentResult,
    IngestRequest,
    LiveBinding,
    PendingAccess,
    Provisioning,
    QueueStats,
    Resource,
    RoleChange,
    ScimGroup,
    SodRule,
    StepPlan,
    ToolCall,
)
from ingest.services import CorruptDocumentError
from notify.models import ChannelReceipt, Delivery, Notice, Outgoing, Person, Preferences

VOCABULARY = ("vpn", "down", "password", "laptop", "access", "database", "printer", "salary")


def embed_text(text: str) -> list[float]:
    lowered = text.lower()
    return [1.0 if word in lowered else 0.0 for word in VOCABULARY] + [0.01]


def cosine(a: Sequence[float], b: Sequence[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b, strict=True))
    return dot / (math.sqrt(sum(x * x for x in a)) * math.sqrt(sum(y * y for y in b)))


class FakeModel:
    def __init__(
        self,
        reply: str = "An answer [1]",
        tool_message: dict[str, Any] | None = None,
        fail: bool = False,
        replies: list[str] | None = None,
    ) -> None:
        self.reply = reply
        self.replies = list(replies or [])
        self.tool_message = tool_message
        self.fail = fail
        self.chat_calls: list[list[dict[str, Any]]] = []
        self.offered_tools: list[list[str]] = []
        self.embedded: list[str] = []

    async def generate(self, messages: list[dict[str, Any]]) -> str:
        if self.fail:
            raise RuntimeError("model unavailable")
        self.chat_calls.append(messages)
        return self.replies.pop(0) if self.replies else self.reply

    async def generate_with_tools(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> dict[str, Any]:
        self.chat_calls.append(messages)
        self.offered_tools.append([tool["function"]["name"] for tool in tools])
        return self.tool_message or {"content": self.reply}

    async def embed(self, texts: list[str]) -> list[list[float]]:
        self.embedded.extend(texts)
        return [embed_text(text) for text in texts]


class FakeAudit:
    def __init__(self) -> None:
        self.entries: list[tuple[str, str, dict[str, Any]]] = []

    async def record(self, actor_id: str, action: str, detail: dict[str, Any]) -> None:
        self.entries.append((actor_id, action, detail))


class FakeRetriever:
    def __init__(self, chunks: list[ChunkResult]) -> None:
        self.chunks = chunks

    async def search(self, query: str, user: Any, top_k: int) -> list[ChunkResult]:
        return self.chunks[:top_k]


class _Tickets:
    def __init__(self, state: dict[str, Any]) -> None:
        self._state = state

    async def create(self, title: str, description: str, priority: str, requester_id: str) -> dict[str, Any]:
        ticket_id = str(uuid.UUID(int=(len(self._state["tickets"]) + 1) << 96))
        self._state["tickets"][ticket_id] = {"title": title, "status": "OPEN", "requester_id": requester_id}
        return {"ticket_id": ticket_id, "status": "OPEN"}

    async def find_for_requester(self, reference: str, requester_id: str) -> dict[str, Any] | None:
        for ticket_id, ticket in self._state["tickets"].items():
            if ticket_id.startswith(reference) and ticket["requester_id"] == requester_id:
                return {"ticket_id": ticket_id, "status": ticket["status"], "title": ticket["title"]}
        return None


class _Grants:
    def __init__(self, state: dict[str, Any]) -> None:
        self._state = state

    async def grant(self, run_id: str, requester_id: str, system: str, role: str, lease_seconds: int) -> str:
        self._state["grants"].append((run_id, requester_id, system, role, lease_seconds))
        return f"grant-{len(self._state['grants'])}"

    async def revoke(self, grant_id: str) -> bool:
        if grant_id in self._state["revoked"]:
            return False
        self._state["revoked"].append(grant_id)
        return True


class _ToolWorkspace:
    def __init__(self, state: dict[str, Any], audit: FakeAudit) -> None:
        self._state = state
        self.tickets = _Tickets(state)
        self.grants = _Grants(state)
        self.audit = audit
        self.lease_seconds = {"read": 30 * 86400, "write": 7 * 86400}

    async def claim(self, key: str, tool: str, arguments: dict[str, Any], user_id: str) -> dict[str, Any] | None:
        entry = self._state["ledger"].setdefault(key, {"status": "STARTED", "result": None})
        return entry["result"] if entry["status"] == "COMPLETED" else None

    async def complete(self, key: str, result: dict[str, Any]) -> None:
        self._state["ledger"][key] = {"status": "COMPLETED", "result": result}


class FakeToolUnitOfWork:
    def __init__(self, crash_after_commit: bool = False) -> None:
        self.state: dict[str, Any] = {"ledger": {}, "tickets": {}, "grants": [], "revoked": []}
        self.audit = FakeAudit()
        self.crash_after_commit = crash_after_commit

    @asynccontextmanager
    async def begin(self) -> AsyncIterator[_ToolWorkspace]:
        working = copy.deepcopy(self.state)
        yield _ToolWorkspace(working, self.audit)
        self.state = working
        if self.crash_after_commit:
            self.crash_after_commit = False
            raise ConnectionError("worker died after commit")


class FakeApprovalStore:
    def __init__(self) -> None:
        self.opened: dict[str, dict[str, Any]] = {}
        self.escalated: list[str] = []
        self.expired: list[str] = []
        self.auto_approved: list[str] = []
        self.routes: dict[str, ApprovalRoute] = {}
        self.summaries: dict[str, ApprovalSummary] = {}
        self.pending: set[str] = set()

    async def open(
        self, approval_key: str, run_id: str, requester_id: str, call: ToolCall, route: ApprovalRoute
    ) -> tuple[str, bool]:
        created = approval_key not in self.opened
        self.opened.setdefault(approval_key, {"id": f"approval-{len(self.opened) + 1}", "run_id": run_id})
        approval_id = self.opened[approval_key]["id"]
        if created:
            self.routes[approval_id] = route
            role = str(call.arguments.get("role") or "read")
            self.summaries[approval_id] = ApprovalSummary(approval_id, requester_id, route.target, role, route.note)
            self.pending.add(approval_id)
        return approval_id, created

    def _settle(self, approval_id: str) -> ApprovalSummary | None:
        if approval_id not in self.pending:
            return None
        self.pending.discard(approval_id)
        return self.summaries[approval_id]

    async def escalate(self, approval_id: str) -> ApprovalSummary | None:
        self.escalated.append(approval_id)
        return self.summaries.get(approval_id) if approval_id in self.pending else None

    async def expire(self, approval_id: str) -> ApprovalSummary | None:
        self.expired.append(approval_id)
        return self._settle(approval_id)

    async def auto_approve(self, approval_id: str) -> ApprovalSummary | None:
        route = self.routes.get(approval_id)
        if route is None or not route.auto_approve:
            return None
        self.auto_approved.append(approval_id)
        return self._settle(approval_id)


class _IncidentWorkspace:
    def __init__(self, state: dict[str, Any], audit: FakeAudit) -> None:
        self._state = state
        self._audit = audit

    async def find_report(self, report_id: str) -> IncidentResult | None:
        incident_id = self._state["reports"].get(report_id)
        if incident_id is None:
            return None
        incident = self._state["incidents"][incident_id]
        return IncidentResult(incident_id, incident["title"], created=False, reporter_count=incident["count"])

    async def find_similar_open(
        self, embedding: Sequence[float], window_minutes: int, threshold: float
    ) -> tuple[str, str] | None:
        scored = [
            (cosine(embedding, incident["embedding"]), incident_id, incident["title"])
            for incident_id, incident in self._state["incidents"].items()
            if incident["open"] and incident["system"] is None
        ]
        best = max(scored, default=None)
        return None if best is None or best[0] < threshold else (best[1], best[2])

    async def find_open_for_system(self, system: str, window_minutes: int) -> tuple[str, str] | None:
        for incident_id, incident in self._state["incidents"].items():
            if incident["open"] and incident["system"] == system:
                return incident_id, incident["title"]
        return None

    async def open_incident(self, title: str, embedding: Sequence[float], system: str | None) -> str:
        incident_id = f"incident-{len(self._state['incidents']) + 1}"
        self._state["incidents"][incident_id] = {
            "title": title,
            "embedding": list(embedding),
            "count": 0,
            "open": True,
            "system": system,
        }
        return incident_id

    async def add_report(self, report_id: str, incident_id: str, reporter_id: str, text: str) -> int:
        self._state["reports"][report_id] = incident_id
        self._state.setdefault("reporters", {})[report_id] = reporter_id
        incident = self._state["incidents"][incident_id]
        incident["count"] = len(
            {self._state["reporters"][rid] for rid, linked in self._state["reports"].items() if linked == incident_id}
        )
        return incident["count"]

    async def latest_update(self, incident_id: str) -> str | None:
        return self._state.get("updates", {}).get(incident_id)

    async def record(self, actor_id: str, action: str, detail: dict[str, Any]) -> None:
        await self._audit.record(actor_id, action, detail)


class FakeIncidentUnitOfWork:
    def __init__(self) -> None:
        self.state: dict[str, Any] = {"incidents": {}, "reports": {}}
        self.audit = FakeAudit()

    @asynccontextmanager
    async def begin_exclusive(self) -> AsyncIterator[_IncidentWorkspace]:
        yield _IncidentWorkspace(self.state, self.audit)


class FakeAnswerCache:
    def __init__(self, active_versions: set[str] | None = None) -> None:
        self.entries: list[dict[str, Any]] = []
        self.active_versions = active_versions if active_versions is not None else set()

    async def find(
        self, groups_key: str, embedding: Sequence[float], ttl_hours: int, threshold: float
    ) -> CachedAnswer | None:
        for entry in self.entries:
            fresh = all(version in self.active_versions for version in entry["version_ids"])
            similar = cosine(embedding, entry["embedding"]) >= threshold
            if entry["groups_key"] == groups_key and fresh and similar:
                return CachedAnswer(entry["answer"], entry["citations"])
        return None

    async def save(
        self,
        question: str,
        embedding: Sequence[float],
        groups_key: str,
        answer: str,
        citations: list[ChunkResult],
        version_ids: list[str],
    ) -> None:
        self.entries.append(
            {
                "question": question,
                "embedding": list(embedding),
                "groups_key": groups_key,
                "answer": answer,
                "citations": citations,
                "version_ids": version_ids,
            }
        )


class FakeObjectStore:
    def __init__(self, objects: dict[str, bytes] | None = None) -> None:
        self.objects = objects or {}

    async def get(self, key: str) -> bytes:
        return self.objects[key]

    async def put(self, key: str, data: bytes, content_type: str) -> None:
        self.objects[key] = data

    async def delete_prefix(self, prefix: str) -> int:
        doomed = [key for key in self.objects if key.startswith(prefix)]
        for key in doomed:
            del self.objects[key]
        return len(doomed)


class FakeVersionStore:
    def __init__(self) -> None:
        self.status: dict[str, tuple[str, str | None]] = {}
        self.text_keys: dict[str, str] = {}

    async def set_status(self, version_id: str, status: str, error: str | None = None) -> None:
        self.status[version_id] = (status, error)

    async def set_text_key(self, version_id: str, text_key: str) -> None:
        self.text_keys[version_id] = text_key


class FakeChunkStore:
    def __init__(self) -> None:
        self.chunks: dict[str, tuple[str, str, int, str]] = {}
        self.embeddings: dict[str, list[float]] = {}

    async def replace_chunks(self, document_id: str, version_id: str, pieces: list[tuple[int, str]]) -> list[str]:
        self.chunks = {key: value for key, value in self.chunks.items() if value[1] != version_id}
        ids = [f"{version_id}-chunk-{index}" for index in range(len(pieces))]
        for chunk_id, (page, text) in zip(ids, pieces, strict=True):
            self.chunks[chunk_id] = (document_id, version_id, page, text)
        return ids

    async def texts(self, chunk_ids: list[str]) -> list[tuple[str, str]]:
        return [(chunk_id, self.chunks[chunk_id][3]) for chunk_id in chunk_ids if chunk_id in self.chunks]

    async def save_embeddings(self, pairs: list[tuple[str, Sequence[float]]]) -> None:
        for chunk_id, vector in pairs:
            self.embeddings[chunk_id] = list(vector)


class _PublishWorkspace:
    def __init__(self, owner: "FakePublishUnitOfWork") -> None:
        self._owner = owner

    async def embedding_counts(self, version_id: str) -> tuple[int, int]:
        return self._owner.counts[version_id]

    async def activate(self, document_id: str, version_id: str) -> None:
        self._owner.active[document_id] = version_id


class FakePublishUnitOfWork:
    def __init__(self, counts: dict[str, tuple[int, int]]) -> None:
        self.counts = counts
        self.active: dict[str, str] = {}

    @asynccontextmanager
    async def begin(self) -> AsyncIterator[_PublishWorkspace]:
        yield _PublishWorkspace(self)


class FakeLifecycle:
    def __init__(self) -> None:
        self.events: list[tuple[str, str, int | None]] = []

    async def start_deletion(self, document_id: str) -> None:
        self.events.append(("start", document_id, None))

    async def finish_deletion(self, document_id: str, removed_objects: int) -> None:
        self.events.append(("finish", document_id, removed_objects))


class FakeQueueInspector:
    def __init__(self, stats: QueueStats | None = None, fail: bool = False) -> None:
        self._stats = stats
        self._fail = fail

    async def stats(self, queue: str) -> QueueStats:
        if self._fail:
            raise ConnectionError("temporal unreachable")
        return self._stats


class FakeSearchIndex:
    def __init__(self, chunks: list[ChunkResult]) -> None:
        self.chunks = chunks
        self.calls: list[tuple[list[str], int]] = []

    async def nearest(self, embedding: Sequence[float], groups: list[str], top_k: int) -> list[ChunkResult]:
        self.calls.append((groups, top_k))
        return self.chunks[:top_k]


class FakeVersionScanner:
    def __init__(self, stale: list[IngestRequest], failed: list[tuple[IngestRequest, str]] | None = None) -> None:
        self.stale = stale
        self.failed = failed or []
        self.queries: list[tuple[list[str], int]] = []
        self.failed_queries: list[int] = []

    async def stale_versions(self, statuses: list[str], older_than_minutes: int) -> list[IngestRequest]:
        self.queries.append((statuses, older_than_minutes))
        return self.stale

    async def failed_versions(self, older_than_minutes: int) -> list[tuple[IngestRequest, str]]:
        self.failed_queries.append(older_than_minutes)
        return self.failed


class FakeWorkflowInspector:
    def __init__(self, running: set[str]) -> None:
        self.running = running

    async def is_running(self, workflow_id: str) -> bool:
        return workflow_id in self.running


class FakeCatalog:
    def __init__(self, documents: dict[str, dict[str, Any]] | None = None) -> None:
        self.uploads: list[dict[str, Any]] = []
        self.documents = documents or {}

    async def create_upload(
        self,
        document_id: str,
        version_id: str,
        owner_id: str,
        title: str,
        object_key: str,
        content_type: str,
        groups: list[str],
    ) -> None:
        self.uploads.append({"document_id": document_id, "title": title, "groups": groups, "owner_id": owner_id})

    async def add_version(
        self, document_id: str, version_id: str, uploaded_by: str, object_key: str, content_type: str, note: str
    ) -> int:
        self.added = getattr(self, "added", []) + [
            (document_id, version_id, uploaded_by, object_key, content_type, note)
        ]
        versions = self.documents[document_id].setdefault("versions", [])
        number = max((v["version_number"] for v in versions), default=0) + 1
        versions.append({"version_id": version_id, "version_number": number, "status": "UPLOADED"})
        return number

    async def set_active(self, document_id: str, version_id: str) -> None:
        self.documents[document_id]["active_version_id"] = version_id

    async def list_for_groups(self, groups: list[str], title: str | None = None) -> list[dict[str, Any]]:
        self.listed = (groups, title)
        return [
            dict(document)
            for document in self.documents.values()
            if not document.get("deleted")
            and set(groups).intersection(document.get("groups", []))
            and title in (None, document.get("title"))
        ]

    async def get(self, document_id: str) -> dict[str, Any] | None:
        return self.documents.get(document_id)

    async def count_in_flight(self) -> int:
        return len(self.uploads)


def _approval_row(approval_id: str, row: tuple) -> dict[str, Any]:
    run_id, status, escalated, requester, *route = row
    approver_id, approver_group = (route + [None, None])[:2]
    return {
        "approval_id": approval_id,
        "run_id": run_id,
        "status": status,
        "escalated": escalated,
        "requester_id": requester,
        "approver_id": approver_id,
        "approver_group": approver_group,
        "target": "prod-db",
        "role": "read",
    }


STEP_FIELDS = tuple(ApprovalStep.__dataclass_fields__)


def _step_fields(step: dict[str, Any]) -> dict[str, Any]:
    return {name: step[name] for name in STEP_FIELDS if name in step}


def chain_step(position: int, total: int, approver_id: str | None, **extra: Any) -> dict[str, Any]:
    group = "managers" if approver_id else "security-leads"
    return {
        "request_id": "req",
        "position": position,
        "total": total,
        "kind": "manager" if approver_id else "security-lead",
        "approver_id": approver_id,
        "approver_group": group,
        "reason": "why",
        "status": "WAITING",
        "escalation_level": 0,
        "escalated_to": None,
        "delegated_from": None,
        "decided_by": None,
        **extra,
    }


class _DecisionWorkspace:
    def __init__(self, inbox: "FakeInbox") -> None:
        self._inbox = inbox

    async def lock(self, approval_id: str) -> dict[str, Any] | None:
        row = self._inbox.rows.get(approval_id)
        return _approval_row(approval_id, row) if row else None

    async def record(self, approval_id: str, approver_id: str, approved: bool, note: str = "") -> None:
        self._inbox.notes[approval_id] = note
        run_id, _, escalated, requester, *route = self._inbox.rows[approval_id]
        self._inbox.rows[approval_id] = (run_id, "APPROVED" if approved else "DENIED", escalated, requester, *route)
        self._inbox.decided_by[approval_id] = approver_id

    async def steps(self, approval_id: str) -> list[ApprovalStep]:
        return [ApprovalStep(**_step_fields(step)) for step in self._inbox.chains.get(approval_id, [])]

    async def record_step(
        self,
        approval_id: str,
        position: int,
        approver_id: str,
        approved: bool,
        note: str,
        final: bool,
        on_behalf_of: str | None,
    ) -> None:
        step = self._inbox.chains[approval_id][position - 1]
        step["status"], step["decided_by"] = ("APPROVED" if approved else "DENIED"), approver_id
        self._inbox.step_decisions.append((approval_id, position, approver_id, approved, note, final, on_behalf_of))
        if final:
            await self.record(approval_id, approver_id, approved, note)


class FakeInbox:
    def __init__(self, rows: dict[str, tuple] | None = None, chains: dict[str, list[dict]] | None = None) -> None:
        self.rows = rows or {}
        self.chains = chains or {}
        self.decided_by: dict[str, str] = {}
        self.notes: dict[str, str] = {}
        self.step_decisions: list[tuple] = []

    async def pending(self) -> list[dict[str, Any]]:
        return [
            {
                **_approval_row(key, row),
                **({"chain": {"steps": self.chains[key], "events": []}} if key in self.chains else {}),
            }
            for key, row in self.rows.items()
            if row[1] == "PENDING"
        ]

    @asynccontextmanager
    async def begin(self) -> AsyncIterator[_DecisionWorkspace]:
        yield _DecisionWorkspace(self)


class FakePdfPages:
    def __init__(self, documents: dict[bytes, list[str]]) -> None:
        self._documents = documents

    def pages(self, data: bytes) -> list[str]:
        if data not in self._documents:
            raise CorruptDocumentError("not a PDF")
        return self._documents[data]


class FakeBacklogReader:
    def __init__(self, backlogs: dict[str, int | None | Exception]) -> None:
        self._backlogs = backlogs
        self.read: list[str] = []

    async def backlog(self, queue: str) -> int | None:
        self.read.append(queue)
        value = self._backlogs[queue]
        if isinstance(value, Exception):
            raise value
        return value


class FakeProcessingDocuments:
    def __init__(self, count: int | Exception) -> None:
        self._count = count

    async def documents_processing(self) -> int:
        if isinstance(self._count, Exception):
            raise self._count
        return self._count


class FakeLoadGauges:
    def __init__(self) -> None:
        self.backlogs: dict[str, int] = {}
        self.processing: list[int] = []

    def backlog(self, queue: str, value: int) -> None:
        self.backlogs[queue] = value

    def documents_processing(self, value: int) -> None:
        self.processing.append(value)


DEMO_DIRECTORY = (
    DirectoryEntry("dave", "Dave", "Security lead", "Security", None, ["employees", "security-leads"]),
    DirectoryEntry("carol", "Carol", "IT manager", "IT", "dave", ["employees", "managers"]),
    DirectoryEntry("alice", "Alice", "Analyst", "Finance", "carol", ["employees"]),
    DirectoryEntry("bob", "Bob", "Contractor", "Finance", "carol", ["contractors"]),
    DirectoryEntry("erin", "Erin", "SRE", "Platform", "dave", ["employees", "operators"]),
)


class FakeDirectory:
    def __init__(self, entries: Sequence[DirectoryEntry] = DEMO_DIRECTORY) -> None:
        self.entries = {entry.user_id: copy.deepcopy(entry) for entry in entries}
        self.lookups = 0

    async def get(self, user_id: str) -> DirectoryEntry | None:
        self.lookups += 1
        return copy.deepcopy(self.entries.get(user_id))

    async def all(self) -> list[DirectoryEntry]:
        return [copy.deepcopy(entry) for entry in self.entries.values()]


class FakeHoldings:
    def __init__(self, grants: Sequence[dict[str, Any]] = ()) -> None:
        self.grants = list(grants)
        self.asked: list[list[str]] = []

    async def live_on(self, systems: Sequence[str]) -> list[dict[str, Any]]:
        wanted = [system.lower() for system in systems]
        self.asked.append(wanted)
        return [grant for grant in self.grants if grant["system"].lower() in wanted]


class FakeRoleChanges:
    def __init__(self, directory: FakeDirectory, lose_race: bool = False) -> None:
        self.directory = directory
        self.changes: dict[str, RoleChange] = {}
        self.lose_race = lose_race

    async def create(self, user_id: str, add: list[str], remove: list[str], reason: str, requested_by: str) -> str:
        change_id = f"chg-{len(self.changes) + 1}"
        self.changes[change_id] = RoleChange(change_id, user_id, add, remove, reason, requested_by, "PENDING")
        return change_id

    async def get(self, change_id: str) -> RoleChange | None:
        return copy.deepcopy(self.changes.get(change_id))

    async def pending_for(self, user_id: str) -> RoleChange | None:
        return next((c for c in self.changes.values() if c.user_id == user_id and c.status == "PENDING"), None)

    async def recent(self, limit: int) -> list[RoleChange]:
        return list(reversed(self.changes.values()))[:limit]

    async def complete(self, change_id: str, decided_by: str, approved: bool, groups: list[str] | None) -> bool:
        change = self.changes[change_id]
        if self.lose_race or change.status != "PENDING":
            return False
        change.status, change.decided_by = ("APPROVED" if approved else "REJECTED"), decided_by
        if groups is not None:
            self.directory.entries[change.user_id].groups = groups
        return True


DEMO_RESOURCES = (
    Resource("prod-db", "Production database", "database", "medium", ("production database", "prod-db", "prod db")),
    Resource("payroll-db", "Payroll database", "database", "high", ("payroll",)),
    Resource("jira", "Jira", "saas", "low", ("jira",), auto_approve_read=True),
)


class FakePendingRequests:
    def __init__(self, found: dict[tuple[str, str, str], PendingAccess] | None = None) -> None:
        self.found = dict(found or {})
        self.asked: list[tuple[str, str, str]] = []

    async def pending_access(self, requester_id: str, resource: Resource, role: str) -> PendingAccess | None:
        key = (requester_id, resource.resource_id, role)
        self.asked.append(key)
        return self.found.get(key)


class FakeResources:
    def __init__(self, resources: Sequence[Resource] = DEMO_RESOURCES) -> None:
        self.resources = list(resources)

    async def all(self) -> list[Resource]:
        return list(self.resources)


class FakeBirthrights:
    def __init__(self, policies: Sequence[BirthrightPolicy] = ()) -> None:
        self.policies = list(policies)
        self.reads = 0

    async def all(self) -> list[BirthrightPolicy]:
        self.reads += 1
        return list(self.policies)


class FakeNotifier:
    def __init__(self) -> None:
        self.sent: list[tuple[Any, str, str, str, str]] = []
        self.subjects: list[str] = []

    async def notify(
        self, user_ids: Sequence[str], kind: str, title: str, body: str, link: str, subject: str = ""
    ) -> None:
        self.sent.append((tuple(user_ids), kind, title, body, link))
        self.subjects.append(subject)

    async def notify_group(self, group: str, kind: str, title: str, body: str, link: str, subject: str = "") -> None:
        self.sent.append((f"group:{group}", kind, title, body, link))
        self.subjects.append(subject)


class FakeNotificationFeed:
    def __init__(self, items: Sequence[dict[str, Any]] = ()) -> None:
        self.items = [dict(item) for item in items]
        self.asked: list[str] = []
        self.marked: list[tuple[str, list[int] | None]] = []

    async def recent(self, user_id: str, limit: int = 50) -> list[dict[str, Any]]:
        self.asked.append(user_id)
        return [dict(item) for item in self.items[:limit]]

    async def mark_read(self, user_id: str, notification_ids: Sequence[int] | None = None) -> int:
        ids = None if notification_ids is None else list(notification_ids)
        self.marked.append((user_id, ids))
        fresh = [item for item in self.items if not item["read"] and (ids is None or item["notification_id"] in ids)]
        for item in fresh:
            item["read"] = True
        return len(fresh)


class FakeGrantRecords:
    def __init__(self) -> None:
        self.rows: dict[str, tuple[Provisioning, str]] = {}
        self.live: set[str] = set()
        self.checks: list[tuple[str, bool]] = []
        self.checked_at = "2026-12-10T12:00:00+00:00"

    async def provisioned(self, provisioning: Provisioning, handle: str) -> None:
        self.rows[provisioning.grant_id] = (provisioning, handle)
        self.live.add(provisioning.grant_id)

    def end(self, grant_id: str) -> None:
        self.live.discard(grant_id)

    async def checked(self, grant_id: str, live: bool) -> str:
        self.checks.append((grant_id, live))
        return self.checked_at

    async def find(self, grant_id: str) -> Provisioning | None:
        row = self.rows.get(grant_id)
        return row[0] if row else None

    async def still_needed_by(self, provisioning: Provisioning) -> str | None:
        same = (provisioning.connector, provisioning.locator, provisioning.principal, provisioning.role)
        for grant_id, (other, _) in self.rows.items():
            mine = (other.connector, other.locator, other.principal, other.role)
            if grant_id != provisioning.grant_id and grant_id in self.live and mine == same:
                return grant_id
        return None


class _FakeOutboxBatch:
    def __init__(self, outbox: "FakeOutbox") -> None:
        self.outbox = outbox
        self.added: list[Delivery] = []
        self.finished: list[int] = []

    async def claim(self, limit: int) -> list[Notice]:
        waiting = [notice for notice in self.outbox.notices if notice.notification_id not in self.outbox.done]
        return waiting[:limit]

    async def people(self, user_ids: Sequence[str]) -> dict[str, Person]:
        return {user_id: self.outbox.people[user_id] for user_id in user_ids if user_id in self.outbox.people}

    async def preferences(self, user_ids: Sequence[str]) -> dict[str, Preferences]:
        return {user_id: self.outbox.preferences[user_id] for user_id in user_ids if user_id in self.outbox.preferences}

    async def add(self, deliveries: Sequence[Delivery]) -> int:
        self.added += deliveries
        return len(deliveries)

    async def done(self, notification_ids: Sequence[int]) -> None:
        self.finished += notification_ids


class FakeOutbox:
    def __init__(
        self,
        notices: Sequence[Notice] = (),
        people: Sequence[Person] = (),
        preferences: dict[str, Preferences] | None = None,
        crash_before_commit: bool = False,
    ) -> None:
        self.notices = list(notices)
        self.people = {person.user_id: person for person in people}
        self.preferences = preferences or {}
        self.crash_before_commit = crash_before_commit
        self.deliveries: dict[tuple[str, str, str], Delivery] = {}
        self.done: set[int] = set()

    @asynccontextmanager
    async def begin(self) -> AsyncIterator[_FakeOutboxBatch]:
        batch = _FakeOutboxBatch(self)
        yield batch
        if self.crash_before_commit:
            self.crash_before_commit = False
            raise ConnectionError("notifier died before commit")
        for delivery in batch.added:
            self.deliveries.setdefault((delivery.channel, delivery.target, delivery.dedupe_key), delivery)
        self.done.update(batch.finished)


class FakeDeliveryQueue:
    def __init__(self, items: Sequence[Outgoing] = ()) -> None:
        self.items = list(items)
        self.claims: list[tuple[str, int, float, int]] = []
        self.outcomes: dict[int, tuple[Any, ...]] = {}

    async def claim(self, replica: str, limit: int, lease_seconds: float, max_attempts: int) -> list[Outgoing]:
        self.claims.append((replica, limit, lease_seconds, max_attempts))
        due, self.items = self.items[:limit], self.items[limit:]
        return due

    async def sent(self, delivery_id: int, replica: str, receipt: dict[str, Any]) -> bool:
        self.outcomes[delivery_id] = ("SENT", replica, receipt)
        return True

    async def retry(self, delivery_id: int, replica: str, delay_seconds: float, error: str) -> bool:
        self.outcomes[delivery_id] = ("RETRY", replica, delay_seconds, error)
        return True

    async def fail(self, delivery_id: int, replica: str, error: str) -> bool:
        self.outcomes[delivery_id] = ("FAILED", replica, error)
        return True

    async def skip(self, delivery_id: int, replica: str, reason: str) -> bool:
        self.outcomes[delivery_id] = ("SKIPPED", replica, reason)
        return True


class FakeChannel:
    def __init__(self, *failures: Exception) -> None:
        self.failures = list(failures)
        self.sent: list[Outgoing] = []

    async def send(self, message: Outgoing) -> ChannelReceipt:
        if self.failures:
            raise self.failures.pop(0)
        self.sent.append(message)
        return ChannelReceipt({"ok": True, "target": message.target})


class FakeDeliveryLog:
    def __init__(
        self,
        rows: Sequence[dict[str, Any]] = (),
        stats: dict[str, dict[str, Any]] | None = None,
        failed: Sequence[int] = (),
    ) -> None:
        self.rows = [dict(row) for row in rows]
        self.counts = stats or {}
        self.failed = set(failed)
        self.enqueued: list[Delivery] = []
        self.asked: list[tuple[Any, ...]] = []

    async def recent(self, status: str | None, channel: str | None, limit: int) -> list[dict[str, Any]]:
        self.asked.append((status, channel, limit))
        return [
            row
            for row in self.rows
            if (status is None or row["status"] == status) and (channel is None or row["channel"] == channel)
        ][:limit]

    async def stats(self, hours: int) -> dict[str, dict[str, Any]]:
        self.asked.append(("stats", hours))
        return self.counts

    async def previews(self, limit: int) -> list[dict[str, Any]]:
        self.asked.append(("previews", limit))
        return [row for row in self.rows if row["channel"] == "preview"][:limit]

    async def enqueue(self, delivery: Delivery) -> int:
        self.enqueued.append(delivery)
        return 100 + len(self.enqueued)

    async def redrive(self, delivery_id: int) -> bool:
        if delivery_id not in self.failed:
            return False
        self.failed.discard(delivery_id)
        return True


class FakeDispatchers:
    def __init__(self, live: Sequence[dict[str, Any]] = ()) -> None:
        self.replicas = [dict(replica) for replica in live]

    async def live(self, within_seconds: int) -> list[dict[str, Any]]:
        return [dict(replica) for replica in self.replicas]


class FakePreferenceStore:
    def __init__(self, saved: dict[str, Preferences] | None = None) -> None:
        self.saved = saved or {}

    async def get(self, user_id: str) -> Preferences:
        return dict(self.saved.get(user_id, {}))

    async def put(self, user_id: str, changes: Sequence[tuple[str, str, bool]]) -> None:
        mine = self.saved.setdefault(user_id, {})
        for category, channel, enabled in changes:
            mine[(category, channel)] = enabled


class FakeContacts:
    def __init__(self, people: Sequence[Person] = ()) -> None:
        self.people = {person.user_id: person for person in people}

    async def contact(self, user_id: str) -> Person | None:
        return self.people.get(user_id)


class FakeAccessGrants:
    def __init__(self, rows: Sequence[dict[str, Any]] = ()) -> None:
        self.rows = [dict(row) for row in rows]

    async def live(self) -> list[dict[str, Any]]:
        return [{k: v for k, v in row.items() if k != "revoked_at"} for row in self.rows if row["revoked_at"] is None]

    async def find(self, grant_id: str) -> dict[str, Any] | None:
        row = next((row for row in self.rows if row["grant_id"] == grant_id), None)
        return {**row, "live": row["revoked_at"] is None} if row else None


class FakeAlertDesk:
    def __init__(self, alerts: Sequence[Alert] = (), incidents: dict[str, tuple[str, str]] | None = None) -> None:
        self.alerts = {alert.alert_id: alert for alert in alerts}
        self.incidents = dict(incidents or {})
        self.timeline: list[tuple[int, str, str, str]] = []
        self.enqueued: list[Delivery] = []
        self.audited: list[tuple[str, str, dict[str, Any]]] = []
        self.opened: list[tuple[str, str]] = []
        self.commits = 0

    @asynccontextmanager
    async def begin(self) -> AsyncIterator["FakeAlertDesk"]:
        yield self
        self.commits += 1

    async def find(self, fingerprint: str) -> Alert | None:
        return next((alert for alert in self.alerts.values() if alert.fingerprint == fingerprint), None)

    async def get(self, alert_id: int) -> Alert | None:
        return self.alerts.get(alert_id)

    async def insert(self, signal: Signal, now: datetime) -> Alert:
        alert = Alert(
            alert_id=len(self.alerts) + 1,
            fingerprint=signal.fingerprint,
            name=signal.name,
            status=signal.status,
            severity=signal.severity,
            starts_at=signal.starts_at,
            fired_at=now,
            last_seen_at=now,
            ends_at=signal.ends_at,
            rule_id=signal.rule_id,
            summary=signal.summary,
            description=signal.description,
            system=signal.system,
            source_url=signal.source_url,
            labels=dict(signal.labels),
        )
        self.alerts[alert.alert_id] = alert
        return alert

    async def save(self, alert: Alert) -> None:
        self.alerts[alert.alert_id] = alert

    async def event(self, alert_id: int, kind: str, actor: str, detail: str) -> None:
        self.timeline.append((alert_id, kind, actor, detail))

    async def enqueue(self, deliveries: Sequence[Delivery]) -> int:
        self.enqueued += deliveries
        return len(deliveries)

    async def incident_is_open(self, incident_id: str) -> bool:
        return self.incidents.get(incident_id, ("", "RESOLVED"))[1] == "OPEN"

    async def open_incident_for(self, system: str) -> str | None:
        return next((key for key, (sys, status) in self.incidents.items() if sys == system and status == "OPEN"), None)

    async def open_incident(self, title: str, system: str) -> str:
        key = f"inc-{len(self.incidents) + 1}"
        self.incidents[key] = (system, "OPEN")
        self.opened.append((title, system))
        return key

    async def audit(self, actor: str, action: str, detail: dict[str, Any]) -> None:
        self.audited.append((actor, action, detail))

    async def recent(self, since: datetime, limit: int) -> list[Alert]:
        shown = [alert for alert in self.alerts.values() if alert.status == "firing" or alert.last_seen_at >= since]
        return sorted(shown, key=lambda alert: alert.last_seen_at, reverse=True)[:limit]

    async def alert(self, alert_id: int) -> Alert | None:
        return self.alerts.get(alert_id)

    async def events(self, alert_id: int) -> list[Event]:
        return [
            Event(kind, actor, detail, datetime(2026, 12, 9, 10, index, tzinfo=UTC))
            for index, (key, kind, actor, detail) in enumerate(self.timeline)
            if key == alert_id
        ]


class FakeOnCallBook:
    def __init__(self, contacts: Sequence[Contact] = ()) -> None:
        self.book = {contact.contact_id: contact for contact in contacts}
        self.enqueued: list[Delivery] = []
        self.added_by: list[str] = []

    async def contacts(self) -> list[Contact]:
        return sorted(self.book.values(), key=lambda contact: contact.contact_id)

    async def add(self, channel: str, target: str, label: str, min_severity: str, actor: str) -> Contact | None:
        if any(contact.channel == channel and contact.target == target for contact in self.book.values()):
            return None
        contact = Contact(max(self.book, default=0) + 1, channel, target, label, min_severity)
        self.book[contact.contact_id] = contact
        self.added_by.append(actor)
        return contact

    async def change(self, contact_id: int, min_severity: str | None, enabled: bool | None) -> Contact | None:
        contact = self.book.get(contact_id)
        if contact is None:
            return None
        if min_severity is not None:
            contact = replace(contact, min_severity=min_severity)
        if enabled is not None:
            contact = replace(contact, enabled=enabled)
        self.book[contact_id] = contact
        return contact

    async def remove(self, contact_id: int) -> bool:
        return self.book.pop(contact_id, None) is not None

    async def enqueue(self, deliveries: Sequence[Delivery]) -> int:
        self.enqueued += deliveries
        return len(deliveries)


class FakePeopleStore(FakeDirectory):
    def __init__(self, entries: Sequence[DirectoryEntry] = DEMO_DIRECTORY) -> None:
        super().__init__(entries)
        self.saved: list[DirectoryEntry] = []

    async def add(self, entry: DirectoryEntry) -> bool:
        if entry.user_id in self.entries:
            return False
        self.entries[entry.user_id] = copy.deepcopy(entry)
        return True

    async def save(self, entry: DirectoryEntry) -> None:
        self.saved.append(copy.deepcopy(entry))
        self.entries[entry.user_id] = copy.deepcopy(entry)

    async def deactivate(self, user_id: str) -> bool:
        entry = self.entries[user_id]
        changed, entry.active = entry.active, False
        return changed

    async def reassign_reports(self, manager_id: str, to_id: str | None) -> list[str]:
        moved = [e.user_id for e in self.entries.values() if e.manager_id == manager_id and e.user_id != to_id]
        for user_id in moved:
            self.entries[user_id].manager_id = to_id
        return moved


class FakeLiveGrants:
    def __init__(self, rows: Sequence[dict[str, Any]] = ()) -> None:
        self.rows = [dict(row) for row in rows]

    async def live_for(self, user_id: str) -> list[dict[str, Any]]:
        return [dict(row) for row in self.rows if row["requester_id"] == user_id and not row.get("revoked")]


class FakeLifecycleApprovals:
    def __init__(self, rows: Sequence[dict[str, Any]] = ()) -> None:
        self.rows = [{"status": "PENDING", "approver_group": "managers", **row} for row in rows]

    async def requested_by(self, user_id: str) -> list[dict[str, Any]]:
        return [dict(r) for r in self.rows if r["requester_id"] == user_id and r["status"] == "PENDING"]

    async def owed_by(self, user_id: str) -> list[dict[str, Any]]:
        return [dict(r) for r in self.rows if r["approver_id"] == user_id and r["status"] == "PENDING"]

    async def cancel(self, user_id: str, note: str) -> list[str]:
        for row in self.rows:
            if row["requester_id"] == user_id and row["status"] == "PENDING":
                row["status"], row["note"] = "CANCELLED", note
        return [r["run_id"] for r in self.rows if r["requester_id"] == user_id and r["status"] == "CANCELLED"]

    async def reroute(self, approval_ids: Sequence[str], approver_id: str | None, approver_group: str) -> int:
        moved = 0
        for row in self.rows:
            if row["approval_id"] in approval_ids and row["status"] == "PENDING":
                row["approver_id"], row["approver_group"] = approver_id, approver_group
                moved += 1
        return moved


class FakeOwnedResources(FakeResources):
    async def reassign_owner(self, owner_id: str, to_id: str) -> list[str]:
        names = [resource.name for resource in self.resources if resource.owner_id == owner_id]
        self.resources = [
            replace(resource, owner_id=to_id) if resource.owner_id == owner_id else resource
            for resource in self.resources
        ]
        return names


class FakeEvents:
    def __init__(self) -> None:
        self.events: dict[str, dict[str, Any]] = {}
        self.steps: dict[str, dict[str, dict[str, Any]]] = {}

    async def open(self, user_id: str, kind: str, actor_id: str, source: str, reason: str, summary: dict) -> str:
        event_id = f"evt-{len(self.events) + 1}"
        self.events[event_id] = {
            "event_id": event_id,
            "user_id": user_id,
            "kind": kind,
            "actor_id": actor_id,
            "source": source,
            "reason": reason,
            "summary": summary,
            "status": "RUNNING",
        }
        self.steps[event_id] = {}
        return event_id

    async def step(self, event_id: str, key: str, title: str, detail: dict) -> None:
        self.steps.setdefault(event_id, {}).setdefault(key, {"key": key, "title": title, "detail": detail})

    async def finish(self, event_id: str, status: str, summary: dict) -> None:
        self.events[event_id].update(status=status, summary=summary)

    async def recent(self, limit: int) -> list[dict[str, Any]]:
        return list(reversed(self.events.values()))[:limit]

    async def of(self, user_id: str) -> list[dict[str, Any]]:
        return [
            {**event, "steps": list(self.steps.get(event["event_id"], {}).values())}
            for event in reversed(self.events.values())
            if event["user_id"] == user_id
        ]


class FakeScimDirectory:
    def __init__(self, accounts: Sequence[DirectoryAccount] = ()) -> None:
        self.accounts = {account.entry.user_id: copy.deepcopy(account) for account in accounts}
        self.deleted: set[str] = set()

    async def get(self, user_id: str) -> DirectoryAccount | None:
        return None if user_id in self.deleted else copy.deepcopy(self.accounts.get(user_id))

    async def find(self, attribute: str, value: str) -> DirectoryAccount | None:
        for user_id, account in self.accounts.items():
            if user_id in self.deleted:
                continue
            linked = account.user_name.lower() == value.lower()
            unlinked = not account.user_name and user_id == value.split("@")[0].lower()
            if attribute == "userName" and (linked or unlinked):
                return copy.deepcopy(account)
            if attribute == "externalId" and account.external_id and account.external_id == value:
                return copy.deepcopy(account)
        return None

    async def page(self, start: int, count: int) -> tuple[int, list[DirectoryAccount]]:
        live = [a for uid, a in sorted(self.accounts.items()) if uid not in self.deleted]
        return len(live), copy.deepcopy(live[start - 1 : start - 1 + count])

    async def with_role(self, role: str) -> list[DirectoryAccount]:
        return [
            copy.deepcopy(a) for uid, a in self.accounts.items() if uid not in self.deleted and role in a.entry.groups
        ]

    async def taken(self, user_id: str) -> bool:
        return user_id in self.accounts

    async def create(self, account: DirectoryAccount) -> None:
        self.accounts[account.entry.user_id] = copy.deepcopy(account)

    async def save(self, account: DirectoryAccount) -> None:
        self.accounts[account.entry.user_id] = copy.deepcopy(account)

    async def delete(self, user_id: str) -> None:
        self.accounts[user_id].entry.active = False
        self.deleted.add(user_id)


class FakeScimGroups:
    def __init__(self, groups: Sequence[ScimGroup] = ()) -> None:
        self.groups = {group.group_id: copy.deepcopy(group) for group in groups}
        self.memberships: dict[str, list[str]] = {}
        self.directory: FakeScimDirectory | None = None

    async def page(self, start: int, count: int) -> tuple[int, list[ScimGroup]]:
        items = sorted(self.groups.values(), key=lambda group: group.display_name)
        return len(items), copy.deepcopy(items[start - 1 : start - 1 + count])

    async def get(self, group_id: str) -> ScimGroup | None:
        return copy.deepcopy(self.groups.get(group_id))

    async def find(self, attribute: str, value: str) -> ScimGroup | None:
        for group in self.groups.values():
            if (attribute == "displayName" and group.display_name.lower() == value.lower()) or (
                attribute == "externalId" and group.external_id and group.external_id == value
            ):
                return copy.deepcopy(group)
        return None

    async def create(self, group: ScimGroup) -> None:
        self.groups[group.group_id] = copy.deepcopy(group)

    async def save(self, group: ScimGroup) -> None:
        self.groups[group.group_id] = copy.deepcopy(group)

    async def delete(self, group_id: str) -> None:
        self.groups.pop(group_id)
        self.memberships.pop(group_id, None)

    async def members(self, group_id: str) -> list[str]:
        return list(self.memberships.get(group_id, []))

    async def set_members(self, group_id: str, user_ids: Sequence[str]) -> None:
        self.memberships[group_id] = list(user_ids)

    async def of(self, user_id: str) -> list[ScimGroup]:
        account = self.directory.accounts.get(user_id) if self.directory else None
        roles = set(account.entry.groups) if account else set()
        return [
            copy.deepcopy(group)
            for group in self.groups.values()
            if (group.role and group.role in roles) or user_id in self.memberships.get(group.group_id, [])
        ]


class FakeLifecycleStarter:
    def __init__(self) -> None:
        self.started: list[tuple[str, str, str]] = []

    async def begin(
        self, kind: str, before: DirectoryEntry | None, after: DirectoryEntry, actor_id: str, source: str
    ) -> dict[str, Any]:
        self.started.append((kind, after.user_id, source))
        return {"event_id": f"evt-{len(self.started)}"}


class FakeApprovalChains:
    def __init__(self) -> None:
        self.chains: dict[str, ApprovalChain] = {}
        self.step_rows: dict[str, list[ApprovalStep]] = {}
        self.events: list[tuple[str, int | None, str, str, str | None, str]] = []
        self.sla: dict[tuple[str, int], int] = {}
        self.lose_race = False

    async def create(self, chain: ApprovalChain, plans: Sequence[StepPlan]) -> None:
        if chain.request_id in self.chains:
            return
        self.chains[chain.request_id] = chain
        self.step_rows[chain.request_id] = [
            ApprovalStep(
                chain.request_id, index, len(plans), plan.kind, plan.approver_id, plan.approver_group, plan.reason
            )
            for index, plan in enumerate(plans, start=1)
        ]
        self.events.append((chain.request_id, None, "requested", chain.requester_id, None, ""))

    async def get(self, request_id: str) -> ApprovalChain | None:
        return self.chains.get(request_id)

    async def steps(self, request_id: str) -> list[ApprovalStep]:
        return copy.deepcopy(self.step_rows.get(request_id, []))

    def _step(self, request_id: str, position: int) -> ApprovalStep:
        return self.step_rows[request_id][position - 1]

    async def activate(
        self,
        request_id: str,
        position: int,
        approver_id: str | None,
        approver_group: str,
        reason: str,
        delegated_from: str | None,
        sla_seconds: int,
    ) -> bool:
        step = self._step(request_id, position)
        if self.lose_race or step.status != "WAITING":
            return False
        step.status, step.approver_id, step.approver_group, step.reason = "PENDING", approver_id, approver_group, reason
        step.delegated_from = delegated_from
        self.sla[(request_id, position)] = sla_seconds
        return True

    async def escalate(
        self, request_id: str, position: int, level: int, escalated_to: str | None, sla_seconds: int
    ) -> bool:
        step = self._step(request_id, position)
        if self.lose_race or step.status != "PENDING" or step.escalation_level >= level:
            return False
        step.escalation_level, step.escalated_to = level, escalated_to or step.escalated_to
        self.sla[(request_id, position)] = sla_seconds
        return True

    async def expire(self, request_id: str) -> bool:
        changed = False
        for step in self.step_rows.get(request_id, []):
            if step.status in ("WAITING", "PENDING"):
                step.status, changed = "EXPIRED", True
        return changed

    async def event(
        self, request_id: str, position: int | None, kind: str, actor_id: str, target: str | None, note: str
    ) -> None:
        self.events.append((request_id, position, kind, actor_id, target, note))

    def decide(self, request_id: str, position: int, user_id: str, approved: bool) -> None:
        step = self._step(request_id, position)
        step.status, step.decided_by = ("APPROVED" if approved else "DENIED"), user_id


class FakeDelegations:
    def __init__(self, active: dict[str, str] | None = None) -> None:
        self.active = dict(active or {})

    async def active_for(self, user_id: str) -> str | None:
        return self.active.get(user_id)


NORTHWIND = (
    DirectoryEntry("maya", "Maya Chen", "CEO", "Executive", None, ["employees", "managers"]),
    DirectoryEntry("dave", "Dave Okafor", "CISO", "Security", "maya", ["employees", "managers", "security-leads"]),
    DirectoryEntry("priya", "Priya Nair", "Security engineer", "Security", "dave", ["employees", "security-leads"]),
    DirectoryEntry("ravi", "Ravi Menon", "VP Engineering", "Engineering", "maya", ["employees", "managers"]),
    DirectoryEntry("carol", "Carol Smith", "Engineering manager", "Engineering", "ravi", ["employees", "managers"]),
    DirectoryEntry("jun", "Jun Park", "Engineering manager", "Engineering", "ravi", ["employees", "managers"]),
    DirectoryEntry("alice", "Alice Wong", "Backend engineer", "Engineering", "carol", ["employees"]),
    DirectoryEntry("erin", "Erin Walsh", "SRE", "Engineering", "carol", ["employees", "operators"]),
    DirectoryEntry("helen", "Helen Brooks", "Head of People", "People", "maya", ["employees", "managers"]),
)


class FakeDelegationBook:
    def __init__(self) -> None:
        self.handed: dict[str, dict[str, Any]] = {}

    async def current(self, delegator_id: str) -> dict[str, Any] | None:
        return copy.deepcopy(self.handed.get(delegator_id))

    async def acting_for(self, delegate_id: str) -> list[dict[str, Any]]:
        return [dict(entry) for entry in self.handed.values() if entry["delegate_id"] == delegate_id]

    async def hand_over(self, delegator_id: str, delegate_id: str, reason: str, days: int) -> dict[str, Any]:
        entry = {
            "delegator_id": delegator_id,
            "delegate_id": delegate_id,
            "reason": reason,
            "ends_at": f"2026-12-{9 + days:02d}T12:00:00+00:00",
        }
        self.handed[delegator_id] = entry
        return dict(entry)

    async def end(self, delegator_id: str) -> bool:
        return self.handed.pop(delegator_id, None) is not None


class FakeRoleChains:
    def __init__(self) -> None:
        self.chains = FakeApprovalChains()
        self.decisions: list[tuple[str, int, str, bool, str | None]] = []
        self.lose_race = False

    async def create(self, chain: ApprovalChain, plans: Sequence[StepPlan]) -> None:
        await self.chains.create(chain, plans)

    async def views(self, request_ids: Sequence[str]) -> dict[str, dict[str, Any]]:
        return {
            request_id: {"steps": [dict(step.__dict__) for step in self.chains.step_rows[request_id]], "events": []}
            for request_id in request_ids
            if request_id in self.chains.step_rows
        }

    async def decide(
        self, request_id: str, position: int, approver_id: str, approved: bool, on_behalf_of: str | None
    ) -> bool:
        if self.lose_race:
            return False
        self.chains.decide(request_id, position, approver_id, approved)
        self.decisions.append((request_id, position, approver_id, approved, on_behalf_of))
        return True

    async def activate(self, request_id: str, position: int) -> None:
        step = self.chains.step_rows[request_id][position - 1]
        step.status = "PENDING"


FIXED_TIME = datetime(2026, 12, 1, tzinfo=UTC)


class FakeGovernance:
    def __init__(
        self,
        grants: Sequence[dict[str, Any]] = (),
        ended: Sequence[dict[str, Any]] = (),
        used: dict[str, datetime] | None = None,
        rules: Sequence[SodRule] = (),
    ) -> None:
        self.grants = [dict(row) for row in grants]
        self.ended = [dict(row) for row in ended]
        self.used = dict(used or {})
        self.rules = list(rules)
        self.rows: dict[str, dict[str, Any]] = {}
        self.scans: dict[str, dict[str, Any]] = {}
        self.audit: list[dict[str, Any]] = []

    async def open_grants(self) -> list[dict[str, Any]]:
        return [dict(row) for row in self.grants]

    async def ended_bindings(self) -> list[dict[str, Any]]:
        return [dict(row) for row in self.ended]

    async def last_used(self) -> dict[str, datetime]:
        return dict(self.used)

    async def sod_rules(self) -> list[SodRule]:
        return list(self.rules)

    async def open_fingerprints(self, category: str) -> dict[str, str]:
        return {
            row["fingerprint"]: key
            for key, row in self.rows.items()
            if row["status"] == "OPEN" and row["category"] == category
        }

    async def history(self, category: str) -> dict[str, tuple[str, datetime | None]]:
        decided = [row for row in self.rows.values() if row["category"] == category and row["status"] != "OPEN"]
        return {row["fingerprint"]: (row["status"], row["decided_at"]) for row in decided}

    async def add(self, finding: GovernanceFinding, status: str, scan_id: str | None) -> str | None:
        if status == "OPEN" and finding.fingerprint in await self.open_fingerprints(finding.category):
            return None
        key = f"rec-{len(self.rows) + 1}"
        self.rows[key] = {
            **asdict(finding),
            "recommendation_id": key,
            "status": status,
            "scan_id": scan_id,
            "explanation": None,
            "explained_by": None,
            "decided_by": None if status == "OPEN" else "governance-agent",
            "decided_at": None if status == "OPEN" else FIXED_TIME,
            "decision_note": None,
            "outcome": None,
            "created_at": FIXED_TIME,
        }
        return key

    async def resolve(self, recommendation_ids: Sequence[str]) -> int:
        for key in recommendation_ids:
            self.rows[key]["status"] = "RESOLVED"
        return len(recommendation_ids)

    async def start_scan(self, trigger: str) -> str:
        scan_id = f"scan-{len(self.scans) + 1}"
        self.scans[scan_id] = {"scan_id": scan_id, "trigger": trigger, "stats": None, "finished_at": None}
        return scan_id

    async def finish_scan(self, scan_id: str, stats: dict[str, Any]) -> None:
        self.scans[scan_id].update(stats=stats, finished_at=FIXED_TIME)

    async def unexplained(self, limit: int) -> list[dict[str, Any]]:
        rows = [row for row in self.rows.values() if row["status"] == "OPEN" and row["explanation"] is None]
        return [dict(row) for row in rows[:limit]]

    async def explain(self, recommendation_id: str, text: str, by: str) -> None:
        self.rows[recommendation_id].update(explanation=text, explained_by=by)

    async def recommendations(self, statuses: Sequence[str], category: str | None, limit: int) -> list[dict]:
        rows = [
            dict(row)
            for row in self.rows.values()
            if row["status"] in statuses and (category is None or row["category"] == category)
        ]
        return rows[:limit]

    async def find(self, recommendation_id: str) -> dict[str, Any] | None:
        row = self.rows.get(recommendation_id)
        return dict(row) if row else None

    async def decide(
        self, recommendation_id: str, status: str, actor_id: str, note: str, outcome: dict[str, Any] | None
    ) -> bool:
        row = self.rows.get(recommendation_id)
        if row is None or row["status"] != "OPEN":
            return False
        row.update(status=status, decided_by=actor_id, decision_note=note, outcome=outcome, decided_at=FIXED_TIME)
        return True

    async def settle(self, recommendation_id: str, status: str, outcome: dict[str, Any]) -> None:
        self.rows[recommendation_id].update(status=status, outcome=outcome)

    async def last_scan(self) -> dict[str, Any] | None:
        return dict(list(self.scans.values())[-1]) if self.scans else None

    async def trail(
        self, prefixes: Sequence[str], since: datetime, limit: int, actor: str | None = None
    ) -> list[dict[str, Any]]:
        rows = [
            row
            for row in self.audit
            if row["action"].startswith(tuple(prefixes))
            and row["created_at"] >= since
            and actor in (None, row["actor_id"])
        ]
        return rows[:limit]

    async def record_use(self, grant_id: str, source: str, used_at: datetime) -> bool:
        if not any(row["grant_id"] == grant_id for row in self.grants):
            return False
        self.used[grant_id] = max(used_at, self.used.get(grant_id, used_at))
        return True


class FakeBindingConnector:
    def __init__(self, bindings: dict[str, list[LiveBinding]], live: Sequence[str] = (), broken: bool = False) -> None:
        self.held = {locator: list(found) for locator, found in bindings.items()}
        self.live = set(live)
        self.broken = broken
        self.granted: list[Provisioning] = []
        self.removed: list[tuple[str, LiveBinding]] = []

    async def bindings(self, locator: str) -> list[LiveBinding]:
        if self.broken:
            raise RuntimeError("policy read failed")
        return list(self.held.get(locator, []))

    async def check(self, provisioning: Provisioning) -> bool:
        return provisioning.grant_id in self.live

    async def grant(self, provisioning: Provisioning) -> str:
        self.granted.append(provisioning)
        return "binding"

    async def unbind(self, locator: str, binding: LiveBinding) -> bool:
        self.removed.append((locator, binding))
        return True


class FakeReviews:
    def __init__(self) -> None:
        self.campaigns: dict[str, dict[str, Any]] = {}
        self.entries: dict[str, dict[str, Any]] = {}

    async def create_review(
        self,
        name: str,
        department: str | None,
        created_by: str,
        deadline: datetime,
        auto_revoke: bool,
        items: Sequence[dict[str, Any]],
    ) -> str:
        review_id = f"rev-{len(self.campaigns) + 1}"
        self.campaigns[review_id] = {
            "review_id": review_id,
            "name": name,
            "department": department,
            "created_by": created_by,
            "created_at": FIXED_TIME,
            "deadline": deadline,
            "auto_revoke": auto_revoke,
            "status": "OPEN",
            "closed_at": None,
            "closed_by": None,
        }
        for item in items:
            item_id = f"item-{len(self.entries) + 1}"
            self.entries[item_id] = {
                **item,
                "item_id": item_id,
                "review_id": review_id,
                "decision": None,
                "decided_by": None,
                "decided_at": None,
                "note": None,
                "outcome": None,
            }
        return review_id

    async def reviews(self, limit: int) -> list[dict[str, Any]]:
        return [dict(row) for row in reversed(self.campaigns.values())][:limit]

    async def review(self, review_id: str) -> dict[str, Any] | None:
        row = self.campaigns.get(review_id)
        return dict(row) if row else None

    async def items(self, review_id: str) -> list[dict[str, Any]]:
        return [dict(row) for row in self.entries.values() if row["review_id"] == review_id]

    async def record_decision(self, item_id: str, decision: str, actor_id: str, note: str) -> bool:
        row = self.entries[item_id]
        if row["decision"] is not None:
            return False
        row.update(decision=decision, decided_by=actor_id, note=note, decided_at=FIXED_TIME)
        return True

    async def set_outcome(self, item_id: str, outcome: str) -> None:
        self.entries[item_id]["outcome"] = outcome

    async def close_review(self, review_id: str, closed_by: str) -> bool:
        row = self.campaigns[review_id]
        if row["status"] != "OPEN":
            return False
        row.update(status="CLOSED", closed_by=closed_by, closed_at=FIXED_TIME)
        return True
