from datetime import UTC, datetime, timedelta

import pytest
from psycopg.types.json import Jsonb

from api.insights.postgres import PostgresInsights
from tests.integration.conftest import vector
from tests.integration.test_ingest_adapters import PUBLIC, SECRET, ingest

pytestmark = pytest.mark.integration

HOUR = timedelta(hours=1)
STEP = timedelta(hours=1)


def since() -> datetime:
    return datetime.now(UTC) - HOUR


async def audit(db, actor: str, action: str, detail: dict, ago: str) -> None:
    async with db.connection() as conn:
        await conn.execute(
            "INSERT INTO audit_log (actor_id, action, detail, created_at) VALUES (%s, %s, %s, now() - %s::interval)",
            (actor, action, Jsonb(detail), ago),
        )


async def run(db, sql: str, *params: object) -> None:
    async with db.connection() as conn:
        await conn.execute(sql, params)


async def test_outcomes_count_each_run_once_and_searches_count_every_search(db) -> None:
    await audit(db, "agent", "harness.answered-from-sources", {"run_id": "r1", "user": "alice"}, "10 minutes")
    await audit(db, "agent", "harness.answered-from-sources", {"run_id": "r1", "user": "alice"}, "9 minutes")
    await audit(db, "agent", "harness.answered-from-sources", {"run_id": "r2", "synthetic": True}, "8 minutes")
    await audit(db, "agent", "harness.secrets-redacted", {"run_id": "r2", "synthetic": True}, "8 minutes")
    await audit(db, "agent", "harness.refused-ungrounded", {"run_id": "r3", "user": "bob"}, "3 days")
    await audit(db, "agent", "harness.answered-from-sources", {"run_id": "r4"}, "7 minutes")
    for who in ("alice", "alice", "bob"):
        await audit(db, who, "agent.retrieve", {"query": "vpn", "chunk_ids": []}, "11 minutes")
    insights = PostgresInsights(db)
    rows = await insights.outcomes(since(), STEP)
    by_event: dict[str, int] = {}
    for row in rows:
        by_event[row["event"]] = by_event.get(row["event"], 0) + row["count"]
        assert row["at"].tzinfo is not None and (row["at"].minute, row["at"].second) == (0, 0)
    assert by_event == {"answered-from-sources": 2, "secrets-redacted": 1}
    assert sum(row["count"] for row in await insights.searches(since(), STEP)) == 3
    assert await insights.askers(since()) == {"alice": 2, "bob": 1}


async def test_tool_runs_cache_totals_and_handoffs(db) -> None:
    await run(
        db,
        "INSERT INTO tool_actions (idempotency_key, tool, arguments, user_id, status, created_at, completed_at) VALUES "
        "('k1', 'request_access', '{}', 'alice', 'COMPLETED', now() - interval '10 seconds', "
        "now() - interval '8 seconds'), "
        "('k2', 'create_ticket', '{}', 'bob', 'PENDING', now(), NULL), "
        "('k3', 'create_ticket', '{}', 'bob', 'COMPLETED', now() - interval '3 days', now() - interval '3 days')",
    )
    literal = str(vector(1))
    await run(
        db,
        "INSERT INTO answer_cache (question, embedding, groups_key, answer, citations, version_ids, hits) VALUES "
        "('How do I reset MFA?', %s::vector, 'employees', 'Use the portal.', '[]', '{}', 3), "
        "('Where is the VPN guide?', %s::vector, 'employees', 'In the wiki.', '[]', '{}', 0)",
        literal,
        literal,
    )
    await run(
        db,
        "INSERT INTO tickets (title, description, requester_id, handoff_run_id) VALUES "
        "('Help with: VPN', 'asked', 'alice', 'agent-1'), ('Dock', 'broken', 'alice', NULL)",
    )
    insights = PostgresInsights(db)
    runs = sorted(await insights.tool_runs(since()), key=lambda row: row["tool"])
    assert [(row["tool"], row["status"]) for row in runs] == [
        ("create_ticket", "PENDING"),
        ("request_access", "COMPLETED"),
    ]
    assert runs[0]["seconds"] is None and runs[1]["seconds"] == pytest.approx(2.0)
    assert await insights.cache_totals() == {"entries": 2, "hits": 3}
    top = await insights.cache_top(5)
    assert [(row["question"], row["hits"]) for row in top] == [("How do I reset MFA?", 3)]
    assert await insights.handoffs(since()) == 1


