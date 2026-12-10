import pytest

from api.directory import services
from common.models import DirectoryEntry, UserContext
from tests.fakes import FakeDirectory, FakeNotifier, FakeRoleChanges

CAROL = UserContext("carol", ["employees", "managers"])
DAVE = UserContext("dave", ["employees", "security-leads"])
ALICE = UserContext("alice", ["employees"])
ERIN = UserContext("erin", ["employees", "operators"])
REASON = "Leads the finance access reviews from January"


def stores(**options) -> tuple[FakeDirectory, FakeRoleChanges]:
    directory = FakeDirectory()
    return directory, FakeRoleChanges(directory, **options)


NOTIFIER = FakeNotifier()


def test_an_unknown_user_keeps_the_groups_they_were_given() -> None:
    claimed = UserContext("svc-loadtest", ["employees"])
    assert services.effective_user(claimed, None) is claimed


def test_a_directory_user_gets_the_directory_groups_not_the_claimed_ones() -> None:
    entry = DirectoryEntry("alice", "Alice", groups=["managers", "employees"])
    user = services.effective_user(UserContext("alice", ["operators"]), entry)
    assert (user.user_id, user.groups) == ("alice", ["employees", "managers"])


def test_a_disabled_account_is_refused() -> None:
    entry = DirectoryEntry("bob", "Bob", groups=["contractors"], active=False)
    with pytest.raises(services.AccountDisabledError):
        services.effective_user(UserContext("bob", ["contractors"]), entry)


async def test_a_manager_can_ask_to_promote_a_direct_report() -> None:
    directory, changes = stores()
    change_id = await services.request_role_change(
        CAROL, directory, changes, NOTIFIER, "alice", ["managers"], [], REASON
    )
    change = await changes.get(change_id)
    assert (change.user_id, change.add, change.requested_by, change.status) == (
        "alice",
        ["managers"],
        "carol",
        "PENDING",
    )


@pytest.mark.parametrize("role", ["security-leads", "executives", "auditors"])
async def test_a_manager_cannot_give_a_report_a_role_only_security_leads_may_grant(role: str) -> None:
    directory, changes = stores()
    with pytest.raises(services.RoleChangeForbiddenError, match="security lead"):
        await services.request_role_change(CAROL, directory, changes, NOTIFIER, "alice", [role], [], REASON)
    assert await services.request_role_change(DAVE, directory, changes, NOTIFIER, "alice", [role], [], REASON)


def test_each_viewer_is_offered_only_the_roles_they_may_grant() -> None:
    assert "security-leads" not in services.grantable_roles(CAROL)
    assert services.grantable_roles(CAROL) == [
        role for role in services.KNOWN_GROUPS if role not in services.SECURITY_LEAD_ONLY
    ]
    assert services.grantable_roles(DAVE) == list(services.KNOWN_GROUPS)


async def test_a_security_lead_can_ask_for_anyone() -> None:
    directory, changes = stores()
    assert await services.request_role_change(DAVE, directory, changes, NOTIFIER, "erin", [], ["operators"], REASON)


@pytest.mark.parametrize("actor", [ALICE, ERIN, UserContext("carol", ["managers"])])
async def test_others_cannot_ask_for_a_role_change(actor: UserContext) -> None:
    directory, changes = stores()
    with pytest.raises(services.RoleChangeForbiddenError):
        await services.request_role_change(actor, directory, changes, NOTIFIER, "erin", ["managers"], [], REASON)


async def test_a_role_change_for_an_unknown_person_is_not_found() -> None:
    directory, changes = stores()
    with pytest.raises(services.RoleChangeNotFoundError):
        await services.request_role_change(DAVE, directory, changes, NOTIFIER, "mallory", ["managers"], [], REASON)


@pytest.mark.parametrize(
    ("add", "remove", "reason", "message"),
    [
        (["admins"], [], REASON, "Unknown role"),
        ([], [], REASON, "Choose a role"),
        (["managers"], ["managers"], REASON, "both add and remove"),
        (["employees"], [], REASON, "already"),
        ([], ["operators"], REASON, "does not have"),
        (["managers"], [], "ok", "reason"),
    ],
)
async def test_a_role_change_must_make_sense(add: list[str], remove: list[str], reason: str, message: str) -> None:
    directory, changes = stores()
    with pytest.raises(services.RoleChangeError, match=message):
        await services.request_role_change(CAROL, directory, changes, NOTIFIER, "alice", add, remove, reason)


async def test_only_one_change_per_person_can_wait_at_a_time() -> None:
    directory, changes = stores()
    await services.request_role_change(CAROL, directory, changes, NOTIFIER, "alice", ["managers"], [], REASON)
    with pytest.raises(services.RoleChangeError, match="already waiting"):
        await services.request_role_change(DAVE, directory, changes, NOTIFIER, "alice", ["service-desk"], [], REASON)


