import pytest

from agent.postgres import (
    PostgresApprovalChains,
    PostgresApprovalStore,
    PostgresDelegations,
    PostgresPendingRequests,
)
from api.approvals.postgres import PostgresDelegationBook
from api.directory.postgres import PostgresRoleChains
from api.postgres import PostgresApprovalInbox, PostgresRequestLog
from common.models import ApprovalChain, ApprovalRoute, PendingAccess, Resource, StepPlan, ToolCall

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


async def test_the_inbox_shows_each_pending_approval_with_its_named_steps_and_events(db) -> None:
    chains = PostgresApprovalChains(db)
    approval_id = await _approval(db)
    await chains.create(ApprovalChain(approval_id, "access", "alice", "alice", "x"), PLANS)
    await chains.activate(approval_id, 1, "carol", "managers", "why", None, 120)
    [item] = await PostgresApprovalInbox(db).pending()
    steps, events = item["chain"]["steps"], item["chain"]["events"]
    assert [(s["position"], s["approver_id"], s["approver_name"], s["status"]) for s in steps] == [
        (1, "carol", "Carol Smith", "PENDING"),
        (2, "helen", "Helen Brooks", "WAITING"),
    ]
    assert steps[0]["due_at"] > steps[0]["activated_at"]
    assert [(e["kind"], e["actor_name"]) for e in events] == [("requested", "Alice Wong")]
    [mine] = await PostgresRequestLog(db).access_of("alice", 5)
    assert mine["chain"]["steps"][0]["approver_name"] == "Carol Smith"


async def test_deciding_steps_moves_the_chain_and_only_the_last_one_settles_the_approval(db) -> None:
    chains = PostgresApprovalChains(db)
    inbox = PostgresApprovalInbox(db)
    approval_id = await _approval(db)
    await chains.create(ApprovalChain(approval_id, "access", "alice", "alice", "x"), PLANS)
    await chains.activate(approval_id, 1, "jun", "managers", "why", "carol", 120)
    async with inbox.begin() as workspace:
        assert [step.status for step in await workspace.steps(approval_id)] == ["PENDING", "WAITING"]
        await workspace.record_step(approval_id, 1, "jun", True, "ok", False, "carol")
    assert (await _approval_row(db, approval_id))[0] == "PENDING"
    await chains.activate(approval_id, 2, "helen", "owners", "owner", None, 120)
    async with inbox.begin() as workspace:
        await workspace.record_step(approval_id, 2, "helen", True, "", True, None)
        await workspace.record_step(approval_id, 2, "helen", True, "", True, None)
    assert (await _approval_row(db, approval_id))[0] == "APPROVED"
    views = (await PostgresRequestLog(db).access_of("alice", 5))[0]["chain"]
    assert [(s["status"], s["decided_by_name"], s["delegated_from_name"]) for s in views["steps"]] == [
        ("APPROVED", "Jun Park", "Carol Smith"),
        ("APPROVED", "Helen Brooks", None),
    ]
    assert [(e["kind"], e["actor_id"], e["target"]) for e in views["events"]] == [
        ("requested", "alice", None),
        ("approved", "jun", "carol"),
        ("approved", "helen", None),
    ]


async def test_a_denied_step_cancels_the_steps_after_it(db) -> None:
    chains = PostgresApprovalChains(db)
    approval_id = await _approval(db)
    await chains.create(ApprovalChain(approval_id, "access", "alice", "alice", "x"), PLANS)
    await chains.activate(approval_id, 1, "carol", "managers", "why", None, 120)
    async with PostgresApprovalInbox(db).begin() as workspace:
        await workspace.record_step(approval_id, 1, "carol", False, "no", True, None)
    assert [step.status for step in await chains.steps(approval_id)] == ["DENIED", "CANCELLED"]
    assert (await _approval_row(db, approval_id))[0] == "DENIED"


async def test_a_hand_over_can_be_replaced_read_from_both_sides_and_ended(db) -> None:
    book = PostgresDelegationBook(db)
    first = await book.hand_over("carol", "ravi", "Conference", 2)
    second = await book.hand_over("carol", "jun", "Leave", 3)
    assert (first["delegate_id"], second["delegate_id"], second["reason"]) == ("ravi", "jun", "Leave")
    assert second["ends_at"] > second["starts_at"]
    assert (await book.current("carol"))["delegate_id"] == "jun"
    assert [entry["delegator_id"] for entry in await book.acting_for("jun")] == ["carol"]
    assert await book.acting_for("ravi") == []
    assert await PostgresDelegations(db).active_for("carol") == "jun"
    assert await book.end("carol") is True
    assert await book.end("carol") is False
    assert await book.current("carol") is None