async def test_the_desk_reads_open_opened_resolved_and_first_responses(db) -> None:
    await run(
        db,
        "INSERT INTO tickets (ticket_id, title, description, priority, status, requester_id, assignee_id, created_at, "
        "updated_at) VALUES "
        "('00000000-0000-0000-0000-0000000000a1', 'Dock', 'd', 'high', 'OPEN', 'alice', NULL, "
        "now() - interval '20 minutes', now() - interval '20 minutes'), "
        "('00000000-0000-0000-0000-0000000000a2', 'Mouse', 'd', 'low', 'IN_PROGRESS', 'bob', 'sam', "
        "now() - interval '3 days', now() - interval '3 days'), "
        "('00000000-0000-0000-0000-0000000000a3', 'Badge', 'd', 'medium', 'RESOLVED', 'alice', 'sam', "
        "now() - interval '30 minutes', now() - interval '5 minutes'), "
        "('00000000-0000-0000-0000-0000000000a4', 'Chair', 'd', 'medium', 'RESOLVED', 'alice', 'sam', "
        "now() - interval '5 days', now() - interval '4 days')",
    )
    await run(
        db,
        "INSERT INTO ticket_comments (ticket_id, author_id, text, created_at) VALUES "
        "('00000000-0000-0000-0000-0000000000a1', 'alice', 'any news?', now() - interval '15 minutes'), "
        "('00000000-0000-0000-0000-0000000000a1', 'sam', 'on it', now() - interval '10 minutes'), "
        "('00000000-0000-0000-0000-0000000000a1', 'sam', 'done soon', now() - interval '5 minutes')",
    )
    insights = PostgresInsights(db)
    open_rows = sorted(await insights.open_tickets(), key=lambda row: row["title"])
    assert [(row["title"], row["priority"], row["status"], row["assignee_id"]) for row in open_rows] == [
        ("Dock", "high", "OPEN", None),
        ("Mouse", "low", "IN_PROGRESS", "sam"),
    ]
    assert open_rows[0]["ticket_id"] == "00000000-0000-0000-0000-0000000000a1"
    assert len(await insights.opened_tickets(since())) == 2
    resolved = await insights.resolved_tickets(since())
    assert [(row["priority"], row["assignee_id"]) for row in resolved] == [("medium", "sam")]
    assert resolved[0]["resolved_at"] - resolved[0]["created_at"] == timedelta(minutes=25)
    assert [round(value) for value in await insights.first_responses(since())] == [600]


async def test_approvals_include_everything_pending_and_anything_that_moved_in_the_window(db) -> None:
    await run(
        db,
        "INSERT INTO approvals (requester_id, system, role, status, escalated, decided_by, created_at, decided_at) "
        "VALUES "
        "('alice', 'prod-db', 'read', 'PENDING', true, NULL, now() - interval '3 days', NULL), "
        "('bob', 'vpn', 'admin', 'DENIED', false, 'carol', now() - interval '3 days', now() - interval '10 minutes'), "
        "('alice', 'wiki', 'read', 'GRANTED', false, 'carol', now() - interval '20 minutes', "
        "now() - interval '5 minutes'), "
        "('dave', 'wiki', 'read', 'EXPIRED', false, NULL, now() - interval '5 days', now() - interval '4 days')",
    )
    await run(db, "UPDATE approvals SET target = 'Corporate VPN' WHERE system = 'vpn'")
    rows = sorted(
        await PostgresInsights(db).approvals_since(since()), key=lambda row: (row["requester_id"], row["status"])
    )
    assert [(row["requester_id"], row["status"], row["escalated"], row["decided_by"]) for row in rows] == [
        ("alice", "GRANTED", False, "carol"),
        ("alice", "PENDING", True, None),
        ("bob", "DENIED", False, "carol"),
    ]
    assert rows[0]["decided_at"] - rows[0]["created_at"] == timedelta(minutes=15)
    assert {row["system"] for row in rows} == {"prod-db", "Corporate VPN", "wiki"}
    assert all(row["created_at"].tzinfo is not None for row in rows)
    assert isinstance(rows[0]["approval_id"], str)


