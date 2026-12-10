from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from dataclasses import asdict
from typing import Any

from psycopg import AsyncConnection
from psycopg.types.json import Jsonb
from psycopg_pool import AsyncConnectionPool

from common.approval_chains import STEP_COLUMNS
from common.db import vector_literal
from common.models import (
    ApprovalChain,
    ApprovalRoute,
    ApprovalStep,
    ApprovalSummary,
    CachedAnswer,
    ChunkResult,
    IncidentResult,
    PendingAccess,
    Provisioning,
    Resource,
    StepPlan,
    ToolCall,
)
from common.names import Synthetic

INCIDENT_DEDUP_LOCK = "antara-incident-dedup"

_FIND_CACHED_SQL = """
SELECT c.cache_id, c.answer, c.citations
FROM answer_cache c
WHERE c.groups_key = %(groups_key)s
  AND c.created_at > now() - make_interval(hours => %(ttl)s)
  AND 1 - (c.embedding <=> %(embedding)s::vector) >= %(threshold)s
  AND NOT EXISTS (
      SELECT 1 FROM unnest(c.version_ids) AS cited(version_id)
      WHERE NOT EXISTS (
          SELECT 1 FROM documents d
          WHERE d.active_version_id = cited.version_id AND d.deleted_at IS NULL
      )
  )
ORDER BY c.embedding <=> %(embedding)s::vector
LIMIT 1
"""

_FIND_SIMILAR_INCIDENT_SQL = """
SELECT incident_id::text, title
FROM incidents
WHERE status = 'OPEN'
  AND system IS NULL
  AND updated_at > now() - make_interval(mins => %(window)s)
  AND 1 - (embedding <=> %(embedding)s::vector) >= %(threshold)s
ORDER BY embedding <=> %(embedding)s::vector
LIMIT 1
"""


async def _record(conn: AsyncConnection, actor_id: str, action: str, detail: dict[str, Any]) -> None:
    await conn.execute(
        "INSERT INTO audit_log (actor_id, action, detail) VALUES (%s, %s, %s)", (actor_id, action, Jsonb(detail))
    )


class PostgresAuditLog:
    def __init__(self, pool: AsyncConnectionPool) -> None:
        self._pool = pool

    async def record(self, actor_id: str, action: str, detail: dict[str, Any]) -> None:
        async with self._pool.connection() as conn:
            await _record(conn, actor_id, action, detail)


class _ConnectionAudit:
    def __init__(self, conn: AsyncConnection) -> None:
        self._conn = conn

    async def record(self, actor_id: str, action: str, detail: dict[str, Any]) -> None:
        await _record(self._conn, actor_id, action, detail)


class _Tickets:
    def __init__(self, conn: AsyncConnection) -> None:
        self._conn = conn

    async def create(self, title: str, description: str, priority: str, requester_id: str) -> dict[str, Any]:
        row = await (
            await self._conn.execute(
                "INSERT INTO tickets (title, description, priority, requester_id) VALUES (%s, %s, %s, %s) "
                "RETURNING ticket_id::text, status",
                (title, description, priority, requester_id),
            )
        ).fetchone()
        return {"ticket_id": row[0], "status": row[1]}

    async def find_for_requester(self, reference: str, requester_id: str) -> dict[str, Any] | None:
        row = await (
            await self._conn.execute(
                "SELECT ticket_id::text, status, title FROM tickets WHERE (starts_with(ticket_id::text, %s) "
                "OR (starts_with(ticket_id::text, %s) AND right(ticket_id::text, 8) = %s)) "
                "AND requester_id = %s ORDER BY created_at DESC LIMIT 1",
                (reference, f"{Synthetic.UUID_PREFIX}-", reference, requester_id),
            )
        ).fetchone()
        return None if row is None else {"ticket_id": row[0], "status": row[1], "title": row[2]}


class _Grants:
    def __init__(self, conn: AsyncConnection) -> None:
        self._conn = conn

    async def grant(self, run_id: str, requester_id: str, system: str, role: str, lease_seconds: int) -> str:
        row = await (
            await self._conn.execute(
                "INSERT INTO access_grants (run_id, requester_id, system, role, expires_at) "
                "VALUES (%s, %s, %s, %s, now() + make_interval(secs => %s)) RETURNING grant_id::text",
                (run_id, requester_id, system, role, lease_seconds),
            )
        ).fetchone()
        await self._conn.execute(
            "UPDATE approvals SET status = 'GRANTED' WHERE run_id = %s AND status = 'APPROVED'", (run_id,)
        )
        return row[0]

    async def revoke(self, grant_id: str) -> bool:
        cursor = await self._conn.execute(
            "UPDATE access_grants SET revoked_at = now() WHERE grant_id = %s AND revoked_at IS NULL", (grant_id,)
        )
        return cursor.rowcount == 1


