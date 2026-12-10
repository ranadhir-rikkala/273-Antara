from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import Any

from psycopg.types.json import Jsonb
from psycopg_pool import AsyncConnectionPool

from common.models import GovernanceFinding, SodRule
from common.names import GOVERNANCE_AGENT, Synthetic, TestAccounts

GRANT_KEYS = (
    "grant_id",
    "requester_id",
    "system",
    "role",
    "connector",
    "locator",
    "principal",
    "binding",
    "granted_at",
    "expires_at",
)
FINDING_KEYS = (
    "recommendation_id",
    "fingerprint",
    "kind",
    "category",
    "severity",
    "action",
    "status",
    "grant_id",
    "holder_id",
    "resource_id",
    "system",
    "role",
    "title",
    "summary",
    "explanation",
    "explained_by",
    "evidence",
    "scan_id",
    "created_at",
    "decided_by",
    "decided_at",
    "decision_note",
    "outcome",
)
FINDING_COLUMNS = ", ".join(f"{key}::text" if key in ("recommendation_id", "scan_id") else key for key in FINDING_KEYS)
REVIEW_KEYS = (
    "review_id",
    "name",
    "department",
    "created_by",
    "created_at",
    "deadline",
    "auto_revoke",
    "status",
    "closed_at",
    "closed_by",
)
ITEM_KEYS = (
    "item_id",
    "review_id",
    "grant_id",
    "holder_id",
    "reviewer_id",
    "system",
    "role",
    "resource_id",
    "granted_at",
    "expires_at",
    "decision",
    "decided_by",
    "decided_at",
    "note",
    "outcome",
)
SEVERITY_ORDER = "CASE severity WHEN 'high' THEN 0 WHEN 'medium' THEN 1 ELSE 2 END"
REAL_HOLDER = "coalesce(holder_id, '') !~ %s"


def _rows(keys: Sequence[str], rows: Sequence[tuple]) -> list[dict[str, Any]]:
    return [dict(zip(keys, row, strict=True)) for row in rows]


def _columns(keys: Sequence[str], text: Sequence[str]) -> str:
    return ", ".join(f"{key}::text" if key in text else key for key in keys)


