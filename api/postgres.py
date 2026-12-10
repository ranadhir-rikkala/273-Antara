from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from typing import Any

from psycopg import AsyncConnection
from psycopg_pool import AsyncConnectionPool

from common.approval_chains import chain_views, locked_steps, record_step
from common.models import ApprovalStep, VersionStatus
from common.names import TestAccounts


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
                "(version_id, document_id, version_number, status, object_key, content_type, uploaded_by) "
                "VALUES (%s, %s, 1, %s, %s, %s, %s)",
                (version_id, document_id, VersionStatus.UPLOADED, object_key, content_type, owner_id),
            )
            async with conn.cursor() as cursor:
                await cursor.executemany(
                    "INSERT INTO document_acl (document_id, group_name) VALUES (%s, %s)",
                    [(document_id, group) for group in groups],
                )

    async def add_version(
        self, document_id: str, version_id: str, uploaded_by: str, object_key: str, content_type: str, note: str
    ) -> int:
        async with self._pool.connection() as conn, conn.transaction():
            # Lock the document so two uploads at once cannot take the same version number.
            await conn.execute("SELECT 1 FROM documents WHERE document_id::text = %s FOR UPDATE", (document_id,))
            row = await (
                await conn.execute(
                    "INSERT INTO document_versions "
                    "(version_id, document_id, version_number, status, object_key, content_type, uploaded_by, note) "
                    "SELECT %s, %s, coalesce(max(version_number), 0) + 1, %s, %s, %s, %s, %s "
                    "FROM document_versions WHERE document_id::text = %s RETURNING version_number",
                    (
                        version_id,
                        document_id,
                        VersionStatus.UPLOADED,
                        object_key,
                        content_type,
                        uploaded_by,
                        note or None,
                        document_id,
                    ),
                )
            ).fetchone()
        return int(row[0])

    async def set_active(self, document_id: str, version_id: str) -> None:
        async with self._pool.connection() as conn:
            await conn.execute(
                "UPDATE documents SET active_version_id = %s WHERE document_id::text = %s", (version_id, document_id)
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
                    "SELECT version_id::text, version_number, status, error, object_key, text_key, content_type, "
                    "created_at, uploaded_by, note "
                    "FROM document_versions WHERE document_id::text = %s ORDER BY version_number",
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
            "versions": [
                {
                    "version_id": v[0],
                    "version_number": v[1],
                    "status": v[2],
                    "error": v[3],
                    "object_key": v[4],
                    "text_key": v[5],
                    "content_type": v[6],
                    "created_at": v[7].isoformat(),
                    "uploaded_by": v[8],
                    "note": v[9],
                }
                for v in versions
            ],
        }


APPROVAL_COLUMNS = (
    "approval_id::text, run_id, status, escalated, requester_id, system, role, reason, approver_id, approver_group, "
    "risk, resource_id, COALESCE(NULLIF(target, ''), system), route_note, requested_seconds, created_at"
)
APPROVAL_KEYS = (
    "approval_id",
    "run_id",
    "status",
    "escalated",
    "requester_id",
    "system",
    "role",
    "reason",
    "approver_id",
    "approver_group",
    "risk",
    "resource_id",
    "target",
    "route_note",
    "requested_seconds",
)


def _approval(row: tuple) -> dict[str, Any]:
    return {**dict(zip(APPROVAL_KEYS, row[:-1], strict=True)), "created_at": row[-1].isoformat()}


class _DecisionWorkspace:
    def __init__(self, conn: AsyncConnection) -> None:
        self._conn = conn

    async def lock(self, approval_id: str) -> dict[str, Any] | None:
        row = await (
            await self._conn.execute(
                f"SELECT {APPROVAL_COLUMNS} FROM approvals WHERE approval_id::text = %s FOR UPDATE", (approval_id,)
            )
        ).fetchone()
        return None if row is None else _approval(row)

    async def record(self, approval_id: str, approver_id: str, approved: bool, note: str) -> None:
        await self._conn.execute(
            "UPDATE approvals SET status = %s, decided_by = %s, decided_at = now(), decision_note = NULLIF(%s, '') "
            "WHERE approval_id::text = %s",
            ("APPROVED" if approved else "DENIED", approver_id, note, approval_id),
        )

    async def steps(self, approval_id: str) -> list[ApprovalStep]:
        return await locked_steps(self._conn, approval_id)

    async def record_step(
        self,
        approval_id: str,
        position: int,
        approver_id: str,
        approved: bool,
        note: str,
        final: bool,
        on_behalf_of: str | None,
    ) -> None:
        await record_step(self._conn, approval_id, position, approver_id, approved, note, on_behalf_of)
        if final:
            await self.record(approval_id, approver_id, approved, note)


