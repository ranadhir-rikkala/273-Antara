import pytest

from agent import chain
from common.models import ApprovalStep, DirectoryEntry, Resource, StepPlan

PROD_DB = Resource("prod-db", "Production database", "database", "medium")
PAYROLL = Resource("payroll-db", "Payroll database", "database", "high", owner_id="helen")
JIRA = Resource("jira", "Jira", "saas", "low", auto_approve_read=True)
ALICE = DirectoryEntry("alice", "Alice", "Engineer", "Engineering", "carol", ["employees"])
CAROL = DirectoryEntry("carol", "Carol", "Manager", "Engineering", "ravi", ["employees", "managers"])
RAVI = DirectoryEntry("ravi", "Ravi", "VP", "Engineering", "maya", ["employees", "managers"])
MAYA = DirectoryEntry("maya", "Maya", "CEO", "Executive", None, ["employees", "managers"])
HELEN = DirectoryEntry("helen", "Helen", "Head of People", "People", "maya", ["employees", "managers"])
PRIYA = DirectoryEntry("priya", "Priya", "Security", "Security", "dave", ["employees", "security-leads"])
ZOE = DirectoryEntry("zoe", "Zoe", "Data engineer", "Engineering", "jun", ["employees"])
GONE = DirectoryEntry("gone", "Gone", "Manager", "Engineering", "ravi", ["managers"], active=False)
LINE = [CAROL, RAVI, MAYA]


def step(position: int = 1, total: int = 1, **changes: object) -> ApprovalStep:
    fields = {"kind": chain.MANAGER, "approver_id": "carol", "approver_group": chain.MANAGERS, "reason": "why"}
    fields.update(changes)
    return ApprovalStep("req-1", position, total, **fields)


def test_low_risk_reads_that_policy_allows_need_no_one() -> None:
    assert chain.plan_access("alice", ALICE, LINE, JIRA, None, "read") == []


def test_medium_risk_goes_to_the_requester_s_manager_only() -> None:
    assert chain.plan_access("alice", ALICE, LINE, PROD_DB, None, "write") == [
        StepPlan(chain.MANAGER, "carol", chain.MANAGERS, "Carol is Alice's manager.")
    ]


def test_an_unknown_system_still_needs_the_manager() -> None:
    assert [plan.approver_id for plan in chain.plan_access("alice", ALICE, LINE, None, None, "read")] == ["carol"]


def test_high_risk_needs_the_manager_then_the_owner() -> None:
    plans = chain.plan_access("alice", ALICE, LINE, PAYROLL, HELEN, "read")
    assert [(plan.kind, plan.approver_id) for plan in plans] == [(chain.MANAGER, "carol"), (chain.OWNER, "helen")]
    assert plans[1].reason == "Helen owns Payroll database."


def test_an_owner_who_is_already_the_manager_hands_the_second_step_to_a_security_lead() -> None:
    owned_by_carol = Resource("payroll-db", "Payroll database", "database", "high", owner_id="carol")
    plans = chain.plan_access("alice", ALICE, LINE, owned_by_carol, CAROL, "read")
    assert [plan.kind for plan in plans] == [chain.MANAGER, chain.SECURITY]
    assert plans[1].reason == (
        "Carol owns Payroll database but is already part of this request, so a security lead decides."
    )


def test_a_resource_without_an_owner_goes_to_a_security_lead_after_the_manager() -> None:
    plans = chain.plan_access("alice", ALICE, LINE, PAYROLL, None, "read")
    assert plans[1] == StepPlan(
        chain.SECURITY,
        None,
        chain.SECURITY_LEADS,
        "Payroll database has no owner who approves requests, so a security lead decides.",
    )


def test_an_owner_who_cannot_approve_requests_hands_over_to_a_security_lead() -> None:
    plans = chain.plan_access("alice", ALICE, LINE, PAYROLL, ZOE, "read")
    assert plans[1].reason == "Zoe owns Payroll database but cannot approve requests, so a security lead decides."


def test_a_requester_without_a_manager_who_can_approve_goes_to_one_security_step() -> None:
    plans = chain.plan_access("maya", MAYA, [], PAYROLL, None, "read")
    assert plans == [
        StepPlan(
            chain.SECURITY,
            None,
            chain.SECURITY_LEADS,
            "Maya has no manager who can approve, so a security lead decides.",
        )
    ]


def test_a_requester_missing_from_the_directory_is_named_by_id() -> None:
    assert chain.plan_access("ghost", None, [], PROD_DB, None, "read")[0].reason.startswith("ghost has no manager")


