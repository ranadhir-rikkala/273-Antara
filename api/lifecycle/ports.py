from collections.abc import Sequence
from typing import Any, Protocol

from common.models import BirthrightPolicy, DirectoryEntry, Resource

Row = dict[str, Any]


class People(Protocol):
    async def get(self, user_id: str) -> DirectoryEntry | None: ...

    async def all(self) -> list[DirectoryEntry]: ...


class PeopleStore(People, Protocol):
    async def add(self, entry: DirectoryEntry) -> bool: ...

    async def save(self, entry: DirectoryEntry) -> None: ...

    async def deactivate(self, user_id: str) -> bool: ...

    async def reassign_reports(self, manager_id: str, to_id: str | None) -> list[str]: ...


class Birthrights(Protocol):
    async def all(self) -> list[BirthrightPolicy]: ...


class Resources(Protocol):
    async def all(self) -> list[Resource]: ...


class OwnedResources(Resources, Protocol):
    async def reassign_owner(self, owner_id: str, to_id: str) -> list[str]: ...


class Grants(Protocol):
    async def live_for(self, user_id: str) -> list[Row]: ...


class Approvals(Protocol):
    async def requested_by(self, user_id: str) -> list[Row]: ...

    async def owed_by(self, user_id: str) -> list[Row]: ...

    async def cancel(self, user_id: str, note: str) -> list[str]: ...

    async def reroute(self, approval_ids: Sequence[str], approver_id: str | None, approver_group: str) -> int: ...


class Events(Protocol):
    async def open(self, user_id: str, kind: str, actor_id: str, source: str, reason: str, summary: Row) -> str: ...

    async def step(self, event_id: str, key: str, title: str, detail: Row) -> None: ...

    async def finish(self, event_id: str, status: str, summary: Row) -> None: ...

    async def recent(self, limit: int) -> list[Row]: ...

    async def of(self, user_id: str) -> list[Row]: ...


class Notifier(Protocol):
    async def notify(
        self, user_ids: Sequence[str], kind: str, title: str, body: str, link: str, subject: str = ""
    ) -> None: ...

    async def notify_group(
        self, group: str, kind: str, title: str, body: str, link: str, subject: str = ""
    ) -> None: ...


class AuditLog(Protocol):
    async def record(self, actor_id: str, action: str, detail: dict[str, Any]) -> None: ...
