import asyncio
import os

import pytest
from psycopg import AsyncConnection
from psycopg.types.json import Jsonb

from scripts import purge_test_accounts
from tests.integration.conftest import vector

pytestmark = pytest.mark.integration

EVAL_TICKET = "00000000-0000-4000-8000-000000000001"
REAL_TICKET = "00000000-0000-4000-8000-000000000002"
EVAL_INCIDENT = "00000000-0000-4000-8000-0000000000a1"
SHARED_INCIDENT = "00000000-0000-4000-8000-0000000000a2"
EVAL_GRANT = "00000000-0000-4000-8000-0000000000b1"
REAL_GRANT = "00000000-0000-4000-8000-0000000000b2"


async def seed(db) -> None:
    flat = str(vector(0))
    async with db.connection() as conn:
        await conn.execute(
            "INSERT INTO tickets (ticket_id, title, description, requester_id) VALUES "
            "(%s, 'Eval', 'd', 'eval-alice'), (%s, 'Real', 'd', 'alice')",
            (EVAL_TICKET, REAL_TICKET),
        )
        await conn.execute(
            "INSERT INTO ticket_comments (ticket_id, author_id, text) VALUES (%s, 'sam', 'x'), (%s, 'sam', 'y')",
            (EVAL_TICKET, REAL_TICKET),
        )
        await conn.execute(
            "INSERT INTO incidents (incident_id, title, embedding, status, reporter_count) VALUES "
            "(%s, 'Eval outage', %s::vector, 'OPEN', 1), (%s, 'Shared outage', %s::vector, 'OPEN', 2)",
            (EVAL_INCIDENT, flat, SHARED_INCIDENT, flat),
        )
        await conn.execute(
            "INSERT INTO incident_reports (report_id, incident_id, reporter_id, text) VALUES "
            "('r1', %s, 'eval-bob', 'down'), ('r2', %s, 'eval-bob', 'down'), ('r3', %s, 'priya', 'down')",
            (EVAL_INCIDENT, SHARED_INCIDENT, SHARED_INCIDENT),
        )
        await conn.execute(
            "INSERT INTO incident_updates (incident_id, author_id, kind, text) VALUES (%s, 'erin', 'update', 'on it')",
            (EVAL_INCIDENT,),
        )
        await conn.execute(
            "INSERT INTO approvals (approval_key, run_id, requester_id, system, role, reason, status) VALUES "
            "('k1', 'run-1', 'eval-alice', 'jira', 'read', '', 'PENDING'), "
            "('k2', 'run-2', 'alice', 'jira', 'read', '', 'PENDING')"
        )
        await conn.execute(
            "INSERT INTO approval_chains (request_id, request_kind, requester_id, subject_id, summary) VALUES "
            "('c1', 'access', 'eval-alice', 'eval-alice', 's'), ('c2', 'access', 'alice', 'alice', 's')"
        )
        await conn.execute(
            "INSERT INTO access_grants (grant_id, run_id, requester_id, system, role) VALUES "
            "(%s, 'run-1', 'warm-alice', 'jira', 'read'), (%s, 'run-2', 'alice', 'jira', 'read')",
            (EVAL_GRANT, REAL_GRANT),
        )
        await conn.execute(
            "INSERT INTO access_usage (grant_id, source, last_used_at) VALUES "
            "(%s, 'audit-log', now()), (%s, 'audit-log', now())",
            (EVAL_GRANT, REAL_GRANT),
        )
        await conn.execute(
            "INSERT INTO governance_recommendations (fingerprint, kind, severity, action, grant_id, holder_id, "
            "title, summary) VALUES "
            "('eligibility:e', 'eligibility', 'high', 'revoke', %s, 'warm-alice', 't', 's'), "
            "('drift-unknown:e', 'drift-unknown', 'high', 'remove-binding', NULL, 'eval-bob', 't', 's'), "
            "('eligibility:r', 'eligibility', 'high', 'revoke', %s, 'alice', 't', 's')",
            (EVAL_GRANT, REAL_GRANT),
        )
        review = await (
            await conn.execute(
                "INSERT INTO access_reviews (name, created_by, deadline) VALUES ('Q4', 'dave', now()) "
                "RETURNING review_id"
            )
        ).fetchone()
        await conn.execute(
            "INSERT INTO access_review_items (review_id, grant_id, holder_id, system, role) VALUES "
            "(%s, %s, 'warm-alice', 'jira', 'read'), (%s, %s, 'alice', 'jira', 'read')",
            (review[0], EVAL_GRANT, review[0], REAL_GRANT),
        )
        await conn.execute(
            "INSERT INTO audit_log (actor_id, action, detail) VALUES "
            "('warm-alice', 'agent.retrieve', '{}'), ('agent', 'harness.answered-from-sources', %s), "
            "('alice', 'agent.retrieve', '{}'), ('agent', 'harness.answered-from-sources', %s)",
            (Jsonb({"user": "eval-bob"}), Jsonb({"user": "alice"})),
        )
        await conn.execute(
            "INSERT INTO notifications (user_id, kind, title) VALUES ('eval-alice', 'k', 't'), ('alice', 'k', 't')"
        )


async def left(db, table: str) -> int:
    async with db.connection() as conn:
        return (await (await conn.execute(f"SELECT count(*) FROM {table}")).fetchone())[0]


async def test_the_cleanup_removes_only_what_eval_and_warm_accounts_made(db) -> None:
    await seed(db)
    async with await AsyncConnection.connect(os.environ["DATABASE_URL"]) as conn:
        removed = await purge_test_accounts.remove(conn)
    assert removed == {
        "ticket_comments": 1,
        "tickets": 1,
        "incidents": 1,
        "approval_chains": 1,
        "approvals": 1,
        "governance_recommendations": 2,
        "access_usage": 1,
        "access_review_items": 1,
        "access_grants": 1,
        "tool_actions": 0,
        "notifications": 1,
        "audit_log": 2,
    }
    for table, count in (
        ("tickets", 1),
        ("ticket_comments", 1),
        ("incidents", 1),
        ("incident_reports", 2),
        ("incident_updates", 0),
        ("approvals", 1),
        ("approval_chains", 1),
        ("access_grants", 1),
        ("governance_recommendations", 1),
        ("access_usage", 1),
        ("access_review_items", 1),
        ("audit_log", 2),
        ("notifications", 1),
    ):
        assert await left(db, table) == count, table


async def test_a_dry_run_counts_the_rows_and_keeps_them(db, capsys: pytest.CaptureFixture[str]) -> None:
    await seed(db)
    assert await asyncio.to_thread(purge_test_accounts.run, ["--dry-run"], os.environ) == 0
    assert "Would remove" in capsys.readouterr().out
    assert await left(db, "tickets") == 2
    assert await asyncio.to_thread(purge_test_accounts.run, [], os.environ) == 0
    assert "Removed" in capsys.readouterr().out
    assert await left(db, "tickets") == 1
