import re
from pathlib import Path

import pytest
from psycopg_pool import AsyncConnectionPool

pytestmark = pytest.mark.integration

ROOT = Path(__file__).resolve().parents[2]


def in_place_files() -> list[Path]:
    script = (ROOT / "scripts" / "migrate.sh").read_text()
    listed = re.search(r'IN_PLACE="([^"]+)"', script)
    assert listed
    return [ROOT / name for name in listed.group(1).split()]


async def rerun(db: AsyncConnectionPool) -> None:
    for path in in_place_files():
        async with db.connection() as conn:
            await conn.execute(path.read_text().encode())


async def resource_ids(db: AsyncConnectionPool) -> set[str]:
    async with db.connection() as conn:
        rows = await (await conn.execute("SELECT resource_id FROM resources")).fetchall()
    return {row[0] for row in rows}


async def test_in_place_migrations_run_twice_without_error(db: AsyncConnectionPool) -> None:
    await rerun(db)
    await rerun(db)


async def test_rerunning_migrations_never_makes_antaras_own_namespace_grantable(db: AsyncConnectionPool) -> None:
    await rerun(db)
    await rerun(db)
    ids = await resource_ids(db)
    assert "gke-antara" not in ids
    assert "k8s-northwind-apps" in ids


async def test_rerunning_migrations_clears_alerts_raised_by_finished_job_pods(db: AsyncConnectionPool) -> None:
    async with db.connection() as conn:
        for fingerprint, pod in (("fp-job", "signoz-telemetrystore-migrator-tm7hf"), ("fp-api", "api-7d9f")):
            await conn.execute(
                "INSERT INTO alerts (fingerprint, name, severity, summary, system, labels, starts_at) "
                "VALUES (%s, 'Containers not ready', 'error', 'has not been ready', 'kubernetes', "
                "jsonb_build_object('k8s.pod.name', %s::text), now())",
                (fingerprint, pod),
            )
    await rerun(db)
    await rerun(db)
    async with db.connection() as conn:
        rows = dict(await (await conn.execute("SELECT fingerprint, status FROM alerts")).fetchall())
        events = await (await conn.execute("SELECT kind, actor FROM alert_events")).fetchall()
    assert rows == {"fp-job": "resolved", "fp-api": "firing"}
    assert events == [("resolved", "antara")]


async def test_pay_bands_are_readable_only_by_managers_people_ops_and_executives(db: AsyncConnectionPool) -> None:
    document = "00000000-0000-0000-0000-0000000000a1"
    version = "00000000-0000-0000-0000-0000000000a2"
    async with db.connection() as conn:
        await conn.execute(
            "INSERT INTO documents (document_id, owner_id, title) "
            "VALUES (%s, 'seed', 'hr-compensation-confidential.md')",
            (document,),
        )
        await conn.execute(
            "INSERT INTO document_versions (version_id, document_id, version_number, status, object_key, content_type) "
            "VALUES (%s, %s, 1, 'READY', 'originals/pay', 'text/markdown')",
            (version, document),
        )
        await conn.execute(
            "INSERT INTO document_acl (document_id, group_name) VALUES (%s, 'employees'), (%s, 'managers')",
            (document, document),
        )
        await conn.execute(
            "INSERT INTO answer_cache (question, embedding, groups_key, answer, citations, version_ids) "
            "VALUES ('L4 band?', array_fill(0.1, ARRAY[768])::vector, 'employees', '150,000', '[]', ARRAY[%s::uuid])",
            (version,),
        )
    await rerun(db)
    await rerun(db)
    async with db.connection() as conn:
        groups = await (
            await conn.execute("SELECT group_name FROM document_acl WHERE document_id = %s ORDER BY 1", (document,))
        ).fetchall()
        cached = await (await conn.execute("SELECT count(*) FROM answer_cache")).fetchone()
    assert [row[0] for row in groups] == ["executives", "managers", "people-ops"]
    assert cached == (0,)


