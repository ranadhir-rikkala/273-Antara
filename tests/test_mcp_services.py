from typing import Any

import pytest

from api.access.services import AccessForbiddenError
from api.lifecycle.services import LifecycleForbiddenError
from api.mcp import services
from common.models import DirectoryEntry, LifecycleAsk, Resource, UserContext

DAVE = UserContext("dave", ["employees", "security-leads"])
CAROL = UserContext("carol", ["employees", "managers"])
PEOPLE = [
    DirectoryEntry("dave", "Dave Okafor", "CISO", "Security", "maya", ["employees", "security-leads"]),
    DirectoryEntry("maya", "Maya Chen", "CEO", "Executive", None, ["employees", "executives"]),
    DirectoryEntry("carol", "Carol Smith", "Engineering manager", "Engineering", "maya", ["employees", "managers"]),
    DirectoryEntry("alice", "Alice Wong", "Backend engineer", "Engineering", "carol", ["employees"]),
    DirectoryEntry("alan", "Alan Park", "Analyst", "Finance", "carol", ["employees"]),
]
RESOURCES = [
    Resource(
        "finance-ledger",
        "Finance ledger (BigQuery)",
        "data",
        "high",
        ("finance ledger", "ledger"),
        connector="bigquery",
        locator="demo/finance_ledger/transactions",
    ),
    Resource("finance-reports", "Finance reports bucket", "storage", "medium", ("finance reports",), connector="gcs"),
    Resource("jira", "Jira", "saas", "low", ("jira",)),
]
GRANT = {
    "grant_id": "g-1",
    "requester_id": "alice",
    "display_name": "Alice Wong",
    "system": "Finance ledger (BigQuery)",
    "resource_id": "finance-ledger",
    "role": "read",
    "connector": "bigquery",
    "live_system": True,
    "expires_at": "2026-12-08T05:00:00+00:00",
}


class FakeOperations:
    def __init__(self) -> None:
        self.calls: list[tuple[Any, ...]] = []
        self.grants = [dict(GRANT)]
        self.outcome = {"run_id": "agent-1", "status": "approved", "approver_id": None, "approver_group": None}

    async def people(self) -> list[DirectoryEntry]:
        return PEOPLE

    async def resources(self) -> list[Resource]:
        return RESOURCES

    async def person_access(self, actor: UserContext, person_id: str) -> dict:
        self.calls.append(("person", actor.user_id, person_id))
        if person_id == "maya" and actor.user_id == "carol":
            raise AccessForbiddenError("You can see your own access and the access of the people you manage")
        mine = [grant for grant in self.grants if grant["requester_id"] == person_id]
        return {"person": {"user_id": person_id, "display_name": person_id.title()}, "grants": mine}

    async def resource_access(self, actor: UserContext, resource_id: str) -> dict:
        self.calls.append(("resource", resource_id))
        holders = [grant for grant in self.grants if grant["resource_id"] == resource_id]
        return {"resource": {"resource_id": resource_id, "name": resource_id}, "holders": holders}

    async def request(self, actor: UserContext, person_id: str, resource_id: str, role: str, reason: str) -> dict:
        self.calls.append(("request", actor.user_id, person_id, resource_id, role, reason))
        return self.outcome

    async def change(self, actor: UserContext, grant_id: str, role: str, reason: str) -> dict:
        self.calls.append(("change", grant_id, role, reason))
        old = next(grant for grant in self.grants if grant["grant_id"] == grant_id)
        held = {"system": old["system"], "display_name": old["display_name"]}
        return {**self.outcome, **held, "replaces": grant_id, "old_removed": True}

    async def revoke(self, actor: UserContext, grant_id: str, reason: str) -> dict:
        self.calls.append(("revoke", grant_id, reason))
        return {"grant_id": grant_id, "status": "revoked", "system": "Finance ledger (BigQuery)"}

    async def verify(self, actor: UserContext, grant_id: str) -> dict:
        self.calls.append(("verify", grant_id))
        return {"grant_id": grant_id, "connector": "bigquery", "live": True}

    async def approvals(self, actor: UserContext) -> list[dict]:
        return [{"approval_id": "a-1", "requester_id": "alice", "target": "Payroll", "role": "read", "risk": "high"}]

    async def decide(self, actor: UserContext, approval_id: str, approve: bool, note: str) -> dict:
        self.calls.append(("decide", approval_id, approve, note))
        return {"approval_id": approval_id, "status": "approved" if approve else "denied"}

    async def lifecycle_preview(self, actor: UserContext, ask: LifecycleAsk) -> dict:
        self.calls.append(("preview", ask))
        if ask.user_id == "maya":
            raise LifecycleForbiddenError("People ops, a security lead, or the person's manager can do this")
        return {"person": ask.user_id, "plan": PLANS[ask.kind]}

    async def lifecycle_start(self, actor: UserContext, ask: LifecycleAsk) -> dict:
        self.calls.append(("start", ask))
        return {"event_id": "evt-1", "workflow_id": "lifecycle-evt-1", "plan": PLANS[ask.kind]}


