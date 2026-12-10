from datetime import UTC, datetime, timedelta

import pytest

from api import services
from common.models import UserContext
from tests.fakes import FakeDirectory, FakeInbox, FakeNotifier, chain_step

ALICE = UserContext("alice", ["employees"])
CAROL = UserContext("carol", ["employees", "managers"])
JUN = UserContext("jun", ["employees", "managers"])
HELEN = UserContext("helen", ["employees", "managers"])
DAVE = UserContext("dave", ["employees", "managers", "security-leads"])
PRIYA = UserContext("priya", ["employees", "security-leads"])
NOW = datetime(2026, 12, 9, 12, tzinfo=UTC)


def two_step(first: str = "PENDING", second: str = "WAITING", **first_extra: object) -> FakeInbox:
    return FakeInbox(
        {"a1": ("run-1", "PENDING", False, "alice", "carol", "managers")},
        {
            "a1": [
                chain_step(1, 2, "carol", status=first, **first_extra),
                chain_step(2, 2, "helen", status=second, kind="owner"),
            ]
        },
    )


async def test_the_first_approver_sees_the_request_with_its_step() -> None:
    [item] = await services.approvals_for(CAROL, two_step())
    assert (item["step"], item["total"], item["escalated"]) == (1, 2, False)
    assert await services.approvals_for(HELEN, two_step()) == []


async def test_requests_from_test_accounts_never_reach_real_approvers() -> None:
    inbox = FakeInbox(
        {
            "a1": ("run-1", "PENDING", True, "eval-alice", None, "security-leads"),
            "a2": ("run-2", "PENDING", True, "alice", None, "security-leads"),
        }
    )
    eval_manager = UserContext("eval-manager", ["managers", "security-leads"])
    assert [item["approval_id"] for item in await services.approvals_for(PRIYA, inbox)] == ["a2"]
    assert [item["approval_id"] for item in await services.approvals_for(eval_manager, inbox)] == ["a1"]


async def test_a_request_between_steps_is_in_nobody_s_inbox() -> None:
    inbox = two_step("APPROVED", decided_by="carol")
    assert await services.approvals_for(CAROL, inbox) == []
    assert await services.approvals_for(HELEN, inbox) == []


async def test_an_escalated_step_reaches_the_approver_s_manager_and_then_security_leads() -> None:
    inbox = two_step(escalation_level=1, escalated_to="ravi")
    assert [item["escalated"] for item in await services.approvals_for(UserContext("ravi", ["managers"]), inbox)] == [
        True
    ]
    assert await services.approvals_for(PRIYA, inbox) == []
    assert len(await services.approvals_for(PRIYA, two_step(escalation_level=2))) == 1


async def test_a_delegate_sees_and_decides_the_steps_handed_to_them() -> None:
    inbox = two_step()
    assert await services.approvals_for(JUN, inbox) == []
    assert len(await services.approvals_for(JUN, inbox, acting_for=["carol"])) == 1
    outcome = await services.decide("a1", JUN, True, inbox, "fine", acting_for=["carol"])
    assert inbox.step_decisions == [("a1", 1, "jun", True, "fine", False, "carol")]
    assert (outcome.final, outcome.step, outcome.total) == (False, 1, 2)


async def test_approving_the_first_step_leaves_the_request_pending() -> None:
    inbox = two_step()
    outcome = await services.decide("a1", CAROL, True, inbox, "  ok  ")
    assert inbox.step_decisions == [("a1", 1, "carol", True, "ok", False, None)]
    assert inbox.rows["a1"][1] == "PENDING"
    assert (outcome.approved, outcome.final) == (True, False)


async def test_approving_the_last_step_approves_the_request() -> None:
    inbox = two_step("APPROVED", "PENDING", decided_by="carol")
    outcome = await services.decide("a1", HELEN, True, inbox)
    assert (outcome.final, inbox.rows["a1"][1], inbox.decided_by["a1"]) == (True, "APPROVED", "helen")


async def test_a_denial_at_any_step_ends_the_request() -> None:
    inbox = two_step()
    outcome = await services.decide("a1", CAROL, False, inbox, "no")
    assert (outcome.final, inbox.rows["a1"][1]) == (True, "DENIED")


async def test_the_first_approver_cannot_also_take_the_second_step() -> None:
    inbox = two_step("APPROVED", "PENDING", decided_by="dave")
    with pytest.raises(services.ForbiddenError, match="another step"):
        await services.decide("a1", DAVE, True, inbox)


