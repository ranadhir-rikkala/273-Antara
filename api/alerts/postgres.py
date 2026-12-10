from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from datetime import datetime
from typing import Any

from psycopg import AsyncConnection
from psycopg.types.json import Jsonb
from psycopg_pool import AsyncConnectionPool

from api.alerts.models import Alert, Contact, Event, Signal
from notify.models import Delivery

ALERT_COLUMNS = (
    "alert_id, fingerprint, name, status, severity, starts_at, fired_at, last_seen_at, ends_at, rule_id, summary, "
    "description, system, source_url, labels, fire_count, acked_by, acked_at, assignee, silenced_until, silenced_by, "
    "incident_id::text"
)
CONTACT_COLUMNS = "contact_id, channel, target, label, min_severity, enabled"


def _alert(row: Sequence[Any] | None) -> Alert | None:
    return None if row is None else Alert(*row)


async def _enqueue(conn: AsyncConnection, deliveries: Sequence[Delivery]) -> int:
    added = 0
    for delivery in deliveries:
        cursor = await conn.execute(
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


class PostgresAlertWorkspace:
    def __init__(self, conn: AsyncConnection) -> None:
        self._conn = conn

    async def _one(self, sql: str, values: tuple[Any, ...]) -> Alert | None:
        return _alert(await (await self._conn.execute(sql, values)).fetchone())

    async def find(self, fingerprint: str) -> Alert | None:
        return await self._one(f"SELECT {ALERT_COLUMNS} FROM alerts WHERE fingerprint = %s FOR UPDATE", (fingerprint,))

    async def get(self, alert_id: int) -> Alert | None:
        return await self._one(f"SELECT {ALERT_COLUMNS} FROM alerts WHERE alert_id = %s FOR UPDATE", (alert_id,))

    async def insert(self, signal: Signal, now: datetime) -> Alert:
        alert = await self._one(
            "INSERT INTO alerts (fingerprint, name, status, severity, starts_at, ends_at, rule_id, summary, "
            "description, system, source_url, labels, fired_at, last_seen_at, updated_at) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) "
            f"RETURNING {ALERT_COLUMNS}",
            (
                signal.fingerprint,
                signal.name,
                signal.status,
                signal.severity,
                signal.starts_at,
                signal.ends_at,
                signal.rule_id,
                signal.summary,
                signal.description,
                signal.system,
                signal.source_url,
                Jsonb(signal.labels),
                now,
                now,
                now,
            ),
        )
        assert alert is not None
        return alert

    async def save(self, alert: Alert) -> None:
        await self._conn.execute(
            "UPDATE alerts SET name = %s, status = %s, severity = %s, starts_at = %s, fired_at = %s, "
            "last_seen_at = %s, ends_at = %s, rule_id = %s, summary = %s, description = %s, system = %s, "
            "source_url = %s, labels = %s, fire_count = %s, acked_by = %s, acked_at = %s, assignee = %s, "
            "silenced_until = %s, silenced_by = %s, incident_id = %s, updated_at = now() WHERE alert_id = %s",
            (
                alert.name,
                alert.status,
                alert.severity,
                alert.starts_at,
                alert.fired_at,
                alert.last_seen_at,
                alert.ends_at,
                alert.rule_id,
                alert.summary,
                alert.description,
                alert.system,
                alert.source_url,
                Jsonb(alert.labels),
                alert.fire_count,
                alert.acked_by,
                alert.acked_at,
                alert.assignee,
                alert.silenced_until,
                alert.silenced_by,
                alert.incident_id,
                alert.alert_id,
            ),
        )

    async def event(self, alert_id: int, kind: str, actor: str, detail: str) -> None:
        await self._conn.execute(
            "INSERT INTO alert_events (alert_id, kind, actor, detail) VALUES (%s, %s, %s, %s)",
            (alert_id, kind, actor, detail),
        )

    async def enqueue(self, deliveries: Sequence[Delivery]) -> int:
        return await _enqueue(self._conn, deliveries)

    async def incident_is_open(self, incident_id: str) -> bool:
        row = await (
            await self._conn.execute("SELECT status FROM incidents WHERE incident_id::text = %s", (incident_id,))
        ).fetchone()
        return row is not None and row[0] == "OPEN"

    async def open_incident_for(self, system: str) -> str | None:
        row = await (
            await self._conn.execute(
                "SELECT incident_id::text FROM incidents WHERE status = 'OPEN' AND system = %s "
                "ORDER BY updated_at DESC LIMIT 1",
                (system,),
            )
        ).fetchone()
        return None if row is None else row[0]

    async def open_incident(self, title: str, system: str) -> str:
        row = await (
            await self._conn.execute(
                "INSERT INTO incidents (title, system) VALUES (%s, %s) RETURNING incident_id::text", (title, system)
            )
        ).fetchone()
        assert row is not None
        return row[0]

    async def audit(self, actor: str, action: str, detail: dict[str, Any]) -> None:
        await self._conn.execute(
            "INSERT INTO audit_log (actor_id, action, detail) VALUES (%s, %s, %s)", (actor, action, Jsonb(detail))
        )


class PostgresAlertDesk:
    def __init__(self, pool: AsyncConnectionPool) -> None:
        self._pool = pool

    @asynccontextmanager
    async def begin(self) -> AsyncIterator[PostgresAlertWorkspace]:
        async with self._pool.connection() as conn, conn.transaction():
            yield PostgresAlertWorkspace(conn)

    async def recent(self, since: datetime, limit: int) -> list[Alert]:
        async with self._pool.connection() as conn:
            rows = await (
                await conn.execute(
                    f"SELECT {ALERT_COLUMNS} FROM alerts WHERE status = 'firing' OR last_seen_at >= %s "
                    "ORDER BY last_seen_at DESC LIMIT %s",
                    (since, limit),
                )
            ).fetchall()
        return [Alert(*row) for row in rows]

    async def alert(self, alert_id: int) -> Alert | None:
        async with self._pool.connection() as conn:
            row = await (
                await conn.execute(f"SELECT {ALERT_COLUMNS} FROM alerts WHERE alert_id = %s", (alert_id,))
            ).fetchone()
        return _alert(row)

    async def events(self, alert_id: int) -> list[Event]:
        async with self._pool.connection() as conn:
            rows = await (
                await conn.execute(
                    "SELECT kind, actor, detail, created_at FROM alert_events WHERE alert_id = %s "
                    "ORDER BY created_at, event_id",
                    (alert_id,),
                )
            ).fetchall()
        return [Event(*row) for row in rows]


class PostgresOnCallBook:
    def __init__(self, pool: AsyncConnectionPool) -> None:
        self._pool = pool

    async def contacts(self) -> list[Contact]:
        async with self._pool.connection() as conn:
            rows = await (
                await conn.execute(f"SELECT {CONTACT_COLUMNS} FROM oncall_contacts ORDER BY contact_id")
            ).fetchall()
        return [Contact(*row) for row in rows]

    async def add(self, channel: str, target: str, label: str, min_severity: str, actor: str) -> Contact | None:
        async with self._pool.connection() as conn:
            row = await (
                await conn.execute(
                    "INSERT INTO oncall_contacts (channel, target, label, min_severity, created_by) "
                    "VALUES (%s, %s, %s, %s, %s) ON CONFLICT (channel, target) DO NOTHING "
                    f"RETURNING {CONTACT_COLUMNS}",
                    (channel, target, label, min_severity, actor),
                )
            ).fetchone()
        return None if row is None else Contact(*row)

    async def change(self, contact_id: int, min_severity: str | None, enabled: bool | None) -> Contact | None:
        async with self._pool.connection() as conn:
            row = await (
                await conn.execute(
                    "UPDATE oncall_contacts SET min_severity = coalesce(%s, min_severity), "
                    f"enabled = coalesce(%s, enabled) WHERE contact_id = %s RETURNING {CONTACT_COLUMNS}",
                    (min_severity, enabled, contact_id),
                )
            ).fetchone()
        return None if row is None else Contact(*row)

    async def remove(self, contact_id: int) -> bool:
        async with self._pool.connection() as conn:
            cursor = await conn.execute("DELETE FROM oncall_contacts WHERE contact_id = %s", (contact_id,))
            return cursor.rowcount == 1

    async def enqueue(self, deliveries: Sequence[Delivery]) -> int:
        async with self._pool.connection() as conn:
            return await _enqueue(conn, deliveries)
