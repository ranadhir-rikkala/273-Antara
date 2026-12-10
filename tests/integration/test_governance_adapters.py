from datetime import UTC, datetime, timedelta

import pytest

from common.models import GovernanceFinding
from governance.postgres import PostgresGovernance, PostgresReviews

pytestmark = pytest.mark.integration

PRINCIPAL = "persona-alice@demo.iam.gserviceaccount.com"


async def insert_grant(db, who: str, seconds: int, revoked: bool = False, grant_id: str | None = None) -> str:
    async with db.connection() as conn:
        row = await (
            await conn.execute(
                "INSERT INTO access_grants (grant_id, run_id, requester_id, system, role, expires_at, revoked_at, "
                "connector, locator, principal) VALUES (coalesce(%s::uuid, gen_random_uuid()), 'run', %s, "
                "'Finance ledger (BigQuery)', 'read', now() + make_interval(secs => %s), CASE WHEN %s THEN now() END, "
                "'bigquery', 'demo/ledger/t', %s) RETURNING grant_id::text",
                (grant_id, who, seconds, revoked, PRINCIPAL),
            )
        ).fetchone()
    return row[0]


def finding(fingerprint: str, category: str = "access", grant_id: str | None = "g-1") -> GovernanceFinding:
    return GovernanceFinding(
        fingerprint,
        "unused",
        "medium",
        "revoke",
        "Alice has not used it",
        "Never used.",
        category=category,
        grant_id=grant_id,
        holder_id="alice",
        evidence={"days": 30},
    )


async def test_open_grants_skip_revoked_and_synthetic_rows_and_ended_bindings_are_listed(db) -> None:
    live = await insert_grant(db, "alice", 3600)
    expired = await insert_grant(db, "alice", -60)
    await insert_grant(db, "leo", 3600, revoked=True)
    await insert_grant(db, "zed", 3600, grant_id="5eed5eed-0000-0000-0000-000000000001")
    store = PostgresGovernance(db)
    grants = await store.open_grants()
    assert {grant["grant_id"] for grant in grants} == {live, expired}
    assert grants[0]["principal"] == PRINCIPAL and isinstance(grants[0]["granted_at"], datetime)
    assert await store.ended_bindings() == [
        {"connector": "bigquery", "locator": "demo/ledger/t", "principal": PRINCIPAL, "role": "read"}
    ]
    rules = await store.sod_rules()
    assert "ledger-write-payroll" in [rule.rule_id for rule in rules]
    assert next(rule for rule in rules if rule.rule_id == "prod-db-write-approver").right == "approver:prod-db"


async def test_use_is_recorded_only_for_live_grants_and_keeps_the_latest_time(db) -> None:
    live = await insert_grant(db, "alice", 3600)
    gone = await insert_grant(db, "leo", 3600, revoked=True)
    store = PostgresGovernance(db)
    now = datetime.now(UTC)
    assert await store.record_use(live, "audit-log", now - timedelta(days=2)) is True
    assert await store.record_use(live, "audit-log", now - timedelta(days=9)) is True
    assert await store.record_use(live, "manual", now - timedelta(days=1)) is True
    assert await store.record_use(gone, "manual", now) is False
    used = await store.last_used()
    assert list(used) == [live] and abs(used[live] - (now - timedelta(days=1))) < timedelta(seconds=1)


async def test_a_finding_is_open_once_and_decided_findings_form_its_history(db) -> None:
    store = PostgresGovernance(db)
    scan_id = await store.start_scan("manual")
    first = await store.add(finding("unused:g-1"), "OPEN", scan_id)
    assert await store.add(finding("unused:g-1"), "OPEN", scan_id) is None
    auto = await store.add(finding("expired-lease:g-2"), "AUTO_APPLIED", scan_id)
    drift = await store.add(finding("drift-unknown:x", "drift", None), "OPEN", None)
    assert await store.open_fingerprints("access") == {"unused:g-1": first}
    assert await store.open_fingerprints("drift") == {"drift-unknown:x": drift}
    history = await store.history("access")
    assert history["expired-lease:g-2"][0] == "AUTO_APPLIED" and history["expired-lease:g-2"][1] is not None
    assert await store.decide(first, "DISMISSED", "dave", "Known exception", None) is True
    assert await store.decide(first, "ACCEPTED", "carol", "", None) is False
    again = await store.add(finding("unused:g-1"), "OPEN", scan_id)
    await store.decide(again, "ACCEPTED", "dave", "", {"status": "revoked"})
    assert (await store.history("access"))["unused:g-1"][0] == "DISMISSED"
    row = await store.find(again)
    assert (row["status"], row["decided_by"], row["outcome"], row["evidence"]) == (
        "ACCEPTED",
        "dave",
        {"status": "revoked"},
        {"days": 30},
    )
    assert row["scan_id"] == scan_id and auto
    await store.settle(again, "FAILED", {"error": "boom"})
    assert (await store.find(again))["status"] == "FAILED"
    assert await store.find("00000000-0000-0000-0000-000000000000") is None


