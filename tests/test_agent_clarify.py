from agent import services
from common.models import (
    Clarification,
    ClarificationReply,
    ClarifyOption,
    GenerateRequest,
    ModelTurn,
    PendingAccess,
    Resource,
    ToolCall,
    UserContext,
)
from tests.fakes import FakeDirectory, FakeModel, FakePendingRequests, FakeResources

DAY = 86400
CAPS = {"read": 30 * DAY, "write": 7 * DAY}
ALICE = UserContext("alice", ["employees"])
BOB = UserContext("bob", ["contractors"])
CATALOG = (
    Resource("prod-db", "Production database", "database", "medium", ("production database", "prod db")),
    Resource("payroll-db", "Payroll database", "database", "high", ("payroll",)),
    Resource("analytics", "Analytics sandbox", "database", "low", ("analytics sandbox",), auto_approve_read=True),
    Resource("vpn", "Corporate VPN", "network", "medium", ("vpn",), write_audience=("dept:IT",)),
    Resource("jira", "Jira", "saas", "low", ("jira",), auto_approve_read=True),
)


async def settle(question: str, arguments: dict | None = None, user: UserContext = ALICE) -> ModelTurn:
    request = GenerateRequest(question, [], tool_names=["request_access"], user=user)
    call = {"tool_calls": [{"function": {"name": "request_access", "arguments": arguments or {}}}]}
    turn = await services.generate(request, FakeModel(tool_message=call))
    return await services.settle(turn, request, FakeDirectory(), FakeResources(CATALOG), CAPS)


async def answer(pending: Clarification, reply: str, user: UserContext = ALICE) -> ModelTurn:
    return await services.answer_clarification(
        ClarificationReply(pending, reply, user), FakeDirectory(), FakeResources(CATALOG), CAPS
    )


def values(turn: ModelTurn) -> list[str]:
    return [option.value for option in turn.clarify.options]


async def test_missing_details_come_back_as_a_question_that_remembers_the_request() -> None:
    turn = await services.generate(
        GenerateRequest("Please create a ticket", [], tool_names=["create_ticket"]), FakeModel(tool_message={})
    )
    assert turn.needs_input and turn.answer.startswith("What is the problem?")
    assert turn.clarify == Clarification(
        "create_ticket", "title", turn.answer, {"priority": "medium"}, [], "Please create a ticket"
    )


async def test_turns_without_a_catalog_tool_are_left_alone() -> None:
    plain = ModelTurn(answer="Use the helpdesk [1]")
    request = GenerateRequest("vpn?", [], user=ALICE)
    assert await services.settle(plain, request, FakeDirectory(), FakeResources(CATALOG), CAPS) is plain
    ticket = ModelTurn(tool_call=ToolCall("create_ticket", {"title": "x"}))
    assert await services.settle(ticket, request, FakeDirectory(), FakeResources(CATALOG), CAPS) is ticket
    access = ModelTurn(tool_call=ToolCall("request_access", {"system": "vpn"}))
    no_user = GenerateRequest("vpn", [])
    assert await services.settle(access, no_user, FakeDirectory(), FakeResources(CATALOG), CAPS) is access


async def test_someone_who_may_not_request_access_is_refused_instead_of_questioned() -> None:
    turn = await settle("I need access", user=BOB)
    assert turn.tool_call == ToolCall("request_access", {"reason": "I need access"}, requires_approval=True)


async def test_a_vague_resource_is_a_question_with_every_matching_resource() -> None:
    turn = await settle("I need read access to the database for the quarterly report", {"system": "prod-db"})
    assert turn.tool_call is None and turn.needs_input
    assert turn.answer == "Which database do you mean?"
    assert turn.clarify.field == "system"
    assert values(turn) == ["prod-db", "payroll-db", "analytics"]
    assert [option.tone for option in turn.clarify.options] == ["medium", "high", "low"]
    assert turn.clarify.arguments["role"] == "read"


async def test_a_resource_the_user_never_named_is_never_guessed() -> None:
    turn = await settle("I need write access", {"system": "Production database"})
    assert turn.answer == "Which system do you need access to?"
    assert values(turn) == ["prod-db", "payroll-db", "analytics", "vpn", "jira"]


async def test_an_unknown_resource_is_named_back_with_what_can_be_asked_for() -> None:
    turn = await settle("I need write access to the moon base for the rehearsal")
    assert turn.answer == "I couldn't find moon base in the catalog. Which system do you need?"
    assert turn.clarify.field == "system"


async def test_a_loose_match_is_confirmed_before_it_is_used() -> None:
    turn = await settle("I need read access to the network drive for the audit")
    assert turn.answer == "Did you mean Corporate VPN?" and values(turn) == ["vpn"]


