from collections.abc import Sequence
from typing import Any, Protocol

from notify.models import Delivery, Person, Preferences


class DeliveryLog(Protocol):
    async def recent(self, status: str | None, channel: str | None, limit: int) -> list[dict[str, Any]]: ...

    async def stats(self, hours: int) -> dict[str, dict[str, Any]]: ...

    async def previews(self, limit: int) -> list[dict[str, Any]]: ...

    async def enqueue(self, delivery: Delivery) -> int: ...

    async def redrive(self, delivery_id: int) -> bool: ...


class Dispatchers(Protocol):
    async def live(self, within_seconds: int) -> list[dict[str, Any]]: ...


class PreferenceStore(Protocol):
    async def get(self, user_id: str) -> Preferences: ...

    async def put(self, user_id: str, changes: Sequence[tuple[str, str, bool]]) -> None: ...


class Contacts(Protocol):
    async def contact(self, user_id: str) -> Person | None: ...
