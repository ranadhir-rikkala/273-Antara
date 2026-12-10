from agent.tools import REGISTRY, prepare_arguments, schemas


def test_schemas_can_be_narrowed_by_name() -> None:
    assert len(schemas()) == 3
    assert [tool["function"]["name"] for tool in schemas(["request_access"])] == ["request_access"]


def test_tool_permissions_by_group() -> None:
    from agent.tools import may_use

    assert may_use("request_access", ["employees"]) is True
    assert may_use("request_access", ["contractors"]) is False
    assert may_use("create_ticket", ["contractors"]) is True
    assert may_use("drop_tables", ["managers"]) is False


def test_missing_and_blank_required_arguments_are_reported() -> None:
    from agent.tools import REGISTRY, prepare_arguments

    args, missing = prepare_arguments(REGISTRY["request_access"], {"system": " ", "role": "read"}, "I need access")
    assert missing == ["system", "role"]


def test_a_role_the_model_guessed_waits_for_the_user_to_say_it() -> None:
    spec = REGISTRY["request_access"]
    args, missing = prepare_arguments(spec, {"system": "Jira", "role": "read"}, "I need access to Jira")
    assert "role" not in args and missing == ["role"]


def test_everyday_words_name_the_role() -> None:
    from agent.tools import inferred_choice

    spec = REGISTRY["request_access"]
    assert prepare_arguments(spec, {"system": "wiki"}, "I need access to edit the wiki")[0]["role"] == "write"
    assert prepare_arguments(spec, {"system": "wiki"}, "Let me view the wiki")[0]["role"] == "read"
    assert inferred_choice("read-only please", ("read", "write"), spec.synonyms) == "read"
    assert inferred_choice("Write", ("read", "write"), spec.synonyms) == "write"
    assert inferred_choice("whatever", ("read", "write"), spec.synonyms) is None


def test_invalid_choices_are_inferred_from_the_question_or_reported() -> None:
    from agent.tools import REGISTRY, prepare_arguments

    spec = REGISTRY["request_access"]
    args, missing = prepare_arguments(
        spec, {"system": "billing db", "role": "employee"}, "I need write access to billing"
    )
    assert args["role"] == "write" and missing == []
    args, missing = prepare_arguments(spec, {"system": "billing db", "role": "employee"}, "I need access to billing")
    assert missing == ["role"]


def test_a_ticket_needs_the_user_to_describe_the_problem() -> None:
    from agent.tools import REGISTRY, prepare_arguments

    spec = REGISTRY["create_ticket"]
    model_guess = {"title": "Ticket", "description": "User wants a ticket"}
    assert prepare_arguments(spec, model_guess, "Please create a ticket")[1] == ["description"]
    real = {"title": "Keyboard", "description": "Keys stick"}
    assert prepare_arguments(spec, real, "Please create a ticket: my keyboard keys keep sticking")[1] == []
    assert (
        prepare_arguments(spec, {"title": "x", "description": "y", "priority": "urgent"}, "my keyboard keys stick")[0][
            "priority"
        ]
        == "medium"
    )


def test_clarifying_questions_name_what_is_missing() -> None:
    from agent.tools import REGISTRY, clarifying_question

    assert "read or write" in clarifying_question(REGISTRY["request_access"], ["role"])
    assert "Which system" in clarifying_question(REGISTRY["request_access"], ["system", "role"])


def test_a_system_the_model_dropped_is_taken_from_the_users_words() -> None:
    from agent.tools import REGISTRY, prepare_arguments

    spec = REGISTRY["request_access"]
    question = "I need read access to the production database for the billing migration"
    args, missing = prepare_arguments(spec, {"role": "read"}, question)
    assert args["system"] == "production database" and missing == []
    args, missing = prepare_arguments(spec, {"system": "", "role": "write"}, "Can I get write access to Jira?")
    assert args["system"] == "Jira" and missing == []


def test_the_users_own_words_name_the_system_the_approver_sees() -> None:
    spec = REGISTRY["request_access"]
    args, _ = prepare_arguments(spec, {"system": "billing db", "role": "read"}, "read access to the orders database")
    assert args["system"] == "orders database"
    question = "I need read access to the Jira admin console for the quarterly security audit"
    args, _ = prepare_arguments(spec, {"system": "Jira", "role": "read"}, question)
    assert args["system"] == "Jira admin console"
    args, _ = prepare_arguments(spec, {"system": "GitHub", "role": "read"}, "Can you give me read rights on GitHub?")
    assert args["system"] == "GitHub"


def test_an_access_request_keeps_the_users_own_words_when_the_model_drops_the_reason() -> None:
    spec = REGISTRY["request_access"]
    question = "I need read access to the production database for the Q4 revenue reconciliation"
    args, missing = prepare_arguments(spec, {"system": "production database", "role": "read"}, question)
    assert args["reason"] == question and missing == []
    args, _ = prepare_arguments(spec, {"system": "Jira", "role": "read", "reason": "  "}, f"  {question}  ")
    assert args["reason"] == question


def test_a_reason_the_model_gave_is_kept_and_other_tools_get_no_reason() -> None:
    spec = REGISTRY["request_access"]
    args, _ = prepare_arguments(spec, {"system": "Jira", "role": "read", "reason": "audit"}, "read access to Jira")
    assert args["reason"] == "audit"
    ticket, _ = prepare_arguments(REGISTRY["create_ticket"], {"title": "x", "description": "y"}, "my keyboard broke")
    assert "reason" not in ticket


def test_a_ticket_reference_in_the_message_fills_the_ticket_id() -> None:
    spec = REGISTRY["get_ticket_status"]
    found = prepare_arguments(spec, {}, "What is the status of ticket TKT-1a2b3c4d?")
    assert found == ({"ticket_id": "TKT-1a2b3c4d"}, [])
    assert prepare_arguments(spec, {}, "status of my ticket please") == ({}, ["ticket_id"])


def test_an_approver_can_shorten_access_but_never_extend_it() -> None:
    from agent.tools import granted_lease

    policy = {"read": 30 * 86400, "write": 7 * 86400}
    assert granted_lease(policy, "read", None) == 30 * 86400
    assert granted_lease(policy, "read", 7 * 86400) == 7 * 86400
    assert granted_lease(policy, "write", 30 * 86400) == 7 * 86400
    assert granted_lease(policy, "admin", None) == 7 * 86400
    assert granted_lease(policy, "read", 0) == 30 * 86400


def test_a_tool_run_is_described_with_genai_attributes() -> None:
    from agent.tools import genai_tool

    assert genai_tool("request_access", "run-1:access") == {
        "gen_ai.operation.name": "execute_tool",
        "gen_ai.tool.name": "request_access",
        "gen_ai.tool.type": "function",
        "gen_ai.tool.call.id": "run-1:access",
    }
