from collections.abc import Sequence
from typing import Any

from psycopg_pool import AsyncConnectionPool

from common.models import DirectoryAccount, DirectoryEntry, ScimGroup

ACCOUNT_COLUMNS = (
    "user_id, display_name, title, department, manager_id, groups, source, active, cloud_principal, "
    "COALESCE(user_name, ''), COALESCE(external_id, ''), email, given_name, family_name, created_at, updated_at"
)
GROUP_COLUMNS = "group_id, display_name, COALESCE(external_id, ''), role, created_at, updated_at"
PRESENT = "deleted_at IS NULL"
BY_ATTRIBUTE = {
    "userName": "(lower(user_name) = lower(%(value)s) OR (user_name IS NULL AND user_id = %(local)s))",
    "externalId": "external_id = %(value)s",
}
GROUP_BY_ATTRIBUTE = {"displayName": "lower(display_name) = lower(%(value)s)", "externalId": "external_id = %(value)s"}


def _iso(value: Any) -> str | None:
    return value.isoformat() if value is not None else None


def _account(row: tuple) -> DirectoryAccount:
    user_id, name, title, department, manager, groups, source, active, principal = row[:9]
    user_name, external_id, email, given, family, created, updated = row[9:]
    entry = DirectoryEntry(user_id, name, title, department, manager, sorted(groups), source, active, principal)
    return DirectoryAccount(entry, user_name, external_id, email, given, family, _iso(created), _iso(updated))


def _group(row: tuple) -> ScimGroup:
    group_id, name, external_id, role, created, updated = row
    return ScimGroup(group_id, name, external_id, role, _iso(created), _iso(updated))


def _values(account: DirectoryAccount) -> dict[str, Any]:
    entry = account.entry
    return {
        "user_id": entry.user_id,
        "display_name": entry.display_name,
        "title": entry.title,
        "department": entry.department,
        "manager_id": entry.manager_id,
        "groups": sorted(entry.groups),
        "source": entry.source,
        "active": entry.active,
        "cloud_principal": entry.cloud_principal,
        "user_name": account.user_name or None,
        "external_id": account.external_id or None,
        "email": account.email,
        "given_name": account.given_name,
        "family_name": account.family_name,
    }


class PostgresScimDirectory:
    def __init__(self, pool: AsyncConnectionPool) -> None:
        self._pool = pool

    async def _one(self, where: str, params: dict[str, Any]) -> DirectoryAccount | None:
        async with self._pool.connection() as conn:
            row = await (
                await conn.execute(
                    f"SELECT {ACCOUNT_COLUMNS} FROM directory_users WHERE {PRESENT} AND {where} LIMIT 1", params
                )
            ).fetchone()
        return _account(row) if row else None

    async def get(self, user_id: str) -> DirectoryAccount | None:
        return await self._one("user_id = %(value)s", {"value": user_id})

    async def find(self, attribute: str, value: str) -> DirectoryAccount | None:
        return await self._one(BY_ATTRIBUTE[attribute], {"value": value, "local": value.split("@")[0].lower()})

    async def page(self, start: int, count: int) -> tuple[int, list[DirectoryAccount]]:
        async with self._pool.connection() as conn:
            total = await (await conn.execute(f"SELECT count(*) FROM directory_users WHERE {PRESENT}")).fetchone()
            rows = await (
                await conn.execute(
                    f"SELECT {ACCOUNT_COLUMNS} FROM directory_users WHERE {PRESENT} ORDER BY user_id "
                    "OFFSET %s LIMIT %s",
                    (start - 1, count),
                )
            ).fetchall()
        return total[0], [_account(row) for row in rows]

    async def with_role(self, role: str) -> list[DirectoryAccount]:
        async with self._pool.connection() as conn:
            rows = await (
                await conn.execute(
                    f"SELECT {ACCOUNT_COLUMNS} FROM directory_users WHERE {PRESENT} AND %s = ANY(groups) "
                    "ORDER BY user_id",
                    (role,),
                )
            ).fetchall()
        return [_account(row) for row in rows]

    async def taken(self, user_id: str) -> bool:
        async with self._pool.connection() as conn:
            row = await (await conn.execute("SELECT 1 FROM directory_users WHERE user_id = %s", (user_id,))).fetchone()
        return row is not None

    async def create(self, account: DirectoryAccount) -> None:
        values = _values(account)
        columns = ", ".join(values)
        async with self._pool.connection() as conn:
            await conn.execute(
                f"INSERT INTO directory_users ({columns}) VALUES ({', '.join(f'%({key})s' for key in values)})",
                values,
            )

    async def save(self, account: DirectoryAccount) -> None:
        values = _values(account)
        assignments = ", ".join(f"{key} = %({key})s" for key in values if key != "user_id")
        async with self._pool.connection() as conn:
            await conn.execute(
                f"UPDATE directory_users SET {assignments}, updated_at = now() WHERE user_id = %(user_id)s", values
            )

    async def delete(self, user_id: str) -> None:
        async with self._pool.connection() as conn:
            await conn.execute(
                "UPDATE directory_users SET active = false, deleted_at = now(), user_name = NULL, external_id = NULL, "
                "updated_at = now() WHERE user_id = %s",
                (user_id,),
            )