async def test_a_missing_role_is_asked_with_who_approves_each_one() -> None:
    turn = await settle("I need access to the production database for the billing migration")
    assert turn.answer == "Do you need read or write access to Production database?"
    assert turn.clarify.options == [
        ClarifyOption("Read", "read", "Carol approves, up to 30 days"),
        ClarifyOption("Write", "write", "Carol approves, up to 7 days"),
    ]


async def test_a_request_the_person_cannot_make_goes_straight_to_the_refusal() -> None:
    turn = await settle("I need write access to the vpn")
    assert turn.tool_call == ToolCall("request_access", {"system": "vpn", "role": "write"}, requires_approval=True)


async def test_pre_approved_access_needs_no_reason_or_duration() -> None:
    question = "I need read access to the analytics sandbox"
    turn = await settle(question)
    assert turn.tool_call == ToolCall(
        "request_access", {"system": "analytics sandbox", "role": "read", "reason": question}, requires_approval=True
    )


async def test_an_approver_routed_request_asks_why_then_for_how_long() -> None:
    why = await settle("I need write access to the production database")
    assert why.answer == "What do you need Production database for? Your approver reads this."
    assert why.clarify.field == "reason" and why.clarify.options == []
    when = await settle("I need write access to the production database for the billing migration")
    assert when.answer == "How long do you need write access to Production database?"
    assert values(when) == ["3600", str(DAY), str(7 * DAY)]


async def test_the_approver_reads_the_users_own_reason_not_the_models() -> None:
    question = "I need access to the production database for the billing migration"
    turn = await settle(question, {"reason": "Needs database access"})
    assert turn.clarify.arguments["reason"] == question


async def test_no_duration_is_asked_when_the_policy_allows_only_one() -> None:
    request = GenerateRequest(
        "I need write access to the production database for the billing migration",
        [],
        tool_names=["request_access"],
        user=ALICE,
    )
    turn = await services.generate(request, FakeModel())
    short = {"read": 180, "write": 120}
    settled = await services.settle(turn, request, FakeDirectory(), FakeResources(CATALOG), short)
    assert settled.tool_call is not None and "lease_seconds" not in settled.tool_call.arguments


async def test_a_request_that_says_everything_goes_ahead_with_its_duration() -> None:
    question = "I need write access to the production database for the billing migration for 7 days"
    turn = await settle(question, {"lease_seconds": 99})
    assert turn.tool_call == ToolCall(
        "request_access",
        {"system": "production database", "role": "write", "reason": question, "lease_seconds": 7 * DAY},
        requires_approval=True,
    )


WAITING = FakePendingRequests({("alice", "prod-db", "write"): PendingAccess("1a2b3c4d-ffff", "carol", "managers")})
ALREADY = "You already asked for write access to Production database; it's waiting on Carol. See request [1a2b3c4d]"


async def test_asking_again_for_access_already_waiting_points_to_the_open_request() -> None:
    async def ask(question: str) -> ModelTurn:
        request = GenerateRequest(question, [], tool_names=["request_access"], user=ALICE)
        call = {"tool_calls": [{"function": {"name": "request_access", "arguments": {}}}]}
        turn = await services.generate(request, FakeModel(tool_message=call))
        return await services.settle(turn, request, FakeDirectory(), FakeResources(CATALOG), CAPS, WAITING)

    question = "I need write access to the production database for the billing migration for 7 days"
    settled = await ask(question)
    assert settled.tool_call is None and settled.clarify is None
    assert settled.answer.startswith(ALREADY)
    assert (await ask(question.replace("write", "read"))).tool_call is not None
    assert WAITING.asked == [("alice", "prod-db", "write"), ("alice", "prod-db", "read")]


async def test_a_clarified_request_already_waiting_points_to_the_open_request() -> None:
    reply = ClarificationReply(pending("role", {"system": "Production database"}), "Write", ALICE)
    turn = await services.answer_clarification(reply, FakeDirectory(), FakeResources(CATALOG), CAPS, WAITING)
    assert turn.answer.startswith(ALREADY) and turn.clarify is None


async def test_a_resource_named_anywhere_in_the_request_is_found() -> None:
    turn = await settle("Grant me write on payroll because the audit starts", {"system": "payroll"})
    assert turn.clarify.field == "lease_seconds"
    assert turn.clarify.arguments["system"] == "Payroll database"


def pending(
    field: str,
    arguments: dict,
    options: list[ClarifyOption] | None = None,
    tool: str = "request_access",
    request: str = "I need access to the database for the billing migration",
) -> Clarification:
    return Clarification(tool, field, "Which database do you mean?", arguments, options or [], request)


DATABASES = [ClarifyOption("Production database", "prod-db"), ClarifyOption("Payroll database", "payroll-db")]


