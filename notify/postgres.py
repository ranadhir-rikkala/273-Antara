from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from typing import Any

from psycopg import AsyncConnection
from psycopg.types.json import Jsonb
from psycopg_pool import AsyncConnectionPool

from notify.models import Delivery, Notice, Outgoing, Person, Preferences

GAVE_UP = "Gave up: the last attempt never reported back before its lease ran out"
FENCE = "WHERE delivery_id = %s AND claimed_by = %s AND status = 'PENDING'"


class PostgresOutboxBatch:
    def __init__(self, conn: AsyncConnection) -> None:
        self._conn = conn

    async def claim(self, limit: int) -> list[Notice]:
        rows = await (
            await self._conn.execute(
                "SELECT notification_id, user_id, kind, title, body, link, created_at FROM notifications "
                "WHERE fanned_out_at IS NULL ORDER BY notification_id LIMIT %s FOR UPDATE SKIP LOCKED",
                (limit,),
            )
        ).fetchall()
        return [Notice(*row) for row in rows]

    async def people(self, user_ids: Sequence[str]) -> dict[str, Person]:
        rows = await (
            await self._conn.execute(
                "SELECT user_id, display_name, email, active FROM directory_users WHERE user_id = ANY(%s)",
                (list(user_ids),),
            )
        ).fetchall()
        return {row[0]: Person(*row) for row in rows}

    async def preferences(self, user_ids: Sequence[str]) -> dict[str, Preferences]:
        rows = await (
            await self._conn.execute(
                "SELECT user_id, category, channel, enabled FROM notification_preferences WHERE user_id = ANY(%s)",
                (list(user_ids),),
            )
        ).fetchall()
        found: dict[str, Preferences] = {}
        for user_id, category, channel, enabled in rows:
            found.setdefault(user_id, {})[(category, channel)] = enabled
        return found

    async def add(self, deliveries: Sequence[Delivery]) -> int:
        added = 0
        for delivery in deliveries:
            cursor = await self._conn.execute(
                "INSERT INTO deliveries (notification_id, dedupe_key, channel, target, category, title, payload) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s) ON CONFLICT (channel, target, dedupe_key) DO NOTHING",
                (
                    delivery.notification_id,
                    delivery.dedupe_key,
                    delivery.channel,
                    delivery.target,
                    delivery.category,
                    delivery.title,
                    Jsonb(delivery.payload),
                ),
            )
            added += cursor.rowcount
        return added

    async def done(self, notification_ids: Sequence[int]) -> None:
        await self._conn.execute(
            "UPDATE notifications SET fanned_out_at = now() WHERE notification_id = ANY(%s)", (list(notification_ids),)
        )


class PostgresOutbox:
    def __init__(self, pool: AsyncConnectionPool) -> None:
        self._pool = pool

    @asynccontextmanager
    async def begin(self) -> AsyncIterator[PostgresOutboxBatch]:
        async with self._pool.connection() as conn, conn.transaction():
            yield PostgresOutboxBatch(conn)


class PostgresDeliveryQueue:
    def __init__(self, pool: AsyncConnectionPool) -> None:
        self._pool = pool

    async def claim(self, replica: str, limit: int, lease_seconds: float, max_attempts: int) -> list[Outgoing]:
        async with self._pool.connection() as conn, conn.transaction():
            await conn.execute(
                "UPDATE deliveries SET status = 'FAILED', claimed_until = NULL, last_error = %s "
                "WHERE status = 'PENDING' AND attempts >= %s AND claimed_until < now()",
                (GAVE_UP, max_attempts),
            )
            rows = await (
                await conn.execute(
                    "UPDATE deliveries SET attempts = attempts + 1, claimed_by = %s, "
                    "claimed_until = now() + make_interval(secs => %s) "
                    "WHERE delivery_id IN (SELECT delivery_id FROM deliveries WHERE status = 'PENDING' "
                    "AND next_attempt_at <= now() AND (claimed_until IS NULL OR claimed_until < now()) "
                    "AND attempts < %s ORDER BY next_attempt_at, delivery_id LIMIT %s FOR UPDATE SKIP LOCKED) "
                    "RETURNING delivery_id, channel, target, attempts, payload",
                    (replica, lease_seconds, max_attempts, limit),
                )
            ).fetchall()
        return sorted((Outgoing(*row) for row in rows), key=lambda item: item.delivery_id)

    async def _finish(self, assignments: str, values: tuple[Any, ...], delivery_id: int, replica: str) -> bool:
        async with self._pool.connection() as conn:
            cursor = await conn.execute(
                f"UPDATE deliveries SET {assignments}, claimed_until = NULL {FENCE}", (*values, delivery_id, replica)
            )
            return cursor.rowcount == 1

    async def sent(self, delivery_id: int, replica: str, receipt: dict[str, Any]) -> bool:
        return await self._finish(
            "status = 'SENT', sent_at = now(), receipt = %s, last_error = NULL", (Jsonb(receipt),), delivery_id, replica
        )

    async def retry(self, delivery_id: int, replica: str, delay_seconds: float, error: str) -> bool:
        return await self._finish(
            "next_attempt_at = now() + make_interval(secs => %s), last_error = %s",
            (delay_seconds, error),
            delivery_id,
            replica,
        )

    async def fail(self, delivery_id: int, replica: str, error: str) -> bool:
        return await self._finish("status = 'FAILED', last_error = %s", (error,), delivery_id, replica)

    async def skip(self, delivery_id: int, replica: str, reason: str) -> bool:
        return await self._finish("status = 'SKIPPED', last_error = %s", (reason,), delivery_id, replica)


class PostgresReplicas:
    def __init__(self, pool: AsyncConnectionPool) -> None:
        self._pool = pool

    async def beat(self, replica: str, host: str, channels: dict[str, Any]) -> None:
        async with self._pool.connection() as conn:
            await conn.execute(
                "INSERT INTO notifier_replicas (replica_id, host, channels) VALUES (%s, %s, %s) "
                "ON CONFLICT (replica_id) DO UPDATE SET host = EXCLUDED.host, channels = EXCLUDED.channels, "
                "last_seen = now()",
                (replica, host, Jsonb(channels)),
            )
            await conn.execute("DELETE FROM notifier_replicas WHERE last_seen < now() - interval '1 day'")
