from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from psycopg import AsyncConnection
from psycopg_pool import AsyncConnectionPool

from common.db import vector_literal
from common.models import VersionStatus


class PostgresDocumentCatalog:
    def __init__(self, pool: AsyncConnectionPool) -> None:
        self._pool = pool

    async def create_upload(
        self,
        document_id: str,
        version_id: str,
        owner_id: str,
        title: str,
        object_key: str,
        content_type: str,
        groups: list[str],
    ) -> None:
        async with self._pool.connection() as conn, conn.transaction():
            await conn.execute(
                "INSERT INTO documents (document_id, owner_id, title) VALUES (%s, %s, %s)",
                (document_id, owner_id, title),
            )
            await conn.execute(
                "INSERT INTO document_versions "
                "(version_id, document_id, version_number, status, object_key, content_type) "
                "VALUES (%s, %s, 1, %s, %s, %s)",
                (version_id, document_id, VersionStatus.UPLOADED, object_key, content_type),
            )
            async with conn.cursor() as cursor:
                await cursor.executemany(
                    "INSERT INTO document_acl (document_id, group_name) VALUES (%s, %s)",
                    [(document_id, group) for group in groups],
                )

    async def list_for_groups(self, groups: list[str], title: str | None = None) -> list[dict[str, Any]]:
        async with self._pool.connection() as conn:
            rows = await (
                await conn.execute(
                    "SELECT d.document_id::text, d.title, v.status, v.version_number, d.created_at, "
                    "array(SELECT group_name FROM document_acl a WHERE a.document_id = d.document_id ORDER BY 1), "
                    "d.owner_id "
                    "FROM documents d "
                    "JOIN LATERAL (SELECT status, version_number FROM document_versions "
                    "WHERE document_id = d.document_id ORDER BY version_number DESC LIMIT 1) v ON true "
                    "WHERE d.deleted_at IS NULL AND EXISTS ("
                    "SELECT 1 FROM document_acl a WHERE a.document_id = d.document_id AND a.group_name = ANY(%s)) "
                    "AND (%s::text IS NULL OR d.title = %s) "
                    "ORDER BY d.created_at DESC LIMIT 200",
                    (groups, title, title),
                )
            ).fetchall()
        return [
            {
                "document_id": row[0],
                "title": row[1],
                "status": row[2],
                "version_number": row[3],
                "created_at": row[4].isoformat(),
                "groups": row[5],
                "owner_id": row[6],
            }
            for row in rows
        ]

    async def add_version(self, document_id: str, version_id: str, object_key: str, content_type: str) -> int:
        async with self._pool.connection() as conn, conn.transaction():
            await conn.execute("SELECT 1 FROM documents WHERE document_id::text = %s FOR UPDATE", (document_id,))
            row = await (
                await conn.execute(
                    "INSERT INTO document_versions "
                    "(version_id, document_id, version_number, status, object_key, content_type) "
                    "SELECT %s, %s, COALESCE(max(version_number), 0) + 1, %s, %s, %s FROM document_versions "
                    "WHERE document_id = %s RETURNING version_number",
                    (version_id, document_id, VersionStatus.UPLOADED, object_key, content_type, document_id),
                )
            ).fetchone()
        return row[0]

    async def set_groups(self, document_id: str, groups: list[str]) -> None:
        async with self._pool.connection() as conn, conn.transaction():
            await conn.execute("DELETE FROM document_acl WHERE document_id = %s", (document_id,))
            async with conn.cursor() as cursor:
                await cursor.executemany(
                    "INSERT INTO document_acl (document_id, group_name) VALUES (%s, %s)",
                    [(document_id, group) for group in groups],
                )
            await conn.execute(
                "DELETE FROM answer_cache WHERE version_ids && "
                "ARRAY(SELECT version_id FROM document_versions WHERE document_id = %s)",
                (document_id,),
            )

    async def count_in_flight(self) -> int:
        async with self._pool.connection() as conn:
            row = await (
                await conn.execute(
                    "SELECT count(*) FROM document_versions WHERE status = ANY(%s)",
                    ([VersionStatus.UPLOADED, VersionStatus.PROCESSING],),
                )
            ).fetchone()
        return row[0]

    async def get(self, document_id: str) -> dict[str, Any] | None:
        async with self._pool.connection() as conn:
            document = await (
                await conn.execute(
                    "SELECT title, active_version_id::text, deleted_at IS NOT NULL, owner_id, "
                    "ARRAY(SELECT group_name FROM document_acl a WHERE a.document_id = d.document_id) "
                    "FROM documents d WHERE document_id::text = %s",
                    (document_id,),
                )
            ).fetchone()
            if document is None:
                return None
            versions = await (
                await conn.execute(
                    "SELECT version_id::text, version_number, status, error FROM document_versions "
                    "WHERE document_id::text = %s ORDER BY version_number",
                    (document_id,),
                )
            ).fetchall()
        return {
            "document_id": document_id,
            "title": document[0],
            "active_version_id": document[1],
            "deleted": document[2],
            "owner_id": document[3],
            "groups": list(document[4]),
            "versions": [{"version_id": v[0], "version_number": v[1], "status": v[2], "error": v[3]} for v in versions],
        }


