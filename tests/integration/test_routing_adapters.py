import pytest

from common.notifications import PostgresNotificationFeed, PostgresNotifier
from common.resources import PostgresResources

pytestmark = pytest.mark.integration


async def test_the_resource_catalog_is_seeded_with_cloud_vm_and_saas_entries(db) -> None:
    resources = {resource.resource_id: resource for resource in await PostgresResources(db).all()}
    assert {"prod-db", "payroll-db", "gcp-antara-prod", "k8s-northwind-apps", "vm-bastion", "jira"} <= set(resources)
    assert {resource.kind for resource in resources.values()} >= {"cloud", "vm", "kubernetes", "saas", "database"}
    jira, bastion = resources["jira"], resources["vm-bastion"]
    assert (jira.risk, jira.auto_approve_read, "jira" in jira.aliases) == ("low", True, True)
    assert (bastion.risk, bastion.auto_approve_read) == ("high", False)


async def test_notifications_reach_people_and_groups_and_can_be_marked_read(db) -> None:
    async with db.connection() as conn:
        await conn.execute(
            "INSERT INTO directory_users (user_id, display_name, groups) VALUES "
            "('t-zed', 'Zed', '{t-reviewers}'), ('t-yan', 'Yan', '{t-reviewers}') ON CONFLICT (user_id) DO NOTHING"
        )
        await conn.execute("UPDATE directory_users SET active = false WHERE user_id = 't-yan'")
    notifier, feed = PostgresNotifier(db), PostgresNotificationFeed(db)
    await notifier.notify(("alice", "alice"), "approval", "Approved", "carol approved it.", "#requests")
    await notifier.notify_group("t-reviewers", "role", "Role change", "Reason", "#people")
    [item] = await feed.recent("alice")
    assert (item["title"], item["body"], item["link"], item["read"]) == (
        "Approved",
        "carol approved it.",
        "#requests",
        False,
    )
    assert [entry["title"] for entry in await feed.recent("t-zed")] == ["Role change"]
    assert await feed.recent("t-yan") == []
    assert await feed.mark_read("alice", [item["notification_id"] + 1000]) == 0
    assert await feed.mark_read("alice") == 1
    assert (await feed.recent("alice"))[0]["read"] is True
    async with db.connection() as conn:
        await conn.execute("DELETE FROM directory_users WHERE user_id IN ('t-zed', 't-yan')")


async def test_a_notification_about_a_request_reads_back_how_the_request_stands(db) -> None:
    async with db.connection() as conn:
        approval_id = (
            await (
                await conn.execute(
                    "INSERT INTO approvals (approval_key, run_id, requester_id, system, role, status) "
                    "VALUES ('k-bell', 'run-bell', 'alice', 'vpn', 'read', 'DENIED') RETURNING approval_id::text"
                )
            ).fetchone()
        )[0]
    notifier, feed = PostgresNotifier(db), PostgresNotificationFeed(db)
    await notifier.notify(("carol",), "approval", "Alice asks", "", "#approvals", subject=approval_id)
    await notifier.notify(("carol",), "approval", "Other", "", "#approvals", subject="missing")
    await notifier.notify(("carol",), "approval", "Plain", "", "#approvals")
    statuses = {item["title"]: item["subject_status"] for item in await feed.recent("carol")}
    assert statuses == {"Alice asks": "DENIED", "Other": None, "Plain": None}