class PostgresScimGroups:
    def __init__(self, pool: AsyncConnectionPool) -> None:
        self._pool = pool

    async def page(self, start: int, count: int) -> tuple[int, list[ScimGroup]]:
        async with self._pool.connection() as conn:
            total = await (await conn.execute("SELECT count(*) FROM scim_groups")).fetchone()
            rows = await (
                await conn.execute(
                    f"SELECT {GROUP_COLUMNS} FROM scim_groups ORDER BY display_name OFFSET %s LIMIT %s",
                    (start - 1, count),
                )
            ).fetchall()
        return total[0], [_group(row) for row in rows]

    async def _one(self, where: str, value: str) -> ScimGroup | None:
        async with self._pool.connection() as conn:
            row = await (
                await conn.execute(f"SELECT {GROUP_COLUMNS} FROM scim_groups WHERE {where} LIMIT 1", {"value": value})
            ).fetchone()
        return _group(row) if row else None

    async def get(self, group_id: str) -> ScimGroup | None:
        return await self._one("group_id = %(value)s", group_id)

    async def find(self, attribute: str, value: str) -> ScimGroup | None:
        return await self._one(GROUP_BY_ATTRIBUTE[attribute], value)

    async def create(self, group: ScimGroup) -> None:
        async with self._pool.connection() as conn:
            await conn.execute(
                "INSERT INTO scim_groups (group_id, display_name, external_id, role) VALUES (%s, %s, %s, %s)",
                (group.group_id, group.display_name, group.external_id or None, group.role),
            )

    async def save(self, group: ScimGroup) -> None:
        async with self._pool.connection() as conn:
            await conn.execute(
                "UPDATE scim_groups SET display_name = %s, external_id = %s, updated_at = now() WHERE group_id = %s",
                (group.display_name, group.external_id or None, group.group_id),
            )

    async def delete(self, group_id: str) -> None:
        async with self._pool.connection() as conn:
            await conn.execute("DELETE FROM scim_groups WHERE group_id = %s", (group_id,))

    async def members(self, group_id: str) -> list[str]:
        async with self._pool.connection() as conn:
            rows = await (
                await conn.execute(
                    "SELECT user_id FROM scim_group_members WHERE group_id = %s ORDER BY user_id", (group_id,)
                )
            ).fetchall()
        return [row[0] for row in rows]

    async def set_members(self, group_id: str, user_ids: Sequence[str]) -> None:
        async with self._pool.connection() as conn, conn.transaction():
            await conn.execute(
                "DELETE FROM scim_group_members WHERE group_id = %s AND NOT (user_id = ANY(%s))",
                (group_id, list(user_ids)),
            )
            await conn.execute(
                "INSERT INTO scim_group_members (group_id, user_id) SELECT %s, unnest(%s::text[]) "
                "ON CONFLICT DO NOTHING",
                (group_id, list(user_ids)),
            )

    async def of(self, user_id: str) -> list[ScimGroup]:
        async with self._pool.connection() as conn:
            rows = await (
                await conn.execute(
                    f"SELECT {GROUP_COLUMNS} FROM scim_groups g WHERE (g.role <> '' AND g.role = ANY("
                    "SELECT unnest(groups) FROM directory_users WHERE user_id = %(user)s)) OR EXISTS ("
                    "SELECT 1 FROM scim_group_members m WHERE m.group_id = g.group_id AND m.user_id = %(user)s) "
                    "ORDER BY g.display_name",
                    {"user": user_id},
                )
            ).fetchall()
        return [_group(row) for row in rows]
