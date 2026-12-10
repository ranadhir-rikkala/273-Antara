import time
from collections.abc import Callable, Sequence
from typing import Any

from psycopg.types.json import Jsonb
from psycopg_pool import AsyncConnectionPool

from agent.postgres import PostgresApprovalChains
from api.directory.ports import Directory
from common.approval_chains import chain_views, record_step
from common.models import ApprovalChain, DirectoryEntry, RoleChange, StepPlan

ENTRY_COLUMNS = "user_id, display_name, title, department, manager_id, groups, source, active, cloud_principal"
CHANGE_COLUMNS = (
    "change_id::text, user_id, add_groups, remove_groups, reason, requested_by, status, decided_by, "
    "created_at, decided_at"
)


def _entry(row: tuple) -> DirectoryEntry:
    user_id, name, title, department, manager_id, groups, source, active, principal = row
    return DirectoryEntry(user_id, name, title, department, manager_id, sorted(groups), source, active, principal)


def _stamp(value: Any) -> str | None:
    return value.isoformat() if value else None


def _change(row: tuple) -> RoleChange:
    change_id, user_id, add, remove, reason, requested_by, status, decided_by, created, decided = row
    return RoleChange(
        change_id,
        user_id,
        list(add),
        list(remove),
        reason,
        requested_by,
        status,
        decided_by,
        _stamp(created),
        _stamp(decided),
    )


class PostgresDirectory:
    def __init__(self, pool: AsyncConnectionPool) -> None:
        self._pool = pool

    async def get(self, user_id: str) -> DirectoryEntry | None:
        async with self._pool.connection() as conn:
            row = await (
                await conn.execute(f"SELECT {ENTRY_COLUMNS} FROM directory_users WHERE user_id = %s", (user_id,))
            ).fetchone()
        return _entry(row) if row else None

    async def all(self) -> list[DirectoryEntry]:
        async with self._pool.connection() as conn:
            rows = await (
                await conn.execute(f"SELECT {ENTRY_COLUMNS} FROM directory_users ORDER BY department, display_name")
            ).fetchall()
        return [_entry(row) for row in rows]


class CachedDirectory:
    def __init__(self, inner: Directory, ttl_seconds: float = 5, clock: Callable[[], float] = time.monotonic) -> None:
        self._inner = inner
        self._ttl = ttl_seconds
        self._clock = clock
        self._cache: dict[str, tuple[float, DirectoryEntry | None]] = {}

    async def get(self, user_id: str) -> DirectoryEntry | None:
        now = self._clock()
        cached = self._cache.get(user_id)
        if cached and cached[0] > now:
            return cached[1]
        entry = await self._inner.get(user_id)
        self._cache[user_id] = (now + self._ttl, entry)
        return entry

    async def all(self) -> list[DirectoryEntry]:
        return await self._inner.all()


class PostgresRoleChanges:
    def __init__(self, pool: AsyncConnectionPool) -> None:
        self._pool = pool

    async def create(self, user_id: str, add: list[str], remove: list[str], reason: str, requested_by: str) -> str:
        async with self._pool.connection() as conn:
            row = await (
                await conn.execute(
                    "INSERT INTO role_changes (user_id, add_groups, remove_groups, reason, requested_by, status) "
                    "VALUES (%s, %s, %s, %s, %s, 'PENDING') RETURNING change_id::text",
                    (user_id, add, remove, reason, requested_by),
                )
            ).fetchone()
            detail = {"change_id": row[0], "user_id": user_id, "add": add, "remove": remove, "reason": reason}
            await conn.execute(
                "INSERT INTO audit_log (actor_id, action, detail) VALUES (%s, 'directory.role-change-requested', %s)",
                (requested_by, Jsonb(detail)),
            )
        return row[0]

    async def get(self, change_id: str) -> RoleChange | None:
        async with self._pool.connection() as conn:
            row = await (
                await conn.execute(
                    f"SELECT {CHANGE_COLUMNS} FROM role_changes WHERE change_id::text = %s", (change_id,)
                )
            ).fetchone()
        return _change(row) if row else None

    async def pending_for(self, user_id: str) -> RoleChange | None:
        async with self._pool.connection() as conn:
            row = await (
                await conn.execute(
                    f"SELECT {CHANGE_COLUMNS} FROM role_changes WHERE user_id = %s AND status = 'PENDING' LIMIT 1",
                    (user_id,),
                )
            ).fetchone()
        return _change(row) if row else None

    async def recent(self, limit: int) -> list[RoleChange]:
        async with self._pool.connection() as conn:
            rows = await (
                await conn.execute(
                    f"SELECT {CHANGE_COLUMNS} FROM role_changes ORDER BY created_at DESC LIMIT %s", (limit,)
                )
            ).fetchall()
        return [_change(row) for row in rows]

    async def complete(self, change_id: str, decided_by: str, approved: bool, groups: list[str] | None) -> bool:
        status = "APPROVED" if approved else "REJECTED"
        async with self._pool.connection() as conn:
            row = await (
                await conn.execute(
                    "UPDATE role_changes SET status = %s, decided_by = %s, decided_at = now() "
                    "WHERE change_id::text = %s AND status = 'PENDING' RETURNING user_id",
                    (status, decided_by, change_id),
                )
            ).fetchone()
            if row is None:
                return False
            if groups is not None:
                await conn.execute(
                    "UPDATE directory_users SET groups = %s, updated_at = now() WHERE user_id = %s", (groups, row[0])
                )
            detail = {"change_id": change_id, "user_id": row[0], "groups": groups}
            await conn.execute(
                "INSERT INTO audit_log (actor_id, action, detail) VALUES (%s, %s, %s)",
                (decided_by, f"directory.role-change-{status.lower()}", Jsonb(detail)),
            )
        return True


class PostgresRoleChains:
    def __init__(self, pool: AsyncConnectionPool) -> None:
        self._pool = pool

    async def create(self, chain: ApprovalChain, plans: Sequence[StepPlan]) -> None:
        await PostgresApprovalChains(self._pool).create(chain, plans)

    async def views(self, request_ids: Sequence[str]) -> dict[str, dict[str, Any]]:
        async with self._pool.connection() as conn:
            return await chain_views(conn, request_ids)

    async def decide(
        self, request_id: str, position: int, approver_id: str, approved: bool, on_behalf_of: str | None
    ) -> bool:
        async with self._pool.connection() as conn, conn.transaction():
            return await record_step(conn, request_id, position, approver_id, approved, "", on_behalf_of)
