from datetime import datetime, timedelta
from typing import Any

from psycopg.types.json import Jsonb
from psycopg_pool import AsyncConnectionPool

from api.insights.services import OUTCOMES
from common.names import Synthetic, TestAccounts

BUCKET = "date_bin(%s::interval, created_at, timestamptz '2000-01-01 00:00:00+00')"
MATCH_WINDOW = "3 minutes"
OUTCOME_ACTIONS = [f"harness.{event}" for event in OUTCOMES]
PEOPLE = TestAccounts.PATTERN
PERSON_ASKED = "coalesce({row}detail->>'user' !~ %s, {row}detail->>'" + Synthetic.FLAG + "' = 'true')"
ASKED_BY_PERSON = PERSON_ASKED.format(row="")
MARKED = "count(*) FILTER (WHERE {key}::text LIKE %(pattern)s), count(*) FROM {table} WHERE {at} >= %(since)s"


def _named(keys: tuple[str, ...], rows: list[tuple]) -> list[dict[str, Any]]:
    return [dict(zip(keys, row, strict=True)) for row in rows]


class PostgresInsights:
    def __init__(self, pool: AsyncConnectionPool) -> None:
        self._pool = pool

    async def _rows(self, sql: str, params: tuple | dict = ()) -> list[tuple]:
        async with self._pool.connection() as conn:
            return await (await conn.execute(sql, params)).fetchall()

    async def _counts(self, sql: str, params: tuple = ()) -> dict[str, int]:
        return {key: count for key, count in await self._rows(sql, params)}

    async def _one(self, sql: str, params: tuple | dict = ()) -> tuple:
        return (await self._rows(sql, params))[0]

    async def outcomes(self, since: datetime, step: timedelta) -> list[dict[str, Any]]:
        rows = await self._rows(
            f"SELECT {BUCKET}, substr(action, 9), count(DISTINCT coalesce(detail->>'run_id', audit_id::text)) "
            f"FROM audit_log WHERE action LIKE 'harness.%%' AND created_at >= %s AND {ASKED_BY_PERSON} GROUP BY 1, 2",
            (step, since, PEOPLE),
        )
        return _named(("at", "event", "count"), rows)

    async def searches(self, since: datetime, step: timedelta) -> list[dict[str, Any]]:
        rows = await self._rows(
            f"SELECT {BUCKET}, count(*) FROM audit_log WHERE action = 'agent.retrieve' AND created_at >= %s "
            "AND actor_id !~ %s GROUP BY 1",
            (step, since, PEOPLE),
        )
        return _named(("at", "count"), rows)

    async def tool_runs(self, since: datetime) -> list[dict[str, Any]]:
        rows = await self._rows(
            "SELECT tool, status, extract(epoch FROM completed_at - created_at)::float FROM tool_actions "
            "WHERE created_at >= %s AND user_id !~ %s",
            (since, PEOPLE),
        )
        return _named(("tool", "status", "seconds"), rows)

    async def askers(self, since: datetime) -> dict[str, int]:
        return await self._counts(
            "SELECT actor_id, count(*) FROM audit_log WHERE action = 'agent.retrieve' AND created_at >= %s "
            "AND actor_id !~ %s GROUP BY 1",
            (since, PEOPLE),
        )

    async def cache_totals(self) -> dict[str, Any]:
        entries, hits = await self._one("SELECT count(*), coalesce(sum(hits), 0)::int FROM answer_cache")
        return {"entries": entries, "hits": hits}

    async def cache_top(self, limit: int) -> list[dict[str, Any]]:
        rows = await self._rows(
            "SELECT question, hits, created_at FROM answer_cache WHERE hits > 0 "
            "ORDER BY hits DESC, created_at DESC LIMIT %s",
            (limit,),
        )
        return _named(("question", "hits", "created_at"), rows)

    async def handoffs(self, since: datetime) -> int:
        (count,) = await self._one(
            "SELECT count(*) FROM tickets WHERE handoff_run_id IS NOT NULL AND created_at >= %s AND requester_id !~ %s",
            (since, PEOPLE),
        )
        return count

    async def open_tickets(self) -> list[dict[str, Any]]:
        rows = await self._rows(
            "SELECT ticket_id::text, title, priority, status, assignee_id, created_at FROM tickets "
            "WHERE status <> 'RESOLVED' AND requester_id !~ %s",
            (PEOPLE,),
        )
        return _named(("ticket_id", "title", "priority", "status", "assignee_id", "created_at"), rows)

    async def opened_tickets(self, since: datetime) -> list[datetime]:
        rows = await self._rows(
            "SELECT created_at FROM tickets WHERE created_at >= %s AND requester_id !~ %s", (since, PEOPLE)
        )
        return [row[0] for row in rows]

    async def resolved_tickets(self, since: datetime) -> list[dict[str, Any]]:
        rows = await self._rows(
            "SELECT priority, assignee_id, created_at, updated_at FROM tickets "
            "WHERE status = 'RESOLVED' AND updated_at >= %s AND requester_id !~ %s",
            (since, PEOPLE),
        )
        return _named(("priority", "assignee_id", "created_at", "resolved_at"), rows)

    async def first_responses(self, since: datetime) -> list[float]:
        rows = await self._rows(
            "SELECT extract(epoch FROM min(c.created_at) - t.created_at)::float FROM tickets t "
            "JOIN ticket_comments c ON c.ticket_id = t.ticket_id AND c.author_id <> t.requester_id "
            "WHERE t.created_at >= %s AND t.requester_id !~ %s GROUP BY t.ticket_id, t.created_at",
            (since, PEOPLE),
        )
        return [row[0] for row in rows]

    async def approvals_since(self, since: datetime) -> list[dict[str, Any]]:
        rows = await self._rows(
            "SELECT approval_id::text, requester_id, coalesce(target, system), role, status, escalated, decided_by, "
            "created_at, "
            "decided_at FROM approvals WHERE (status = 'PENDING' OR created_at >= %s OR decided_at >= %s) "
            "AND requester_id !~ %s",
            (since, since, PEOPLE),
        )
        keys = (
            "approval_id",
            "requester_id",
            "system",
            "role",
            "status",
            "escalated",
            "decided_by",
            "created_at",
            "decided_at",
        )
        return _named(keys, rows)

    async def grants_since(self, since: datetime) -> list[dict[str, Any]]:
        rows = await self._rows(
            "SELECT grant_id::text, system, role, requester_id, granted_at, expires_at, revoked_at FROM access_grants "
            "WHERE (revoked_at IS NULL OR granted_at >= %s OR revoked_at >= %s) AND requester_id !~ %s",
            (since, since, PEOPLE),
        )
        return _named(("grant_id", "system", "role", "requester_id", "granted_at", "expires_at", "revoked_at"), rows)

    async def incidents_since(self, since: datetime) -> list[dict[str, Any]]:
        rows = await self._rows(
            "SELECT i.incident_id::text, i.title, i.system, i.status, i.reporter_count, i.created_at, "
            "CASE WHEN i.status = 'RESOLVED' THEN coalesce((SELECT max(u.created_at) FROM incident_updates u "
            "WHERE u.incident_id = i.incident_id AND u.kind = 'resolved'), i.updated_at) END, "
            "(SELECT min(u.created_at) FROM incident_updates u WHERE u.incident_id = i.incident_id) "
            "FROM incidents i WHERE (i.status = 'OPEN' OR i.created_at >= %s OR i.updated_at >= %s) "
            "AND NOT (EXISTS (SELECT 1 FROM incident_reports r WHERE r.incident_id = i.incident_id) "
            "AND NOT EXISTS (SELECT 1 FROM incident_reports r WHERE r.incident_id = i.incident_id "
            "AND r.reporter_id !~ %s))",
            (since, since, PEOPLE),
        )
        keys = (
            "incident_id",
            "title",
            "system",
            "status",
            "reporter_count",
            "created_at",
            "resolved_at",
            "first_update_at",
        )
        return _named(keys, rows)

    async def reports_since(self, since: datetime) -> list[datetime]:
        rows = await self._rows(
            "SELECT created_at FROM incident_reports WHERE created_at >= %s AND reporter_id !~ %s", (since, PEOPLE)
        )
        return [row[0] for row in rows]

    async def documents(self) -> list[dict[str, Any]]:
        rows = await self._rows(
            "SELECT d.document_id::text, d.title, coalesce(v.status, 'UPLOADED'), "
            "coalesce(v.updated_at, d.created_at), "
            "array(SELECT a.group_name FROM document_acl a WHERE a.document_id = d.document_id ORDER BY 1), "
            "(SELECT count(*) FROM document_chunks c WHERE c.version_id = d.active_version_id)::int, "
            "(SELECT count(*) FROM document_chunks c JOIN document_embeddings e ON e.chunk_id = c.chunk_id "
            "WHERE c.version_id = d.active_version_id)::int "
            "FROM documents d LEFT JOIN LATERAL (SELECT status, updated_at FROM document_versions "
            "WHERE document_id = d.document_id ORDER BY version_number DESC LIMIT 1) v ON true "
            "WHERE d.deleted_at IS NULL AND d.owner_id !~ %s",
            (PEOPLE,),
        )
        return _named(("document_id", "title", "status", "updated_at", "groups", "chunks", "embedded"), rows)

    async def versions_since(self, since: datetime) -> list[dict[str, Any]]:
        rows = await self._rows(
            "SELECT status, created_at, updated_at FROM document_versions WHERE created_at >= %s", (since,)
        )
        return _named(("status", "created_at", "updated_at"), rows)

    async def retrievals(self, since: datetime) -> dict[str, int]:
        return await self._counts(
            "SELECT c.document_id::text, count(DISTINCT a.audit_id)::int FROM audit_log a "
            "CROSS JOIN LATERAL jsonb_array_elements_text(coalesce(a.detail->'chunk_ids', '[]'::jsonb)) "
            "AS ids(chunk_id) "
            "JOIN document_chunks c ON c.chunk_id = ids.chunk_id::uuid "
            "WHERE a.action = 'agent.retrieve' AND a.created_at >= %s GROUP BY 1",
            (since,),
        )

    async def unanswered(self, since: datetime, limit: int) -> list[dict[str, Any]]:
        rows = await self._rows(
            "SELECT h.detail->>'run_id', h.created_at, r.detail->>'query', coalesce(h.detail->>'user', r.actor_id) "
            "FROM audit_log h LEFT JOIN LATERAL (SELECT s.detail, s.actor_id FROM audit_log s "
            "WHERE s.action = 'agent.retrieve' "
            f"AND s.created_at <= h.created_at AND s.created_at > h.created_at - interval '{MATCH_WINDOW}' "
            "AND CASE WHEN s.detail ? 'run_id' THEN s.detail->>'run_id' = h.detail->>'run_id' "
            "ELSE s.actor_id = h.detail->>'user' END "
            "ORDER BY s.created_at DESC LIMIT 1) r ON true "
            "WHERE h.action = 'harness.refused-ungrounded' AND h.created_at >= %s "
            f"AND {PERSON_ASKED.format(row='h.')} "
            "ORDER BY h.created_at DESC LIMIT %s",
            (since, PEOPLE, limit),
        )
        return _named(("run_id", "at", "query", "asked_by"), rows)

    async def deletions_since(self, since: datetime) -> list[dict[str, Any]]:
        rows = await self._rows(
            "SELECT status, started_at, finished_at FROM deletion_jobs WHERE started_at >= %s", (since,)
        )
        return _named(("status", "started_at", "finished_at"), rows)

    async def audit_hourly(self, since: datetime) -> list[dict[str, Any]]:
        rows = await self._rows(
            f"SELECT {BUCKET}, count(*) FROM audit_log WHERE created_at >= %s AND actor_id !~ %s GROUP BY 1",
            (timedelta(hours=1), since, PEOPLE),
        )
        return _named(("at", "count"), rows)

    async def audit_actions(self, since: datetime) -> dict[str, int]:
        return await self._counts(
            "SELECT action, count(*) FROM audit_log WHERE created_at >= %s AND actor_id !~ %s GROUP BY 1",
            (since, PEOPLE),
        )

    async def audit_actors(self, since: datetime) -> dict[str, int]:
        return await self._counts(
            "SELECT actor_id, count(*) FROM audit_log WHERE created_at >= %s AND actor_id !~ %s GROUP BY 1",
            (since, PEOPLE),
        )

    async def question_runs(self, since: datetime) -> list[dict[str, Any]]:
        rows = await self._rows(
            "SELECT r.run_id, r.at, r.event, EXISTS (SELECT 1 FROM tickets t WHERE t.handoff_run_id = r.run_id), "
            "EXISTS (SELECT 1 FROM tickets t WHERE t.handoff_run_id = r.run_id AND t.status = 'RESOLVED') "
            "FROM (SELECT DISTINCT ON (coalesce(detail->>'run_id', audit_id::text)) "
            "coalesce(detail->>'run_id', audit_id::text) AS run_id, created_at AS at, substr(action, 9) AS event "
            f"FROM audit_log WHERE action = ANY(%s) AND created_at >= %s AND {ASKED_BY_PERSON} "
            "ORDER BY coalesce(detail->>'run_id', audit_id::text), created_at) r",
            (OUTCOME_ACTIONS, since, PEOPLE),
        )
        return _named(("run_id", "at", "event", "handed_off", "desk_resolved"), rows)

    async def asks(self, since: datetime) -> list[dict[str, Any]]:
        rows = await self._rows(
            "SELECT actor_id, created_at, detail->>'query' FROM audit_log "
            "WHERE action = 'agent.retrieve' AND created_at >= %s AND actor_id !~ %s",
            (since, PEOPLE),
        )
        return _named(("actor_id", "at", "query"), rows)

    async def ticket_lifecycles(self, since: datetime) -> list[dict[str, Any]]:
        rows = await self._rows(
            "SELECT requester_id, title, created_at, CASE WHEN status = 'RESOLVED' THEN updated_at END, "
            "handoff_run_id IS NOT NULL FROM tickets "
            "WHERE (created_at >= %s OR (status = 'RESOLVED' AND updated_at >= %s)) AND requester_id !~ %s",
            (since, since, PEOPLE),
        )
        return _named(("requester_id", "title", "created_at", "resolved_at", "handoff"), rows)

    async def access_requests(self, since: datetime) -> list[dict[str, Any]]:
        rows = await self._rows(
            "SELECT a.requester_id, a.system, a.role, a.risk, a.approver_group, a.status, a.decided_by, a.escalated, "
            "a.created_at, a.decided_at, g.granted_at, g.expires_at, g.revoked_at FROM approvals a "
            "LEFT JOIN LATERAL (SELECT granted_at, expires_at, revoked_at FROM access_grants "
            "WHERE run_id = a.run_id AND requester_id = a.requester_id ORDER BY granted_at LIMIT 1) g ON true "
            "WHERE a.created_at >= %s AND a.requester_id !~ %s",
            (since, PEOPLE),
        )
        keys = (
            "requester_id",
            "system",
            "role",
            "risk",
            "approver_group",
            "status",
            "decided_by",
            "escalated",
            "created_at",
            "decided_at",
            "granted_at",
            "expires_at",
            "revoked_at",
        )
        return _named(keys, rows)

    async def members(self) -> frozenset[str]:
        return frozenset(user_id for (user_id,) in await self._rows("SELECT user_id FROM directory_users WHERE active"))

    async def synthetic_rows(self, since: datetime) -> dict[str, int]:
        parts = [
            "SELECT count(*) FILTER (WHERE detail @> %(flag)s), count(*) FROM audit_log WHERE created_at >= %(since)s",
            "SELECT " + MARKED.format(key="ticket_id", table="tickets", at="created_at"),
            "SELECT " + MARKED.format(key="approval_id", table="approvals", at="created_at"),
            "SELECT " + MARKED.format(key="grant_id", table="access_grants", at="granted_at"),
            "SELECT " + MARKED.format(key="incident_id", table="incidents", at="created_at"),
        ]
        marked, total = await self._one(
            f"SELECT coalesce(sum(m), 0)::int, coalesce(sum(t), 0)::int FROM ({' UNION ALL '.join(parts)}) c (m, t)",
            {"flag": Jsonb({Synthetic.FLAG: True}), "pattern": Synthetic.UUID_PATTERN, "since": since},
        )
        return {"synthetic": marked, "total": total}

    async def ops_events(self, since: datetime, limit: int) -> list[dict[str, Any]]:
        rows = await self._rows(
            "SELECT kind, actor_id, detail, created_at FROM ops_events WHERE created_at >= %s AND actor_id !~ %s "
            "ORDER BY created_at DESC LIMIT %s",
            (since, PEOPLE, limit),
        )
        return _named(("kind", "actor", "detail", "at"), rows)
