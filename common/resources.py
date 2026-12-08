from psycopg_pool import AsyncConnectionPool

from common.models import Resource

RESOURCE_COLUMNS = (
    "resource_id, name, kind, risk, aliases, auto_approve_read, owner_group, connector, description, locator"
)


def resource_from_row(row: tuple) -> Resource:
    resource_id, name, kind, risk, aliases, auto_read, owner_group, connector, description, locator = row
    return Resource(
        resource_id, name, kind, risk, tuple(aliases), auto_read, owner_group, connector, description, locator
    )


class PostgresResources:
    def __init__(self, pool: AsyncConnectionPool) -> None:
        self._pool = pool

    async def all(self) -> list[Resource]:
        async with self._pool.connection() as conn:
            rows = await (
                await conn.execute(f"SELECT {RESOURCE_COLUMNS} FROM resources ORDER BY kind, name")
            ).fetchall()
        return [resource_from_row(row) for row in rows]