def test_an_unavailable_manager_passes_the_step_up_the_reporting_line() -> None:
    plans = chain.plan_access("alice", ALICE, [GONE, RAVI], PROD_DB, None, "read")
    assert plans[0] == StepPlan(
        chain.MANAGER, "ravi", chain.MANAGERS, "Gone is not available, so Ravi, next up the reporting line, approves."
    )


def test_a_role_change_needs_the_manager_then_a_security_lead() -> None:
    plans = chain.plan_role_change(ALICE, LINE, "dave")
    assert [(plan.kind, plan.approver_id) for plan in plans] == [(chain.MANAGER, "carol"), (chain.SECURITY, None)]


def test_a_manager_who_asks_for_a_role_change_never_approves_it_so_their_manager_does() -> None:
    plans = chain.plan_role_change(ALICE, LINE, "carol")
    assert plans[0].approver_id == "ravi"
    assert plans[0].reason == "Carol asked for this, so Ravi, next up the reporting line, approves."


def test_a_role_change_with_no_manager_needs_only_a_security_lead() -> None:
    assert [plan.kind for plan in chain.plan_role_change(MAYA, [], "dave")] == [chain.SECURITY]


def test_the_current_step_is_the_pending_one() -> None:
    steps = [step(1, 2, status=chain.APPROVED), step(2, 2, status=chain.PENDING)]
    assert chain.current(steps).position == 2
    assert chain.current([step(status=chain.WAITING)]) is None


def test_the_next_step_is_the_first_waiting_one_while_nothing_failed() -> None:
    steps = [step(1, 2, status=chain.APPROVED), step(2, 2)]
    assert chain.next_waiting(steps).position == 2
    assert chain.next_waiting([step(1, 2, status=chain.DENIED), step(2, 2)]) is None
    assert chain.next_waiting([step(status=chain.APPROVED)]) is None


def test_everyone_on_another_step_is_excluded_from_this_one() -> None:
    steps = [step(1, 2, decided_by="ravi", status=chain.APPROVED), step(2, 2, approver_id="helen")]
    assert chain.excluded(steps[1], steps, "alice", "alice") == {"alice", "ravi", "carol"}


def test_a_step_keeps_its_approver_when_they_can_still_approve() -> None:
    assignment = chain.assign(step(), CAROL, None, {"alice"})
    assert assignment == chain.Assignment("carol", chain.MANAGERS, "why", None)


def test_a_group_step_stays_with_the_group() -> None:
    group = step(approver_id=None, approver_group=chain.SECURITY_LEADS)
    assert chain.assign(group, None, None, set()) == chain.Assignment(None, chain.SECURITY_LEADS, "why", None)


def test_an_approver_who_already_decided_an_earlier_step_hands_over_to_a_security_lead() -> None:
    assignment = chain.assign(step(approver_id="helen"), HELEN, None, {"helen"})
    assert assignment == chain.Assignment(
        None, chain.SECURITY_LEADS, "Helen can no longer approve this step, so a security lead decides.", None
    )


def test_an_approver_missing_from_the_directory_hands_over_by_id() -> None:
    assert chain.assign(step(approver_id="ghost"), None, None, set()).reason.startswith("ghost can no longer")


def test_an_approver_who_is_away_hands_the_step_to_their_delegate() -> None:
    assignment = chain.assign(step(), CAROL, RAVI, {"alice"})
    assert assignment == chain.Assignment(
        "ravi", chain.MANAGERS, "why Carol is away, so Ravi decides for them.", "carol"
    )


def test_a_delegate_who_is_part_of_the_request_is_ignored() -> None:
    assert chain.assign(step(), CAROL, RAVI, {"ravi"}).approver_id == "carol"


def test_an_overdue_step_escalates_to_the_approver_s_manager_first() -> None:
    assert chain.escalation(step(), RAVI, {"alice"}) == (1, "ravi")


def test_an_overdue_step_whose_approver_has_no_usable_manager_goes_to_security_leads() -> None:
    assert chain.escalation(step(), None, set()) == (2, None)
    assert chain.escalation(step(), RAVI, {"ravi"}) == (2, None)


def test_an_already_escalated_step_goes_to_security_leads_next() -> None:
    assert chain.escalation(step(escalation_level=1, escalated_to="ravi"), MAYA, set()) == (2, None)


def test_a_step_already_with_security_leads_has_nowhere_left_to_go() -> None:
    assert chain.escalation(step(escalation_level=2), MAYA, set()) is None
    assert chain.escalation(step(approver_id=None, approver_group=chain.SECURITY_LEADS), None, set()) is None


