import pytest

from api.directory import services
from common.models import UserContext
from tests.fakes import NORTHWIND, FakeDirectory, FakeNotifier, FakeRoleChains, FakeRoleChanges

DAVE = UserContext("dave", ["employees", "managers", "security-leads"])
CAROL = UserContext("carol", ["employees", "managers"])
RAVI = UserContext("ravi", ["employees", "managers"])
JUN = UserContext("jun", ["employees", "managers"])
PRIYA = UserContext("priya", ["employees", "security-leads"])
REASON = "Joins the on-call rota from Monday"


class Desk:
    def __init__(self) -> None:
        self.directory = FakeDirectory(NORTHWIND)
        self.changes = FakeRoleChanges(self.directory)
        self.notifier = FakeNotifier()
        self.chains = FakeRoleChains()

    async def ask(self, actor: UserContext, user_id: str = "alice", add: tuple[str, ...] = ("operators",)) -> str:
        return await services.request_role_change(
            actor, self.directory, self.changes, self.notifier, user_id, list(add), [], REASON, chains=self.chains
        )

    async def decide(self, actor: UserContext, change_id: str, approve: bool = True, **options: object) -> str:
        return await services.decide_role_change(
            actor, self.directory, self.changes, self.notifier, change_id, approve, chains=self.chains, **options
        )

    async def view(self, actor: UserContext, **options: object) -> dict:
        return await services.people_view(actor, self.directory, self.changes, chains=self.chains, **options)


async def test_a_role_change_asks_the_manager_then_a_security_lead_and_leaves_notices_to_the_workflow() -> None:
    desk = Desk()
    change_id = await desk.ask(DAVE)
    steps = desk.chains.chains.step_rows[change_id]
    assert [(step.kind, step.approver_id, step.approver_group) for step in steps] == [
        ("manager", "carol", "managers"),
        ("security-lead", None, "security-leads"),
    ]
    header = desk.chains.chains.chains[change_id]
    assert (header.request_kind, header.requester_id, header.subject_id, header.summary) == (
        "role",
        "dave",
        "alice",
        "to make Alice Wong Operator",
    )
    assert desk.notifier.sent == []


async def test_a_manager_asking_for_their_report_sends_the_first_step_to_their_own_manager() -> None:
    desk = Desk()
    change_id = await desk.ask(CAROL)
    assert desk.chains.chains.step_rows[change_id][0].approver_id == "ravi"


async def test_approving_the_manager_step_keeps_the_change_pending() -> None:
    desk = Desk()
    change_id = await desk.ask(DAVE)
    await desk.chains.activate(change_id, 1)
    assert await desk.decide(CAROL, change_id) == "STEP_APPROVED"
    assert desk.changes.changes[change_id].status == "PENDING"
    assert desk.notifier.sent == []
    assert "operators" not in desk.directory.entries["alice"].groups


async def test_a_security_lead_who_did_not_ask_settles_the_last_step() -> None:
    desk = Desk()
    change_id = await desk.ask(DAVE)
    await desk.chains.activate(change_id, 1)
    await desk.decide(CAROL, change_id)
    await desk.chains.activate(change_id, 2)
    with pytest.raises(services.RoleChangeForbiddenError, match="own request"):
        await desk.decide(DAVE, change_id)
    assert await desk.decide(PRIYA, change_id) == "APPROVED"
    assert "operators" in desk.directory.entries["alice"].groups
    assert desk.notifier.sent[-1][2] == "Alice Wong: make Operator was approved"


async def test_a_rejection_at_the_manager_step_ends_the_change() -> None:
    desk = Desk()
    change_id = await desk.ask(DAVE)
    await desk.chains.activate(change_id, 1)
    assert await desk.decide(CAROL, change_id, False) == "REJECTED"
    assert desk.changes.changes[change_id].status == "REJECTED"


async def test_a_step_still_being_routed_or_routed_elsewhere_cannot_be_decided() -> None:
    desk = Desk()
    change_id = await desk.ask(DAVE)
    with pytest.raises(services.RoleChangeError, match="next step"):
        await desk.decide(CAROL, change_id)
    await desk.chains.activate(change_id, 1)
    with pytest.raises(services.RoleChangeForbiddenError, match="routed to someone else"):
        await desk.decide(JUN, change_id)
    assert await desk.decide(JUN, change_id, acting_for=["carol"]) == "STEP_APPROVED"
    assert desk.chains.decisions == [(change_id, 1, "jun", True, "carol")]


async def test_a_step_someone_else_just_decided_is_reported() -> None:
    desk = Desk()
    change_id = await desk.ask(DAVE)
    await desk.chains.activate(change_id, 1)
    desk.chains.lose_race = True
    with pytest.raises(services.RoleChangeError, match="already decided"):
        await desk.decide(CAROL, change_id)


async def test_the_people_view_lets_the_current_approver_decide_and_shows_the_chain() -> None:
    desk = Desk()
    change_id = await desk.ask(DAVE)
    await desk.chains.activate(change_id, 1)
    [change] = (await desk.view(CAROL))["changes"]
    assert (change["change_id"], change["can_decide"], change["step"], change["total"]) == (change_id, True, 1, 2)
    assert change["chain"]["steps"][0]["approver_id"] == "carol"
    assert (await desk.view(PRIYA))["changes"][0]["can_decide"] is False
    assert (await desk.view(JUN))["changes"] == []
    assert (await desk.view(JUN, acting_for=["carol"]))["changes"][0]["can_decide"] is True


async def test_a_role_change_between_steps_shows_no_current_step() -> None:
    desk = Desk()
    await desk.ask(DAVE)
    [change] = (await desk.view(DAVE))["changes"]
    assert (change["can_decide"], change["step"]) == (False, None)