async def test_findings_are_listed_by_severity_explained_and_resolved(db) -> None:
    store = PostgresGovernance(db)
    low = await store.add(finding("a"), "OPEN", None)
    high_finding = finding("b")
    high_finding.severity = "high"
    high = await store.add(high_finding, "OPEN", None)
    drift = await store.add(finding("c", "drift", None), "OPEN", None)
    listed = await store.recommendations(["OPEN"], None, 10)
    assert [row["recommendation_id"] for row in listed] == [high, drift, low]
    assert [row["recommendation_id"] for row in await store.recommendations(["OPEN"], "drift", 10)] == [drift]
    assert len(await store.unexplained(2)) == 2
    await store.explain(low, "Alice never used it.", "model")
    assert low not in [row["recommendation_id"] for row in await store.unexplained(10)]
    assert (await store.find(low))["explained_by"] == "model"
    assert await store.resolve([]) == 0
    assert await store.resolve([low, drift]) == 2
    assert (await store.find(low))["status"] == "RESOLVED"
    assert await store.resolve([low]) == 0


async def test_findings_about_test_accounts_are_never_listed_or_explained(db) -> None:
    store = PostgresGovernance(db)
    real = await store.add(finding("unused:g-real"), "OPEN", None)
    for fingerprint, holder in (("unused:g-eval", "eval-alice"), ("drift-unknown:w", "warm-bob")):
        test = finding(fingerprint)
        test.holder_id = holder
        await store.add(test, "OPEN", None)
    assert [row["recommendation_id"] for row in await store.recommendations(["OPEN"], None, 10)] == [real]
    assert [row["recommendation_id"] for row in await store.unexplained(10)] == [real]


async def test_scans_record_their_numbers_and_the_audit_trail_filters_by_prefix_and_time(db) -> None:
    store = PostgresGovernance(db)
    assert await store.last_scan() is None
    scan_id = await store.start_scan("schedule")
    await store.finish_scan(scan_id, {"opened": 2})
    last = await store.last_scan()
    assert (last["scan_id"], last["trigger"], last["stats"]) == (scan_id, "schedule", {"opened": 2})
    async with db.connection() as conn:
        for action, age in (
            ("governance.accepted", 0),
            ("review.closed", 0),
            ("chat.asked", 0),
            ("access.revoked", 40),
        ):
            await conn.execute(
                "INSERT INTO audit_log (actor_id, action, detail, created_at) "
                "VALUES ('dave', %s, '{\"grant_id\": \"g\"}', now() - make_interval(days => %s))",
                (action, age),
            )
    since = datetime.now(UTC) - timedelta(days=30)
    rows = await store.trail(("governance.", "review.", "access."), since, 10)
    assert sorted(row["action"] for row in rows) == ["governance.accepted", "review.closed"]
    assert rows[0]["detail"] == {"grant_id": "g"}


async def test_the_audit_trail_includes_human_approval_decisions_and_filters_by_actor(db) -> None:
    store = PostgresGovernance(db)
    async with db.connection() as conn:
        await conn.execute(
            "INSERT INTO approval_chains (request_id, request_kind, requester_id, subject_id, summary) "
            "VALUES ('q-1', 'access', 'alice', 'alice', 'Write access to Jira')"
        )
        for kind, actor, target, note in (
            ("requested", "alice", None, ""),
            ("routed", "system", "carol", ""),
            ("delegated", "carol", "maya", ""),
            ("approved", "maya", "carol", "Fine for the sprint"),
            ("denied", "dave", None, ""),
        ):
            await conn.execute(
                "INSERT INTO approval_events (request_id, position, kind, actor_id, target, note) "
                "VALUES ('q-1', 1, %s, %s, %s, %s)",
                (kind, actor, target, note),
            )
        await conn.execute(
            "INSERT INTO audit_log (actor_id, action, detail) VALUES "
            "('maya', 'review.decided', '{}'), ('system', 'approval.opened', '{\"approval_id\": \"a\"}')"
        )
    since = datetime.now(UTC) - timedelta(days=1)
    rows = await store.trail(("approval.", "review."), since, 50)
    assert sorted(row["action"] for row in rows) == [
        "approval.approved",
        "approval.delegated",
        "approval.denied",
        "approval.opened",
        "review.decided",
    ]
    assert len({row["audit_id"] for row in rows}) == 5
    approved = next(row for row in rows if row["action"] == "approval.approved")
    assert approved["actor_id"] == "maya"
    assert approved["detail"] == {
        "request_id": "q-1",
        "step": 1,
        "on_behalf_of": "carol",
        "note": "Fine for the sprint",
        "summary": "Write access to Jira",
        "requester_id": "alice",
        "request_kind": "access",
    }
    maya = await store.trail(("approval.", "review."), since, 50, "maya")
    assert sorted(row["action"] for row in maya) == ["approval.approved", "review.decided"]
    assert await store.trail(("access.",), since, 50) == []


