import asyncio
import os
from datetime import UTC, datetime

import pytest
from psycopg.types.json import Jsonb

from api.insights import impact
from api.insights.postgres import PostgresInsights
from scripts import history, seed_history
from tests.integration.conftest import vector

pytestmark = pytest.mark.integration

REAL = {
    "tickets": "SELECT count(*) FROM tickets WHERE requester_id = 'real-user'",
    "ticket_comments": "SELECT count(*) FROM ticket_comments WHERE author_id = 'real-user'",
    "approvals": "SELECT count(*) FROM approvals WHERE requester_id = 'real-user'",
    "access_grants": "SELECT count(*) FROM access_grants WHERE requester_id = 'real-user'",
    "tool_actions": "SELECT count(*) FROM tool_actions WHERE user_id = 'real-user'",
    "incidents": "SELECT count(*) FROM incidents WHERE title = 'Real outage'",
    "incident_reports": "SELECT count(*) FROM incident_reports WHERE reporter_id = 'real-user'",
    "incident_updates": "SELECT count(*) FROM incident_updates WHERE author_id = 'real-user'",
    "answer_cache": "SELECT count(*) FROM answer_cache WHERE groups_key = 'employees'",
    "audit_log": "SELECT count(*) FROM audit_log WHERE actor_id = 'real-user'",
}


def end() -> datetime:
    return seed_history.anchor(datetime.now(UTC))


async def real_rows(db) -> None:
    async with db.connection() as conn:
        ticket = await (
            await conn.execute(
                "INSERT INTO tickets (title, description, status, requester_id) "
                "VALUES ('VPN keeps dropping', 'since Monday', 'RESOLVED', 'real-user') RETURNING ticket_id"
            )
        ).fetchone()
        await conn.execute(
            "INSERT INTO ticket_comments (ticket_id, author_id, text) VALUES (%s, 'real-user', 'still broken')", ticket
        )
        await conn.execute(
            "INSERT INTO approvals (approval_key, requester_id, system, role, status, decided_by) "
            "VALUES ('agent-1:2', 'real-user', 'Jira', 'read', 'GRANTED', 'policy')"
        )
        await conn.execute(
            "INSERT INTO access_grants (run_id, requester_id, system, role) "
            "VALUES ('agent-1', 'real-user', 'Jira', 'read')"
        )
        await conn.execute(
            "INSERT INTO tool_actions (idempotency_key, tool, arguments, user_id, status) "
            "VALUES ('agent-1:2', 'request_access', '{}', 'real-user', 'COMPLETED')"
        )
        incident = await (
            await conn.execute(
                "INSERT INTO incidents (title, embedding, system) VALUES ('Real outage', %s::vector, 'vpn') "
                "RETURNING incident_id",
                (str(vector(1)),),
            )
        ).fetchone()
        await conn.execute(
            "INSERT INTO incident_reports (report_id, incident_id, reporter_id, text) "
            "VALUES ('seed-lookalike', %s, 'real-user', 'VPN down')",
            incident,
        )
        await conn.execute(
            "INSERT INTO incident_updates (incident_id, author_id, kind, text) "
            "VALUES (%s, 'real-user', 'update', 'on it')",
            incident,
        )
        await conn.execute(
            "INSERT INTO answer_cache (question, embedding, groups_key, answer, citations, version_ids) "
            "VALUES ('vpn?', %s::vector, 'employees', 'Use the client.', '[]', '{}')",
            (str(vector(2)),),
        )
        await conn.execute(
            "INSERT INTO audit_log (actor_id, action, detail) VALUES ('real-user', 'agent.retrieve', %s)",
            (Jsonb({"query": "vpn", "synthetic": False}),),
        )


async def counted(db, queries: dict[str, str]) -> dict[str, int]:
    async with db.connection() as conn:
        return {name: (await (await conn.execute(sql)).fetchone())[0] for name, sql in queries.items()}


async def everything(db) -> dict[str, int]:
    return await counted(db, {table: f"SELECT count(*) FROM {table}" for table in REAL})


async def test_seeding_twice_writes_the_same_history_and_purge_removes_only_marked_rows(db) -> None:
    await real_rows(db)
    made = history.generate(end(), days=history.MIN_DAYS)
    expected = {table: len(getattr(made, name)) for name, table, _ in seed_history.TABLES}
    async with db.connection() as conn:
        removed, written = await seed_history.replace(conn, made)
    assert sum(removed.values()) == 0 and written == expected
    first = await everything(db)
    async with db.connection() as conn:
        removed, written = await seed_history.replace(conn, made)
    assert removed == written == expected
    assert await everything(db) == first
    async with db.connection() as conn:
        assert await seed_history.remove(conn) == expected
    assert await counted(db, REAL) == dict.fromkeys(REAL, 1)
    assert await everything(db) == dict.fromkeys(REAL, 1)


async def test_the_cli_seeds_and_purges_the_database_in_database_url(db, capsys: pytest.CaptureFixture[str]) -> None:
    until = end().isoformat()
    assert await asyncio.to_thread(seed_history.run, ["--days", "28", "--until", until], os.environ) == 0
    assert "Wrote synthetic rows:" in capsys.readouterr().out
    assert (await everything(db))["tickets"] > 0
    assert await asyncio.to_thread(seed_history.run, ["--purge"], os.environ) == 0
    assert "Removed synthetic rows:" in capsys.readouterr().out
    assert sum((await everything(db)).values()) == 0


async def test_the_seeded_history_tells_the_impact_story(db) -> None:
    async with db.connection() as conn:
        await seed_history.replace(conn, history.generate(end()))
    assert await counted(
        db,
        {
            "open_tickets": "SELECT count(*) FROM tickets WHERE status <> 'RESOLVED'",
            "pending": "SELECT count(*) FROM approvals WHERE status IN ('PENDING', 'APPROVED')",
            "live_grants": "SELECT count(*) FROM access_grants WHERE revoked_at IS NULL",
            "open_incidents": "SELECT count(*) FROM incidents WHERE status <> 'RESOLVED'",
        },
    ) == {"open_tickets": 0, "pending": 0, "live_grants": 0, "open_incidents": 0}
    report = await impact.impact(PostgresInsights(db), impact.window("90d"), datetime.now(UTC))
    assert report["synthetic_share"] == 1.0
    compared = {row["key"]: (row["before"], row["after"]) for row in report["before_after"]["metrics"]}
    before, after = compared["deflection_rate"]
    assert before < 0.5 < after
    before, after = compared["time_to_access_seconds"]
    assert before > 6 * 3600 and after < 30 * 60
    before, after = compared["auto_approval_rate"]
    assert before < after
    assert report["hygiene"]["standing_privileged_start"] > report["hygiene"]["standing_privileged_end"] == 0
    assert report["hero"]["hours_saved"] > 50 and report["adoption"]["weekly_active"] >= 8
    assert {row["key"] for row in report["topics"]} >= {"VPN", "MFA", "Access"}
