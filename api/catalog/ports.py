from typing import Protocol

from common.models import DirectoryEntry, Resource


class Resources(Protocol):
    async def all(self) -> list[Resource]: ...


class People(Protocol):
    async def get(self, user_id: str) -> DirectoryEntry | None: ...