class _DecisionWorkspace:
    def __init__(self, conn: AsyncConnection) -> None:
        self._conn = conn

    async def lock(self, approval_id: str) -> tuple[str, str, bool, str] | None:
        row = await (
            await self._conn.execute(
                "SELECT run_id, status, escalated, requester_id FROM approvals WHERE approval_id::text = %s FOR UPDATE",
                (approval_id,),
            )
        ).fetchone()
        return None if row is None else (row[0], row[1], row[2], row[3])

    async def record(self, approval_id: str, approver_id: str, approved: bool, note: str) -> None:
        await self._conn.execute(
            "UPDATE approvals SET status = %s, decided_by = %s, decided_at = now(), decision_note = NULLIF(%s, '') "
            "WHERE approval_id::text = %s",
            ("APPROVED" if approved else "DENIED", approver_id, note, approval_id),
        )


class PostgresApprovalInbox:
    def __init__(self, pool: AsyncConnectionPool) -> None:
        self._pool = pool

    async def pending(self, escalated_only: bool) -> list[dict[str, Any]]:
        async with self._pool.connection() as conn:
            rows = await (
                await conn.execute(
                    "SELECT approval_id::text, run_id, requester_id, system, role, reason, escalated, created_at "
                    "FROM approvals WHERE status = 'PENDING' AND (escalated OR NOT %s) ORDER BY created_at",
                    (escalated_only,),
                )
            ).fetchall()
        keys = ("approval_id", "run_id", "requester_id", "system", "role", "reason", "escalated")
        return [{**dict(zip(keys, row[:7], strict=True)), "created_at": row[7].isoformat()} for row in rows]

    @asynccontextmanager
    async def begin(self) -> AsyncIterator[_DecisionWorkspace]:
        async with self._pool.connection() as conn, conn.transaction():
            yield _DecisionWorkspace(conn)


def _stamp(value: Any) -> str:
    return value.isoformat() if value is not None else ""


class PostgresIncidentDesk:
    def __init__(self, pool: AsyncConnectionPool) -> None:
        self._pool = pool

    async def incident(self, incident_id: str) -> dict[str, Any] | None:
        async with self._pool.connection() as conn:
            row = await (
                await conn.execute(
                    "SELECT incident_id::text, title, system, status, reporter_count, created_at, updated_at "
                    "FROM incidents WHERE incident_id = %s",
                    (incident_id,),
                )
            ).fetchone()
            if row is None:
                return None
            reports = await (
                await conn.execute(
                    "SELECT reporter_id, text, created_at FROM incident_reports "
                    "WHERE incident_id = %s ORDER BY created_at",
                    (incident_id,),
                )
            ).fetchall()
            updates = await (
                await conn.execute(
                    "SELECT author_id, kind, text, created_at FROM incident_updates WHERE incident_id = %s "
                    "ORDER BY created_at, update_id",
                    (incident_id,),
                )
            ).fetchall()
        return {
            "incident_id": row[0],
            "title": row[1],
            "system": row[2],
            "status": row[3],
            "reporters": row[4],
            "opened": _stamp(row[5]),
            "updated": _stamp(row[6]),
            "reports": [{"reporter_id": r[0], "text": r[1], "at": _stamp(r[2])} for r in reports],
            "updates": [{"author_id": u[0], "kind": u[1], "text": u[2], "at": _stamp(u[3])} for u in updates],
        }

    async def add_update(self, incident_id: str, author_id: str, kind: str, text: str, status: str) -> None:
        async with self._pool.connection() as conn, conn.transaction():
            await conn.execute(
                "INSERT INTO incident_updates (incident_id, author_id, kind, text) VALUES (%s, %s, %s, %s)",
                (incident_id, author_id, kind, text),
            )
            await conn.execute(
                "UPDATE incidents SET status = %s, updated_at = now() WHERE incident_id = %s", (status, incident_id)
            )

    async def open(self, title: str, system: str | None, embedding: list[float]) -> str:
        async with self._pool.connection() as conn:
            row = await (
                await conn.execute(
                    "INSERT INTO incidents (title, embedding, system) VALUES (%s, %s::vector, %s) "
                    "RETURNING incident_id::text",
                    (title, vector_literal(embedding), system),
                )
            ).fetchone()
        return row[0]

    async def edit(self, incident_id: str, title: str, system: str | None, embedding: list[float] | None) -> None:
        async with self._pool.connection() as conn:
            await conn.execute(
                "UPDATE incidents SET title = %s, system = %s, updated_at = now(), "
                "embedding = COALESCE(%s::vector, embedding) WHERE incident_id::text = %s",
                (title, system, vector_literal(embedding) if embedding else None, incident_id),
            )

    async def reported_by(self, reporter_id: str, limit: int) -> list[dict[str, Any]]:
        async with self._pool.connection() as conn:
            rows = await (
                await conn.execute(
                    "SELECT i.incident_id::text, i.title, i.status, i.reporter_count, max(r.created_at), "
                    "(SELECT json_build_object('kind', u.kind, 'text', u.text, 'at', u.created_at) "
                    " FROM incident_updates u WHERE u.incident_id = i.incident_id "
                    " ORDER BY u.created_at DESC, u.update_id DESC LIMIT 1) "
                    "FROM incidents i JOIN incident_reports r USING (incident_id) WHERE r.reporter_id = %s "
                    "GROUP BY i.incident_id ORDER BY max(r.created_at) DESC LIMIT %s",
                    (reporter_id, limit),
                )
            ).fetchall()
        return [
            {
                "incident_id": row[0],
                "title": row[1],
                "status": row[2],
                "reporters": row[3],
                "reported_at": _stamp(row[4]),
                "latest": row[5],
            }
            for row in rows
        ]