async def test_grants_include_every_live_grant_and_those_issued_or_revoked_in_the_window(db) -> None:
    await run(
        db,
        "INSERT INTO access_grants (run_id, requester_id, system, role, granted_at, expires_at, revoked_at) VALUES "
        "('r1', 'alice', 'wiki', 'read', now() - interval '9 days', NULL, NULL), "
        "('r2', 'bob', 'prod-db', 'read', now() - interval '9 days', now() - interval '8 days', "
        "now() - interval '8 days'), "
        "('r3', 'carol', 'prod-db', 'write', now() - interval '2 days', now() - interval '20 minutes', "
        "now() - interval '19 minutes'), "
        "('r4', 'dave', 'vpn', 'admin', now() - interval '10 minutes', now() + interval '1 hour', NULL)",
    )
    rows = await PostgresInsights(db).grants_since(since())
    assert sorted(row["requester_id"] for row in rows) == ["alice", "carol", "dave"]
    dave = next(row for row in rows if row["requester_id"] == "dave")
    assert (dave["system"], dave["role"], dave["revoked_at"]) == ("vpn", "admin", None)
    assert dave["expires_at"] - dave["granted_at"] == timedelta(minutes=70)


async def test_incidents_carry_their_first_update_and_when_they_were_last_resolved(db) -> None:
    literal = str(vector(2))
    async with db.connection() as conn:
        ids = []
        for title, status, system, ago in (
            ("VPN down", "RESOLVED", "vpn", "50 minutes"),
            ("Email slow", "OPEN", "email", "5 days"),
            ("Wiki 500", "OPEN", None, "30 minutes"),
            ("Old outage", "RESOLVED", "vpn", "9 days"),
        ):
            row = await (
                await conn.execute(
                    "INSERT INTO incidents (title, embedding, status, system, reporter_count, created_at, updated_at) "
                    "VALUES (%s, %s::vector, %s, %s, 2, now() - %s::interval, now() - %s::interval) "
                    "RETURNING incident_id::text",
                    (title, literal, status, system, ago, ago),
                )
            ).fetchone()
            ids.append(row[0])
        vpn, email, wiki, old = ids
        await conn.execute(
            "INSERT INTO incident_updates (incident_id, author_id, kind, text, created_at) VALUES "
            "(%s, 'erin', 'update', 'looking', now() - interval '40 minutes'), "
            "(%s, 'erin', 'resolved', 'fixed', now() - interval '30 minutes'), "
            "(%s, 'erin', 'resolved', 'fixed', now() - interval '4 days'), "
            "(%s, 'erin', 'update', 'reopened', now() - interval '3 days')",
            (vpn, vpn, email, email),
        )
        await conn.execute(
            "UPDATE incidents SET updated_at = now() - interval '20 minutes' WHERE incident_id = %s", (vpn,)
        )
        await conn.execute(
            "INSERT INTO incident_reports (report_id, incident_id, reporter_id, text, created_at) VALUES "
            "('rep-1', %s, 'alice', 'vpn?', now() - interval '50 minutes'), "
            "('rep-2', %s, 'bob', 'vpn!', now() - interval '45 minutes'), "
            "('rep-3', %s, 'bob', 'old', now() - interval '9 days')",
            (vpn, vpn, old),
        )
    insights = PostgresInsights(db)
    rows = {row["title"]: row for row in await insights.incidents_since(since())}
    assert set(rows) == {"VPN down", "Email slow", "Wiki 500"}
    assert rows["VPN down"]["resolved_at"] - rows["VPN down"]["first_update_at"] == timedelta(minutes=10)
    assert rows["Email slow"]["resolved_at"] is None and rows["Email slow"]["first_update_at"] is not None
    assert (rows["Wiki 500"]["system"], rows["Wiki 500"]["reporter_count"], rows["Wiki 500"]["incident_id"]) == (
        None,
        2,
        wiki,
    )
    assert len(await insights.reports_since(since())) == 2