async def test_a_security_lead_approval_applies_the_new_roles() -> None:
    directory, changes = stores()
    change_id = await services.request_role_change(
        CAROL, directory, changes, NOTIFIER, "alice", ["managers"], [], REASON
    )
    status = await services.decide_role_change(DAVE, directory, changes, NOTIFIER, change_id, approve=True)
    assert status == "APPROVED"
    assert directory.entries["alice"].groups == ["employees", "managers"]


async def test_an_approved_removal_takes_the_role_away() -> None:
    directory, changes = stores()
    change_id = await services.request_role_change(
        DAVE, directory, changes, NOTIFIER, "erin", [], ["operators"], REASON
    )
    other_lead = UserContext("frank", ["security-leads"])
    await services.decide_role_change(other_lead, directory, changes, NOTIFIER, change_id, approve=True)
    assert directory.entries["erin"].groups == ["employees"]


async def test_a_rejection_leaves_the_roles_alone() -> None:
    directory, changes = stores()
    change_id = await services.request_role_change(
        CAROL, directory, changes, NOTIFIER, "alice", ["managers"], [], REASON
    )
    assert await services.decide_role_change(DAVE, directory, changes, NOTIFIER, change_id, approve=False) == "REJECTED"
    assert directory.entries["alice"].groups == ["employees"]


@pytest.mark.parametrize(
    ("requester", "decider"),
    [(CAROL, CAROL), (CAROL, ERIN), (DAVE, DAVE)],
)
async def test_a_change_needs_a_security_lead_who_did_not_ask_for_it(requester, decider) -> None:
    directory, changes = stores()
    change_id = await services.request_role_change(
        requester, directory, changes, NOTIFIER, "alice", ["managers"], [], REASON
    )
    with pytest.raises(services.RoleChangeForbiddenError):
        await services.decide_role_change(decider, directory, changes, NOTIFIER, change_id, approve=True)


async def test_a_security_lead_cannot_approve_their_own_role_change() -> None:
    directory, changes = stores()
    lead = UserContext("frank", ["security-leads"])
    change_id = await services.request_role_change(
        lead, directory, changes, NOTIFIER, "dave", [], ["security-leads"], REASON
    )
    with pytest.raises(services.RoleChangeForbiddenError):
        await services.decide_role_change(DAVE, directory, changes, NOTIFIER, change_id, approve=False)


async def test_a_decided_or_missing_change_cannot_be_decided_again() -> None:
    directory, changes = stores()
    change_id = await services.request_role_change(
        CAROL, directory, changes, NOTIFIER, "alice", ["managers"], [], REASON
    )
    await services.decide_role_change(DAVE, directory, changes, NOTIFIER, change_id, approve=True)
    with pytest.raises(services.RoleChangeError, match="already"):
        await services.decide_role_change(DAVE, directory, changes, NOTIFIER, change_id, approve=False)
    with pytest.raises(services.RoleChangeNotFoundError):
        await services.decide_role_change(DAVE, directory, changes, NOTIFIER, "chg-missing", approve=True)


async def test_a_decision_that_loses_a_race_is_reported() -> None:
    directory, changes = stores(lose_race=True)
    change_id = await services.request_role_change(
        CAROL, directory, changes, NOTIFIER, "alice", ["managers"], [], REASON
    )
    with pytest.raises(services.RoleChangeError, match="already"):
        await services.decide_role_change(DAVE, directory, changes, NOTIFIER, change_id, approve=True)


async def test_the_people_view_shows_what_each_viewer_may_do() -> None:
    directory, changes = stores()
    await services.request_role_change(CAROL, directory, changes, NOTIFIER, "alice", ["managers"], [], REASON)
    await services.request_role_change(DAVE, directory, changes, NOTIFIER, "erin", [], ["operators"], REASON)
    for_carol = await services.people_view(CAROL, directory, changes)
    for_dave = await services.people_view(DAVE, directory, changes)
    can_change = {person["user_id"]: person["can_change"] for person in for_carol["people"]}
    assert can_change == {"dave": False, "carol": False, "alice": True, "bob": True, "erin": False}
    assert [change["user_id"] for change in for_carol["changes"]] == ["alice"]
    assert {c["user_id"]: c["can_decide"] for c in for_dave["changes"]} == {"erin": False, "alice": True}
    assert for_dave["roles"] == list(services.KNOWN_GROUPS)
    assert for_dave["grantable"] == list(services.KNOWN_GROUPS)
    assert "auditors" not in for_carol["grantable"]


async def test_the_security_leads_hear_of_a_request_and_both_people_hear_the_outcome() -> None:
    directory, changes = stores()
    notifier = FakeNotifier()
    change_id = await services.request_role_change(
        CAROL, directory, changes, notifier, "alice", ["managers"], [], REASON
    )
    await services.decide_role_change(DAVE, directory, changes, notifier, change_id, approve=True)
    assert notifier.sent == [
        ("group:security-leads", "role", "Carol asks to make Alice Manager", REASON, "#people"),
        (("alice", "carol"), "role", "Alice: make Manager was approved", "Dave approved it.", "#people"),
    ]
