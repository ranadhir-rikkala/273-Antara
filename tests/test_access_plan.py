import pytest

from scripts.access_plan import (
    DECIDE,
    DONE,
    GRANT,
    LEAVE,
    MIDWAY,
    PAUSE,
    PLAN,
    REQUEST,
    REVIEW,
    WAIT,
    Ask,
    next_action,
    review_open,
    summary,
)

LEDGER = "Finance ledger (BigQuery)"


def ask(goal: str = GRANT, lease_days: float | None = None, role: str = "write") -> Ask:
    return Ask("frank", "finance-ledger", role, goal, "Booking the Q4 close entries", "Fine for the close", lease_days)


def step(position: int, status: str, approver: str | None, total: int = 2, decided_by: str | None = None) -> dict:
    return {
        "position": position,
        "total": total,
        "status": status,
        "approver_id": approver,
        "approver_group": "managers" if approver else "security-leads",
        "decided_by": decided_by,
    }


def item(*steps: dict, title: str = f"Write access to {LEDGER}", kind: str = "access") -> dict:
    return {"kind": kind, "id": "ap-1", "title": title, "chain": {"steps": list(steps), "events": []}}


def test_every_planned_ask_is_well_formed_and_unique() -> None:
    keys = [(entry.persona, entry.resource_id, entry.role) for entry in PLAN]
    assert len(keys) == len(set(keys))
    assert all(entry.role in ("read", "write") and len(entry.reason) >= 10 for entry in PLAN)
    assert {entry.goal for entry in PLAN} == {GRANT, WAIT, MIDWAY}


def test_the_plan_grants_on_every_real_connector_and_leaves_work_for_real_approvers() -> None:
    granted = {entry.resource_id for entry in PLAN if entry.goal == GRANT}
    assert {"eng-artifacts", "finance-reports", "finance-ledger", "analytics-sandbox", "payments-events"} <= granted
    assert {"vm-build-runner", "k8s-northwind-apps", "prod-db", "payroll-db", "vm-bastion"} <= granted
    assert 3 <= sum(entry.goal != GRANT for entry in PLAN) <= 4
    assert any(entry.goal == MIDWAY for entry in PLAN)


def test_leases_default_to_the_role_cap_and_follow_the_plan_when_set() -> None:
    assert ask(role="read").lease_seconds == 30 * 86400
    assert ask(role="write").lease_seconds == 7 * 86400
    assert ask(lease_days=2).lease_seconds == 2 * 86400


def test_a_live_grant_on_the_resource_ends_the_ask() -> None:
    grants = [{"system": LEDGER, "role": "write"}]
    assert next_action(ask(), LEDGER, grants, [], False, set()).text == "already granted"
    assert next_action(ask(), LEDGER, grants, [], True, set()).kind == DONE
    assert next_action(ask(), LEDGER, grants, [], True, set()).text == "granted"
    assert next_action(ask(), LEDGER, grants, [], False, {1}).text == "granted"


def test_a_grant_for_another_role_or_resource_does_not_count() -> None:
    grants = [{"system": LEDGER, "role": "read"}, {"system": "Finance reports bucket", "role": "write"}]
    assert next_action(ask(), LEDGER, grants, [], False, set()).kind == REQUEST


def test_asks_once_then_waits_for_the_request_to_show_up() -> None:
    assert next_action(ask(), LEDGER, [], [], False, set()).kind == REQUEST
    assert next_action(ask(), LEDGER, [], [], True, set()).kind == PAUSE


def test_waits_for_the_grant_after_approving_a_request_someone_else_had_in_flight() -> None:
    assert next_action(ask(), LEDGER, [], [], False, {1}).kind == PAUSE


def test_ignores_finished_requests_other_titles_and_other_kinds() -> None:
    items = [
        item(step(1, "APPROVED", "grace"), step(2, "DENIED", "fiona")),
        item(step(1, "PENDING", "grace"), title=f"Read access to {LEDGER}"),
        item(step(1, "PENDING", "grace"), kind="ticket"),
        {"kind": "access", "id": "old", "title": f"Write access to {LEDGER}", "chain": None},
    ]
    assert next_action(ask(), LEDGER, [], items, False, set()).kind == REQUEST


