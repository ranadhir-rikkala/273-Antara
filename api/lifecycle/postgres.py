from collections.abc import Sequence
from typing import Any

from psycopg.types.json import Jsonb
from psycopg_pool import AsyncConnectionPool

from api.directory.postgres import PostgresDirectory
from common.models import BirthrightPolicy, DirectoryEntry
from common.resources import PostgresResources

LIVE = "revoked_at IS NULL AND (expires_at IS NULL OR expires_at > now())"
APPROVAL_COLUMNS = "approval_id::text, run_id, requester_id, approver_id, approver_group, system, role"
APPROVAL_KEYS = ("approval_id", "run_id", "requester_id", "approver_id", "approver_group", "system", "role")
EVENT_COLUMNS = "event_id::text, user_id, kind, status, actor_id, source, reason, summary, created_at, finished_at"
EVENT_KEYS = ("event_id", "user_id", "kind", "status", "actor_id", "source", "reason", "summary")
CANCELLER = "lifecycle"


def _iso(value: Any) -> str | None:
    return value.isoformat() if value is not None else None


def _event(row: tuple) -> dict[str, Any]:
    return {**dict(zip(EVENT_KEYS, row[:8], strict=True)), "created_at": _iso(row[8]), "finished_at": _iso(row[9])}


class PostgresBirthrights:
    def __init__(self, pool: AsyncConnectionPool) -> None:
        self._pool = pool

    async def all(self) -> list[BirthrightPolicy]:
        async with self._pool.connection() as conn:
            rows = await (
                await conn.execute(
                    "SELECT policy_id, resource_id, role, department, group_name, description "
                    "FROM birthright_policies ORDER BY department, group_name, policy_id"
                )
            ).fetchall()
        return [BirthrightPolicy(*row) for row in rows]


class PostgresPeopleStore(PostgresDirectory):
    async def add(self, entry: DirectoryEntry) -> bool:
        async with self._pool.connection() as conn:
            row = await (
                await conn.execute(
                    "INSERT INTO directory_users (user_id, display_name, title, department, manager_id, groups, "
                    "source, active, cloud_principal) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s) "
                    "ON CONFLICT (user_id) DO NOTHING RETURNING user_id",
                    (
                        entry.user_id,
                        entry.display_name,
                        entry.title,
                        entry.department,
                        entry.manager_id,
                        sorted(entry.groups),
                        entry.source,
                        entry.active,
                        entry.cloud_principal,
                    ),
                )
            ).fetchone()
        return row is not None

    async def save(self, entry: DirectoryEntry) -> None:
        async with self._pool.connection() as conn:
            await conn.execute(
                "UPDATE directory_users SET display_name = %s, title = %s, department = %s, manager_id = %s, "
                "groups = %s, active = %s, cloud_principal = %s, updated_at = now() WHERE user_id = %s",
                (
                    entry.display_name,
                    entry.title,
                    entry.department,
                    entry.manager_id,
                    sorted(entry.groups),
                    entry.active,
                    entry.cloud_principal,
                    entry.user_id,
                ),
            )

    async def deactivate(self, user_id: str) -> bool:
        async with self._pool.connection() as conn:
            row = await (
                await conn.execute(
                    "UPDATE directory_users SET active = false, updated_at = now() "
                    "WHERE user_id = %s AND active RETURNING user_id",
                    (user_id,),
                )
            ).fetchone()
        return row is not None

    async def reassign_reports(self, manager_id: str, to_id: str | None) -> list[str]:
        async with self._pool.connection() as conn:
            rows = await (
                await conn.execute(
                    "UPDATE directory_users SET manager_id = %s, updated_at = now() "
                    "WHERE manager_id = %s AND user_id IS DISTINCT FROM %s RETURNING user_id",
                    (to_id, manager_id, to_id),
                )
            ).fetchall()
        return sorted(row[0] for row in rows)


class PostgresOwnedResources(PostgresResources):
    async def reassign_owner(self, owner_id: str, to_id: str) -> list[str]:
        async with self._pool.connection() as conn:
            rows = await (
                await conn.execute(
                    "UPDATE resources SET owner_id = %s WHERE owner_id = %s AND owner_id <> '' RETURNING name",
                    (to_id, owner_id),
                )
            ).fetchall()
        return sorted(row[0] for row in rows)


class PostgresLiveGrants:
    def __init__(self, pool: AsyncConnectionPool) -> None:
        self._pool = pool

    async def live_for(self, user_id: str) -> list[dict[str, Any]]:
        async with self._pool.connection() as conn:
            rows = await (
                await conn.execute(
                    f"SELECT grant_id::text, requester_id, system, role, connector FROM access_grants "
                    f"WHERE requester_id = %s AND {LIVE} ORDER BY granted_at, system",
                    (user_id,),
                )
            ).fetchall()
        return [
            dict(zip(("grant_id", "requester_id", "system", "role", "connector"), row, strict=True)) for row in rows
        ]


