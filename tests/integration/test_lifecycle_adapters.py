from collections.abc import AsyncIterator

import pytest

from api.lifecycle.postgres import (
    PostgresBirthrights,
    PostgresLifecycleApprovals,
    PostgresLifecycleEvents,
    PostgresLiveGrants,
    PostgresOwnedResources,
    PostgresPeopleStore,
)
from common.models import DirectoryEntry

pytestmark = pytest.mark.integration


@pytest.fixture
async def people(db) -> AsyncIterator[PostgresPeopleStore]:
    yield PostgresPeopleStore(db)
    async with db.connection() as conn:
        await conn.execute("DELETE FROM directory_users WHERE user_id LIKE 'lc-%'")
        await conn.execute("DELETE FROM resources WHERE resource_id LIKE 'lc-%'")


async def test_the_seeded_birthright_policies_name_catalog_resources(db) -> None:
    policies = await PostgresBirthrights(db).all()
    finance = {(p.resource_id, p.role) for p in policies if p.department == "Finance"}
    assert finance == {("finance-reports", "read"), ("analytics-sandbox", "read")}
    assert any(p.group == "employees" and p.department == "" for p in policies)
    async with db.connection() as conn:
        missing = await (
            await conn.execute(
                "SELECT policy_id FROM birthright_policies WHERE resource_id NOT IN (SELECT resource_id FROM resources)"
            )
        ).fetchall()
    assert missing == []


async def test_people_are_added_once_saved_disabled_once_and_their_reports_reassigned(people) -> None:
    nina = DirectoryEntry("lc-nina", "Nina", "Analyst", "Finance", "lc-boss", ["employees"], "local", True, "p@x")
    boss = DirectoryEntry("lc-boss", "Boss", "Lead", "Finance", None, ["employees", "managers"])
    assert await people.add(boss) is True
    assert await people.add(nina) is True
    assert await people.add(nina) is False
    nina.department, nina.title = "Sales", "Seller"
    await people.save(nina)
    saved = await people.get("lc-nina")
    assert (saved.department, saved.title, saved.cloud_principal, saved.groups) == (
        "Sales",
        "Seller",
        "p@x",
        ["employees"],
    )
    assert await people.deactivate("lc-boss") is True
    assert await people.deactivate("lc-boss") is False
    assert await people.reassign_reports("lc-boss", "maya") == ["lc-nina"]
    assert (await people.get("lc-nina")).manager_id == "maya"
    assert await people.reassign_reports("lc-boss", None) == []


async def test_owned_resources_change_hands(db, people) -> None:
    async with db.connection() as conn:
        await conn.execute(
            "INSERT INTO resources (resource_id, name, kind, risk, owner_id) VALUES "
            "('lc-one', 'LC one', 'saas', 'low', 'lc-leo'), ('lc-two', 'LC two', 'saas', 'low', 'lc-leo')"
        )
    owned = PostgresOwnedResources(db)
    assert await owned.reassign_owner("lc-leo", "lc-carol") == ["LC one", "LC two"]
    assert await owned.reassign_owner("lc-leo", "lc-carol") == []
    assert await owned.reassign_owner("", "lc-carol") == []


async def test_only_live_grants_are_listed(db) -> None:
    async with db.connection() as conn:
        await conn.execute(
            "INSERT INTO access_grants (run_id, requester_id, system, role, connector, expires_at, revoked_at) VALUES "
            "('r1', 'leo', 'Wiki', 'read', NULL, now() + interval '1 day', NULL), "
            "('r2', 'leo', 'Ledger', 'read', 'bigquery', NULL, NULL), "
            "('r3', 'leo', 'Old', 'read', NULL, now() - interval '1 day', NULL), "
            "('r4', 'leo', 'Gone', 'read', NULL, NULL, now()), "
            "('r5', 'alice', 'Wiki', 'read', NULL, NULL, NULL)"
        )
    live = await PostgresLiveGrants(db).live_for("leo")
    assert [(g["system"], g["connector"]) for g in live] == [("Ledger", "bigquery"), ("Wiki", None)]