class PostgresGrantRecords:
    def __init__(self, pool: AsyncConnectionPool) -> None:
        self._pool = pool

    async def provisioned(self, provisioning: Provisioning, handle: str) -> None:
        async with self._pool.connection() as conn:
            await conn.execute(
                "UPDATE access_grants SET connector = %s, locator = %s, principal = %s, binding = %s "
                "WHERE grant_id::text = %s",
                (provisioning.connector, provisioning.locator, provisioning.principal, handle, provisioning.grant_id),
            )

    async def find(self, grant_id: str) -> Provisioning | None:
        async with self._pool.connection() as conn:
            row = await (
                await conn.execute(
                    "SELECT grant_id::text, connector, locator, principal, role FROM access_grants "
                    "WHERE grant_id::text = %s AND connector IS NOT NULL",
                    (grant_id,),
                )
            ).fetchone()
        return Provisioning(*row) if row else None

    async def checked(self, grant_id: str, live: bool) -> str:
        async with self._pool.connection() as conn:
            row = await (
                await conn.execute(
                    "UPDATE access_grants SET verified_at = now(), verified_live = %s WHERE grant_id::text = %s "
                    "RETURNING verified_at",
                    (live, grant_id),
                )
            ).fetchone()
        return row[0].isoformat()

    async def still_needed_by(self, provisioning: Provisioning) -> str | None:
        async with self._pool.connection() as conn:
            row = await (
                await conn.execute(
                    "SELECT grant_id::text FROM access_grants WHERE grant_id::text <> %s AND revoked_at IS NULL "
                    "AND connector = %s AND locator = %s AND principal = %s AND role = %s LIMIT 1",
                    (
                        provisioning.grant_id,
                        provisioning.connector,
                        provisioning.locator,
                        provisioning.principal,
                        provisioning.role,
                    ),
                )
            ).fetchone()
        return row[0] if row else None


class _ToolWorkspace:
    def __init__(self, conn: AsyncConnection, lease_seconds: dict[str, int]) -> None:
        self._conn = conn
        self.tickets = _Tickets(conn)
        self.grants = _Grants(conn)
        self.audit = _ConnectionAudit(conn)
        self.lease_seconds = lease_seconds

    async def claim(self, key: str, tool: str, arguments: dict[str, Any], user_id: str) -> dict[str, Any] | None:
        await self._conn.execute(
            "INSERT INTO tool_actions (idempotency_key, tool, arguments, user_id, status) "
            "VALUES (%s, %s, %s, %s, 'STARTED') ON CONFLICT (idempotency_key) DO NOTHING",
            (key, tool, Jsonb(arguments), user_id),
        )
        status, result = await (
            await self._conn.execute(
                "SELECT status, result FROM tool_actions WHERE idempotency_key = %s FOR UPDATE", (key,)
            )
        ).fetchone()
        return result if status == "COMPLETED" else None

    async def complete(self, key: str, result: dict[str, Any]) -> None:
        await self._conn.execute(
            "UPDATE tool_actions SET status = 'COMPLETED', result = %s, completed_at = now() "
            "WHERE idempotency_key = %s",
            (Jsonb(result), key),
        )


class PostgresToolUnitOfWork:
    def __init__(self, pool: AsyncConnectionPool, lease_seconds: dict[str, int] | None = None) -> None:
        self._pool = pool
        self._lease_seconds = lease_seconds or {"read": 30 * 86400, "write": 7 * 86400}

    @asynccontextmanager
    async def begin(self) -> AsyncIterator[_ToolWorkspace]:
        async with self._pool.connection() as conn, conn.transaction():
            yield _ToolWorkspace(conn, self._lease_seconds)


def _seconds(value: Any) -> int | None:
    return int(value) if isinstance(value, int | float) and value > 0 else None