class PostgresRequestLog:
    def __init__(self, pool: AsyncConnectionPool) -> None:
        self._pool = pool

    async def tickets_of(self, requester_id: str, limit: int) -> list[dict[str, Any]]:
        async with self._pool.connection() as conn:
            rows = await (
                await conn.execute(
                    "SELECT t.ticket_id::text, t.title, t.status, t.created_at, t.updated_at, t.assignee_id, "
                    "(SELECT c.text FROM ticket_comments c WHERE c.ticket_id = t.ticket_id "
                    " ORDER BY c.created_at DESC, c.comment_id DESC LIMIT 1) "
                    "FROM tickets t WHERE t.requester_id = %s ORDER BY t.created_at DESC LIMIT %s",
                    (requester_id, limit),
                )
            ).fetchall()
        keys = ("ticket_id", "title", "status", "created_at", "updated_at", "assignee_id", "latest_reply")
        return [dict(zip(keys, row, strict=True)) for row in rows]

    async def access_of(self, requester_id: str, limit: int) -> list[dict[str, Any]]:
        async with self._pool.connection() as conn:
            rows = await (
                await conn.execute(
                    "SELECT a.approval_id::text, a.system, a.role, a.reason, a.status, a.escalated, a.decided_by, "
                    "a.created_at, a.decided_at, g.expires_at, g.revoked_at, a.decision_note FROM approvals a "
                    "LEFT JOIN access_grants g ON g.run_id = a.run_id AND g.requester_id = a.requester_id "
                    "WHERE a.requester_id = %s ORDER BY a.created_at DESC LIMIT %s",
                    (requester_id, limit),
                )
            ).fetchall()
        keys = (
            "approval_id",
            "system",
            "role",
            "reason",
            "status",
            "escalated",
            "decided_by",
            "created_at",
            "decided_at",
            "expires_at",
            "revoked_at",
            "decision_note",
        )
        return [dict(zip(keys, row, strict=True)) for row in rows]


TICKET_COLUMNS = (
    "ticket_id",
    "title",
    "priority",
    "status",
    "requester_id",
    "assignee_id",
    "created_at",
    "updated_at",
)