class PostgresGovernance:
    def __init__(self, pool: AsyncConnectionPool) -> None:
        self._pool = pool

    async def _fetch(self, query: str, params: Sequence[Any] | Mapping[str, Any] = ()) -> list[tuple]:
        async with self._pool.connection() as conn:
            return await (await conn.execute(query, params)).fetchall()

    async def _change(self, query: str, params: Sequence[Any]) -> int:
        async with self._pool.connection() as conn:
            return (await conn.execute(query, params)).rowcount

    async def open_grants(self) -> list[dict[str, Any]]:
        rows = await self._fetch(
            f"SELECT {_columns(GRANT_KEYS, ('grant_id',))} FROM access_grants "
            "WHERE revoked_at IS NULL AND grant_id::text NOT LIKE %s ORDER BY granted_at",
            (Synthetic.UUID_PATTERN,),
        )
        return _rows(GRANT_KEYS, rows)

    async def ended_bindings(self) -> list[dict[str, Any]]:
        rows = await self._fetch(
            "SELECT DISTINCT connector, locator, principal, role FROM access_grants "
            "WHERE revoked_at IS NOT NULL AND connector IS NOT NULL AND principal IS NOT NULL"
        )
        return _rows(("connector", "locator", "principal", "role"), rows)

    async def last_used(self) -> dict[str, datetime]:
        return dict(await self._fetch("SELECT grant_id, max(last_used_at) FROM access_usage GROUP BY grant_id"))

    async def sod_rules(self) -> list[SodRule]:
        rows = await self._fetch(
            "SELECT rule_id, name, left_entitlement, right_entitlement, severity, rationale FROM sod_rules "
            "WHERE enabled ORDER BY rule_id"
        )
        return [SodRule(*row) for row in rows]

    async def open_fingerprints(self, category: str) -> dict[str, str]:
        rows = await self._fetch(
            "SELECT fingerprint, recommendation_id::text FROM governance_recommendations "
            "WHERE status = 'OPEN' AND category = %s",
            (category,),
        )
        return dict(rows)

    async def history(self, category: str) -> dict[str, tuple[str, datetime | None]]:
        rows = await self._fetch(
            "SELECT DISTINCT ON (fingerprint) fingerprint, status, decided_at FROM governance_recommendations "
            "WHERE category = %s AND status <> 'OPEN' "
            "ORDER BY fingerprint, status = 'DISMISSED' DESC, decided_at DESC NULLS LAST",
            (category,),
        )
        return {fingerprint: (status, decided) for fingerprint, status, decided in rows}

    async def add(self, finding: GovernanceFinding, status: str, scan_id: str | None) -> str | None:
        decided = status != "OPEN"
        rows = await self._fetch(
            "INSERT INTO governance_recommendations (fingerprint, kind, category, severity, action, status, "
            "grant_id, holder_id, resource_id, system, role, title, summary, evidence, scan_id, decided_by, "
            "decided_at) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, "
            "CASE WHEN %s THEN now() END) ON CONFLICT (fingerprint) WHERE status = 'OPEN' DO NOTHING "
            "RETURNING recommendation_id::text",
            (
                finding.fingerprint,
                finding.kind,
                finding.category,
                finding.severity,
                finding.action,
                status,
                finding.grant_id,
                finding.holder_id,
                finding.resource_id,
                finding.system,
                finding.role,
                finding.title,
                finding.summary,
                Jsonb(finding.evidence),
                scan_id,
                GOVERNANCE_AGENT if decided else None,
                decided,
            ),
        )
        return rows[0][0] if rows else None

    async def resolve(self, recommendation_ids: Sequence[str]) -> int:
        if not recommendation_ids:
            return 0
        return await self._change(
            "UPDATE governance_recommendations SET status = 'RESOLVED', decided_by = %s, decided_at = now(), "
            "updated_at = now() WHERE recommendation_id::text = ANY(%s) AND status = 'OPEN'",
            (GOVERNANCE_AGENT, list(recommendation_ids)),
        )

    async def start_scan(self, trigger: str) -> str:
        rows = await self._fetch(
            "INSERT INTO governance_scans (trigger) VALUES (%s) RETURNING scan_id::text", (trigger,)
        )
        return rows[0][0]

    async def finish_scan(self, scan_id: str, stats: dict[str, Any]) -> None:
        await self._change(
            "UPDATE governance_scans SET finished_at = now(), stats = %s WHERE scan_id::text = %s",
            (Jsonb(stats), scan_id),
        )

    async def unexplained(self, limit: int) -> list[dict[str, Any]]:
        rows = await self._fetch(
            f"SELECT {FINDING_COLUMNS} FROM governance_recommendations WHERE status = 'OPEN' "
            f"AND explanation IS NULL AND {REAL_HOLDER} ORDER BY created_at DESC LIMIT %s",
            (TestAccounts.PATTERN, limit),
        )
        return _rows(FINDING_KEYS, rows)

    async def explain(self, recommendation_id: str, text: str, by: str) -> None:
        await self._change(
            "UPDATE governance_recommendations SET explanation = %s, explained_by = %s, updated_at = now() "
            "WHERE recommendation_id::text = %s",
            (text, by, recommendation_id),
        )

    async def recommendations(self, statuses: Sequence[str], category: str | None, limit: int) -> list[dict[str, Any]]:
        rows = await self._fetch(
            f"SELECT {FINDING_COLUMNS} FROM governance_recommendations WHERE status = ANY(%s) "
            f"AND (%s::text IS NULL OR category = %s) AND {REAL_HOLDER} ORDER BY {SEVERITY_ORDER}, "
            "coalesce(decided_at, created_at) DESC LIMIT %s",
            (list(statuses), category, category, TestAccounts.PATTERN, limit),
        )
        return _rows(FINDING_KEYS, rows)

    async def find(self, recommendation_id: str) -> dict[str, Any] | None:
        rows = await self._fetch(
            f"SELECT {FINDING_COLUMNS} FROM governance_recommendations WHERE recommendation_id::text = %s",
            (recommendation_id,),
        )
        return _rows(FINDING_KEYS, rows)[0] if rows else None

    async def decide(
        self, recommendation_id: str, status: str, actor_id: str, note: str, outcome: dict[str, Any] | None
    ) -> bool:
        return (
            await self._change(
                "UPDATE governance_recommendations SET status = %s, decided_by = %s, decided_at = now(), "
                "decision_note = %s, outcome = %s, updated_at = now() "
                "WHERE recommendation_id::text = %s AND status = 'OPEN'",
                (status, actor_id, note, Jsonb(outcome) if outcome is not None else None, recommendation_id),
            )
            == 1
        )

    async def settle(self, recommendation_id: str, status: str, outcome: dict[str, Any]) -> None:
        await self._change(
            "UPDATE governance_recommendations SET status = %s, outcome = %s, updated_at = now() "
            "WHERE recommendation_id::text = %s",
            (status, Jsonb(outcome), recommendation_id),
        )

    async def last_scan(self) -> dict[str, Any] | None:
        rows = await self._fetch(
            "SELECT scan_id::text, trigger, started_at, finished_at, stats FROM governance_scans "
            "ORDER BY started_at DESC LIMIT 1"
        )
        return _rows(("scan_id", "trigger", "started_at", "finished_at", "stats"), rows)[0] if rows else None

    async def trail(
        self, prefixes: Sequence[str], since: datetime, limit: int, actor: str | None = None
    ) -> list[dict[str, Any]]:
        rows = await self._fetch(
            "SELECT t.audit_id, t.actor_id, t.action, t.detail, t.created_at, jsonb_strip_nulls(jsonb_build_object("
            "'requester_id', coalesce(a.requester_id, g.requester_id), "
            "'resource', coalesce(r.name, a.target, a.system, g.system), 'role', coalesce(a.role, g.role), "
            "'seconds', coalesce(a.requested_seconds, round(extract(epoch FROM g.expires_at - g.granted_at))::int))) "
            "FROM (SELECT * FROM ("
            "SELECT audit_id::text AS audit_id, actor_id, action, detail, created_at FROM audit_log "
            "WHERE created_at >= %(since)s AND action LIKE ANY(%(patterns)s) "
            "AND (%(actor)s::text IS NULL OR actor_id = %(actor)s) "
            "AND actor_id !~ %(tests)s AND coalesce(detail->>'user', '') !~ %(tests)s "
            "AND coalesce(detail->>'requester_id', '') !~ %(tests)s "
            "AND coalesce(detail->>'holder_id', '') !~ %(tests)s "
            "AND coalesce(detail->>'approver', '') !~ %(tests)s "
            "AND NOT EXISTS (SELECT 1 FROM access_grants tg WHERE tg.grant_id::text = audit_log.detail->>'grant_id' "
            "AND tg.requester_id ~ %(tests)s) "
            "AND NOT EXISTS (SELECT 1 FROM approvals ta WHERE ta.approval_id::text = "
            "coalesce(audit_log.detail->>'approval_id', audit_log.detail->>'request_id') "
            "AND ta.requester_id ~ %(tests)s) "
            "AND NOT EXISTS (SELECT 1 FROM approval_chains tc WHERE tc.request_id = audit_log.detail->>'request_id' "
            "AND (tc.requester_id ~ %(tests)s OR tc.subject_id ~ %(tests)s)) "
            "UNION ALL "
            "SELECT 'approval-' || e.event_id, coalesce(e.actor_id, 'system'), 'approval.' || e.kind, "
            "jsonb_strip_nulls(jsonb_build_object('request_id', e.request_id, 'step', e.position, "
            "'on_behalf_of', e.target, 'note', NULLIF(e.note, ''), 'summary', c.summary, "
            "'requester_id', c.requester_id, 'request_kind', c.request_kind)), e.created_at "
            "FROM approval_events e JOIN approval_chains c USING (request_id) "
            "WHERE e.created_at >= %(since)s AND e.kind IN ('approved', 'denied', 'delegated') "
            "AND 'approval.' || e.kind LIKE ANY(%(patterns)s) "
            "AND (%(actor)s::text IS NULL OR e.actor_id = %(actor)s) "
            "AND c.requester_id !~ %(tests)s AND c.subject_id !~ %(tests)s AND coalesce(e.actor_id, '') !~ %(tests)s"
            ") AS trail ORDER BY created_at DESC, audit_id DESC LIMIT %(limit)s) AS t "
            "LEFT JOIN approvals a "
            "ON a.approval_id::text = coalesce(t.detail->>'approval_id', t.detail->>'request_id') "
            "LEFT JOIN resources r ON r.resource_id = a.resource_id "
            "LEFT JOIN access_grants g ON g.grant_id::text = t.detail->>'grant_id' "
            "ORDER BY t.created_at DESC, t.audit_id DESC",
            {
                "since": since,
                "patterns": [f"{prefix}%" for prefix in prefixes],
                "actor": actor,
                "limit": limit,
                "tests": TestAccounts.PATTERN,
            },
        )
        return _rows(("audit_id", "actor_id", "action", "detail", "created_at", "context"), rows)

    async def record_use(self, grant_id: str, source: str, used_at: datetime) -> bool:
        return (
            await self._change(
                "INSERT INTO access_usage (grant_id, source, last_used_at) SELECT %s, %s, %s WHERE EXISTS "
                "(SELECT 1 FROM access_grants WHERE grant_id::text = %s AND revoked_at IS NULL) "
                "ON CONFLICT (grant_id, source) DO UPDATE SET "
                "last_used_at = greatest(access_usage.last_used_at, EXCLUDED.last_used_at)",
                (grant_id, source, used_at, grant_id),
            )
            == 1
        )