READ_REPORTS = {"role": "read", "name": "Finance reports bucket"}
PLANS = {
    "joiner": {"kind": "joiner", "display_name": "Nina Shah", "grants": [READ_REPORTS], "notes": []},
    "mover": {
        "kind": "mover",
        "display_name": "Alice Wong",
        "grants": [READ_REPORTS],
        "revokes": [{"role": "read", "system": "Eng artifacts"}],
        "keeps": [{"role": "write", "system": "Jira"}],
        "reroutes": 2,
        "overlap_seconds": 300,
        "notes": [],
    },
    "leaver": {
        "kind": "leaver",
        "display_name": "Alice Wong",
        "revokes": [],
        "cancels": 1,
        "owed": 0,
        "owned": ["Eng artifacts"],
        "reports": [],
        "handover_name": "Carol Smith",
        "notes": ["Leo is a contractor"],
    },
}


async def rpc(method: str, params: dict | None = None, actor: UserContext = DAVE, ops: Any = None) -> dict:
    message = {"jsonrpc": "2.0", "id": 7, "method": method, **({"params": params} if params is not None else {})}
    return await services.handle(message, actor, ops or FakeOperations())


async def call(name: str, arguments: dict, actor: UserContext = DAVE, ops: Any = None) -> dict:
    return (await rpc("tools/call", {"name": name, "arguments": arguments}, actor, ops))["result"]


async def test_initialize_agrees_a_protocol_version_and_offers_tools() -> None:
    reply = await rpc("initialize", {"protocolVersion": "2025-03-26", "capabilities": {}})
    assert reply["id"] == 7 and reply["jsonrpc"] == "2.0"
    assert reply["result"]["protocolVersion"] == "2025-03-26"
    assert reply["result"]["capabilities"] == {"tools": {"listChanged": False}}
    assert reply["result"]["serverInfo"]["name"] == "antara"
    assert (await rpc("initialize", {"protocolVersion": "1999-01-01"}))["result"]["protocolVersion"] == "2025-06-18"
    assert (await rpc("ping"))["result"] == {}


async def test_the_tool_list_describes_inputs_and_marks_what_changes_things() -> None:
    tools = {tool["name"]: tool for tool in (await rpc("tools/list"))["result"]["tools"]}
    assert set(tools) == {
        "whoami",
        "find_people",
        "list_resources",
        "get_access",
        "who_has_access",
        "request_access",
        "change_access",
        "remove_access",
        "verify_access",
        "list_approvals",
        "decide_approval",
        "onboard_person",
        "move_person",
        "offboard_person",
        "list_my_tickets",
        "create_ticket",
        "get_ticket",
        "reply_ticket",
        "list_queue",
        "update_ticket_status",
        "list_incidents",
        "report_incident",
        "get_incident",
        "update_incident",
        "search_knowledge",
        "get_answer",
        "list_documents",
        "approval_history",
        "get_delegation",
        "delegate_approvals",
        "end_delegation",
        "list_recommendations",
        "decide_recommendation",
        "list_drift",
        "resolve_drift",
        "run_governance_scan",
        "list_access_reviews",
        "get_access_review",
        "decide_review_item",
        "start_access_review",
        "search_audit",
        "list_alerts",
        "acknowledge_alert",
        "silence_alert",
        "alert_to_incident",
        "list_channels_status",
        "send_test_notification",
        "list_notifications",
    }
    assert tools["offboard_person"]["annotations"]["destructiveHint"] is True
    assert tools["onboard_person"]["inputSchema"]["required"] == ["name", "department"]
    request = tools["request_access"]
    assert request["inputSchema"]["required"] == ["resource", "role", "reason"]
    assert request["inputSchema"]["properties"]["role"]["enum"] == ["read", "write"]
    assert request["annotations"] == {"readOnlyHint": False, "destructiveHint": False, "title": "Request access"}
    assert tools["remove_access"]["annotations"]["destructiveHint"] is True
    assert tools["get_access"]["annotations"]["readOnlyHint"] is True