@pytest.mark.parametrize(
    ("user_id", "groups", "changes", "allowed"),
    [
        ("carol", ["managers"], {}, True),
        ("ravi", ["managers"], {}, False),
        ("carol", ["managers"], {"approver_id": "ravi", "delegated_from": "carol"}, True),
        ("ravi", ["managers"], {"escalation_level": 1, "escalated_to": "ravi"}, True),
        ("priya", ["security-leads"], {"escalation_level": 1, "escalated_to": "ravi"}, False),
        ("priya", ["security-leads"], {"escalation_level": 2}, True),
        ("priya", ["security-leads"], {"approver_id": None, "approver_group": "security-leads"}, True),
        ("tom", ["managers"], {"approver_id": None, "approver_group": "security-leads"}, False),
    ],
)
def test_who_may_decide_a_step(user_id: str, groups: list[str], changes: dict, allowed: bool) -> None:
    current = step(**changes)
    assert (chain.refusal(user_id, groups, current, [current], "alice", "alice") is None) is allowed


def test_a_delegate_decides_the_steps_of_whoever_handed_them_over() -> None:
    current = step()
    assert chain.refusal("jun", ["managers"], current, [current], "alice", "alice", {"carol"}) is None
    assert chain.refusal("jun", ["managers"], current, [current], "alice", "alice", {"ravi"}) is not None


def test_nobody_decides_their_own_request_at_any_step() -> None:
    current = step(approver_id=None, approver_group=chain.SECURITY_LEADS)
    assert chain.refusal("priya", ["security-leads"], current, [current], "priya", "alice") == (
        "You cannot approve your own request"
    )
    assert chain.refusal("priya", ["security-leads"], current, [current], "dave", "priya") == (
        "You cannot approve your own request"
    )


def test_the_same_person_never_approves_two_steps() -> None:
    steps = [
        step(1, 2, status=chain.APPROVED, decided_by="priya", escalation_level=2),
        step(2, 2, approver_id=None, approver_group=chain.SECURITY_LEADS, status=chain.PENDING),
    ]
    assert chain.refusal("priya", ["security-leads"], steps[1], steps, "alice", "alice") == (
        "You already approve another step of this request, so someone else must decide this one"
    )


def test_a_named_approver_of_a_later_step_does_not_take_an_earlier_one() -> None:
    steps = [step(1, 2, escalation_level=2, status=chain.PENDING), step(2, 2, approver_id="priya")]
    assert chain.refusal("priya", ["security-leads"], steps[0], steps, "alice", "alice") is not None


def test_who_a_step_is_with_reads_as_a_person_or_a_group() -> None:
    names = {"carol": "Carol Smith", "ravi": "Ravi Menon"}
    assert chain.holder(step(), names) == "Carol Smith"
    assert chain.holder(step(escalation_level=1, escalated_to="ravi"), names) == "Carol Smith or Ravi Menon"
    assert chain.holder(step(escalation_level=2), names) == "Carol Smith or the security leads"
    assert chain.holder(step(approver_id=None, approver_group=chain.SECURITY_LEADS), names) == "the security leads"
    assert chain.holder(step(approver_id="omar", escalation_level=1, escalated_to="kim"), {}) == "omar or kim"


def test_steps_are_read_back_from_their_json_view() -> None:
    view = {"steps": [{**step().__dict__, "approver_name": "Carol"}]}
    assert chain.steps_of(view) == [step()]
    assert chain.steps_of(None) == []


def test_a_test_account_s_request_goes_only_to_the_eval_approver() -> None:
    for resource in (PROD_DB, PAYROLL, None):
        plans = chain.plan_access("eval-alice", None, [], resource, HELEN, "write")
        assert [(plan.approver_id, plan.approver_group) for plan in plans] == [("eval-manager", chain.MANAGERS)]
    assert chain.plan_access("eval-alice", None, [], JIRA, None, "read") == []


def test_a_role_change_for_or_by_a_test_account_goes_only_to_the_eval_approver() -> None:
    eval_alice = DirectoryEntry("eval-alice", "Eval Alice", "", "", None, ["employees"])
    assert [plan.approver_id for plan in chain.plan_role_change(eval_alice, LINE, "carol")] == ["eval-manager"]
    assert [plan.approver_id for plan in chain.plan_role_change(ALICE, LINE, "eval-manager")] == ["eval-manager"]


def test_the_eval_approver_keeps_its_step_and_is_never_escalated_to_people() -> None:
    held = step(approver_id="eval-manager")
    assert chain.assign(held, None, None, {"eval-alice"}) == chain.Assignment(
        "eval-manager", chain.MANAGERS, "why", None
    )
    assert chain.escalation(held, RAVI, set()) is None