class PostgresReviews:
    def __init__(self, pool: AsyncConnectionPool) -> None:
        self._pool = pool

    async def create_review(
        self,
        name: str,
        department: str | None,
        created_by: str,
        deadline: datetime,
        auto_revoke: bool,
        items: Sequence[dict[str, Any]],
    ) -> str:
        async with self._pool.connection() as conn, conn.transaction():
            row = await (
                await conn.execute(
                    "INSERT INTO access_reviews (name, department, created_by, deadline, auto_revoke) "
                    "VALUES (%s, %s, %s, %s, %s) RETURNING review_id::text",
                    (name, department, created_by, deadline, auto_revoke),
                )
            ).fetchone()
            async with conn.cursor() as cursor:
                await cursor.executemany(
                    "INSERT INTO access_review_items (review_id, grant_id, holder_id, reviewer_id, system, role, "
                    "resource_id, granted_at, expires_at) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s) "
                    "ON CONFLICT (review_id, grant_id) DO NOTHING",
                    [
                        (
                            row[0],
                            item["grant_id"],
                            item["holder_id"],
                            item["reviewer_id"],
                            item["system"],
                            item["role"],
                            item["resource_id"],
                            item["granted_at"],
                            item["expires_at"],
                        )
                        for item in items
                    ],
                )
        return row[0]

    async def _fetch(self, query: str, params: Sequence[Any] = ()) -> list[tuple]:
        async with self._pool.connection() as conn:
            return await (await conn.execute(query, params)).fetchall()

    async def _change(self, query: str, params: Sequence[Any]) -> int:
        async with self._pool.connection() as conn:
            return (await conn.execute(query, params)).rowcount

    async def reviews(self, limit: int) -> list[dict[str, Any]]:
        rows = await self._fetch(
            f"SELECT {_columns(REVIEW_KEYS, ('review_id',))} FROM access_reviews ORDER BY created_at DESC LIMIT %s",
            (limit,),
        )
        return _rows(REVIEW_KEYS, rows)

    async def review(self, review_id: str) -> dict[str, Any] | None:
        rows = await self._fetch(
            f"SELECT {_columns(REVIEW_KEYS, ('review_id',))} FROM access_reviews WHERE review_id::text = %s",
            (review_id,),
        )
        return _rows(REVIEW_KEYS, rows)[0] if rows else None

    async def items(self, review_id: str) -> list[dict[str, Any]]:
        rows = await self._fetch(
            f"SELECT {_columns(ITEM_KEYS, ('item_id', 'review_id'))} FROM access_review_items "
            "WHERE review_id::text = %s ORDER BY holder_id, system, role",
            (review_id,),
        )
        return _rows(ITEM_KEYS, rows)

    async def record_decision(self, item_id: str, decision: str, actor_id: str, note: str) -> bool:
        return (
            await self._change(
                "UPDATE access_review_items SET decision = %s, decided_by = %s, decided_at = now(), note = %s "
                "WHERE item_id::text = %s AND decision IS NULL",
                (decision, actor_id, note, item_id),
            )
            == 1
        )

    async def set_outcome(self, item_id: str, outcome: str) -> None:
        await self._change("UPDATE access_review_items SET outcome = %s WHERE item_id::text = %s", (outcome, item_id))

    async def close_review(self, review_id: str, closed_by: str) -> bool:
        return (
            await self._change(
                "UPDATE access_reviews SET status = 'CLOSED', closed_at = now(), closed_by = %s "
                "WHERE review_id::text = %s AND status = 'OPEN'",
                (closed_by, review_id),
            )
            == 1
        )
