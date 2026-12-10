from typing import Any

from psycopg_pool import AsyncConnectionPool

LIVE_COLUMNS = ("grant_id", "system", "role", "connector", "binding", "principal")


class PostgresGrants:
    def __init__(self, pool: AsyncConnectionPool) -> None:
        self._pool = pool

    async def live_for(self, user_id: str) -> list[dict[str, Any]]:
        async with self._pool.connection() as conn:
            rows = await (
                await conn.execute(
                    "SELECT grant_id::text, system, role, connector, binding, principal, granted_at, expires_at, "
                    "verified_at, verified_live "
                    "FROM access_grants WHERE requester_id = %s AND revoked_at IS NULL "
                    "AND (expires_at IS NULL OR expires_at > now()) ORDER BY granted_at DESC",
                    (user_id,),
                )
            ).fetchall()
        return [
            {
                **dict(zip(LIVE_COLUMNS, row[:6], strict=True)),
                "granted_at": row[6].isoformat(),
                "expires_at": row[7].isoformat() if row[7] else None,
                "checked_at": row[8].isoformat() if row[8] else None,
                "checked_live": row[9],
            }
            for row in rows
        ]

    async def owner_of(self, grant_id: str) -> str | None:
        async with self._pool.connection() as conn:
            row = await (
                await conn.execute("SELECT requester_id FROM access_grants WHERE grant_id::text = %s", (grant_id,))
            ).fetchone()
        return row[0] if row else None
