from collections.abc import Sequence
from contextlib import AbstractAsyncContextManager
from typing import Any, Protocol

from common.models import (
    ApprovalChain,
    ApprovalRoute,
    ApprovalStep,
    ApprovalSummary,
    BirthrightPolicy,
    CachedAnswer,
    ChunkResult,
    DirectoryEntry,
    IncidentResult,
    PendingAccess,
    Provisioning,
    Resource,
    StepPlan,
    ToolCall,
    UserContext,
)


class ChatModel(Protocol):
    async def generate(self, messages: list[dict[str, Any]]) -> str: ...

    async def generate_with_tools(
        self, messages: list[dict[str, Any]], tools: list[dict[str, Any]]
    ) -> dict[str, Any]: ...


class Embedder(Protocol):
    async def embed(self, texts: list[str]) -> list[list[float]]: ...


class Retriever(Protocol):
    async def search(self, query: str, user: UserContext, top_k: int) -> list[ChunkResult]: ...


class AuditLog(Protocol):
    async def record(self, actor_id: str, action: str, detail: dict[str, Any]) -> None: ...


class TicketStore(Protocol):
    async def create(self, title: str, description: str, priority: str, requester_id: str) -> dict[str, Any]: ...

    async def find_for_requester(self, reference: str, requester_id: str) -> dict[str, Any] | None: ...


class AccessGrants(Protocol):
    async def grant(self, run_id: str, requester_id: str, system: str, role: str, lease_seconds: int) -> str: ...

    async def revoke(self, grant_id: str) -> bool: ...


class ToolWorkspace(Protocol):
    tickets: TicketStore
    grants: AccessGrants
    audit: AuditLog
    lease_seconds: dict[str, int]

    async def claim(self, key: str, tool: str, arguments: dict[str, Any], user_id: str) -> dict[str, Any] | None: ...

    async def complete(self, key: str, result: dict[str, Any]) -> None: ...


class ToolUnitOfWork(Protocol):
    def begin(self) -> AbstractAsyncContextManager[ToolWorkspace]: ...


class ApprovalStore(Protocol):
    async def open(
        self, approval_key: str, run_id: str, requester_id: str, call: ToolCall, route: ApprovalRoute
    ) -> tuple[str, bool]: ...

    async def escalate(self, approval_id: str) -> ApprovalSummary | None: ...

    async def expire(self, approval_id: str) -> ApprovalSummary | None: ...

    async def auto_approve(self, approval_id: str) -> ApprovalSummary | None: ...


class ApprovalChains(Protocol):
    async def create(self, chain: ApprovalChain, plans: Sequence[StepPlan]) -> None: ...

    async def get(self, request_id: str) -> ApprovalChain | None: ...

    async def steps(self, request_id: str) -> list[ApprovalStep]: ...

    async def activate(
        self,
        request_id: str,
        position: int,
        approver_id: str | None,
        approver_group: str,
        reason: str,
        delegated_from: str | None,
        sla_seconds: int,
    ) -> bool: ...

    async def escalate(
        self, request_id: str, position: int, level: int, escalated_to: str | None, sla_seconds: int
    ) -> bool: ...

    async def expire(self, request_id: str) -> bool: ...

    async def event(
        self, request_id: str, position: int | None, kind: str, actor_id: str, target: str | None, note: str
    ) -> None: ...


class PendingRequests(Protocol):
    async def pending_access(self, requester_id: str, resource: Resource, role: str) -> PendingAccess | None: ...


class Delegations(Protocol):
    async def active_for(self, user_id: str) -> str | None: ...


class People(Protocol):
    async def get(self, user_id: str) -> DirectoryEntry | None: ...


class Resources(Protocol):
    async def all(self) -> list[Resource]: ...


class Birthrights(Protocol):
    async def all(self) -> list[BirthrightPolicy]: ...


class AccessConnector(Protocol):
    async def grant(self, provisioning: Provisioning) -> str: ...

    async def revoke(self, provisioning: Provisioning) -> bool: ...

    async def check(self, provisioning: Provisioning) -> bool: ...


class GrantRecords(Protocol):
    async def provisioned(self, provisioning: Provisioning, handle: str) -> None: ...

    async def find(self, grant_id: str) -> Provisioning | None: ...

    async def still_needed_by(self, provisioning: Provisioning) -> str | None: ...

    async def checked(self, grant_id: str, live: bool) -> str: ...


class Notifier(Protocol):
    async def notify(
        self, user_ids: Sequence[str], kind: str, title: str, body: str, link: str, subject: str = ""
    ) -> None: ...

    async def notify_group(
        self, group: str, kind: str, title: str, body: str, link: str, subject: str = ""
    ) -> None: ...


class IncidentWorkspace(Protocol):
    async def find_report(self, report_id: str) -> IncidentResult | None: ...

    async def find_similar_open(
        self, embedding: Sequence[float], window_minutes: int, threshold: float
    ) -> tuple[str, str] | None: ...

    async def find_open_for_system(self, system: str, window_minutes: int) -> tuple[str, str] | None: ...

    async def open_incident(self, title: str, embedding: Sequence[float], system: str | None) -> str: ...

    async def add_report(self, report_id: str, incident_id: str, reporter_id: str, text: str) -> int: ...

    async def latest_update(self, incident_id: str) -> str | None: ...

    async def record(self, actor_id: str, action: str, detail: dict[str, Any]) -> None: ...


class IncidentUnitOfWork(Protocol):
    def begin_exclusive(self) -> AbstractAsyncContextManager[IncidentWorkspace]: ...


class AnswerCache(Protocol):
    async def find(
        self, groups_key: str, embedding: Sequence[float], ttl_hours: int, threshold: float
    ) -> CachedAnswer | None: ...

    async def save(
        self,
        question: str,
        embedding: Sequence[float],
        groups_key: str,
        answer: str,
        citations: list[ChunkResult],
        version_ids: list[str],
    ) -> None: ...
