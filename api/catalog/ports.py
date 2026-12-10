from typing import Any, Protocol

from common.models import DirectoryEntry, PendingAccess, Resource


class Resources(Protocol):
    async def all(self) -> list[Resource]: ...


class Grants(Protocol):
    async def live_for(self, user_id: str) -> list[dict[str, Any]]: ...

    async def owner_of(self, grant_id: str) -> str | None: ...


class PendingRequests(Protocol):
    async def pending_access(self, requester_id: str, resource: Resource, role: str) -> PendingAccess | None: ...


class People(Protocol):
    async def get(self, user_id: str) -> DirectoryEntry | None: ...
