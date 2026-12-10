from typing import Any

from psycopg_pool import AsyncConnectionPool

KEYS = ("delegator_id", "delegate_id", "reason", "starts_at", "ends_at")
COLUMNS = ", ".join(KEYS)
ACTIVE = "starts_at <= now() AND ends_at > now()"


def _entry(row: tuple) -> dict[str, Any]:
    return {
        key: value.isoformat() if hasattr(value, "isoformat") else value for key, value in zip(KEYS, row, strict=True)
    }


class PostgresDelegationBook:
    def __init__(self, pool: AsyncConnectionPool) -> None:
        self._pool = pool

    async def current(self, delegator_id: str) -> dict[str, Any] | None:
        async with self._pool.connection() as conn:
            row = await (
                await conn.execute(
                    f"SELECT {COLUMNS} FROM approval_delegations WHERE delegator_id = %s AND {ACTIVE}",
                    (delegator_id,),
                )
            ).fetchone()
        return _entry(row) if row else None

    async def acting_for(self, delegate_id: str) -> list[dict[str, Any]]:
        async with self._pool.connection() as conn:
            rows = await (
                await conn.execute(
                    f"SELECT {COLUMNS} FROM approval_delegations WHERE delegate_id = %s AND {ACTIVE} "
                    "ORDER BY delegator_id",
                    (delegate_id,),
                )
            ).fetchall()
        return [_entry(row) for row in rows]

    async def hand_over(self, delegator_id: str, delegate_id: str, reason: str, days: int) -> dict[str, Any]:
        async with self._pool.connection() as conn:
            row = await (
                await conn.execute(
                    "INSERT INTO approval_delegations (delegator_id, delegate_id, reason, starts_at, ends_at) "
                    "VALUES (%s, %s, %s, now(), now() + make_interval(days => %s)) "
                    "ON CONFLICT (delegator_id) DO UPDATE SET delegate_id = EXCLUDED.delegate_id, "
                    "reason = EXCLUDED.reason, starts_at = EXCLUDED.starts_at, ends_at = EXCLUDED.ends_at "
                    f"RETURNING {COLUMNS}",
                    (delegator_id, delegate_id, reason, days),
                )
            ).fetchone()
        return _entry(row)

    async def end(self, delegator_id: str) -> bool:
        async with self._pool.connection() as conn:
            cursor = await conn.execute(
                f"DELETE FROM approval_delegations WHERE delegator_id = %s AND {ACTIVE}", (delegator_id,)
            )
        return cursor.rowcount > 0