class PostgresApprovalInbox:
    def __init__(self, pool: AsyncConnectionPool) -> None:
        self._pool = pool

    async def pending(self) -> list[dict[str, Any]]:
        async with self._pool.connection() as conn:
            rows = await (
                await conn.execute(
                    f"SELECT {APPROVAL_COLUMNS} FROM approvals WHERE status = 'PENDING' ORDER BY created_at"
                )
            ).fetchall()
            items = [_approval(row) for row in rows]
            views = await chain_views(conn, [item["approval_id"] for item in items])
        return [{**item, "chain": views.get(item["approval_id"])} for item in items]

    async def for_run(self, run_id: str) -> dict[str, Any] | None:
        async with self._pool.connection() as conn:
            row = await (
                await conn.execute(
                    f"SELECT {APPROVAL_COLUMNS} FROM approvals WHERE run_id = %s ORDER BY created_at DESC LIMIT 1",
                    (run_id,),
                )
            ).fetchone()
        return _approval(row) if row else None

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
                    "SELECT reporter_id, text, created_at, report_id FROM incident_reports "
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
            "reports": [{"reporter_id": r[0], "text": r[1], "at": _stamp(r[2]), "report_id": r[3]} for r in reports],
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


class PostgresAccessHoldings:
    def __init__(self, pool: AsyncConnectionPool) -> None:
        self._pool = pool

    async def live_on(self, systems: Sequence[str]) -> list[dict[str, Any]]:
        async with self._pool.connection() as conn:
            rows = await (
                await conn.execute(
                    "SELECT requester_id, system, role, expires_at FROM access_grants WHERE revoked_at IS NULL "
                    "AND (expires_at IS NULL OR expires_at > now()) AND lower(system) = ANY(%s)",
                    ([system.lower() for system in systems],),
                )
            ).fetchall()
        keys = ("user_id", "system", "role")
        return [
            {**dict(zip(keys, row[:3], strict=True)), "expires_at": row[3].isoformat() if row[3] else None}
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
                    "c.text, c.author_id, u.display_name FROM tickets t LEFT JOIN LATERAL (SELECT text, author_id "
                    "FROM ticket_comments WHERE ticket_id = t.ticket_id "
                    "ORDER BY created_at DESC, comment_id DESC LIMIT 1) c ON true "
                    "LEFT JOIN directory_users u ON u.user_id = t.assignee_id "
                    "WHERE t.requester_id = %s ORDER BY t.created_at DESC LIMIT %s",
                    (requester_id, limit),
                )
            ).fetchall()
        keys = (
            "ticket_id",
            "title",
            "status",
            "created_at",
            "updated_at",
            "assignee_id",
            "latest_reply",
            "latest_reply_by",
            "assignee_name",
        )
        return [dict(zip(keys, row, strict=True)) for row in rows]

    async def access_of(self, requester_id: str, limit: int) -> list[dict[str, Any]]:
        async with self._pool.connection() as conn:
            rows = await (
                await conn.execute(
                    "SELECT a.approval_id::text, a.system, a.role, a.reason, a.status, a.escalated, a.decided_by, "
                    "a.created_at, a.decided_at, g.expires_at, g.revoked_at, a.decision_note, a.requested_seconds, "
                    "a.resource_id "
                    "FROM approvals a "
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
            "requested_seconds",
            "resource_id",
        )
        items = [dict(zip(keys, row, strict=True)) for row in rows]
        async with self._pool.connection() as conn:
            views = await chain_views(conn, [item["approval_id"] for item in items])
        return [{**item, "chain": views.get(item["approval_id"])} for item in items]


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
                    "AND (%s::text IS NULL OR assignee_id = %s) AND requester_id !~ %s "
                    "ORDER BY status = 'RESOLVED', CASE WHEN status <> 'RESOLVED' THEN created_at END, "
                    "created_at DESC LIMIT %s",
                    (open_only, assignee_id, assignee_id, TestAccounts.PATTERN, limit),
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

    async def matching(self, key: str, requester_id: str | None, limit: int) -> list[str]:
        async with self._pool.connection() as conn:
            rows = await (
                await conn.execute(
                    "SELECT ticket_id::text FROM tickets WHERE (left(ticket_id::text, length(%s)) = lower(%s) "
                    "OR right(ticket_id::text, length(%s)) = lower(%s)) "
                    "AND (%s::text IS NULL OR requester_id = %s) ORDER BY created_at DESC LIMIT %s",
                    (key, key, key, key, requester_id, requester_id, limit),
                )
            ).fetchall()
        return [row[0] for row in rows]

    async def assign(self, ticket_id: str, assignee_id: str | None) -> None:
        # Someone holding it means In progress; back in the queue means Open again.
        async with self._pool.connection() as conn:
            await conn.execute(
                "UPDATE tickets SET assignee_id = %s, updated_at = now(), status = CASE "
                "WHEN %s::text IS NOT NULL AND status = 'OPEN' THEN 'IN_PROGRESS' "
                "WHEN %s::text IS NULL AND status = 'IN_PROGRESS' THEN 'OPEN' ELSE status END "
                "WHERE ticket_id::text = %s",
                (assignee_id, assignee_id, assignee_id, ticket_id),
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
