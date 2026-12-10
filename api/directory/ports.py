from collections.abc import Sequence
from typing import Any, Protocol

from common.models import ApprovalChain, DirectoryEntry, RoleChange, StepPlan


class Directory(Protocol):
    async def get(self, user_id: str) -> DirectoryEntry | None: ...

    async def all(self) -> list[DirectoryEntry]: ...


class RoleChanges(Protocol):
    async def create(self, user_id: str, add: list[str], remove: list[str], reason: str, requested_by: str) -> str: ...

    async def get(self, change_id: str) -> RoleChange | None: ...

    async def pending_for(self, user_id: str) -> RoleChange | None: ...

    async def recent(self, limit: int) -> list[RoleChange]: ...

    async def complete(self, change_id: str, decided_by: str, approved: bool, groups: list[str] | None) -> bool: ...


class Notifier(Protocol):
    async def notify(
        self, user_ids: Sequence[str], kind: str, title: str, body: str, link: str, subject: str = ""
    ) -> None: ...

    async def notify_group(
        self, group: str, kind: str, title: str, body: str, link: str, subject: str = ""
    ) -> None: ...


class RoleChains(Protocol):
    async def create(self, chain: ApprovalChain, plans: Sequence[StepPlan]) -> None: ...

    async def views(self, request_ids: Sequence[str]) -> dict[str, dict[str, Any]]: ...

    async def decide(
        self, request_id: str, position: int, approver_id: str, approved: bool, on_behalf_of: str | None
    ) -> bool: ...
