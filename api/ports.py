from collections.abc import Sequence
from contextlib import AbstractAsyncContextManager
from typing import Any, Protocol

from common.models import ApprovalStep, DirectoryEntry


class DocumentCatalog(Protocol):
    async def create_upload(
        self,
        document_id: str,
        version_id: str,
        owner_id: str,
        title: str,
        object_key: str,
        content_type: str,
        groups: list[str],
    ) -> None: ...

    async def list_for_groups(self, groups: list[str], title: str | None = None) -> list[dict[str, Any]]: ...

    async def get(self, document_id: str) -> dict[str, Any] | None: ...

    async def add_version(
        self, document_id: str, version_id: str, uploaded_by: str, object_key: str, content_type: str, note: str
    ) -> int: ...

    async def set_active(self, document_id: str, version_id: str) -> None: ...

    async def count_in_flight(self) -> int: ...


class ApprovalDecisionWorkspace(Protocol):
    async def lock(self, approval_id: str) -> dict[str, Any] | None: ...

    async def record(self, approval_id: str, approver_id: str, approved: bool, note: str) -> None: ...

    async def steps(self, approval_id: str) -> list[ApprovalStep]: ...

    async def record_step(
        self,
        approval_id: str,
        position: int,
        approver_id: str,
        approved: bool,
        note: str,
        final: bool,
        on_behalf_of: str | None,
    ) -> None: ...


class ApprovalInbox(Protocol):
    async def pending(self) -> list[dict[str, Any]]: ...

    def begin(self) -> AbstractAsyncContextManager[ApprovalDecisionWorkspace]: ...


class Roster(Protocol):
    async def all(self) -> list[DirectoryEntry]: ...


class AccessHoldings(Protocol):
    async def live_on(self, systems: Sequence[str]) -> list[dict[str, Any]]: ...


class NotificationFeed(Protocol):
    async def recent(self, user_id: str, limit: int = 50) -> list[dict[str, Any]]: ...

    async def mark_read(self, user_id: str, notification_ids: Sequence[int] | None = None) -> int: ...


class Notifier(Protocol):
    async def notify(
        self, user_ids: Sequence[str], kind: str, title: str, body: str, link: str, subject: str = ""
    ) -> None: ...

    async def notify_group(
        self, group: str, kind: str, title: str, body: str, link: str, subject: str = ""
    ) -> None: ...

    def begin(self) -> AbstractAsyncContextManager[ApprovalDecisionWorkspace]: ...


class ObjectStore(Protocol):
    async def put(self, key: str, data: bytes, content_type: str) -> None: ...

    async def get(self, key: str) -> bytes: ...


class BacklogReader(Protocol):
    async def backlog(self, queue: str) -> int | None: ...


class AdmissionMetrics(Protocol):
    def rejected(self, reason: str) -> None: ...

    def backlog(self, queue: str, value: int) -> None: ...


class ProcessingDocuments(Protocol):
    async def documents_processing(self) -> int: ...


class LoadGauges(Protocol):
    def backlog(self, queue: str, value: int) -> None: ...

    def documents_processing(self, value: int) -> None: ...


class IncidentFeed(Protocol):
    async def reported_by(self, reporter_id: str, limit: int) -> list[dict[str, Any]]: ...


class RequestLog(Protocol):
    async def tickets_of(self, requester_id: str, limit: int) -> list[dict[str, Any]]: ...

    async def access_of(self, requester_id: str, limit: int) -> list[dict[str, Any]]: ...


class TicketDesk(Protocol):
    async def tickets(self, open_only: bool, assignee_id: str | None, limit: int) -> list[dict[str, Any]]: ...

    async def ticket(self, ticket_id: str) -> dict[str, Any] | None: ...

    async def matching(self, key: str, requester_id: str | None, limit: int) -> list[str]: ...

    async def assign(self, ticket_id: str, assignee_id: str | None) -> None: ...

    async def comment(self, ticket_id: str, author_id: str, text: str, status: str | None) -> None: ...

    async def handoff(self, run_id: str, requester_id: str, title: str, description: str, priority: str) -> str: ...


class TraceStore(Protocol):
    async def get(self, trace_id: str) -> list[dict[str, Any]] | None: ...