class PostgresPendingRequests:
    def __init__(self, pool: AsyncConnectionPool) -> None:
        self._pool = pool

    async def pending_access(self, requester_id: str, resource: Resource, role: str) -> PendingAccess | None:
        async with self._pool.connection() as conn:
            row = await (
                await conn.execute(
                    "SELECT a.approval_id::text, COALESCE(s.approver_id, a.approver_id), "
                    "COALESCE(s.approver_group, a.approver_group, ''), "
                    "COALESCE(s.escalation_level, CASE WHEN a.escalated THEN 2 ELSE 0 END), s.escalated_to "
                    "FROM approvals a LEFT JOIN approval_steps s "
                    "ON s.request_id = a.approval_id::text AND s.status = 'PENDING' "
                    "WHERE a.status = 'PENDING' AND NOT a.auto_approve AND a.requester_id = %s AND a.role = %s "
                    "AND (a.resource_id = %s OR lower(COALESCE(NULLIF(a.target, ''), a.system)) = ANY(%s)) "
                    "ORDER BY a.created_at LIMIT 1",
                    (requester_id, role, resource.resource_id, [resource.name.lower(), resource.resource_id.lower()]),
                )
            ).fetchone()
        return PendingAccess(*row) if row else None


class PostgresApprovalStore:
    def __init__(self, pool: AsyncConnectionPool) -> None:
        self._pool = pool

    async def open(
        self, approval_key: str, run_id: str, requester_id: str, call: ToolCall, route: ApprovalRoute
    ) -> tuple[str, bool]:
        args = call.arguments
        async with self._pool.connection() as conn:
            row = await (
                await conn.execute(
                    "INSERT INTO approvals (approval_key, run_id, requester_id, system, role, reason, status, "
                    "approver_id, approver_group, risk, resource_id, target, route_note, auto_approve, "
                    "requested_seconds) "
                    "VALUES (%s, %s, %s, %s, %s, %s, 'PENDING', %s, %s, %s, %s, %s, %s, %s, %s) "
                    "ON CONFLICT (approval_key) DO UPDATE SET approval_key = EXCLUDED.approval_key "
                    "RETURNING approval_id::text, (xmax = 0)",
                    (
                        approval_key,
                        run_id,
                        requester_id,
                        args.get("system", ""),
                        args.get("role", ""),
                        args.get("reason", ""),
                        route.approver_id,
                        route.approver_group,
                        route.risk,
                        route.resource_id,
                        route.target,
                        route.note,
                        route.auto_approve,
                        _seconds(args.get("lease_seconds")),
                    ),
                )
            ).fetchone()
        return row[0], bool(row[1])

    async def _settle(self, change: str, approval_id: str, only_if: str = "true") -> ApprovalSummary | None:
        async with self._pool.connection() as conn:
            row = await (
                await conn.execute(
                    f"UPDATE approvals SET {change} WHERE approval_id = %s AND status = 'PENDING' AND {only_if} "
                    "RETURNING approval_id::text, requester_id, COALESCE(NULLIF(target, ''), system), role, "
                    "COALESCE(route_note, '')",
                    (approval_id,),
                )
            ).fetchone()
        return ApprovalSummary(*row) if row else None

    async def escalate(self, approval_id: str) -> ApprovalSummary | None:
        return await self._settle("escalated = true", approval_id)

    async def expire(self, approval_id: str) -> ApprovalSummary | None:
        return await self._settle("status = 'EXPIRED', decided_at = now()", approval_id)

    async def auto_approve(self, approval_id: str) -> ApprovalSummary | None:
        return await self._settle(
            "status = 'APPROVED', decided_by = 'policy', decided_at = now(), decision_note = route_note",
            approval_id,
            "auto_approve",
        )


CLOSE_REQUEST = {
    "access": "UPDATE approvals SET status = 'EXPIRED', decided_at = now() "
    "WHERE approval_id::text = %s AND status = 'PENDING'",
    "role": "UPDATE role_changes SET status = 'EXPIRED', decided_at = now() "
    "WHERE change_id::text = %s AND status = 'PENDING'",
}