async def test_pending_approvals_are_cancelled_once_and_rerouted(db) -> None:
    async with db.connection() as conn:
        await conn.execute(
            "INSERT INTO approvals (approval_key, run_id, requester_id, system, role, status, approver_id, "
            "approver_group) VALUES "
            "('k1', 'run-1', 'leo', 'Wiki', 'read', 'PENDING', 'carol', 'managers'), "
            "('k2', 'run-2', 'leo', 'Ledger', 'read', 'APPROVED', 'carol', 'managers'), "
            "('k3', 'run-3', 'bob', 'Wiki', 'read', 'PENDING', 'leo', 'managers')"
        )
    approvals = PostgresLifecycleApprovals(db)
    assert [row["run_id"] for row in await approvals.requested_by("leo")] == ["run-1"]
    owed = await approvals.owed_by("leo")
    assert [(row["requester_id"], row["approver_group"]) for row in owed] == [("bob", "managers")]
    assert await approvals.cancel("leo", "Leo left") == ["run-1"]
    assert await approvals.cancel("leo", "Leo left") == ["run-1"]
    assert await approvals.requested_by("leo") == []
    assert await approvals.reroute([owed[0]["approval_id"]], None, "security-leads") == 1
    async with db.connection() as conn:
        row = await (
            await conn.execute("SELECT approver_id, approver_group FROM approvals WHERE approval_key = 'k3'")
        ).fetchone()
        note = await (
            await conn.execute("SELECT decided_by, decision_note FROM approvals WHERE approval_key = 'k1'")
        ).fetchone()
    assert row == (None, "security-leads") and note == ("lifecycle", "Leo left")
    assert await approvals.reroute([], "carol", "managers") == 0


async def test_events_keep_their_steps_once_and_finish_with_a_result(db) -> None:
    events = PostgresLifecycleEvents(db)
    first = await events.open("leo", "leaver", "dave", "people", "Last day", {"before": {"active": True}})
    second = await events.open("nina", "joiner", "scim", "scim", "", {})
    await events.step(first, "planned", "Planned 2 removals", {"revokes": 2})
    await events.step(first, "planned", "Planned again", {"revokes": 9})
    await events.step(first, "finished", "Done", {})
    await events.finish(first, "COMPLETED", {"removed": 2, "left": 0})
    await events.finish(first, "COMPLETED", {"removed": 2, "left": 0})
    recent = await events.recent(10)
    assert [event["event_id"] for event in recent] == [second, first]
    [leo] = await events.of("leo")
    assert (leo["kind"], leo["status"], leo["actor_id"], leo["reason"]) == ("leaver", "COMPLETED", "dave", "Last day")
    assert leo["summary"] == {"before": {"active": True}, "result": {"removed": 2, "left": 0}}
    assert [(s["key"], s["title"]) for s in leo["steps"]] == [("planned", "Planned 2 removals"), ("finished", "Done")]
    assert leo["finished_at"] is not None and (await events.of("nina"))[0]["steps"] == []


async def test_rerouting_moves_the_pending_chain_step_off_the_leaver(db) -> None:
    async with db.connection() as conn:
        approval_id = (
            await (
                await conn.execute(
                    "INSERT INTO approvals (approval_key, run_id, requester_id, system, role, status, approver_id, "
                    "approver_group) VALUES ('k9', 'run-9', 'bob', 'Ledger', 'write', 'PENDING', 'leo', 'managers') "
                    "RETURNING approval_id::text"
                )
            ).fetchone()
        )[0]
        await conn.execute(
            "INSERT INTO approval_chains (request_id, request_kind, requester_id, subject_id, summary) "
            "VALUES (%s, 'access', 'bob', 'bob', 'Ledger write')",
            (approval_id,),
        )
        await conn.execute(
            "INSERT INTO approval_steps (request_id, position, total, kind, approver_id, approver_group, status) "
            "VALUES (%s, 1, 2, 'manager', 'carol', 'managers', 'APPROVED'), "
            "(%s, 2, 2, 'owner', 'leo', 'managers', 'PENDING')",
            (approval_id, approval_id),
        )
    assert await PostgresLifecycleApprovals(db).reroute([approval_id], None, "security-leads") == 1
    async with db.connection() as conn:
        steps = await (
            await conn.execute(
                "SELECT position, approver_id, approver_group FROM approval_steps WHERE request_id = %s "
                "ORDER BY position",
                (approval_id,),
            )
        ).fetchall()
    assert steps == [(1, "carol", "managers"), (2, None, "security-leads")]