async def test_cancelling_stops_the_request() -> None:
    assert await answer(pending("system", {}), "never mind") == ModelTurn(answer=services.CANCELLED_ANSWER)


async def test_a_reply_to_an_unknown_tool_starts_over() -> None:
    assert await answer(pending("x", {}, tool="drop_tables"), "yes") == ModelTurn()


async def test_a_chosen_resource_fills_the_request_and_the_next_detail_is_asked() -> None:
    turn = await answer(pending("system", {"system": "database"}, DATABASES), "Production database")
    assert turn.clarify.field == "role"
    assert turn.clarify.arguments["system"] == "Production database"
    assert turn.clarify.request == "I need access to the database for the billing migration"


async def test_a_reply_can_fill_more_than_the_detail_asked() -> None:
    turn = await answer(pending("system", {"system": "database"}, DATABASES), "Production database, write please")
    assert turn.clarify.field == "reason"


async def test_a_reply_that_is_still_vague_asks_again_among_its_matches() -> None:
    turn = await answer(pending("system", {"system": "the moon"}), "the database")
    assert turn.answer == "Which database do you mean?"


async def test_each_answer_fills_its_detail_until_the_request_goes_out() -> None:
    role = await answer(pending("role", {"system": "Production database"}), "Write")
    assert role.clarify.field == "reason"
    reason = await answer(role.clarify, "the billing migration needs it")
    assert reason.clarify.field == "lease_seconds" and values(reason) == ["3600", str(DAY), str(7 * DAY)]
    done = await answer(reason.clarify, "7 days")
    assert done.tool_call == ToolCall(
        "request_access",
        {
            "system": "Production database",
            "role": "write",
            "reason": "the billing migration needs it",
            "lease_seconds": 7 * DAY,
        },
        requires_approval=True,
    )


async def test_a_typed_duration_is_kept_within_the_policy() -> None:
    asked = pending("lease_seconds", {"system": "Production database", "role": "write", "reason": "billing"})
    done = await answer(asked, "2 weeks")
    assert done.tool_call.arguments["lease_seconds"] == 7 * DAY


async def test_an_answer_that_does_not_fit_asks_again_once() -> None:
    asked = pending("role", {"system": "Production database"}, [ClarifyOption("Read", "read")])
    again = await answer(asked, "hmm")
    assert again.answer == "I didn't catch that. Which database do you mean?"
    assert (await answer(again.clarify, "dunno")).answer == again.answer
    short = await answer(pending("reason", {"system": "Production database", "role": "write"}), "work")
    assert short.clarify.field == "reason"


async def test_a_new_question_instead_of_an_answer_starts_over() -> None:
    assert await answer(pending("role", {"system": "jira"}), "How do I reset my password?") == ModelTurn()
    assert await answer(pending("system", {}), "What is the VPN policy?") == ModelTurn()


async def test_a_ticket_question_is_answered_by_the_next_message() -> None:
    asked = pending("title", {"priority": "medium"}, tool="create_ticket", request="Please create a ticket")
    turn = await answer(asked, "My laptop screen flickers since this morning")
    assert turn.tool_call == ToolCall(
        "create_ticket",
        {
            "title": "My laptop screen flickers since this morning",
            "description": "My laptop screen flickers since this morning",
            "priority": "medium",
        },
    )


async def test_a_ticket_reply_that_says_too_little_asks_for_the_missing_detail() -> None:
    asked = pending("title", {}, tool="create_ticket", request="Please create a ticket")
    turn = await answer(asked, "it broke")
    assert turn.clarify.field == "description"
    vague = await answer(
        pending("description", {"title": "x"}, tool="create_ticket", request="Open a ticket"), "it broke"
    )
    assert vague.answer.startswith("I didn't catch that.")


async def test_a_ticket_reference_and_a_chosen_option_fill_their_fields() -> None:
    status = await answer(pending("ticket_id", {}, tool="get_ticket_status"), "TKT-1a2b3c4d")
    assert status.tool_call == ToolCall("get_ticket_status", {"ticket_id": "TKT-1a2b3c4d"})
    options = [ClarifyOption("High", "high")]
    asked = pending("priority", {"title": "VPN", "description": "VPN drops every hour"}, options, "create_ticket")
    chosen = await answer(asked, "high")
    assert chosen.tool_call.arguments["priority"] == "high"


async def test_yes_confirms_the_only_option_offered() -> None:
    asked = pending("system", {"system": "network drive"}, [ClarifyOption("Corporate VPN", "vpn")])
    turn = await answer(asked, "Yes please")
    assert turn.clarify.field == "role" and turn.clarify.arguments["system"] == "Corporate VPN"