async def test_an_approver_notice_reads_back_who_decided_or_where_the_request_escalated(db) -> None:
    async with db.connection() as conn:
        await conn.execute(
            "INSERT INTO directory_users (user_id, display_name, groups) VALUES "
            "('t-boss', 'Bea Boss', '{managers}'), ('t-lead', 'Lee Lead', '{security-leads}') "
            "ON CONFLICT (user_id) DO NOTHING"
        )
        ids = []
        for key, status, decided in (
            ("k-esc-1", "PENDING", None),
            ("k-esc-2", "PENDING", None),
            ("k-dec", "APPROVED", "t-lead"),
        ):
            ids.append(
                (
                    await (
                        await conn.execute(
                            "INSERT INTO approvals (approval_key, run_id, requester_id, system, role, status, "
                            "decided_by) "
                            "VALUES (%s, %s, 'alice', 'vpn', 'read', %s, %s) RETURNING approval_id::text",
                            (key, key, status, decided),
                        )
                    ).fetchone()
                )[0]
            )
        for request_id, level, to in ((ids[0], 1, "t-boss"), (ids[1], 2, None)):
            await conn.execute(
                "INSERT INTO approval_chains (request_id, request_kind, requester_id, subject_id, summary) "
                "VALUES (%s, 'access', 'alice', 'alice', 'for read access to VPN')",
                (request_id,),
            )
            await conn.execute(
                "INSERT INTO approval_steps (request_id, position, total, kind, approver_id, status, "
                "escalation_level, escalated_to) VALUES (%s, 1, 1, 'manager', 't-mgr', 'PENDING', %s, %s)",
                (request_id, level, to),
            )
    notifier, feed = PostgresNotifier(db), PostgresNotificationFeed(db)
    for title, subject in (("Boss", ids[0]), ("Leads", ids[1]), ("Decided", ids[2])):
        await notifier.notify(("t-mgr",), "approval", title, "", "#approvals", subject=subject)
    await notifier.notify(("t-boss",), "approval", "Mine now", "", "#approvals", subject=ids[0])
    rows = {item["title"]: item for item in await feed.recent("t-mgr")}
    assert (rows["Boss"]["escalation_level"], rows["Boss"]["escalated_to"]) == (1, "Bea Boss")
    assert (rows["Leads"]["escalation_level"], rows["Leads"]["escalated_to"]) == (2, None)
    assert (rows["Decided"]["escalation_level"], rows["Decided"]["decided_by"]) == (0, "Lee Lead")
    [mine] = await feed.recent("t-boss")
    assert mine["escalation_level"] == 0
    async with db.connection() as conn:
        await conn.execute("DELETE FROM directory_users WHERE user_id IN ('t-boss', 't-lead')")


async def test_the_real_resources_carry_their_connector_and_locator(db) -> None:
    resources = {resource.resource_id: resource for resource in await PostgresResources(db).all()}
    assert (resources["finance-ledger"].connector, resources["finance-ledger"].locator) == (
        "bigquery",
        "antara-273-gke/finance_ledger/transactions",
    )
    assert {resources[name].connector for name in ("eng-artifacts", "vm-build-runner", "payments-events")} == {
        "gcs",
        "compute",
        "pubsub",
    }


async def test_each_resource_names_its_owner_and_who_may_ask_for_it(db) -> None:
    resources = {resource.resource_id: resource for resource in await PostgresResources(db).all()}
    ledger = resources["finance-ledger"]
    assert (ledger.owner_id, ledger.owner_group) == ("fiona", "security-leads")
    assert (ledger.read_audience, ledger.write_audience) == (("dept:Finance", "group:auditors"), ("dept:Finance",))
    assert resources["jira"].read_audience == ("everyone",)
    assert all(resource.owner_id for resource in resources.values())
    assert not any(resource.owner_group == "managers" for resource in resources.values())


async def test_kubernetes_grants_land_in_the_app_namespace_never_in_antaras_own(db) -> None:
    resources = {resource.resource_id: resource for resource in await PostgresResources(db).all()}
    cluster = resources["k8s-northwind-apps"]
    assert (cluster.connector, cluster.locator, cluster.name) == (
        "kubernetes",
        "northwind-apps",
        "Kubernetes namespace northwind-apps",
    )
    assert "gke-antara" not in resources
    assert not any(r.connector == "kubernetes" and r.locator in ("", "antara") for r in resources.values())