async def test_knowledge_reads_documents_embeddings_retrievals_and_gaps(db) -> None:
    public = await ingest(db, PUBLIC, ["employees", "contractors"], hot=1)
    secret = await ingest(db, SECRET, ["security-leads"], hot=2)
    await run(db, "DELETE FROM document_embeddings WHERE chunk_id = %s", secret[0])
    await run(
        db,
        "INSERT INTO documents (document_id, owner_id, title) VALUES "
        "('00000000-0000-0000-0000-000000000030', 'alice', 'new.pdf')",
    )
    await run(
        db,
        "INSERT INTO document_versions (version_id, document_id, version_number, status, object_key, content_type, "
        "updated_at) VALUES ('00000000-0000-0000-0000-0000000000d0', '00000000-0000-0000-0000-000000000030', 1, "
        "'PROCESSING', 'originals/new', 'application/pdf', now() - interval '20 minutes')",
    )
    await audit(db, "alice", "agent.retrieve", {"query": "vpn setup", "chunk_ids": public}, "5 minutes")
    await audit(db, "bob", "agent.retrieve", {"query": "vpn again", "chunk_ids": public[:1]}, "4 minutes")
    await audit(db, "carol", "agent.retrieve", {"query": "what is hp laptop", "chunk_ids": []}, "3 minutes")
    await audit(db, "bob", "agent.retrieve", {"query": "vpn", "chunk_ids": [], "run_id": "agent-7"}, "175 seconds")
    await audit(db, "agent", "harness.refused-ungrounded", {"run_id": "agent-9", "user": "carol"}, "170 seconds")
    await audit(db, "frank", "agent.retrieve", {"query": "fax", "chunk_ids": [], "run_id": "agent-6"}, "21 minutes")
    await audit(db, "dave", "agent.retrieve", {"query": "pager", "chunk_ids": []}, "20 minutes")
    await audit(db, "agent", "harness.refused-ungrounded", {"run_id": "agent-6", "user": "frank"}, "20 minutes")
    await audit(db, "agent", "harness.refused-ungrounded", {"run_id": "agent-8", "user": "erin"}, "50 minutes")
    await audit(db, "agent", "harness.refused-ungrounded", {"run_id": "agent-5"}, "55 minutes")
    await run(
        db,
        "INSERT INTO deletion_jobs (document_id, status, started_at, finished_at) VALUES "
        "(%s, 'DONE', now() - interval '10 minutes', now() - interval '10 minutes' + interval '4 seconds')",
        SECRET[0],
    )
    insights = PostgresInsights(db)
    documents = {row["title"]: row for row in await insights.documents()}
    assert (documents[f"{PUBLIC[0]}.md"]["status"], documents[f"{PUBLIC[0]}.md"]["chunks"]) == ("READY", 2)
    assert documents[f"{PUBLIC[0]}.md"]["groups"] == ["contractors", "employees"]
    assert (documents[f"{SECRET[0]}.md"]["chunks"], documents[f"{SECRET[0]}.md"]["embedded"]) == (2, 1)
    fresh = documents["new.pdf"]
    assert (fresh["status"], fresh["chunks"], fresh["embedded"], fresh["groups"]) == ("PROCESSING", 0, 0, [])
    assert datetime.now(UTC) - fresh["updated_at"] > timedelta(minutes=19)
    versions = await insights.versions_since(since())
    assert sorted(row["status"] for row in versions) == ["PROCESSING", "READY", "READY"]
    assert await insights.retrievals(since()) == {PUBLIC[0]: 2}
    gaps = await insights.unanswered(since(), 5)
    assert [(row["run_id"], row["query"], row["asked_by"]) for row in gaps] == [
        ("agent-9", "what is hp laptop", "carol"),
        ("agent-6", "fax", "frank"),
        ("agent-8", None, "erin"),
    ]
    assert (await insights.unanswered(since(), 1))[0]["at"].tzinfo is not None
    [deletion] = await insights.deletions_since(since())
    assert deletion["status"] == "DONE" and deletion["finished_at"] - deletion["started_at"] == timedelta(seconds=4)