async def test_the_audit_trail_leaves_out_what_test_accounts_did_and_asked_for(db) -> None:
    store = PostgresGovernance(db)
    async with db.connection() as conn:
        for request_id, requester, approver in (("q-1", "alice", "carol"), ("q-2", "eval-alice", "eval-manager")):
            await conn.execute(
                "INSERT INTO approval_chains (request_id, request_kind, requester_id, subject_id, summary) "
                "VALUES (%s, 'access', %s, %s, 'Read access to VPN')",
                (request_id, requester, requester),
            )
            await conn.execute(
                "INSERT INTO approval_events (request_id, position, kind, actor_id) VALUES (%s, 1, 'denied', %s)",
                (request_id, approver),
            )
        await conn.execute(
            "INSERT INTO audit_log (actor_id, action, detail) VALUES "
            "('alice', 'approval.opened', '{}'), ('eval-alice', 'approval.opened', '{}'), "
            "('warm-bob', 'access.granted', '{}'), "
            "('system', 'approval.expired', '{\"requester_id\": \"eval-alice\"}'), "
            "('agent', 'access.granted', '{\"user\": \"eval-alice\"}'), "
            "('governance-agent', 'access.revoked', '{\"holder_id\": \"eval-alice\"}')"
        )
    since = datetime.now(UTC) - timedelta(days=1)
    rows = await store.trail(("approval.", "access."), since, 50)
    assert sorted((row["actor_id"], row["action"]) for row in rows) == [
        ("alice", "approval.opened"),
        ("carol", "approval.denied"),
    ]


async def test_the_audit_trail_leaves_out_events_about_test_accounts_grants_and_requests(db) -> None:
    store = PostgresGovernance(db)
    real_grant, test_grant = await insert_grant(db, "frank", 3600), await insert_grant(db, "eval-mcp-3", 3600)
    async with db.connection() as conn:
        approvals = {}
        for requester in ("alice", "eval-alice"):
            approvals[requester] = (
                await (
                    await conn.execute(
                        "INSERT INTO approvals (requester_id, system, role, status) "
                        "VALUES (%s, 'VPN', 'read', 'APPROVED') RETURNING approval_id::text",
                        (requester,),
                    )
                ).fetchone()
            )[0]
        await conn.execute(
            "INSERT INTO approval_chains (request_id, request_kind, requester_id, subject_id, summary) VALUES "
            "('q-1', 'access', 'alice', 'alice', 'Read access to VPN'), "
            "('q-2', 'access', 'eval-alice', 'eval-alice', 'Read access to VPN'), "
            "('q-3', 'role', 'carol', 'warm-bob', 'Move Bob')"
        )
        await conn.execute(
            "INSERT INTO audit_log (actor_id, action, detail) VALUES "
            "('system', 'access.revoked', jsonb_build_object('grant_id', %(real_grant)s::text)), "
            "('system', 'access.revoked', jsonb_build_object('grant_id', %(test_grant)s::text)), "
            "('policy', 'approval.auto-approved', jsonb_build_object('approval_id', %(real)s::text)), "
            "('policy', 'approval.auto-approved', jsonb_build_object('approval_id', %(test)s::text)), "
            '(\'system\', \'approval.step-routed\', \'{"request_id": "q-1", "step": 1, "approver": "carol"}\'), '
            '(\'system\', \'approval.step-routed\', \'{"request_id": "q-2", "step": 1, "approver": "carol"}\'), '
            '(\'system\', \'approval.step-routed\', \'{"request_id": "q-3", "step": 1, "approver": "dave"}\'), '
            "('system', 'approval.step-routed', "
            '\'{"request_id": "q-1", "step": 2, "approver": "eval-manager"}\')',
            {
                "real_grant": real_grant,
                "test_grant": test_grant,
                "real": approvals["alice"],
                "test": approvals["eval-alice"],
            },
        )
    since = datetime.now(UTC) - timedelta(days=1)
    rows = await store.trail(("approval.", "access."), since, 50)
    assert sorted((row["action"], row["context"].get("requester_id")) for row in rows) == [
        ("access.revoked", "frank"),
        ("approval.auto-approved", "alice"),
        ("approval.step-routed", None),
    ]
    assert [row["detail"]["request_id"] for row in rows if row["action"] == "approval.step-routed"] == ["q-1"]