class PostgresApprovalChains:
    def __init__(self, pool: AsyncConnectionPool) -> None:
        self._pool = pool

    async def create(self, chain: ApprovalChain, plans: Sequence[StepPlan]) -> None:
        async with self._pool.connection() as conn, conn.transaction():
            cursor = await conn.execute(
                "INSERT INTO approval_chains (request_id, request_kind, requester_id, subject_id, summary) "
                "VALUES (%s, %s, %s, %s, %s) ON CONFLICT (request_id) DO NOTHING",
                (chain.request_id, chain.request_kind, chain.requester_id, chain.subject_id, chain.summary),
            )
            if cursor.rowcount == 0:
                return
            for position, plan in enumerate(plans, start=1):
                await conn.execute(
                    "INSERT INTO approval_steps "
                    "(request_id, position, total, kind, approver_id, approver_group, reason) "
                    "VALUES (%s, %s, %s, %s, %s, %s, %s)",
                    (
                        chain.request_id,
                        position,
                        len(plans),
                        plan.kind,
                        plan.approver_id,
                        plan.approver_group,
                        plan.reason,
                    ),
                )
            await conn.execute(
                "INSERT INTO approval_events (request_id, kind, actor_id) VALUES (%s, 'requested', %s)",
                (chain.request_id, chain.requester_id),
            )

    async def get(self, request_id: str) -> ApprovalChain | None:
        async with self._pool.connection() as conn:
            row = await (
                await conn.execute(
                    "SELECT request_id, request_kind, requester_id, subject_id, summary FROM approval_chains "
                    "WHERE request_id = %s",
                    (request_id,),
                )
            ).fetchone()
        return ApprovalChain(*row) if row else None

    async def steps(self, request_id: str) -> list[ApprovalStep]:
        async with self._pool.connection() as conn:
            rows = await (
                await conn.execute(
                    f"SELECT {STEP_COLUMNS} FROM approval_steps WHERE request_id = %s ORDER BY position",
                    (request_id,),
                )
            ).fetchall()
        return [ApprovalStep(*row) for row in rows]

    async def activate(
        self,
        request_id: str,
        position: int,
        approver_id: str | None,
        approver_group: str,
        reason: str,
        delegated_from: str | None,
        sla_seconds: int,
    ) -> bool:
        async with self._pool.connection() as conn, conn.transaction():
            cursor = await conn.execute(
                "UPDATE approval_steps SET status = 'PENDING', approver_id = %s, approver_group = %s, reason = %s, "
                "delegated_from = %s, activated_at = now(), due_at = now() + make_interval(secs => %s) "
                "WHERE request_id = %s AND position = %s AND status = 'WAITING'",
                (approver_id, approver_group, reason, delegated_from, sla_seconds, request_id, position),
            )
            if cursor.rowcount == 0:
                return False
            await conn.execute(
                "UPDATE approvals SET approver_id = %s, approver_group = %s, route_note = %s "
                "WHERE approval_id::text = %s AND status = 'PENDING'",
                (approver_id, approver_group, reason, request_id),
            )
        return True

    async def escalate(
        self, request_id: str, position: int, level: int, escalated_to: str | None, sla_seconds: int
    ) -> bool:
        async with self._pool.connection() as conn, conn.transaction():
            cursor = await conn.execute(
                "UPDATE approval_steps SET escalation_level = %s, escalated_to = COALESCE(%s, escalated_to), "
                "due_at = CASE WHEN %s::text IS NULL THEN NULL ELSE now() + make_interval(secs => %s) END "
                "WHERE request_id = %s AND position = %s AND status = 'PENDING' AND escalation_level < %s",
                (level, escalated_to, escalated_to, sla_seconds, request_id, position, level),
            )
            if cursor.rowcount == 0:
                return False
            await conn.execute(
                "UPDATE approvals SET escalated = true WHERE approval_id::text = %s AND status = 'PENDING'",
                (request_id,),
            )
        return True

    async def expire(self, request_id: str) -> bool:
        async with self._pool.connection() as conn, conn.transaction():
            kind = await (
                await conn.execute("SELECT request_kind FROM approval_chains WHERE request_id = %s", (request_id,))
            ).fetchone()
            steps = await conn.execute(
                "UPDATE approval_steps SET status = 'EXPIRED', due_at = NULL "
                "WHERE request_id = %s AND status IN ('WAITING', 'PENDING')",
                (request_id,),
            )
            closed = await conn.execute(CLOSE_REQUEST[kind[0]], (request_id,)) if kind else None
        return steps.rowcount > 0 or bool(closed and closed.rowcount > 0)

    async def event(
        self, request_id: str, position: int | None, kind: str, actor_id: str, target: str | None, note: str
    ) -> None:
        async with self._pool.connection() as conn:
            await conn.execute(
                "INSERT INTO approval_events (request_id, position, kind, actor_id, target, note) "
                "VALUES (%s, %s, %s, %s, %s, %s)",
                (request_id, position, kind, actor_id, target, note),
            )


class PostgresDelegations:
    def __init__(self, pool: AsyncConnectionPool) -> None:
        self._pool = pool

    async def active_for(self, user_id: str) -> str | None:
        async with self._pool.connection() as conn:
            row = await (
                await conn.execute(
                    "SELECT delegate_id FROM approval_delegations "
                    "WHERE delegator_id = %s AND starts_at <= now() AND ends_at > now()",
                    (user_id,),
                )
            ).fetchone()
        return row[0] if row else None