class PostgresLifecycleApprovals:
    def __init__(self, pool: AsyncConnectionPool) -> None:
        self._pool = pool

    async def _pending(self, column: str, user_id: str) -> list[dict[str, Any]]:
        async with self._pool.connection() as conn:
            rows = await (
                await conn.execute(
                    f"SELECT {APPROVAL_COLUMNS} FROM approvals WHERE {column} = %s AND status = 'PENDING' "
                    "ORDER BY created_at",
                    (user_id,),
                )
            ).fetchall()
        return [dict(zip(APPROVAL_KEYS, row, strict=True)) for row in rows]

    async def requested_by(self, user_id: str) -> list[dict[str, Any]]:
        return await self._pending("requester_id", user_id)

    async def owed_by(self, user_id: str) -> list[dict[str, Any]]:
        return await self._pending("approver_id", user_id)

    async def cancel(self, user_id: str, note: str) -> list[str]:
        async with self._pool.connection() as conn:
            await conn.execute(
                "UPDATE approvals SET status = 'CANCELLED', decided_by = %s, decided_at = now(), decision_note = %s "
                "WHERE requester_id = %s AND status = 'PENDING'",
                (CANCELLER, note, user_id),
            )
            rows = await (
                await conn.execute(
                    "SELECT run_id FROM approvals WHERE requester_id = %s AND status = 'CANCELLED' "
                    "AND decided_by = %s AND run_id IS NOT NULL ORDER BY created_at",
                    (user_id, CANCELLER),
                )
            ).fetchall()
        return [row[0] for row in rows]

    async def reroute(self, approval_ids: Sequence[str], approver_id: str | None, approver_group: str) -> int:
        async with self._pool.connection() as conn:
            cursor = await conn.execute(
                "UPDATE approvals SET approver_id = %s, approver_group = %s "
                "WHERE approval_id::text = ANY(%s) AND status = 'PENDING'",
                (approver_id, approver_group, list(approval_ids)),
            )
            await conn.execute(
                "UPDATE approval_steps SET approver_id = %s, approver_group = %s "
                "WHERE request_id = ANY(%s) AND status = 'PENDING'",
                (approver_id, approver_group, list(approval_ids)),
            )
        return cursor.rowcount


class PostgresLifecycleEvents:
    def __init__(self, pool: AsyncConnectionPool) -> None:
        self._pool = pool

    async def open(
        self, user_id: str, kind: str, actor_id: str, source: str, reason: str, summary: dict[str, Any]
    ) -> str:
        async with self._pool.connection() as conn:
            row = await (
                await conn.execute(
                    "INSERT INTO lifecycle_events (user_id, kind, actor_id, source, reason, summary) "
                    "VALUES (%s, %s, %s, %s, %s, %s) RETURNING event_id::text",
                    (user_id, kind, actor_id, source, reason, Jsonb(summary)),
                )
            ).fetchone()
        return row[0]

    async def step(self, event_id: str, key: str, title: str, detail: dict[str, Any]) -> None:
        async with self._pool.connection() as conn:
            await conn.execute(
                "INSERT INTO lifecycle_steps (event_id, step_key, title, detail) VALUES (%s, %s, %s, %s) "
                "ON CONFLICT (event_id, step_key) DO NOTHING",
                (event_id, key, title, Jsonb(detail)),
            )

    async def finish(self, event_id: str, status: str, summary: dict[str, Any]) -> None:
        async with self._pool.connection() as conn:
            await conn.execute(
                "UPDATE lifecycle_events SET status = %s, summary = summary || %s, "
                "finished_at = COALESCE(finished_at, now()) WHERE event_id = %s",
                (status, Jsonb({"result": summary}), event_id),
            )

    async def recent(self, limit: int) -> list[dict[str, Any]]:
        async with self._pool.connection() as conn:
            rows = await (
                await conn.execute(
                    f"SELECT {EVENT_COLUMNS} FROM lifecycle_events ORDER BY created_at DESC LIMIT %s", (limit,)
                )
            ).fetchall()
        return [_event(row) for row in rows]

    async def of(self, user_id: str) -> list[dict[str, Any]]:
        async with self._pool.connection() as conn:
            rows = await (
                await conn.execute(
                    f"SELECT {EVENT_COLUMNS} FROM lifecycle_events WHERE user_id = %s ORDER BY created_at DESC",
                    (user_id,),
                )
            ).fetchall()
            steps = await (
                await conn.execute(
                    "SELECT s.event_id::text, s.step_key, s.title, s.detail, s.created_at FROM lifecycle_steps s "
                    "JOIN lifecycle_events e ON e.event_id = s.event_id WHERE e.user_id = %s ORDER BY s.created_at",
                    (user_id,),
                )
            ).fetchall()
        by_event: dict[str, list[dict[str, Any]]] = {}
        for event_id, key, title, detail, created in steps:
            by_event.setdefault(event_id, []).append(
                {"key": key, "title": title, "detail": detail, "created_at": _iso(created)}
            )
        return [{**_event(row), "steps": by_event.get(row[0], [])} for row in rows]