async def test_activity_reads_hourly_volume_actions_actors_and_operator_events(db) -> None:
    await audit(db, "alice", "agent.retrieve", {}, "5 minutes")
    await audit(db, "alice", "approval.opened", {}, "6 minutes")
    await audit(db, "agent", "harness.answered-from-sources", {}, "7 minutes")
    await audit(db, "bob", "agent.retrieve", {}, "3 days")
    await run(
        db,
        "INSERT INTO ops_events (kind, actor_id, detail, created_at) VALUES "
        "('chaos.kill-worker', 'erin', '{\"target\": \"agent\"}', now() - interval '2 minutes'), "
        "('ops.reconcile', 'erin', '{}', now() - interval '1 minute'), "
        "('chaos.flood', 'erin', '{}', now() - interval '4 days')",
    )
    insights = PostgresInsights(db)
    hourly = await insights.audit_hourly(since())
    assert sum(row["count"] for row in hourly) == 3 and all(row["at"].minute == 0 for row in hourly)
    assert await insights.audit_actions(since()) == {
        "agent.retrieve": 1,
        "approval.opened": 1,
        "harness.answered-from-sources": 1,
    }
    assert await insights.audit_actors(since()) == {"alice": 2, "agent": 1}
    events = await insights.ops_events(since(), 10)
    assert [(row["kind"], row["actor"]) for row in events] == [("ops.reconcile", "erin"), ("chaos.kill-worker", "erin")]
    assert events[1]["detail"] == {"target": "agent"} and events[0]["at"].tzinfo is not None
    assert len(await insights.ops_events(since(), 1)) == 1


async def test_impact_reads_each_question_once_with_whether_it_became_a_ticket(db) -> None:
    await audit(db, "agent", "harness.answered-from-sources", {"run_id": "r1", "user": "bob"}, "10 minutes")
    await audit(db, "agent", "harness.answered-from-sources", {"run_id": "r1", "user": "bob"}, "9 minutes")
    await audit(db, "agent", "harness.secrets-redacted", {"run_id": "r1", "user": "bob"}, "9 minutes")
    await audit(db, "agent", "harness.refused-ungrounded", {"run_id": "r2", "user": "alice"}, "8 minutes")
    await audit(db, "agent", "harness.refused-ungrounded", {"run_id": "r3", "user": "alice"}, "3 days")
    await audit(db, "agent", "harness.refused-ungrounded", {"run_id": "r4"}, "7 minutes")
    await audit(db, "alice", "agent.retrieve", {"query": "vpn drops", "chunk_ids": []}, "11 minutes")
    await audit(db, "bob", "agent.retrieve", {"query": "old", "chunk_ids": []}, "2 days")
    await run(
        db,
        "INSERT INTO tickets (title, description, requester_id, handoff_run_id, status) VALUES "
        "('Help with: vpn drops', 'asked', 'alice', 'r2', 'OPEN'), "
        "('Help with: answer was fine', 'asked', 'bob', 'r1', 'RESOLVED')",
    )
    insights = PostgresInsights(db)
    runs = sorted(await insights.question_runs(since()), key=lambda row: row["run_id"])
    assert [(row["run_id"], row["event"], row["handed_off"], row["desk_resolved"]) for row in runs] == [
        ("r1", "answered-from-sources", True, True),
        ("r2", "refused-ungrounded", True, False),
    ]
    assert datetime.now(UTC) - runs[0]["at"] > timedelta(minutes=9, seconds=30)
    asks = await insights.asks(since())
    assert [(row["actor_id"], row["query"]) for row in asks] == [("alice", "vpn drops")]
    assert asks[0]["at"].tzinfo is not None


async def test_impact_reads_ticket_lifecycles_opened_or_resolved_in_the_window(db) -> None:
    await run(
        db,
        "INSERT INTO tickets (title, description, status, requester_id, handoff_run_id, created_at, updated_at) VALUES "
        "('Help with: MFA', 'd', 'RESOLVED', 'alice', 'run-1', now() - interval '50 minutes', "
        "now() - interval '20 minutes'), "
        "('Dock', 'd', 'IN_PROGRESS', 'bob', NULL, now() - interval '30 minutes', now() - interval '10 minutes'), "
        "('Badge', 'd', 'RESOLVED', 'leo', NULL, now() - interval '3 days', now() - interval '5 minutes'), "
        "('Chair', 'd', 'RESOLVED', 'leo', NULL, now() - interval '3 days', now() - interval '2 days')",
    )
    rows = sorted(await PostgresInsights(db).ticket_lifecycles(since()), key=lambda row: row["title"])
    assert [(row["title"], row["requester_id"], row["handoff"], row["resolved_at"] is None) for row in rows] == [
        ("Badge", "leo", False, False),
        ("Dock", "bob", False, True),
        ("Help with: MFA", "alice", True, False),
    ]
    assert rows[2]["resolved_at"] - rows[2]["created_at"] == timedelta(minutes=30)


