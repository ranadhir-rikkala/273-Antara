from typing import Any, Protocol

from common.models import DirectoryEntry, Resource

Row = dict[str, Any]


class People(Protocol):
    async def all(self) -> list[DirectoryEntry]: ...


class Resources(Protocol):
    async def all(self) -> list[Resource]: ...


class Grants(Protocol):
    async def live(self) -> list[Row]: ...

    async def find(self, grant_id: str) -> Row | None: ...
