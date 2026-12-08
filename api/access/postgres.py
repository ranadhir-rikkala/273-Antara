from typing import Any

from psycopg_pool import AsyncConnectionPool

COLUMNS = "grant_id::text, requester_id, system, role, connector, binding, principal, granted_at, expires_at"
KEYS = ("grant_id", "requester_id", "system", "role", "connector", "binding", "principal")
LIVE = "revoked_at IS NULL AND (expires_at IS NULL OR expires_at > now())"


def _iso(value: Any) -> str | None:
    return value.isoformat() if value is not None else None


def _grant(row: tuple) -> dict[str, Any]:
    return {**dict(zip(KEYS, row[:7], strict=True)), "granted_at": _iso(row[7]), "expires_at": _iso(row[8])}


class PostgresAccessGrants:
    def __init__(self, pool: AsyncConnectionPool) -> None:
        self._pool = pool

    async def live(self) -> list[dict[str, Any]]:
        async with self._pool.connection() as conn:
            rows = await (
                await conn.execute(f"SELECT {COLUMNS} FROM access_grants WHERE {LIVE} ORDER BY granted_at DESC")
            ).fetchall()
        return [_grant(row) for row in rows]

    async def find(self, grant_id: str) -> dict[str, Any] | None:
        async with self._pool.connection() as conn:
            row = await (
                await conn.execute(
                    f"SELECT {COLUMNS}, revoked_at, {LIVE} FROM access_grants WHERE grant_id::text = %s", (grant_id,)
                )
            ).fetchone()
        return {**_grant(row), "revoked_at": _iso(row[9]), "live": row[10]} if row else None