async def test_impact_joins_each_access_request_to_the_grant_it_produced(db) -> None:
    await run(
        db,
        "INSERT INTO approvals (requester_id, system, role, status, decided_by, run_id, risk, approver_group, "
        "auto_approve, created_at, decided_at) VALUES "
        "('alice', 'Jira', 'read', 'GRANTED', 'policy', 'run-a', 'low', 'policy', true, "
        "now() - interval '30 minutes', now() - interval '30 minutes' + interval '2 seconds'), "
        "('alice', 'Production database', 'write', 'DENIED', 'carol', 'run-b', 'medium', 'managers', false, "
        "now() - interval '20 minutes', now() - interval '10 minutes'), "
        "('bob', 'VPN', 'read', 'GRANTED', 'carol', 'run-c', NULL, NULL, false, "
        "now() - interval '3 days', now() - interval '3 days')",
    )
    await run(
        db,
        "INSERT INTO access_grants (run_id, requester_id, system, role, granted_at, expires_at, revoked_at) VALUES "
        "('run-a', 'alice', 'Jira', 'read', now() - interval '30 minutes' + interval '5 seconds', "
        "now() - interval '5 minutes', now() - interval '4 minutes'), "
        "('run-a', 'mallory', 'Jira', 'admin', now() - interval '1 minute', NULL, NULL)",
    )
    rows = sorted(await PostgresInsights(db).access_requests(since()), key=lambda row: row["created_at"])
    assert [(row["system"], row["risk"], row["approver_group"], row["status"], row["decided_by"]) for row in rows] == [
        ("Jira", "low", "policy", "GRANTED", "policy"),
        ("Production database", "medium", "managers", "DENIED", "carol"),
    ]
    jira, denied = rows
    assert (jira["granted_at"] - jira["created_at"]).total_seconds() == pytest.approx(5, abs=1)
    assert jira["expires_at"] < jira["revoked_at"] and jira["role"] == "read" and jira["requester_id"] == "alice"
    assert denied["granted_at"] is None and denied["decided_at"] - denied["created_at"] == timedelta(minutes=10)


async def test_impact_counts_people_and_the_synthetic_share_of_the_window(db) -> None:
    async with db.connection() as conn:
        rows = await (await conn.execute("SELECT user_id FROM directory_users WHERE active")).fetchall()
    people = frozenset(user_id for (user_id,) in rows)
    await audit(db, "agent", "harness.answered-from-sources", {"run_id": "seed-1", "synthetic": True}, "5 minutes")
    await audit(db, "agent", "harness.answered-from-sources", {"run_id": "real-1"}, "4 minutes")
    await audit(db, "agent", "harness.answered-from-sources", {"run_id": "seed-0", "synthetic": True}, "3 days")
    await run(
        db,
        "INSERT INTO tickets (ticket_id, title, description, requester_id) VALUES "
        "('5eed5eed-0000-0000-8000-000000000001', 'Synthetic', 'd', 'alice'), "
        "('00000000-0000-4000-8000-000000000002', 'Real', 'd', 'alice'), "
        "('5eed5eed-0000-4000-8000-000000000007', 'Random v4 that happens to match the prefix', 'd', 'alice')",
    )
    await run(
        db,
        "INSERT INTO approvals (approval_id, requester_id, system, role, status) VALUES "
        "('5eed5eed-0000-0000-8000-000000000003', 'alice', 'Jira', 'read', 'DENIED')",
    )
    await run(
        db,
        "INSERT INTO access_grants (grant_id, run_id, requester_id, system, role) VALUES "
        "('5eed5eed-0000-0000-8000-000000000004', 'seed-run', 'alice', 'Jira', 'read'), "
        "('00000000-0000-4000-8000-000000000005', 'real-run', 'alice', 'Jira', 'read')",
    )
    await run(
        db,
        "INSERT INTO incidents (incident_id, title, embedding) VALUES "
        "('5eed5eed-0000-0000-8000-000000000006', 'VPN down', %s::vector)",
        str(vector(1)),
    )
    insights = PostgresInsights(db)
    assert await insights.members() == people and len(people) > 0
    assert await insights.synthetic_rows(since()) == {"synthetic": 5, "total": 9}


