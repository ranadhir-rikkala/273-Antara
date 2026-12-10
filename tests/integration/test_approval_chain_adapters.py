import pytest

from agent.postgres import PostgresApprovalChains, PostgresApprovalStore, PostgresDelegations
from common.models import ApprovalChain, ApprovalRoute, StepPlan, ToolCall

pytestmark = pytest.mark.integration

PLANS = [
    StepPlan("manager", "carol", "managers", "Carol is Alice's manager."),
    StepPlan("owner", "helen", "owners", "Helen owns Payroll."),
]


async def _approval(db) -> str:
    call = ToolCall("request_access", {"system": "payroll", "role": "read", "reason": "audit"}, True)
    route = ApprovalRoute("carol", "managers", "high", "payroll-db", "Payroll database", False, "first")
    approval_id, _ = await PostgresApprovalStore(db).open("run-chain:0", "run-chain", "alice", call, route)
    return approval_id


async def _approval_row(db, approval_id: str) -> tuple:
    async with db.connection() as conn:
        return await (
            await conn.execute(
                "SELECT status, approver_id, approver_group, route_note, escalated FROM approvals "
                "WHERE approval_id::text = %s",
                (approval_id,),
            )
        ).fetchone()


async def test_a_chain_is_created_once_with_its_steps_waiting(db) -> None:
    chains = PostgresApprovalChains(db)
    approval_id = await _approval(db)
    chain = ApprovalChain(approval_id, "access", "alice", "alice", "for read access to Payroll database")
    await chains.create(chain, PLANS)
    await chains.create(chain, PLANS[:1])
    assert await chains.get(approval_id) == chain
    assert await chains.get("missing") is None
    steps = await chains.steps(approval_id)
    assert [(s.position, s.total, s.approver_id, s.status, s.escalation_level) for s in steps] == [
        (1, 2, "carol", "WAITING", 0),
        (2, 2, "helen", "WAITING", 0),
    ]
    async with db.connection() as conn:
        events = await (
            await conn.execute("SELECT kind, actor_id FROM approval_events WHERE request_id = %s", (approval_id,))
        ).fetchall()
    assert events == [("requested", "alice")]


async def test_activating_a_step_makes_it_pending_once_and_mirrors_it_on_the_approval(db) -> None:
    chains = PostgresApprovalChains(db)
    approval_id = await _approval(db)
    await chains.create(ApprovalChain(approval_id, "access", "alice", "alice", "x"), PLANS)
    assert await chains.activate(approval_id, 1, "ravi", "managers", "Delegated.", "carol", 120) is True
    assert await chains.activate(approval_id, 1, "ravi", "managers", "Delegated.", "carol", 120) is False
    step = (await chains.steps(approval_id))[0]
    assert (step.status, step.approver_id, step.delegated_from, step.reason) == (
        "PENDING",
        "ravi",
        "carol",
        "Delegated.",
    )
    assert await _approval_row(db, approval_id) == ("PENDING", "ravi", "managers", "Delegated.", False)
    async with db.connection() as conn:
        due = await (
            await conn.execute(
                "SELECT extract(epoch FROM due_at - activated_at) FROM approval_steps "
                "WHERE request_id = %s AND position = 1",
                (approval_id,),
            )
        ).fetchone()
    assert float(due[0]) == 120


async def test_escalation_only_moves_up_and_flags_the_approval(db) -> None:
    chains = PostgresApprovalChains(db)
    approval_id = await _approval(db)
    await chains.create(ApprovalChain(approval_id, "access", "alice", "alice", "x"), PLANS)
    assert await chains.escalate(approval_id, 1, 1, "ravi", 120) is False
    await chains.activate(approval_id, 1, "carol", "managers", "why", None, 120)
    assert await chains.escalate(approval_id, 1, 1, "ravi", 120) is True
    assert await chains.escalate(approval_id, 1, 1, "maya", 120) is False
    assert await chains.escalate(approval_id, 1, 2, None, 120) is True
    step = (await chains.steps(approval_id))[0]
    assert (step.escalation_level, step.escalated_to) == (2, "ravi")
    assert (await _approval_row(db, approval_id))[4] is True
    async with db.connection() as conn:
        due = await (
            await conn.execute(
                "SELECT due_at FROM approval_steps WHERE request_id = %s AND position = 1", (approval_id,)
            )
        ).fetchone()
    assert due == (None,)


async def test_expiry_closes_the_open_steps_and_the_approval(db) -> None:
    chains = PostgresApprovalChains(db)
    approval_id = await _approval(db)
    await chains.create(ApprovalChain(approval_id, "access", "alice", "alice", "x"), PLANS)
    await chains.activate(approval_id, 1, "carol", "managers", "why", None, 120)
    assert await chains.expire(approval_id) is True
    assert await chains.expire(approval_id) is False
    assert [step.status for step in await chains.steps(approval_id)] == ["EXPIRED", "EXPIRED"]
    assert (await _approval_row(db, approval_id))[0] == "EXPIRED"
    assert await chains.expire("missing") is False


async def test_expiry_closes_a_role_change(db) -> None:
    async with db.connection() as conn:
        row = await (
            await conn.execute(
                "INSERT INTO role_changes (user_id, add_groups, reason, requested_by, status) "
                "VALUES ('alice', '{operators}', 'on call rota', 'dave', 'PENDING') RETURNING change_id::text"
            )
        ).fetchone()
    chains = PostgresApprovalChains(db)
    await chains.create(ApprovalChain(row[0], "role", "dave", "alice", "to make Alice Operator"), PLANS[:1])
    assert await chains.expire(row[0]) is True
    async with db.connection() as conn:
        status = await (
            await conn.execute("SELECT status FROM role_changes WHERE change_id::text = %s", (row[0],))
        ).fetchone()
    assert status == ("EXPIRED",)


async def test_events_are_recorded_in_order(db) -> None:
    chains = PostgresApprovalChains(db)
    await chains.create(ApprovalChain("req-ev", "access", "alice", "alice", "x"), PLANS[:1])
    await chains.event("req-ev", 1, "routed", "system", "carol", "why")
    await chains.event("req-ev", None, "expired", "system", None, "late")
    async with db.connection() as conn:
        rows = await (
            await conn.execute(
                "SELECT kind, position, target, note FROM approval_events WHERE request_id = 'req-ev' ORDER BY event_id"
            )
        ).fetchall()
    assert rows == [("requested", None, None, ""), ("routed", 1, "carol", "why"), ("expired", None, None, "late")]


async def test_only_a_current_delegation_counts(db) -> None:
    async with db.connection() as conn:
        await conn.execute(
            "INSERT INTO approval_delegations (delegator_id, delegate_id, ends_at) VALUES "
            "('carol', 'jun', now() + interval '1 day'), ('ravi', 'maya', now() - interval '1 minute'), "
            "('helen', 'maya', now() + interval '2 days')"
        )
        await conn.execute(
            "UPDATE approval_delegations SET starts_at = now() + interval '1 day' WHERE delegator_id = 'helen'"
        )
    delegations = PostgresDelegations(db)
    assert await delegations.active_for("carol") == "jun"
    assert await delegations.active_for("ravi") is None
    assert await delegations.active_for("helen") is None
    assert await delegations.active_for("nobody") is None
