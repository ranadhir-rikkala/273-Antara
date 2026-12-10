import pytest

from agent import approvals
from common.models import (
    ApprovalChain,
    ApprovalOpenRequest,
    DirectoryEntry,
    PendingAccess,
    Resource,
    StepPlan,
    StepRef,
    StepTicket,
    ToolCall,
    UserContext,
)
from tests.fakes import (
    NORTHWIND,
    FakeApprovalChains,
    FakeApprovalStore,
    FakeAudit,
    FakeDelegations,
    FakeDirectory,
    FakeNotifier,
    FakePendingRequests,
    FakeResources,
)

SLA = 120
PROD_DB = Resource("prod-db", "Production database", "database", "medium", ("prod-db",))
PAYROLL = Resource("payroll-db", "Payroll database", "database", "high", ("payroll",), owner_id="helen")
JIRA = Resource("jira", "Jira", "saas", "low", ("jira",), auto_approve_read=True)
CATALOG = FakeResources([PROD_DB, PAYROLL, JIRA])


def _ask(system: str, role: str = "read", user: str = "alice", key: str = "run-1:0") -> ApprovalOpenRequest:
    call = ToolCall("request_access", {"system": system, "role": role, "reason": "on call"}, requires_approval=True)
    return ApprovalOpenRequest(approval_key=key, run_id=key.split(":")[0], user=UserContext(user), call=call)


async def test_a_pending_request_for_the_same_access_is_named_with_who_holds_it() -> None:
    people = FakeDirectory(NORTHWIND)
    waiting = PendingAccess("1a2b3c4d-0000", "carol", "managers")
    pending = FakePendingRequests({("alice", "prod-db", "read"): waiting})
    notice = await approvals.already_asked("alice", PROD_DB, "read", pending, people)
    assert notice == (
        "You already asked for read access to Production database; it's waiting on Carol Smith "
        "(request 1a2b3c4d). [Open My requests](#requests)"
    )
    assert await approvals.already_asked("alice", PROD_DB, "write", pending, people) is None
    escalated = PendingAccess("9f9f9f9f-0000", "carol", "managers", 2)
    pending = FakePendingRequests({("alice", "prod-db", "read"): escalated})
    notice = await approvals.already_asked("alice", PROD_DB, "read", pending, people)
    assert "it's waiting on Carol Smith or the security leads (request 9f9f9f9f)." in notice


class World:
    def __init__(self, delegations: dict[str, str] | None = None) -> None:
        self.store = FakeApprovalStore()
        self.chains = FakeApprovalChains()
        self.audit = FakeAudit()
        self.people = FakeDirectory(NORTHWIND)
        self.notifier = FakeNotifier()
        self.delegations = FakeDelegations(delegations)

    async def open(self, request: ApprovalOpenRequest) -> str:
        return await approvals.open_access_chain(request, self.store, self.chains, self.audit, self.people, CATALOG)

    async def activate(self, request_id: str) -> StepTicket | None:
        return await approvals.activate_next_step(
            request_id, self.chains, self.people, self.delegations, self.notifier, self.audit, SLA
        )

    async def escalate(self, request_id: str, position: int) -> StepTicket:
        return await approvals.escalate_step(
            StepRef(request_id, position), self.chains, self.people, self.notifier, self.audit, SLA
        )

    def events(self, kind: str) -> list[tuple]:
        return [event for event in self.chains.events if event[2] == kind]


async def test_high_risk_access_opens_a_two_step_chain_and_routes_the_row_to_the_first_step() -> None:
    world = World()
    approval_id = await world.open(_ask("payroll"))
    steps = await world.chains.steps(approval_id)
    assert [(step.position, step.total, step.approver_id, step.status) for step in steps] == [
        (1, 2, "carol", "WAITING"),
        (2, 2, "helen", "WAITING"),
    ]
    route = world.store.routes[approval_id]
    assert (route.approver_id, route.approver_group, route.note, route.risk) == (
        "carol",
        "managers",
        "Carol Smith is Alice Wong's manager.",
        "high",
    )
    assert world.chains.chains[approval_id] == ApprovalChain(
        approval_id, "access", "alice", "alice", "for read access to Payroll database"
    )
    assert world.audit.entries[-1][1] == "approval.opened"
    assert world.audit.entries[-1][2]["steps"] == 2
    assert world.notifier.sent == []


async def test_opening_the_same_request_twice_keeps_one_chain() -> None:
    world = World()
    first = await world.open(_ask("payroll"))
    second = await world.open(_ask("payroll"))
    assert first == second
    assert len(world.events("requested")) == 1


async def test_policy_approved_access_opens_no_chain() -> None:
    world = World()
    approval_id = await world.open(_ask("jira"))
    assert world.chains.chains == {}
    assert world.store.routes[approval_id].auto_approve is True


async def test_an_unknown_system_is_named_as_asked() -> None:
    world = World()
    approval_id = await world.open(_ask("the coffee machine", user="ghost"))
    assert world.chains.chains[approval_id].summary == "for read access to the coffee machine"
    steps = await world.chains.steps(approval_id)
    assert steps[0].approver_group == "security-leads"


