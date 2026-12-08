import pytest

from api.directory.postgres import PostgresDirectory, PostgresRoleChanges

pytestmark = pytest.mark.integration


@pytest.fixture
async def people(db):
    async with db.connection() as conn:
        await conn.execute(
            "INSERT INTO directory_users (user_id, display_name, title, manager_id, groups) VALUES "
            "('t-lead', 'Lead', 'Security lead', NULL, '{employees,security-leads}'), "
            "('t-ann', 'Ann', 'Analyst', 't-lead', '{employees}') ON CONFLICT (user_id) DO NOTHING"
        )
    yield db
    async with db.connection() as conn:
        await conn.execute("DELETE FROM role_changes WHERE user_id LIKE 't-%%'")
        await conn.execute("DELETE FROM directory_users WHERE user_id LIKE 't-%%'")


async def test_northwind_ledger_is_in_the_directory_with_cloud_identities(db) -> None:
    alice = await PostgresDirectory(db).get("alice")
    assert (alice.display_name, alice.manager_id, alice.department, alice.source) == (
        "Alice Wong",
        "carol",
        "Engineering",
        "local",
    )
    assert alice.cloud_principal == "persona-alice@antara-273-gke.iam.gserviceaccount.com"
    people = {entry.user_id: entry for entry in await PostgresDirectory(db).all()}
    assert len(people) >= 29 and "nina" not in people
    assert (people["carol"].manager_id, people["ravi"].manager_id, people["maya"].manager_id) == ("ravi", "maya", None)
    assert {"people-ops", "managers"} <= set(people["helen"].groups)
    assert await PostgresDirectory(db).get("nobody") is None


async def test_an_approved_change_updates_the_roles_and_is_audited(people) -> None:
    changes = PostgresRoleChanges(people)
    change_id = await changes.create("t-ann", ["managers"], [], "Runs the team now", "t-lead")
    assert (await changes.pending_for("t-ann")).change_id == change_id
    assert await changes.complete(change_id, "t-boss", True, ["employees", "managers"])
    assert not await changes.complete(change_id, "t-boss", False, None)
    change = await changes.get(change_id)
    assert (change.status, change.decided_by, change.add, change.reason) == (
        "APPROVED",
        "t-boss",
        ["managers"],
        "Runs the team now",
    )
    assert change.decided_at and change.created_at
    assert (await PostgresDirectory(people).get("t-ann")).groups == ["employees", "managers"]
    assert await changes.pending_for("t-ann") is None
    assert change_id in [item.change_id for item in await changes.recent(10)]
    async with people.connection() as conn:
        rows = await (
            await conn.execute(
                "SELECT action FROM audit_log WHERE detail->>'change_id' = %s ORDER BY audit_id", (change_id,)
            )
        ).fetchall()
    assert [row[0] for row in rows] == ["directory.role-change-requested", "directory.role-change-approved"]


async def test_a_rejected_change_keeps_the_roles(people) -> None:
    changes = PostgresRoleChanges(people)
    change_id = await changes.create("t-ann", ["managers"], [], "Runs the team now", "t-lead")
    assert await changes.complete(change_id, "t-boss", False, None)
    assert (await changes.get(change_id)).status == "REJECTED"
    assert (await PostgresDirectory(people).get("t-ann")).groups == ["employees"]
    assert await changes.get("00000000-0000-0000-0000-000000000000") is None