async def test_notifications_get_no_reply_and_bad_messages_get_json_rpc_errors() -> None:
    assert await services.handle({"jsonrpc": "2.0", "method": "notifications/initialized"}, DAVE, None) is None
    assert (await services.handle({"id": 1}, DAVE, None))["error"]["code"] == -32600
    assert (await services.handle("nonsense", DAVE, None))["error"]["code"] == -32600
    assert (await rpc("resources/list"))["error"]["code"] == -32601
    assert (await rpc("tools/call", {"name": "format_disk"}))["error"]["code"] == -32602


async def test_whoami_and_find_people_answer_from_the_directory() -> None:
    me = await call("whoami", {})
    assert me["content"][0]["text"] == (
        "You are Dave Okafor (dave), CISO in Security. Roles: employees, security-leads. Manager: Maya Chen."
    )
    assert me["structuredContent"]["user_id"] == "dave"
    found = await call("find_people", {"query": "engineer"})
    assert [person["user_id"] for person in found["structuredContent"]["items"]] == ["carol", "alice"]
    assert "Alice Wong (alice), Backend engineer, Engineering" in found["content"][0]["text"]
    assert (await call("find_people", {"query": "zzz"}))["content"][0]["text"] == "Nobody matches zzz."


async def test_whoami_leaves_out_a_title_or_department_nobody_recorded() -> None:
    stranger = await call("whoami", {}, UserContext("eval-mcp-1", ["employees"]))
    assert stranger["content"][0]["text"] == "You are eval-mcp-1 (eval-mcp-1). Roles: employees."
    PEOPLE.append(DirectoryEntry("pat", "Pat Lee", "", "Finance", None, ["employees"]))
    try:
        pat = await call("whoami", {}, UserContext("pat", ["employees"]))
    finally:
        PEOPLE.pop()
    assert pat["content"][0]["text"] == "You are Pat Lee (pat) in Finance. Roles: employees."


async def test_list_resources_says_which_are_real_cloud_systems() -> None:
    text = (await call("list_resources", {}))["content"][0]["text"]
    assert "finance-ledger: Finance ledger (BigQuery), high risk, live on bigquery" in text
    assert "jira: Jira, low risk, simulated" in text
    only = await call("list_resources", {"kind": "storage"})
    assert [item["resource_id"] for item in only["structuredContent"]["items"]] == ["finance-reports"]
    unknown = await call("list_resources", {"kind": "Pager"})
    assert unknown["content"][0]["text"] == "No resources are of kind pager. Kinds: data, saas, storage."
    assert unknown["structuredContent"] == {"items": []}


async def test_list_resources_names_the_real_kinds_in_its_description() -> None:
    tools = {tool["name"]: tool for tool in (await rpc("tools/list"))["result"]["tools"]}
    described = tools["list_resources"]["inputSchema"]["properties"]["kind"]["description"]
    for kind in ("cloud", "database", "file-share", "kubernetes", "messaging", "network", "saas", "vm"):
        assert kind in described
    assert "storage" not in described


async def test_access_is_shown_for_me_by_default_or_for_a_person_by_name() -> None:
    ops = FakeOperations()
    alice = await call("get_access", {"person": "Alice"}, ops=ops)
    assert alice["content"][0]["text"] == (
        "Alice has 1 live access grant:\n"
        "- read on Finance ledger (BigQuery), real on bigquery, until 2026-12-08 05:00 UTC (grant g-1)"
    )
    assert ("person", "dave", "alice") in ops.calls
    mine = await call("get_access", {}, ops=ops)
    assert mine["content"][0]["text"] == "Dave has no live access grants."
    holders = await call("who_has_access", {"resource": "the ledger"}, ops=ops)
    assert holders["content"][0]["text"] == "1 person holds Finance ledger (BigQuery):\n- Alice Wong: read (grant g-1)"