async def test_a_step_still_being_routed_cannot_be_decided() -> None:
    with pytest.raises(services.ConflictError, match="next step"):
        await services.decide("a1", HELEN, True, two_step("APPROVED", decided_by="carol"))


async def test_a_step_routed_to_someone_else_cannot_be_decided() -> None:
    with pytest.raises(services.ForbiddenError, match="routed to someone else"):
        await services.decide("a1", JUN, True, two_step())
    with pytest.raises(services.ForbiddenError, match="another step"):
        await services.decide("a1", HELEN, True, two_step())


async def test_an_intermediate_approval_is_announced_by_the_next_step_not_the_api() -> None:
    notifier = FakeNotifier()
    outcome = services.DecisionOutcome("a1", "run-1", True, "alice", "Payroll", "read", final=False)
    await services.announce_decision(outcome, CAROL, "", notifier, FakeDirectory())
    assert notifier.sent == []


def chained(status: str, steps: list[dict], **extra: object) -> dict[str, object]:
    return {
        "approval_id": "a-chain",
        "system": "payroll",
        "role": "read",
        "reason": "audit",
        "status": status,
        "escalated": False,
        "decided_by": None,
        "created_at": NOW - timedelta(hours=1),
        "decided_at": None,
        "expires_at": None,
        "revoked_at": None,
        "chain": {"steps": steps, "events": []},
        **extra,
    }


def test_a_pending_chain_reads_as_its_current_step_with_names() -> None:
    steps = [
        chain_step(1, 2, "carol", status="APPROVED", decided_by="carol", approver_name="Carol Smith"),
        chain_step(2, 2, "helen", status="PENDING", approver_name="Helen Brooks", due_at="2026-12-09T12:02:00"),
    ]
    item = services.access_item(chained("PENDING", steps), NOW)
    assert item["status"] == "Step 2 of 2: waiting on Helen Brooks"
    assert item["due_at"] == "2026-12-09T12:02:00"
    assert item["chain"]["steps"][1]["approver_name"] == "Helen Brooks"


def test_a_single_step_chain_is_not_numbered_and_names_who_it_escalated_to() -> None:
    step = chain_step(
        1,
        1,
        "carol",
        status="PENDING",
        escalation_level=1,
        escalated_to="ravi",
        approver_name="Carol Smith",
        escalated_to_name="Ravi Menon",
    )
    assert services.access_item(chained("PENDING", [step]), NOW)["status"] == "Waiting on Carol Smith or Ravi Menon"


def test_a_chain_between_steps_says_it_is_moving_on() -> None:
    steps = [chain_step(1, 2, "carol", status="APPROVED"), chain_step(2, 2, "helen")]
    item = services.access_item(chained("PENDING", steps), NOW)
    assert (item["status"], item["due_at"]) == ("Moving to the next approver", None)


def test_an_approved_chain_names_every_approver() -> None:
    steps = [
        chain_step(1, 2, "carol", status="APPROVED", decided_by="carol", decided_by_name="Carol Smith"),
        chain_step(2, 2, "helen", status="APPROVED", decided_by="helen", decided_by_name="Helen Brooks"),
    ]
    item = services.access_item(chained("APPROVED", steps, decided_by="helen"), NOW)
    assert item["status"] == "Approved by Carol Smith and Helen Brooks"


def test_a_request_without_a_chain_reads_as_before() -> None:
    row = chained("PENDING", [])
    del row["chain"]
    item = services.access_item(row, NOW)
    assert (item["status"], item["chain"]) == ("Waiting on a manager", None)


def test_a_denied_chain_reads_as_denied() -> None:
    steps = [chain_step(1, 2, "carol", status="DENIED", decided_by="carol"), chain_step(2, 2, "helen")]
    item = services.access_item(chained("DENIED", steps, decided_by="carol"), NOW)
    assert (item["status"], item["open"]) == ("Denied by carol", False)


def test_a_denied_chain_names_who_denied_it_not_their_id() -> None:
    step = chain_step(
        1,
        1,
        "carol",
        status="DENIED",
        escalation_level=1,
        escalated_to="ravi",
        decided_by="carol",
        decided_by_name="Carol Smith",
        escalated_to_name="Ravi Menon",
    )
    item = services.access_item(chained("DENIED", [step], decided_by="carol"), NOW)
    assert item["status"] == "Denied by Carol Smith"