async def test_an_empty_system_is_called_a_system() -> None:
    world = World()
    approval_id = await world.open(_ask(""))
    assert world.chains.chains[approval_id].summary == "for read access to a system"


async def test_activating_the_first_step_notifies_the_approver_and_the_requester() -> None:
    world = World()
    approval_id = await world.open(_ask("payroll"))
    ticket = await world.activate(approval_id)
    assert ticket == StepTicket(1, 2, SLA)
    assert world.notifier.sent == [
        (
            ("carol",),
            "approval",
            "Alice Wong asks for read access to Payroll database (step 1 of 2)",
            "Carol Smith is Alice Wong's manager.",
            "#approvals",
        ),
        (
            ("alice",),
            "approval",
            "Your request for read access to Payroll database is with Carol Smith (step 1 of 2)",
            "Carol Smith is Alice Wong's manager.",
            "#requests",
        ),
    ]
    assert world.notifier.subjects == [approval_id, ""]
    assert world.events("routed") == [
        (approval_id, 1, "routed", "system", "carol", "Carol Smith is Alice Wong's manager.")
    ]
    assert world.audit.entries[-1][1] == "approval.step-routed"


async def test_a_one_step_chain_does_not_number_its_step() -> None:
    world = World()
    approval_id = await world.open(_ask("prod-db"))
    await world.activate(approval_id)
    assert world.notifier.sent[0][2] == "Alice Wong asks for read access to Production database"


async def test_activating_again_returns_the_pending_step_without_notifying_twice() -> None:
    world = World()
    approval_id = await world.open(_ask("payroll"))
    await world.activate(approval_id)
    world.notifier.sent.clear()
    assert await world.activate(approval_id) == StepTicket(1, 2, SLA)
    assert world.notifier.sent == []


async def test_losing_the_activation_race_returns_the_step_quietly() -> None:
    world = World()
    approval_id = await world.open(_ask("payroll"))
    world.chains.lose_race = True
    assert await world.activate(approval_id) == StepTicket(1, 2, SLA)
    assert world.notifier.sent == []


async def test_after_the_manager_approves_the_owner_and_requester_hear_about_the_next_step() -> None:
    world = World()
    approval_id = await world.open(_ask("payroll"))
    await world.activate(approval_id)
    world.chains.decide(approval_id, 1, "carol", True)
    world.notifier.sent.clear()
    assert await world.activate(approval_id) == StepTicket(2, 2, SLA)
    assert [(sent[0], sent[2], sent[3]) for sent in world.notifier.sent] == [
        (
            ("helen",),
            "Alice Wong asks for read access to Payroll database (step 2 of 2)",
            "Helen Brooks owns Payroll database.",
        ),
        (
            ("alice",),
            "Your request for read access to Payroll database is with Helen Brooks (step 2 of 2)",
            "Carol Smith approved step 1. Helen Brooks owns Payroll database.",
        ),
    ]


async def test_once_every_step_is_approved_there_is_nothing_left_to_activate() -> None:
    world = World()
    approval_id = await world.open(_ask("prod-db"))
    await world.activate(approval_id)
    world.chains.decide(approval_id, 1, "carol", True)
    assert await world.activate(approval_id) is None


async def test_a_closed_or_missing_chain_cannot_be_activated() -> None:
    world = World()
    approval_id = await world.open(_ask("payroll"))
    await world.activate(approval_id)
    world.chains.decide(approval_id, 1, "carol", False)
    with pytest.raises(approvals.ChainError):
        await world.activate(approval_id)
    with pytest.raises(approvals.ChainError):
        await world.activate("missing")


async def test_an_approver_who_is_away_has_their_step_routed_to_their_delegate() -> None:
    world = World({"carol": "jun"})
    approval_id = await world.open(_ask("payroll"))
    await world.activate(approval_id)
    step = (await world.chains.steps(approval_id))[0]
    assert (step.approver_id, step.delegated_from) == ("jun", "carol")
    assert world.events("delegated") == [(approval_id, 1, "delegated", "carol", "jun", "")]
    assert world.notifier.sent[0][0] == ("jun",)


async def test_a_group_step_notifies_the_whole_group() -> None:
    world = World()
    approval_id = await world.open(_ask("payroll", user="maya"))
    await world.activate(approval_id)
    assert world.notifier.sent[0][0] == "group:security-leads"
    assert world.notifier.subjects[-2:] == [approval_id, ""]
    assert world.notifier.sent[1][2] == (
        "Your request for read access to Payroll database is with the security leads (step 1 of 2)"
    )


async def test_a_requester_missing_from_the_directory_is_named_by_id() -> None:
    world = World()
    approval_id = await world.open(_ask("prod-db", user="ghost"))
    await world.activate(approval_id)
    assert world.notifier.sent[0][2] == "ghost asks for read access to Production database"