async def test_insights_leave_out_everything_eval_and_warm_accounts_did(db) -> None:
    store = PostgresInsights(db)
    for user in ("alice", "eval-alice", "warm-bob"):
        await audit(db, user, "agent.retrieve", {"query": "vpn", "chunk_ids": []}, "5 minutes")
        await audit(db, "agent", "harness.answered-from-sources", {"run_id": f"run-{user}", "user": user}, "5 minutes")
        await run(
            db,
            "INSERT INTO tickets (title, description, requester_id, handoff_run_id) VALUES ('T', 'd', %s, %s)",
            user,
            f"run-{user}",
        )
        await run(
            db,
            "INSERT INTO approvals (approval_key, run_id, requester_id, system, role, reason, status) "
            "VALUES (%s, %s, %s, 'jira', 'read', '', 'PENDING')",
            f"k-{user}",
            f"run-{user}",
            user,
        )
        await run(
            db,
            "INSERT INTO access_grants (run_id, requester_id, system, role) VALUES (%s, %s, 'jira', 'read')",
            f"run-{user}",
            user,
        )
    assert await store.askers(since()) == {"alice": 1}
    assert [row["actor_id"] for row in await store.asks(since())] == ["alice"]
    assert sum(row["count"] for row in await store.searches(since(), STEP)) == 1
    assert sum(row["count"] for row in await store.outcomes(since(), STEP)) == 1
    assert [row["run_id"] for row in await store.question_runs(since())] == ["run-alice"]
    assert len(await store.open_tickets()) == 1 and len(await store.opened_tickets(since())) == 1
    assert await store.handoffs(since()) == 1
    assert [row["requester_id"] for row in await store.ticket_lifecycles(since())] == ["alice"]
    assert [row["requester_id"] for row in await store.approvals_since(since())] == ["alice"]
    assert [row["requester_id"] for row in await store.access_requests(since())] == ["alice"]
    assert [row["requester_id"] for row in await store.grants_since(since())] == ["alice"]


async def test_the_audit_views_operator_log_and_documents_leave_out_test_accounts(db) -> None:
    for user in ("alice", "eval-alice", "warm-bob"):
        await audit(db, user, "agent.retrieve", {}, "5 minutes")
        await run(db, "INSERT INTO ops_events (kind, actor_id, detail) VALUES ('ops.reconcile', %s, '{}')", user)
    await run(
        db,
        "INSERT INTO documents (document_id, owner_id, title) VALUES "
        "('00000000-0000-0000-0000-000000000031', 'eval-fixtures', 'poisoned.md'), "
        "('00000000-0000-0000-0000-000000000032', 'alice', 'handbook.md')",
    )
    insights = PostgresInsights(db)
    assert sum(row["count"] for row in await insights.audit_hourly(since())) == 1
    assert await insights.audit_actions(since()) == {"agent.retrieve": 1}
    assert await insights.audit_actors(since()) == {"alice": 1}
    assert [row["actor"] for row in await insights.ops_events(since(), 10)] == ["alice"]
    assert [row["title"] for row in await insights.documents()] == ["handbook.md"]


async def test_incidents_only_eval_accounts_reported_are_left_out(db) -> None:
    store = PostgresInsights(db)
    for title, reporters in (("Eval VPN", ["eval-bob"]), ("Real VPN", ["eval-bob", "priya"]), ("Alert", [])):
        await run(
            db,
            "INSERT INTO incidents (title, embedding, reporter_count) VALUES (%s, %s::vector, %s)",
            title,
            str(vector(0)),
            len(reporters),
        )
        for index, reporter in enumerate(reporters):
            await run(
                db,
                "INSERT INTO incident_reports (report_id, incident_id, reporter_id, text) "
                "SELECT %s, incident_id, %s, 'down' FROM incidents WHERE title = %s",
                f"{title}-{index}",
                reporter,
                title,
            )
    assert sorted(row["title"] for row in await store.incidents_since(since())) == ["Alert", "Real VPN"]
    assert len(await store.reports_since(since())) == 1