class PostgresTicketDesk:
    def __init__(self, pool: AsyncConnectionPool) -> None:
        self._pool = pool

    async def tickets(self, open_only: bool, assignee_id: str | None, limit: int) -> list[dict[str, Any]]:
        async with self._pool.connection() as conn:
            rows = await (
                await conn.execute(
                    "SELECT ticket_id::text, title, priority, status, requester_id, assignee_id, created_at, "
                    "updated_at FROM tickets WHERE (NOT %s OR status <> 'RESOLVED') "
                    "AND (%s::text IS NULL OR assignee_id = %s) ORDER BY created_at LIMIT %s",
                    (open_only, assignee_id, assignee_id, limit),
                )
            ).fetchall()
        return [dict(zip(TICKET_COLUMNS, row, strict=True)) for row in rows]

    async def ticket(self, ticket_id: str) -> dict[str, Any] | None:
        async with self._pool.connection() as conn:
            row = await (
                await conn.execute(
                    "SELECT ticket_id::text, title, priority, status, requester_id, assignee_id, created_at, "
                    "updated_at, description FROM tickets WHERE ticket_id::text = %s",
                    (ticket_id,),
                )
            ).fetchone()
            if row is None:
                return None
            comments = await (
                await conn.execute(
                    "SELECT author_id, text, created_at FROM ticket_comments WHERE ticket_id = %s "
                    "ORDER BY created_at, comment_id",
                    (row[0],),
                )
            ).fetchall()
        return {
            **dict(zip(TICKET_COLUMNS, row[:8], strict=True)),
            "description": row[8],
            "comments": [{"author_id": c[0], "text": c[1], "created_at": c[2]} for c in comments],
        }

    async def assign(self, ticket_id: str, assignee_id: str) -> None:
        async with self._pool.connection() as conn:
            await conn.execute(
                "UPDATE tickets SET assignee_id = %s, updated_at = now(), "
                "status = CASE WHEN status = 'OPEN' THEN 'IN_PROGRESS' ELSE status END WHERE ticket_id::text = %s",
                (assignee_id, ticket_id),
            )

    async def comment(self, ticket_id: str, author_id: str, text: str, status: str | None) -> None:
        async with self._pool.connection() as conn, conn.transaction():
            await conn.execute(
                "INSERT INTO ticket_comments (ticket_id, author_id, text) VALUES (%s, %s, %s)",
                (ticket_id, author_id, text),
            )
            await conn.execute(
                "UPDATE tickets SET updated_at = now(), status = COALESCE(%s, status) WHERE ticket_id::text = %s",
                (status, ticket_id),
            )

    async def open(self, requester_id: str, title: str, description: str, priority: str) -> str:
        async with self._pool.connection() as conn:
            row = await (
                await conn.execute(
                    "INSERT INTO tickets (title, description, priority, requester_id) VALUES (%s, %s, %s, %s) "
                    "RETURNING ticket_id::text",
                    (title, description, priority, requester_id),
                )
            ).fetchone()
        return row[0]

    async def set_fields(self, ticket_id: str, priority: str | None, status: str | None) -> None:
        async with self._pool.connection() as conn:
            await conn.execute(
                "UPDATE tickets SET priority = COALESCE(%s, priority), status = COALESCE(%s, status), "
                "updated_at = now() WHERE ticket_id::text = %s",
                (priority, status, ticket_id),
            )

    async def handoff(self, run_id: str, requester_id: str, title: str, description: str, priority: str) -> str:
        async with self._pool.connection() as conn:
            row = await (
                await conn.execute(
                    "INSERT INTO tickets (title, description, priority, requester_id, handoff_run_id) "
                    "VALUES (%s, %s, %s, %s, %s) ON CONFLICT (handoff_run_id) "
                    "DO UPDATE SET handoff_run_id = EXCLUDED.handoff_run_id RETURNING ticket_id::text",
                    (title, description, priority, requester_id, run_id),
                )
            ).fetchone()
        return row[0]


ACCOUNT_COLUMNS = ("username", "password_hash", "groups", "disabled", "created_by", "created_at")


class PostgresAccountStore:
    def __init__(self, pool: AsyncConnectionPool) -> None:
        self._pool = pool

    async def get(self, username: str) -> dict[str, Any] | None:
        async with self._pool.connection() as conn:
            row = await (
                await conn.execute(
                    "SELECT username, password_hash, groups, disabled, created_by, created_at FROM accounts "
                    "WHERE username = %s",
                    (username,),
                )
            ).fetchone()
        return None if row is None else dict(zip(ACCOUNT_COLUMNS, row, strict=True))

    async def all(self) -> list[dict[str, Any]]:
        async with self._pool.connection() as conn:
            rows = await (
                await conn.execute(
                    "SELECT username, password_hash, groups, disabled, created_by, created_at FROM accounts "
                    "ORDER BY username"
                )
            ).fetchall()
        return [dict(zip(ACCOUNT_COLUMNS, row, strict=True)) for row in rows]

    async def create(self, username: str, password_hash: str, groups: list[str], created_by: str) -> bool:
        async with self._pool.connection() as conn:
            row = await (
                await conn.execute(
                    "INSERT INTO accounts (username, password_hash, groups, created_by) VALUES (%s, %s, %s, %s) "
                    "ON CONFLICT (username) DO NOTHING RETURNING username",
                    (username, password_hash, groups, created_by),
                )
            ).fetchone()
        return row is not None

    async def update(
        self, username: str, groups: list[str] | None, password_hash: str | None, disabled: bool | None
    ) -> None:
        async with self._pool.connection() as conn:
            await conn.execute(
                "UPDATE accounts SET groups = COALESCE(%s, groups), password_hash = COALESCE(%s, password_hash), "
                "disabled = COALESCE(%s, disabled), updated_at = now() WHERE username = %s",
                (groups, password_hash, disabled, username),
            )