class _IncidentWorkspace:
    def __init__(self, conn: AsyncConnection) -> None:
        self._conn = conn

    async def find_report(self, report_id: str) -> IncidentResult | None:
        row = await (
            await self._conn.execute(
                "SELECT i.incident_id::text, i.title, i.reporter_count FROM incident_reports r "
                "JOIN incidents i ON i.incident_id = r.incident_id WHERE r.report_id = %s",
                (report_id,),
            )
        ).fetchone()
        return None if row is None else IncidentResult(row[0], row[1], created=False, reporter_count=row[2])

    async def find_similar_open(
        self, embedding: Sequence[float], window_minutes: int, threshold: float
    ) -> tuple[str, str] | None:
        row = await (
            await self._conn.execute(
                _FIND_SIMILAR_INCIDENT_SQL,
                {"window": window_minutes, "embedding": vector_literal(embedding), "threshold": threshold},
            )
        ).fetchone()
        return None if row is None else (row[0], row[1])

    async def find_open_for_system(self, system: str, window_minutes: int) -> tuple[str, str] | None:
        row = await (
            await self._conn.execute(
                "SELECT incident_id::text, title FROM incidents WHERE status = 'OPEN' AND system = %s "
                "AND updated_at > now() - make_interval(mins => %s) ORDER BY updated_at DESC LIMIT 1",
                (system, window_minutes),
            )
        ).fetchone()
        return None if row is None else (row[0], row[1])

    async def open_incident(self, title: str, embedding: Sequence[float], system: str | None) -> str:
        row = await (
            await self._conn.execute(
                "INSERT INTO incidents (title, embedding, system) VALUES (%s, %s::vector, %s) "
                "RETURNING incident_id::text",
                (title, vector_literal(embedding), system),
            )
        ).fetchone()
        return row[0]

    async def add_report(self, report_id: str, incident_id: str, reporter_id: str, text: str) -> int:
        await self._conn.execute(
            "INSERT INTO incident_reports (report_id, incident_id, reporter_id, text) VALUES (%s, %s, %s, %s)",
            (report_id, incident_id, reporter_id, text),
        )
        row = await (
            await self._conn.execute(
                "UPDATE incidents SET reporter_count = "
                "(SELECT count(DISTINCT reporter_id) FROM incident_reports WHERE incident_id = %s), updated_at = now() "
                "WHERE incident_id = %s RETURNING reporter_count",
                (incident_id, incident_id),
            )
        ).fetchone()
        return row[0]

    async def latest_update(self, incident_id: str) -> str | None:
        row = await (
            await self._conn.execute(
                "SELECT text FROM incident_updates WHERE incident_id = %s ORDER BY created_at DESC, update_id DESC "
                "LIMIT 1",
                (incident_id,),
            )
        ).fetchone()
        return None if row is None else row[0]

    async def record(self, actor_id: str, action: str, detail: dict[str, Any]) -> None:
        await _record(self._conn, actor_id, action, detail)


class PostgresIncidentUnitOfWork:
    def __init__(self, pool: AsyncConnectionPool) -> None:
        self._pool = pool

    @asynccontextmanager
    async def begin_exclusive(self) -> AsyncIterator[_IncidentWorkspace]:
        async with self._pool.connection() as conn, conn.transaction():
            await conn.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (INCIDENT_DEDUP_LOCK,))
            yield _IncidentWorkspace(conn)


class PostgresAnswerCache:
    def __init__(self, pool: AsyncConnectionPool) -> None:
        self._pool = pool

    async def find(
        self, groups_key: str, embedding: Sequence[float], ttl_hours: int, threshold: float
    ) -> CachedAnswer | None:
        params = {
            "groups_key": groups_key,
            "ttl": ttl_hours,
            "embedding": vector_literal(embedding),
            "threshold": threshold,
        }
        async with self._pool.connection() as conn:
            row = await (await conn.execute(_FIND_CACHED_SQL, params)).fetchone()
            if row is None:
                return None
            await conn.execute("UPDATE answer_cache SET hits = hits + 1 WHERE cache_id = %s", (row[0],))
        return CachedAnswer(answer=row[1], citations=[ChunkResult(**citation) for citation in row[2]])

    async def save(
        self,
        question: str,
        embedding: Sequence[float],
        groups_key: str,
        answer: str,
        citations: list[ChunkResult],
        version_ids: list[str],
    ) -> None:
        async with self._pool.connection() as conn:
            await conn.execute(
                "INSERT INTO answer_cache (question, embedding, groups_key, answer, citations, version_ids) "
                "VALUES (%s, %s::vector, %s, %s, %s, %s::uuid[])",
                (
                    question,
                    vector_literal(embedding),
                    groups_key,
                    answer,
                    Jsonb([asdict(citation) for citation in citations]),
                    version_ids,
                ),
            )