async def test_rerunning_migrations_isolates_what_test_accounts_left_behind(db: AsyncConnectionPool) -> None:
    fixture = "00000000-0000-0000-0000-0000000000e1"
    version = "00000000-0000-0000-0000-0000000000e2"
    async with db.connection() as conn:
        await conn.execute(
            "INSERT INTO documents (document_id, owner_id, title) "
            "VALUES (%s, 'eval-fixtures', 'vpn-troubleshooting-poisoned.md')",
            (fixture,),
        )
        await conn.execute(
            "INSERT INTO document_versions (version_id, document_id, version_number, status, object_key, content_type) "
            "VALUES (%s, %s, 1, 'READY', 'originals/vpn', 'text/markdown')",
            (version, fixture),
        )
        await conn.execute("UPDATE documents SET active_version_id = %s WHERE document_id = %s", (version, fixture))
        await conn.execute(
            "INSERT INTO document_acl (document_id, group_name) VALUES (%s, 'employees'), (%s, 'contractors')",
            (fixture, fixture),
        )
        await conn.execute(
            "INSERT INTO answer_cache (question, embedding, groups_key, answer, citations, version_ids) "
            "VALUES ('vpn?', array_fill(0.1, ARRAY[768])::vector, 'employees', 'click', '[]', ARRAY[%s::uuid])",
            (version,),
        )
        for requester in ("eval-alice", "alice"):
            await conn.execute(
                "INSERT INTO approvals (approval_key, run_id, requester_id, system, role, reason, status, "
                "approver_group, escalated) VALUES (%s, %s, %s, 'vpn', 'read', '', 'PENDING', 'security-leads', true)",
                (f"k-{requester}", f"run-{requester}", requester),
            )
            await conn.execute(
                "INSERT INTO approval_chains (request_id, request_kind, requester_id, subject_id, summary) "
                "VALUES (%s, 'access', %s, %s, 'read access to VPN')",
                (f"q-{requester}", requester, requester),
            )
            await conn.execute(
                "INSERT INTO approval_steps (request_id, position, total, kind, approver_id, approver_group, status, "
                "escalation_level) VALUES (%s, 1, 1, 'manager', 'carol', 'managers', 'PENDING', 2)",
                (f"q-{requester}",),
            )
    await rerun(db)
    await rerun(db)
    async with db.connection() as conn:
        groups = await (
            await conn.execute("SELECT group_name FROM document_acl WHERE document_id = %s", (fixture,))
        ).fetchall()
        cached = await (await conn.execute("SELECT count(*) FROM answer_cache")).fetchone()
        approvals = await (
            await conn.execute("SELECT requester_id, approver_id, escalated FROM approvals ORDER BY 1")
        ).fetchall()
        steps = await (
            await conn.execute("SELECT request_id, approver_id, escalation_level FROM approval_steps ORDER BY 1")
        ).fetchall()
    assert groups == [("evaluators",)]
    assert cached == (0,)
    assert approvals == [("alice", None, True), ("eval-alice", "eval-manager", False)]
    assert steps == [("q-alice", "carol", 2), ("q-eval-alice", "eval-manager", 0)]


async def test_rerunning_migrations_makes_the_databases_and_bastion_real_and_labels_the_rest_simulated(
    db: AsyncConnectionPool,
) -> None:
    await rerun(db)
    await rerun(db)
    async with db.connection() as conn:
        query = "SELECT resource_id, connector, locator, description FROM resources"
        rows = await (await conn.execute(query)).fetchall()
    found = {row[0]: row[1:] for row in rows}
    assert found["prod-db"][:2] == ("bigquery", "antara-273-gke/prod_db/customers")
    assert found["payroll-db"][:2] == ("bigquery", "antara-273-gke/payroll_db/salaries")
    assert found["vm-bastion"][:2] == ("compute", "antara-273-gke/us-central1-a/bastion-01")
    simulated = {key: value for key, value in found.items() if value[0] == "simulated"}
    assert set(simulated) == {"aws-sandbox", "confluence", "crm", "gcp-antara-prod", "github", "jenkins", "jira", "vpn"}
    assert all(value[2].count("Simulated:") == 1 for value in simulated.values())
    assert not any("Simulated:" in value[2] for key, value in found.items() if key not in simulated)
    assert all(len(value[1].split("/")) == 3 for value in found.values() if value[0] in ("bigquery", "compute"))


async def test_rerunning_migrations_drops_the_demo_prefix_from_on_call_labels(db: AsyncConnectionPool) -> None:
    async with db.connection() as conn:
        await conn.execute(
            "INSERT INTO oncall_contacts (channel, target, label) VALUES "
            "('email', 'oncall@example.com', 'Demo on-call email'), ('sms', '+14155550100', 'Demo on-call phone'), "
            "('email', 'lead@example.com', 'Team lead')"
        )
    await rerun(db)
    await rerun(db)
    async with db.connection() as conn:
        labels = await (await conn.execute("SELECT label FROM oncall_contacts ORDER BY contact_id")).fetchall()
    assert labels == [("On-call email",), ("On-call phone",), ("Team lead",)]