async def test_an_unclear_name_gets_a_question_back_instead_of_a_guess() -> None:
    ambiguous = await call("get_access", {"person": "Al"})
    assert ambiguous["isError"] is True
    assert ambiguous["content"][0]["text"] == "Which Al? Alice Wong (alice), Alan Park (alan)"
    unknown = await call("request_access", {"resource": "mainframe", "role": "read", "reason": "Month-end batch"})
    assert unknown["content"][0]["text"].startswith("I could not find mainframe. Resources: finance-ledger, ")
    nobody = await call("get_access", {"person": "zed"})
    assert nobody["content"][0]["text"] == "I could not find zed in the directory."
    vague = await call("who_has_access", {"resource": "finance"})
    assert vague["content"][0]["text"] == "Which finance? finance-ledger, finance-reports"


async def test_missing_details_are_asked_for_before_anything_happens() -> None:
    ops = FakeOperations()
    reply = await call("request_access", {"resource": "jira"}, ops=ops)
    assert reply["isError"] is True
    assert reply["content"][0]["text"] == (
        "Before I do that I need: role (read or write), reason (why it is needed; the approver reads it)."
    )
    assert ops.calls == []
    assert (await call("request_access", {"resource": "jira", "role": "admin", "reason": "x" * 20}, ops=ops))[
        "content"
    ][0]["text"] == "Read or write access? admin is not a role here."


async def test_requesting_access_reports_who_decided_or_who_it_waits_for() -> None:
    ops = FakeOperations()
    done = await call(
        "request_access", {"resource": "ledger", "role": "read", "reason": "Quarter close", "person": "alice"}, ops=ops
    )
    assert ops.calls[-1] == ("request", "dave", "alice", "finance-ledger", "read", "Quarter close")
    assert done["content"][0]["text"] == "Done: read access to Finance ledger (BigQuery) for Alice Wong is approved."
    ops.outcome = {"run_id": "agent-2", "status": "pending", "approver_id": "carol", "approver_group": "managers"}
    waiting = await call("request_access", {"resource": "jira", "role": "write", "reason": "Sprint work"}, ops=ops)
    assert ops.calls[-1][2] == "dave"
    assert waiting["content"][0]["text"] == "Requested write access to Jira for Dave Okafor. Waiting for Carol Smith."
    ops.outcome = {"run_id": "agent-3", "status": "pending", "approver_id": None, "approver_group": "security-leads"}
    group = await call("request_access", {"resource": "jira", "role": "read", "reason": "Sprint work"}, ops=ops)
    assert group["content"][0]["text"].endswith("Waiting for a security lead.")
    ops.outcome = {"run_id": "agent-4", "status": "started", "approver_id": None, "approver_group": None}
    started = await call("request_access", {"resource": "jira", "role": "read", "reason": "Sprint work"}, ops=ops)
    assert started["content"][0]["text"].endswith("It is being routed now; check get_access in a minute.")
    ops.outcome = {"run_id": "agent-5", "status": "denied", "approver_id": None, "approver_group": None}
    denied = await call("request_access", {"resource": "jira", "role": "read", "reason": "Sprint work"}, ops=ops)
    assert denied["content"][0]["text"] == "The request for read access to Jira for Dave Okafor was denied."


async def test_changing_removing_and_verifying_find_the_grant_by_person_and_resource() -> None:
    ops = FakeOperations()
    changed = await call(
        "change_access", {"person": "alice", "resource": "ledger", "role": "write", "reason": "Owns the close"}, ops=ops
    )
    assert ops.calls[-1] == ("change", "g-1", "write", "Owns the close")
    assert changed["content"][0]["text"] == (
        "Done: write access to Finance ledger (BigQuery) for Alice Wong is approved. The old access was removed."
    )
    by_id = await call("change_access", {"grant_id": "g-1", "role": "write", "reason": "Owns the close"}, ops=ops)
    assert by_id["content"][0]["text"] == (
        "Done: write access to Finance ledger (BigQuery) for Alice Wong is approved. The old access was removed."
    )
    removed = await call("remove_access", {"grant_id": "g-1", "reason": "Left the project"}, ops=ops)
    assert ops.calls[-1] == ("revoke", "g-1", "Left the project")
    assert removed["content"][0]["text"] == "Removed access to Finance ledger (BigQuery) (grant g-1)."
    verified = await call("verify_access", {"person": "alice", "resource": "ledger"}, ops=ops)
    assert verified["content"][0]["text"] == "bigquery confirms grant g-1 is live right now."
    ops.verify = _not_live
    assert (await call("verify_access", {"grant_id": "g-1"}, ops=ops))["content"][0]["text"] == (
        "bigquery says grant g-1 gives no access right now."
    )


async def _not_live(actor: UserContext, grant_id: str) -> dict:
    return {"grant_id": grant_id, "connector": "bigquery", "live": False}