async def test_an_overdue_step_escalates_to_the_approver_s_manager_with_a_fresh_sla() -> None:
    world = World()
    approval_id = await world.open(_ask("payroll"))
    await world.activate(approval_id)
    world.notifier.sent.clear()
    assert await world.escalate(approval_id, 1) == StepTicket(1, 2, SLA)
    step = (await world.chains.steps(approval_id))[0]
    assert (step.escalation_level, step.escalated_to) == (1, "ravi")
    assert [(sent[0], sent[2]) for sent in world.notifier.sent] == [
        (("ravi",), "Escalated: Alice Wong asks for read access to Payroll database"),
        (("alice",), "Your request for read access to Payroll database was escalated to Ravi Menon"),
    ]
    assert world.notifier.sent[0][3] == "Carol Smith did not decide within 2 minutes, so you may decide it now."
    assert world.events("escalated")[0][4] == "ravi"
    assert world.audit.entries[-1][1] == "approval.escalated"


async def test_a_second_escalation_goes_to_the_security_leads_and_then_waits_for_expiry() -> None:
    world = World()
    approval_id = await world.open(_ask("payroll"))
    await world.activate(approval_id)
    await world.escalate(approval_id, 1)
    world.notifier.sent.clear()
    assert await world.escalate(approval_id, 1) == StepTicket(1, 2, 0)
    assert world.notifier.sent[0][0] == "group:security-leads"
    assert world.notifier.sent[0][3] == (
        "Carol Smith or Ravi Menon did not decide within 2 minutes, so you may decide it now."
    )
    assert world.notifier.sent[1][2] == (
        "Your request for read access to Payroll database was escalated to the security leads"
    )
    world.notifier.sent.clear()
    assert await world.escalate(approval_id, 1) == StepTicket(1, 2, 0)
    assert world.notifier.sent == []


async def test_a_decided_step_is_not_escalated() -> None:
    world = World()
    approval_id = await world.open(_ask("payroll"))
    await world.activate(approval_id)
    world.chains.decide(approval_id, 1, "carol", True)
    assert await world.escalate(approval_id, 1) == StepTicket(1, 2, 0)
    assert await world.escalate(approval_id, 9) == StepTicket(9, 0, 0)
    assert world.events("escalated") == []


async def test_an_approver_missing_from_the_directory_escalates_straight_to_security_leads() -> None:
    world = World()
    await world.chains.create(
        ApprovalChain("req-9", "access", "alice", "alice", "for read access to X"),
        [StepPlan("manager", "ghost", "managers", "why")],
    )
    await world.activate("req-9")
    assert await world.escalate("req-9", 1) == StepTicket(1, 1, 0)


async def test_an_escalation_someone_else_already_made_is_not_announced_again() -> None:
    world = World()
    approval_id = await world.open(_ask("payroll"))
    await world.activate(approval_id)
    world.chains.lose_race = True
    world.notifier.sent.clear()
    assert await world.escalate(approval_id, 1) == StepTicket(1, 2, SLA)
    assert world.notifier.sent == []


async def test_an_undecided_chain_expires_and_tells_the_requester() -> None:
    world = World()
    approval_id = await world.open(_ask("payroll"))
    await world.activate(approval_id)
    world.notifier.sent.clear()
    await approvals.expire_chain(approval_id, world.chains, world.notifier, world.audit)
    assert [step.status for step in await world.chains.steps(approval_id)] == ["EXPIRED", "EXPIRED"]
    assert world.notifier.sent == [
        (
            ("alice",),
            "approval",
            "Your request for read access to Payroll database expired",
            "Nobody decided within 24 hours. Ask again if you still need it.",
            "#requests",
        )
    ]
    assert world.events("expired")
    world.notifier.sent.clear()
    await approvals.expire_chain(approval_id, world.chains, world.notifier, world.audit)
    await approvals.expire_chain("missing", world.chains, world.notifier, world.audit)
    assert world.notifier.sent == []


async def test_role_change_chains_link_the_requester_to_the_people_page() -> None:
    world = World()
    chain = ApprovalChain("chg-1", "role", "dave", "alice", "to make Alice Wong Operator")
    await world.chains.create(chain, [StepPlan("manager", "carol", "managers", "Carol Smith is Alice Wong's manager.")])
    await world.activate("chg-1")
    assert world.notifier.sent[0][2] == "Dave Okafor asks to make Alice Wong Operator"
    assert world.notifier.sent[1][4] == "#people"


@pytest.mark.parametrize(
    ("seconds", "text"), [(30, "30 seconds"), (60, "1 minute"), (7200, "2 hours"), (90000, "1 day")]
)
def test_sla_reads_in_words(seconds: int, text: str) -> None:
    assert approvals.sla_text(seconds) == text


async def test_a_reporting_line_that_loops_is_walked_once() -> None:
    world = World()
    world.people = FakeDirectory(
        [
            DirectoryEntry("x", "X", manager_id="y", groups=["employees"]),
            DirectoryEntry("y", "Y", manager_id="x", groups=["employees"]),
        ]
    )
    approval_id = await world.open(_ask("prod-db", user="x"))
    assert (await world.chains.steps(approval_id))[0].approver_group == "security-leads"


async def test_a_manager_missing_from_the_directory_ends_the_reporting_line() -> None:
    people = FakeDirectory([DirectoryEntry("x", "X", manager_id="nobody")])
    assert await approvals.reporting_line(people, await people.get("x")) == []
    assert await approvals.reporting_line(people, None) == []
