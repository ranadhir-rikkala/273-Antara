from collections.abc import Sequence
from datetime import datetime
from typing import Any

from psycopg.types.json import Jsonb
from psycopg_pool import AsyncConnectionPool

from notify.models import Delivery, Person, Preferences

LOG_COLUMNS = (
    "delivery_id",
    "notification_id",
    "channel",
    "target",
    "category",
    "title",
    "status",
    "attempts",
    "last_error",
    "claimed_by",
    "in_flight",
    "created_at",
    "next_attempt_at",
    "sent_at",
)
PREVIEW_COLUMNS = ("delivery_id", "target", "category", "title", "status", "payload", "created_at")


def _iso(value: Any) -> Any:
    return value.isoformat() if isinstance(value, datetime) else value


def _row(columns: Sequence[str], row: Sequence[Any]) -> dict[str, Any]:
    return {column: _iso(value) for column, value in zip(columns, row, strict=True)}


class PostgresDeliveryLog:
    def __init__(self, pool: AsyncConnectionPool) -> None:
        self._pool = pool

    async def recent(self, status: str | None, channel: str | None, limit: int) -> list[dict[str, Any]]:
        async with self._pool.connection() as conn:
            rows = await (
                await conn.execute(
                    "SELECT delivery_id, notification_id, channel, target, category, title, status, attempts, "
                    "last_error, claimed_by, coalesce(claimed_until > now(), false), created_at, next_attempt_at, "
                    "sent_at FROM deliveries WHERE (%s::text IS NULL OR status = %s) "
                    "AND (%s::text IS NULL OR channel = %s) ORDER BY created_at DESC, delivery_id DESC LIMIT %s",
                    (status, status, channel, channel, limit),
                )
            ).fetchall()
        return [_row(LOG_COLUMNS, row) for row in rows]

    async def stats(self, hours: int) -> dict[str, dict[str, Any]]:
        window = (hours,)
        async with self._pool.connection() as conn:
            counts = await (
                await conn.execute(
                    "SELECT channel, status, count(*) FROM deliveries "
                    "WHERE created_at > now() - make_interval(hours => %s) GROUP BY channel, status",
                    window,
                )
            ).fetchall()
            sent = await (
                await conn.execute("SELECT channel, max(sent_at) FROM deliveries WHERE sent_at IS NOT NULL GROUP BY 1")
            ).fetchall()
            errors = await (
                await conn.execute(
                    "SELECT DISTINCT ON (channel) channel, last_error FROM deliveries "
                    "WHERE last_error IS NOT NULL AND created_at > now() - make_interval(hours => %s) "
                    "ORDER BY channel, created_at DESC, delivery_id DESC",
                    window,
                )
            ).fetchall()
        found: dict[str, dict[str, Any]] = {}
        for channel, status, count in counts:
            found.setdefault(channel, {})[status] = count
        for channel, last_sent in sent:
            found.setdefault(channel, {})["last_sent_at"] = _iso(last_sent)
        for channel, error in errors:
            found.setdefault(channel, {})["last_error"] = error
        return found

    async def previews(self, limit: int) -> list[dict[str, Any]]:
        async with self._pool.connection() as conn:
            rows = await (
                await conn.execute(
                    "SELECT delivery_id, target, category, title, status, payload, created_at FROM deliveries "
                    "WHERE channel = 'preview' ORDER BY created_at DESC, delivery_id DESC LIMIT %s",
                    (limit,),
                )
            ).fetchall()
        return [_row(PREVIEW_COLUMNS, row) for row in rows]

    async def enqueue(self, delivery: Delivery) -> int:
        async with self._pool.connection() as conn:
            row = await (
                await conn.execute(
                    "INSERT INTO deliveries (notification_id, dedupe_key, channel, target, category, title, payload) "
                    "VALUES (%s, %s, %s, %s, %s, %s, %s) RETURNING delivery_id",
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
            ).fetchone()
        return row[0]

    async def redrive(self, delivery_id: int) -> bool:
        async with self._pool.connection() as conn:
            cursor = await conn.execute(
                "UPDATE deliveries SET status = 'PENDING', attempts = 0, next_attempt_at = now(), claimed_until = NULL "
                "WHERE delivery_id = %s AND status IN ('FAILED', 'SKIPPED')",
                (delivery_id,),
            )
            return cursor.rowcount == 1


class PostgresDispatchers:
    def __init__(self, pool: AsyncConnectionPool) -> None:
        self._pool = pool

    async def live(self, within_seconds: int) -> list[dict[str, Any]]:
        async with self._pool.connection() as conn:
            rows = await (
                await conn.execute(
                    "SELECT replica_id, host, channels, started_at, last_seen FROM notifier_replicas "
                    "WHERE last_seen > now() - make_interval(secs => %s) ORDER BY last_seen DESC",
                    (within_seconds,),
                )
            ).fetchall()
        return [_row(("replica_id", "host", "channels", "started_at", "last_seen"), row) for row in rows]


class PostgresPreferences:
    def __init__(self, pool: AsyncConnectionPool) -> None:
        self._pool = pool

    async def get(self, user_id: str) -> Preferences:
        async with self._pool.connection() as conn:
            rows = await (
                await conn.execute(
                    "SELECT category, channel, enabled FROM notification_preferences WHERE user_id = %s", (user_id,)
                )
            ).fetchall()
        return {(category, channel): enabled for category, channel, enabled in rows}

    async def put(self, user_id: str, changes: Sequence[tuple[str, str, bool]]) -> None:
        async with self._pool.connection() as conn, conn.transaction():
            for category, channel, enabled in changes:
                await conn.execute(
                    "INSERT INTO notification_preferences (user_id, category, channel, enabled) "
                    "VALUES (%s, %s, %s, %s) ON CONFLICT (user_id, category, channel) "
                    "DO UPDATE SET enabled = EXCLUDED.enabled, updated_at = now()",
                    (user_id, category, channel, enabled),
                )


class PostgresContacts:
    def __init__(self, pool: AsyncConnectionPool) -> None:
        self._pool = pool

    async def contact(self, user_id: str) -> Person | None:
        async with self._pool.connection() as conn:
            row = await (
                await conn.execute(
                    "SELECT user_id, display_name, email, active FROM directory_users WHERE user_id = %s", (user_id,)
                )
            ).fetchone()
        return Person(*row) if row else None
