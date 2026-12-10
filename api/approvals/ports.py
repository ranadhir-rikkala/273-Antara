from collections.abc import Sequence
from typing import Any, Protocol

from common.models import DirectoryEntry


class DelegationBook(Protocol):
    async def current(self, delegator_id: str) -> dict[str, Any] | None: ...

    async def acting_for(self, delegate_id: str) -> list[dict[str, Any]]: ...

    async def hand_over(self, delegator_id: str, delegate_id: str, reason: str, days: int) -> dict[str, Any]: ...

    async def end(self, delegator_id: str) -> bool: ...


class People(Protocol):
    async def get(self, user_id: str) -> DirectoryEntry | None: ...

    async def all(self) -> list[DirectoryEntry]: ...


class Notifier(Protocol):
    async def notify(
        self, user_ids: Sequence[str], kind: str, title: str, body: str, link: str, subject: str = ""
    ) -> None: ...