async def test_the_audit_trail_brings_the_requester_resource_role_and_duration_of_each_request(db) -> None:
    store = PostgresGovernance(db)
    grant_id = await insert_grant(db, "frank", 7200)
    async with db.connection() as conn:
        await conn.execute(
            "INSERT INTO resources (resource_id, name, kind, risk) "
            "VALUES ('vpn', 'Corporate VPN', 'network', 'medium') "
            "ON CONFLICT (resource_id) DO NOTHING"
        )
        approval_id = (
            await (
                await conn.execute(
                    "INSERT INTO approvals (requester_id, system, role, status, resource_id, requested_seconds) "
                    "VALUES ('alice', 'corporate vpn', 'read', 'PENDING', 'vpn', 604800) RETURNING approval_id::text"
                )
            ).fetchone()
        )[0]
        await conn.execute(
            "INSERT INTO audit_log (actor_id, action, detail) VALUES "
            "('alice', 'approval.opened', jsonb_build_object('approval_id', %s::text)), "
            "('system', 'approval.escalated', jsonb_build_object('request_id', %s::text)), "
            "('system', 'access.revoked', jsonb_build_object('grant_id', %s::text)), "
            "('system', 'approval.expired', '{\"request_id\": \"not-a-uuid\"}')",
            (approval_id, approval_id, grant_id),
        )
    since = datetime.now(UTC) - timedelta(days=1)
    rows = {row["action"]: row for row in await store.trail(("approval.", "access."), since, 50)}
    asked = {"requester_id": "alice", "resource": "Corporate VPN", "role": "read", "seconds": 604800}
    assert rows["approval.opened"]["context"] == asked
    assert rows["approval.escalated"]["context"] == asked
    assert rows["access.revoked"]["context"] == {
        "requester_id": "frank",
        "resource": "Finance ledger (BigQuery)",
        "role": "read",
        "seconds": 7200,
    }
    assert rows["approval.expired"]["context"] == {}


async def test_a_review_holds_its_items_records_each_decision_once_and_closes_once(db) -> None:
    reviews = PostgresReviews(db)
    deadline = datetime.now(UTC) + timedelta(days=14)
    item = {
        "holder_id": "alice",
        "reviewer_id": "carol",
        "system": "Finance ledger (BigQuery)",
        "role": "write",
        "resource_id": "finance-ledger",
        "granted_at": datetime.now(UTC),
        "expires_at": None,
    }
    review_id = await reviews.create_review(
        "Q4", "Engineering", "dave", deadline, True, [{**item, "grant_id": "g-1"}, {**item, "grant_id": "g-2"}]
    )
    [listed] = await reviews.reviews(10)
    assert (listed["review_id"], listed["status"], listed["auto_revoke"]) == (review_id, "OPEN", True)
    assert (await reviews.review(review_id))["department"] == "Engineering"
    assert await reviews.review("00000000-0000-0000-0000-000000000000") is None
    first, second = await reviews.items(review_id)
    assert (first["grant_id"], first["reviewer_id"], first["decision"]) == ("g-1", "carol", None)
    assert await reviews.record_decision(first["item_id"], "keep", "carol", "") is True
    assert await reviews.record_decision(first["item_id"], "revoke", "dave", "x") is False
    await reviews.set_outcome(second["item_id"], "revoked")
    after = {row["grant_id"]: row for row in await reviews.items(review_id)}
    assert (after["g-1"]["decision"], after["g-2"]["outcome"]) == ("keep", "revoked")
    assert await reviews.close_review(review_id, "dave") is True
    assert await reviews.close_review(review_id, "dave") is False
    assert (await reviews.review(review_id))["closed_by"] == "dave"
