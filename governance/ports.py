from collections.abc import Sequence
from datetime import datetime
from typing import Any, Protocol

from common.models import DirectoryEntry, GovernanceFinding, LiveBinding, Provisioning, Resource, SodRule

Row = dict[str, Any]


class Directory(Protocol):
    async def all(self) -> list[DirectoryEntry]: ...


class Catalog(Protocol):
    async def all(self) -> list[Resource]: ...


class AuditLog(Protocol):
    async def record(self, actor_id: str, action: str, detail: dict[str, Any]) -> None: ...


class Notifier(Protocol):
    async def notify(
        self, user_ids: Sequence[str], kind: str, title: str, body: str, link: str, subject: str = ""
    ) -> None: ...

    async def notify_group(
        self, group: str, kind: str, title: str, body: str, link: str, subject: str = ""
    ) -> None: ...


class ChatModel(Protocol):
    async def generate(self, messages: list[dict[str, Any]]) -> str: ...


class BindingConnector(Protocol):
    async def bindings(self, locator: str) -> list[LiveBinding]: ...

    async def check(self, provisioning: Provisioning) -> bool: ...

    async def grant(self, provisioning: Provisioning) -> str: ...

    async def unbind(self, locator: str, binding: LiveBinding) -> bool: ...


class GrantLedger(Protocol):
    async def open_grants(self) -> list[Row]: ...

    async def ended_bindings(self) -> list[Row]: ...

    async def last_used(self) -> dict[str, datetime]: ...


class Findings(Protocol):
    async def open_fingerprints(self, category: str) -> dict[str, str]: ...

    async def history(self, category: str) -> dict[str, tuple[str, datetime | None]]: ...

    async def add(self, finding: GovernanceFinding, status: str, scan_id: str | None) -> str | None: ...

    async def resolve(self, recommendation_ids: Sequence[str]) -> int: ...


class ScanLog(Protocol):
    async def start_scan(self, trigger: str) -> str: ...

    async def finish_scan(self, scan_id: str, stats: dict[str, Any]) -> None: ...


class Policies(Protocol):
    async def sod_rules(self) -> list[SodRule]: ...


class ScanStore(GrantLedger, Findings, ScanLog, Policies, Protocol): ...


class DriftStore(GrantLedger, Findings, Protocol): ...


class Explanations(Protocol):
    async def unexplained(self, limit: int) -> list[Row]: ...

    async def explain(self, recommendation_id: str, text: str, by: str) -> None: ...


class Inbox(Protocol):
    async def recommendations(self, statuses: Sequence[str], category: str | None, limit: int) -> list[Row]: ...

    async def find(self, recommendation_id: str) -> Row | None: ...

    async def decide(
        self, recommendation_id: str, status: str, actor_id: str, note: str, outcome: dict[str, Any] | None
    ) -> bool: ...

    async def settle(self, recommendation_id: str, status: str, outcome: dict[str, Any]) -> None: ...

    async def last_scan(self) -> Row | None: ...

    async def sod_rules(self) -> list[SodRule]: ...


class AuditTrail(Protocol):
    async def trail(
        self, prefixes: Sequence[str], since: datetime, limit: int, actor: str | None = None
    ) -> list[Row]: ...


class Usage(Protocol):
    async def record_use(self, grant_id: str, source: str, used_at: datetime) -> bool: ...


class Reviews(Protocol):
    async def create_review(
        self,
        name: str,
        department: str | None,
        created_by: str,
        deadline: datetime,
        auto_revoke: bool,
        items: Sequence[Row],
    ) -> str: ...

    async def reviews(self, limit: int) -> list[Row]: ...

    async def review(self, review_id: str) -> Row | None: ...

    async def items(self, review_id: str) -> list[Row]: ...

    async def record_decision(self, item_id: str, decision: str, actor_id: str, note: str) -> bool: ...

    async def set_outcome(self, item_id: str, outcome: str) -> None: ...

    async def close_review(self, review_id: str, closed_by: str) -> bool: ...
