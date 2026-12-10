import pytest

from api.ops.adapters import PostgresOpsStore
from tests.integration.conftest import vector
from tests.integration.test_ingest_adapters import PUBLIC, ingest

pytestmark = pytest.mark.integration


async def test_corrupting_hides_the_document_and_marks_it_stale_for_the_reconciler(db) -> None:
    await ingest(db, PUBLIC, ["employees"], hot=1)
    store = PostgresOpsStore(db)
    broken = await store.corrupt_latest_document()
    assert broken["version_id"] == PUBLIC[1] and broken["embeddings_deleted"] == 2
    async with db.connection() as conn:
        active, status, stale = await (
            await conn.execute(
                "SELECT d.active_version_id, v.status, v.updated_at < now() - interval '30 minutes' "
                "FROM documents d JOIN document_versions v ON v.document_id = d.document_id"
            )
        ).fetchone()
    assert (active, status, stale) == (None, "PROCESSING", True)
    assert await store.corrupt_latest_document() is None


async def test_counts_incidents_and_events(db) -> None:
    store = PostgresOpsStore(db)
    await ingest(db, PUBLIC, ["employees"], hot=1)
    await store.record("chaos.kill-worker", "erin", {"target": "agent"})
    counts = await store.counts()
    assert counts["documents"] == {"READY": 1} and counts["approvals_pending"] == 0
    assert (counts["tickets_open"], counts["tickets_unassigned"]) == (0, 0)
    assert (await store.events(5))[0]["kind"] == "chaos.kill-worker"
    assert await store.open_incidents(5) == []


async def test_the_operator_log_leaves_out_test_accounts(db) -> None:
    store = PostgresOpsStore(db)
    await store.record("ops.reconcile", "erin", {})
    await store.record("incident.update", "eval-operator", {})
    assert [event["actor"] for event in await store.events(5)] == ["erin"]


async def test_counts_only_unrevoked_grants_and_the_leases_among_them(db) -> None:
    async with db.connection() as conn:
        await conn.execute(
            "INSERT INTO access_grants (run_id, requester_id, system, role, expires_at, revoked_at) VALUES "
            "('r1', 'alice', 'wiki', 'read', NULL, NULL), "
            "('r2', 'alice', 'prod-db', 'read', now() + interval '1 hour', NULL), "
            "('r3', 'alice', 'prod-db', 'write', now() - interval '1 hour', now())"
        )
    counts = await PostgresOpsStore(db).counts()
    assert (counts["access_grants"], counts["leases_active"]) == (2, 1)


async def test_counts_what_the_harness_did_from_the_audit_log(db) -> None:
    async with db.connection() as conn:
        await conn.execute(
            "INSERT INTO audit_log (actor_id, action, detail) VALUES "
            "('agent', 'harness.answered-from-sources', '{\"user\": \"alice\"}'), "
            "('agent', 'harness.answered-from-sources', '{\"synthetic\": true}'), "
            "('agent', 'harness.secrets-redacted', '{\"user\": \"alice\"}'), ('alice', 'agent.retrieve', '{}'), "
            "('alice', 'tool.create_ticket', '{}'), ('alice', 'tool.request_access', '{}'), "
            "('alice', 'approval.opened', '{}'), ('alice', 'document.deleted', '{}')"
        )
    harness = (await PostgresOpsStore(db).counts())["harness"]
    assert harness == {
        "answered-from-sources": 2,
        "secrets-redacted": 1,
        "searches": 1,
        "tool-actions": 2,
        "approvals": 1,
    }


async def test_the_latest_boundary_check_ignores_checks_of_a_single_typed_address(db) -> None:
    store = PostgresOpsStore(db)
    assert await store.latest_boundary_check() is None
    await store.record("ops.egress-check", "cron", {"blocked": 4, "total": 4, "reachable": []})
    await store.record("ops.egress-check", "erin", {"blocked": 0, "total": 1, "target": "wikipedia.org"})
    await store.record("chaos.kill-worker", "erin", {"target": "agent"})
    latest = await store.latest_boundary_check()
    assert (latest["blocked"], latest["total"]) == (4, 4) and latest["at"].tzinfo is not None


async def test_reports_documents_still_processing_and_the_last_event_of_a_kind(db) -> None:
    store = PostgresOpsStore(db)
    assert await store.documents_processing() == 0
    assert await store.last_event_at("chaos.flood-started") is None
    await ingest(db, PUBLIC, ["employees"], hot=1)
    await store.corrupt_latest_document()
    assert await store.documents_processing() == 1
    await store.record("chaos.flood-started", "erin", {})
    await store.record("chaos.kill-worker", "erin", {})
    async with db.connection() as conn:
        query = "SELECT max(created_at) FROM ops_events WHERE kind = 'chaos.flood-started'"
        started = (await (await conn.execute(query)).fetchone())[0]
    assert await store.last_event_at("chaos.flood-started") == started


async def test_a_deleted_document_no_longer_counts_as_processing(db) -> None:
    store = PostgresOpsStore(db)
    await ingest(db, PUBLIC, ["employees"], hot=1)
    await store.corrupt_latest_document()
    assert await store.documents_processing() == 1
    async with db.connection() as conn:
        await conn.execute("UPDATE documents SET deleted_at = now()")
    assert await store.documents_processing() == 0


async def test_counts_leave_out_what_test_accounts_asked_for_and_did(db) -> None:
    async with db.connection() as conn:
        for who in ("alice", "eval-alice", "warm-bob"):
            await conn.execute(
                "INSERT INTO approvals (approval_key, run_id, requester_id, system, role, reason, status, escalated) "
                "VALUES (%s, %s, %s, 'jira', 'read', '', 'PENDING', true)",
                (f"k-{who}", f"run-{who}", who),
            )
            await conn.execute("INSERT INTO tickets (title, description, requester_id) VALUES ('T', 'd', %s)", (who,))
            await conn.execute(
                "INSERT INTO access_grants (run_id, requester_id, system, role, expires_at) "
                "VALUES (%s, %s, 'jira', 'read', now() + interval '1 hour')",
                (f"run-{who}", who),
            )
            await conn.execute(
                "WITH opened AS (INSERT INTO incidents (incident_id, title, embedding, status, reporter_count) "
                "VALUES (gen_random_uuid(), 'Outage', %s::vector, 'OPEN', 1) RETURNING incident_id) "
                "INSERT INTO incident_reports (report_id, incident_id, reporter_id, text) "
                "SELECT %s, incident_id, %s, 'down' FROM opened",
                (str(vector(0)), f"r-{who}", who),
            )
            await conn.execute(
                "INSERT INTO audit_log (actor_id, action, detail) VALUES "
                "('agent', 'harness.answered-from-sources', jsonb_build_object('user', %s::text)), "
                "(%s, 'agent.retrieve', '{}'), (%s, 'tool.create_ticket', '{}'), (%s, 'approval.opened', '{}')",
                (who, who, who, who),
            )
        await conn.execute(
            "INSERT INTO audit_log (actor_id, action, detail) VALUES ('agent', 'harness.secrets-redacted', '{}')"
        )
    counts = await PostgresOpsStore(db).counts()
    assert [counts[key] for key in ("approvals_pending", "approvals_escalated", "incidents_open")] == [1, 1, 1]
    assert [counts[key] for key in ("tickets", "tickets_open", "tickets_unassigned")] == [1, 1, 1]
    assert (counts["access_grants"], counts["leases_active"]) == (1, 1)
    assert counts["harness"] == {"answered-from-sources": 1, "searches": 1, "tool-actions": 1, "approvals": 1}