def test_decides_the_current_step_as_its_approver() -> None:
    items = [item(step(1, "PENDING", "grace"), step(2, "WAITING", "fiona"))]
    action = next_action(ask(), LEDGER, [], items, True, set())
    assert (action.kind, action.approval_id, action.approver, action.position) == (DECIDE, "ap-1", "grace", 1)


def test_waits_while_the_chain_moves_to_the_next_step_or_after_deciding() -> None:
    moving = [item(step(1, "APPROVED", "grace", decided_by="grace"), step(2, "WAITING", "fiona"))]
    assert next_action(ask(), LEDGER, [], moving, True, {1}).kind == PAUSE
    decided = [item(step(1, "PENDING", "grace"), step(2, "WAITING", "fiona"))]
    assert next_action(ask(), LEDGER, [], decided, True, {1}).kind == PAUSE


def test_decides_the_second_step_once_it_is_current() -> None:
    items = [item(step(1, "APPROVED", "grace", decided_by="grace"), step(2, "PENDING", "fiona"))]
    action = next_action(ask(), LEDGER, [], items, False, set())
    assert (action.kind, action.approver, action.position) == (DECIDE, "fiona", 2)


def test_a_security_lead_who_is_not_part_of_the_request_decides_a_group_step() -> None:
    items = [item(step(1, "APPROVED", "priya", decided_by="priya"), step(2, "PENDING", None))]
    assert next_action(ask(), LEDGER, [], items, True, {1}).approver == "dave"
    items = [item(step(1, "APPROVED", "grace", decided_by="grace"), step(2, "PENDING", None))]
    assert next_action(ask(), LEDGER, [], items, True, {1}).approver == "priya"


def test_a_waiting_goal_leaves_the_first_step_for_its_approver() -> None:
    items = [item(step(1, "PENDING", "carol", total=1))]
    action = next_action(ask(WAIT), LEDGER, [], items, True, set())
    assert (action.kind, action.approver, action.text) == (LEAVE, "carol", "waiting on carol (step 1 of 1)")


def test_a_midway_goal_approves_the_first_step_and_leaves_the_second() -> None:
    first = [item(step(1, "PENDING", "grace"), step(2, "WAITING", "fiona"))]
    assert next_action(ask(MIDWAY), LEDGER, [], first, True, set()).kind == DECIDE
    second = [item(step(1, "APPROVED", "grace", decided_by="grace"), step(2, "PENDING", "fiona"))]
    action = next_action(ask(MIDWAY), LEDGER, [], second, True, {1})
    assert (action.kind, action.text) == (LEAVE, "waiting on fiona (step 2 of 2)")


def test_a_group_step_left_waiting_names_the_group() -> None:
    items = [item(step(1, "PENDING", None, total=1))]
    assert next_action(ask(WAIT), LEDGER, [], items, True, set()).text == "waiting on security-leads (step 1 of 1)"


def test_an_unknown_goal_is_refused() -> None:
    with pytest.raises(KeyError):
        assert Ask("frank", "finance-ledger", "write", "maybe", "Booking the Q4 close entries").upto


def test_finds_an_open_access_review_by_name() -> None:
    assert review_open([{"name": REVIEW["name"], "status": "OPEN"}])
    assert not review_open([{"name": REVIEW["name"], "status": "CLOSED"}, {"name": "Other", "status": "OPEN"}])


def test_summary_lists_each_ask_and_tallies_outcomes() -> None:
    results = [
        (ask(), "granted"),
        (ask(role="read"), "already granted"),
        (ask(WAIT), "waiting on carol (step 1 of 1)"),
        (ask(MIDWAY), "timed out waiting for the request"),
    ]
    lines = summary(results)
    assert lines[0].split() == ["frank", "write", "finance-ledger", "granted"]
    assert lines[-1] == "2 granted, 1 pending for approvers, 1 other"
    assert len(lines) == 5