async def test_a_grant_that_cannot_be_pinned_down_gets_a_question() -> None:
    ops = FakeOperations()
    none = await call("remove_access", {"person": "alice", "resource": "jira", "reason": "Not needed"}, ops=ops)
    assert none["content"][0]["text"] == "Alice has no live access to Jira."
    ops.grants.append({**GRANT, "grant_id": "g-2", "role": "write"})
    two = await call("remove_access", {"person": "alice", "resource": "ledger", "reason": "Not needed"}, ops=ops)
    assert (
        two["content"][0]["text"]
        == "Alice has 2 grants on Finance ledger (BigQuery): read (g-1), write (g-2). Which role?"
    )
    one = await call(
        "remove_access", {"person": "alice", "resource": "ledger", "role": "write", "reason": "Not needed"}, ops=ops
    )
    assert ops.calls[-1] == ("revoke", "g-2", "Not needed")
    assert one["isError"] is False
    nothing = await call("remove_access", {"reason": "Not needed"}, ops=ops)
    assert nothing["content"][0]["text"] == "Which access? Give a grant_id, or a resource (and a person if not you)."


async def test_rules_the_caller_breaks_come_back_as_a_plain_error() -> None:
    reply = await call("get_access", {"person": "maya"}, actor=CAROL)
    assert reply == {
        "content": [{"type": "text", "text": "You can see your own access and the access of the people you manage"}],
        "isError": True,
    }


async def test_approvers_list_and_decide_approvals() -> None:
    ops = FakeOperations()
    waiting = await call("list_approvals", {}, ops=ops)
    assert (
        waiting["content"][0]["text"]
        == "1 approval is waiting for you:\n- a-1: alice wants read on Payroll (high risk)"
    )
    decided = await call(
        "decide_approval", {"approval_id": "a-1", "decision": "deny", "comment": "Use the report"}, ops=ops
    )
    assert ops.calls[-1] == ("decide", "a-1", False, "Use the report")
    assert decided["content"][0]["text"] == "Approval a-1 is denied."
    wrong = await call("decide_approval", {"approval_id": "a-1", "decision": "maybe"}, ops=ops)
    assert wrong["content"][0]["text"] == "Approve or deny?"


@pytest.mark.parametrize("text", ["", "  "])
async def test_blank_required_values_count_as_missing(text: str) -> None:
    reply = await call("find_people", {"query": text})
    assert reply["content"][0]["text"] == "Before I do that I need: query (a name, title or department)."


async def test_a_partial_name_that_fits_one_resource_is_enough_and_empty_lists_say_so() -> None:
    ops = FakeOperations()
    nobody = await call("who_has_access", {"resource": "reports"}, ops=ops)
    assert ops.calls[-1] == ("resource", "finance-reports")
    assert nobody["content"][0]["text"] == "Nobody holds Finance reports bucket right now."
    ops.approvals = _no_approvals
    assert (await call("list_approvals", {}, ops=ops))["content"][0]["text"] == "Nothing is waiting for you."


async def _no_approvals(actor: UserContext) -> list[dict]:
    return []


async def test_lifecycle_tools_ask_for_what_is_missing_first() -> None:
    missing = await call("offboard_person", {"person": "alice"})
    assert missing["isError"] is True and "reason (why it is needed" in missing["content"][0]["text"]
    vague = await call("move_person", {"person": "alice", "reason": "Reorganisation of teams"})
    assert vague["content"][0]["text"] == "What changes for Alice Wong: the department, the title or the manager?"
    ops = FakeOperations()
    for name, extra in (("move_person", {"title": "Lead"}), ("offboard_person", {})):
        curt = await call(name, {"person": "alice", "reason": "moved", **extra}, DAVE, ops)
        assert (curt["isError"], curt["content"][0]["text"]) == (
            True,
            "Give a reason of at least a few words; it goes in the audit log",
        )
    assert ops.calls == []
    unknown = await call("offboard_person", {"person": "zed", "reason": "Leaving us"})
    assert unknown["content"][0]["text"] == "I could not find zed in the directory."


