import pytest

from api.approvals import services
from common.models import DirectoryEntry, UserContext
from tests.fakes import NORTHWIND, FakeDelegationBook, FakeDirectory, FakeNotifier

CAROL = UserContext("carol", ["employees", "managers"])
PRIYA = UserContext("priya", ["employees", "security-leads"])
ALICE = UserContext("alice", ["employees"])


class Desk:
    def __init__(self) -> None:
        self.book = FakeDelegationBook()
        self.people = FakeDirectory(NORTHWIND)
        self.notifier = FakeNotifier()

    async def hand_over(self, user: UserContext, delegate_id: str, days: int = 3, reason: str = "On leave") -> dict:
        return await services.hand_over(user, self.book, self.people, self.notifier, delegate_id, days, reason)


async def test_an_approver_sees_their_peers_and_nothing_handed_over_yet() -> None:
    desk = Desk()
    view = await services.delegation_view(CAROL, desk.book, desk.people)
    assert view["delegation"] is None
    assert view["acting_for"] == []
    assert [peer["user_id"] for peer in view["peers"]] == ["maya", "dave", "ravi", "jun", "helen"]
    assert view["peers"][0] == {"user_id": "maya", "display_name": "Maya Chen", "title": "CEO"}


async def test_a_security_lead_s_peers_are_other_security_leads() -> None:
    desk = Desk()
    assert [peer["user_id"] for peer in (await services.delegation_view(PRIYA, desk.book, desk.people))["peers"]] == [
        "dave"
    ]


async def test_handing_over_tells_the_delegate_and_shows_on_both_sides() -> None:
    desk = Desk()
    handed = await desk.hand_over(CAROL, "jun", 3, "  Out at a conference  ")
    assert (handed["delegate_id"], handed["delegate_name"], handed["reason"]) == (
        "jun",
        "Jun Park",
        "Out at a conference",
    )
    assert desk.notifier.sent == [
        (
            ("jun",),
            "approval",
            "Carol Smith handed you their approvals for 3 days",
            "Out at a conference",
            "#approvals",
        )
    ]
    assert (await services.delegation_view(CAROL, desk.book, desk.people))["delegation"]["delegate_name"] == "Jun Park"
    acting = (await services.delegation_view(UserContext("jun", ["managers"]), desk.book, desk.people))["acting_for"]
    assert [(entry["delegator_id"], entry["delegator_name"]) for entry in acting] == [("carol", "Carol Smith")]
    assert await services.acting_for(UserContext("jun", ["managers"]), desk.book) == ["carol"]


async def test_one_day_reads_in_the_singular() -> None:
    desk = Desk()
    await desk.hand_over(CAROL, "jun", 1)
    assert desk.notifier.sent[0][2].endswith("for 1 day")


@pytest.mark.parametrize(
    ("user", "delegate_id", "days", "message"),
    [
        (ALICE, "jun", 3, "Only approvers can hand over their approvals"),
        (CAROL, "carol", 3, "Pick someone other than yourself"),
        (CAROL, "alice", 3, "Alice Wong cannot approve the requests you approve"),
        (CAROL, "nobody", 3, "nobody cannot approve the requests you approve"),
        (PRIYA, "carol", 3, "Carol Smith cannot approve the requests you approve"),
        (CAROL, "jun", 0, "Hand over for 1 to 30 days"),
        (CAROL, "jun", 31, "Hand over for 1 to 30 days"),
    ],
)
async def test_a_hand_over_must_go_to_a_peer_for_a_sensible_time(
    user: UserContext, delegate_id: str, days: int, message: str
) -> None:
    desk = Desk()
    with pytest.raises(services.DelegationError, match=message):
        await desk.hand_over(user, delegate_id, days)


async def test_an_inactive_peer_cannot_take_over() -> None:
    desk = Desk()
    desk.people.entries["jun"].active = False
    with pytest.raises(services.DelegationError, match="cannot approve"):
        await desk.hand_over(CAROL, "jun")


async def test_two_people_cannot_hand_their_approvals_to_each_other() -> None:
    desk = Desk()
    await desk.hand_over(CAROL, "jun")
    with pytest.raises(services.DelegationError, match="Carol Smith already handed their approvals to you"):
        await desk.hand_over(UserContext("jun", ["managers"]), "carol")


async def test_ending_a_hand_over_takes_the_approvals_back() -> None:
    desk = Desk()
    await desk.hand_over(CAROL, "jun")
    assert await services.end_hand_over(CAROL, desk.book) is True
    assert await services.end_hand_over(CAROL, desk.book) is False
    assert await services.acting_for(UserContext("jun", ["managers"]), desk.book) == []


async def test_test_accounts_and_real_people_never_hand_approvals_to_each_other() -> None:
    desk = Desk()
    tester = DirectoryEntry("eval-manager", "Eval Manager", "Manager", "Testing", None, ["employees", "managers"])
    desk.people.entries["eval-manager"] = tester
    desk.people.entries["eval-lead"] = DirectoryEntry("eval-lead", "Eval Lead", "", "", None, ["managers"])
    eval_manager = UserContext("eval-manager", ["employees", "managers"])
    for user, delegate_id in ((eval_manager, "carol"), (CAROL, "eval-manager")):
        with pytest.raises(services.DelegationError, match="Test accounts and real people cannot hand approvals"):
            await desk.hand_over(user, delegate_id)
    assert desk.notifier.sent == []
    assert await desk.book.current("eval-manager") is None
    assert "eval-manager" not in [
        peer["user_id"] for peer in (await services.delegation_view(CAROL, desk.book, desk.people))["peers"]
    ]
    testers = (await services.delegation_view(eval_manager, desk.book, desk.people))["peers"]
    assert [peer["user_id"] for peer in testers] == ["eval-lead"]
    assert (await desk.hand_over(eval_manager, "eval-lead"))["delegate_id"] == "eval-lead"