async def test_role_change_steps_are_stored_viewed_and_decided(db) -> None:
    chains = PostgresRoleChains(db)
    await chains.create(ApprovalChain("chg-int", "role", "dave", "alice", "to make Alice Wong Operator"), PLANS)
    assert await chains.decide("chg-int", 1, "carol", True, None) is False
    await PostgresApprovalChains(db).activate("chg-int", 1, "carol", "managers", "why", None, 120)
    assert await chains.decide("chg-int", 1, "carol", True, None) is True
    view = (await chains.views(["chg-int", "missing"]))["chg-int"]
    assert [(s["status"], s["decided_by"]) for s in view["steps"]] == [("APPROVED", "carol"), ("WAITING", None)]
    assert await chains.views([]) == {}


async def test_the_requested_lease_travels_from_the_request_to_the_inbox_and_the_requester(db) -> None:
    args = {"system": "vpn", "role": "read", "reason": "travel", "lease_seconds": 7 * 86400}
    route = ApprovalRoute("carol", "managers", "low", "vpn", "Corporate VPN", False, "first")
    approval_id, _ = await PostgresApprovalStore(db).open(
        "run-lease:0", "run-lease", "alice", ToolCall("request_access", args, True), route
    )
    await _approval(db)
    inbox = PostgresApprovalInbox(db)
    leases = {item["approval_id"]: item["requested_seconds"] for item in await inbox.pending()}
    assert leases[approval_id] == 7 * 86400 and sorted(leases.values(), key=bool)[0] is None
    async with inbox.begin() as workspace:
        assert (await workspace.lock(approval_id))["requested_seconds"] == 7 * 86400
    mine = {row["approval_id"]: row for row in await PostgresRequestLog(db).access_of("alice", 5)}
    assert mine[approval_id]["requested_seconds"] == 7 * 86400


async def test_a_pending_request_for_the_same_access_is_found_with_who_holds_it_now(db) -> None:
    payroll = Resource("payroll-db", "Payroll database", "database", "high", ("payroll",))
    vpn = Resource("vpn", "Corporate VPN", "network", "medium", ("vpn",))
    pending = PostgresPendingRequests(db)
    assert await pending.pending_access("alice", payroll, "read") is None
    approval_id = await _approval(db)
    chains = PostgresApprovalChains(db)
    await chains.create(ApprovalChain(approval_id, "access", "alice", "alice", "x"), PLANS)
    assert await pending.pending_access("alice", payroll, "read") == PendingAccess(approval_id, "carol", "managers")
    await chains.activate(approval_id, 1, "ravi", "managers", "Delegated.", "carol", 120)
    await chains.escalate(approval_id, 1, 1, "maya", 120)
    assert await pending.pending_access("alice", payroll, "read") == PendingAccess(
        approval_id, "ravi", "managers", 1, "maya"
    )
    assert await pending.pending_access("alice", payroll, "write") is None
    assert await pending.pending_access("bob", payroll, "read") is None
    store = PostgresApprovalStore(db)
    call = ToolCall("request_access", {"system": "corporate vpn", "role": "read", "reason": "x"}, True)
    legacy = ApprovalRoute(None, "security-leads", "medium", None, "Corporate VPN", False, "no manager")
    legacy_id, _ = await store.open("run-legacy:0", "run-legacy", "alice", call, legacy)
    await store.escalate(legacy_id)
    assert await pending.pending_access("alice", vpn, "read") == PendingAccess(legacy_id, None, "security-leads", 2)
    policy = ApprovalRoute(None, "policy", "low", "jira", "Jira", True, "policy")
    jira = Resource("jira", "Jira", "saas", "low", ("jira",), auto_approve_read=True)
    await store.open("run-jira:0", "run-jira", "alice", call, policy)
    assert await pending.pending_access("alice", jira, "read") is None
    await store.expire(legacy_id)
    assert await pending.pending_access("alice", vpn, "read") is None