async def test_lifecycle_tools_preview_until_confirmed_then_start() -> None:
    ops = FakeOperations()
    onboard = {"name": "Nina Shah", "department": "Finance", "manager": "carol", "title": "Analyst"}
    preview = await call("onboard_person", onboard, CAROL, ops)
    assert preview["content"][0]["text"] == (
        "Onboarding Nina Shah grants read on Finance reports bucket by birthright. "
        "Nothing has changed yet; call again with confirm: true to go ahead."
    )
    assert ops.calls[-1] == ("preview", LifecycleAsk("joiner", "nina", "Nina Shah", "Analyst", "Finance", "carol"))
    started = await call(
        "onboard_person", {**onboard, "confirm": True, "contractor": "true", "user_id": "nshah"}, CAROL, ops
    )
    assert started["content"][0]["text"] == "Onboarding Nina Shah has started. Its timeline is on People (event evt-1)."
    assert ops.calls[-1][1].group == "contractors" and ops.calls[-1][1].user_id == "nshah"
    await call("onboard_person", {"name": "Omar", "department": "Sales"}, CAROL, ops)
    assert ops.calls[-1][1].manager_id == "carol"
    await call("onboard_person", {"name": "Omar", "department": "Sales"}, DAVE, ops)
    assert ops.calls[-1][1].manager_id == ""


async def test_moving_and_offboarding_explain_exactly_what_changes() -> None:
    ops = FakeOperations()
    moved = await call(
        "move_person",
        {"person": "alice", "department": "Finance", "manager": "alan", "reason": "Joins close"},
        DAVE,
        ops,
    )
    assert moved["content"][0]["text"] == (
        "Moving Alice Wong grants read on Finance reports bucket. After a 5-minute overlap it removes read on Eng "
        "artifacts. Their new manager is asked to review write on Jira. 2 open requests move to the new manager. "
        "Nothing has changed yet; call again with confirm: true to go ahead."
    )
    assert ops.calls[-1][1] == LifecycleAsk("mover", "alice", "", "", "Finance", "alan", reason="Joins close")
    left = await call("offboard_person", {"person": "alice", "reason": "Last day here", "confirm": "true"}, DAVE, ops)
    assert left["content"][0]["text"].startswith("Offboarding Alice Wong has started.")
    previewed = await call("offboard_person", {"person": "alice", "reason": "Last day here"}, DAVE, ops)
    assert previewed["content"][0]["text"].startswith(
        "Offboarding Alice Wong disables sign-in and removes nothing. It cancels 1 open request and hands 0 approvals, "
        "1 resource and 0 reports to Carol Smith. Leo is a contractor"
    )
    PLANS["mover"] = {**PLANS["mover"], "keeps": [], "reroutes": 0}
    quiet = await call("move_person", {"person": "alice", "title": "Lead", "reason": "Promotion now"}, DAVE, ops)
    assert "review" not in quiet["content"][0]["text"] and "open request" not in quiet["content"][0]["text"]
    refused = await call("offboard_person", {"person": "maya", "reason": "Not allowed"}, CAROL, ops)
    assert refused["isError"] is True and refused["content"][0]["text"].startswith("People ops")


async def test_a_fault_inside_a_tool_comes_back_as_a_tool_error_not_a_crash(caplog) -> None:
    ops = FakeOperations()
    ops.approvals = _broken
    reply = await call("list_approvals", {}, ops=ops)
    assert reply == {
        "content": [
            {
                "type": "text",
                "text": "Antara could not finish that because of a fault on its side. Try again in a moment.",
            }
        ],
        "isError": True,
    }
    assert "MCP tool list_approvals failed" in caplog.text


async def _broken(actor: UserContext) -> list[dict]:
    raise ConnectionError("database is gone")


async def test_the_instructions_name_every_area_the_tools_cover() -> None:
    instructions = (await rpc("initialize", {"protocolVersion": "2025-06-18"}))["result"]["instructions"]
    for area in ("tickets", "knowledge base", "access", "governance", "audit trail", "alerts", "notification"):
        assert area in instructions


@pytest.mark.parametrize(
    ("method", "params"),
    [
        ("tools/call", {"name": "find_people", "arguments": ["finance"]}),
        ("tools/call", {"name": "find_people", "arguments": "finance"}),
        ("tools/call", "x"),
        ("tools/call", ["whoami"]),
        ("tools/call", {"name": ["whoami"]}),
        ("initialize", "x"),
    ],
)
async def test_malformed_params_get_an_invalid_params_error_not_a_crash(method: str, params: Any) -> None:
    message = {"jsonrpc": "2.0", "id": 9, "method": method, "params": params}
    reply = await services.handle(message, DAVE, FakeOperations())
    assert reply["id"] == 9
    assert reply["error"]["code"] == -32602
