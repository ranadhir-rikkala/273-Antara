from typing import Any

import pytest

from agent.postgres import PostgresApprovalChains, PostgresApprovalStore
from api import services as desk
from api.admission import BacklogGate, Overloaded
from api.alerts.services import AlertsForbiddenError
from api.integrations.services import IntegrationsForbiddenError
from api.mcp import operations, services
from api.mcp.operations import McpOperations
from api.ops.services import IncidentNotFoundError
from common.models import (
    AgentRunRequest,
    AgentRunState,
    ApprovalChain,
    ApprovalRoute,
    IncidentResult,
    RunStatus,
    StepPlan,
    ToolCall,
    ToolResult,
    UserContext,
)
from common.names import Queries, Workflows
from common.queues import AGENT, TOOLS
from governance.inbox import GovernanceError, GovernanceForbiddenError
from tests.integration.conftest import vector

pytestmark = pytest.mark.integration

ALICE = UserContext("alice", ["employees"])
SAM = UserContext("sam", ["employees", "service-desk"])
ERIN = UserContext("erin", ["employees", "operators"])
CAROL = UserContext("carol", ["employees", "managers"])
JUN = UserContext("jun", ["employees", "managers"])


class Handle:
    def __init__(self, state: AgentRunState | Exception) -> None:
        self.state = state
        self.signals: list[tuple[str, Any]] = []

    async def signal(self, name: str, argument: Any) -> None:
        self.signals.append((name, argument))

    async def result(self) -> AgentRunState:
        if isinstance(self.state, Exception):
            raise self.state
        return self.state

    async def query(self, name: str, result_type: Any = None, rpc_timeout: Any = None) -> AgentRunState:
        assert name == Queries.STATE
        return await self.result()


class RecordingClient:
    def __init__(self) -> None:
        self.started: list[tuple[str, Any, str, str]] = []
        self.state: AgentRunState | Exception = AgentRunState(status=RunStatus.COMPLETED)

    async def start_workflow(self, name: str, request: Any, id: str, task_queue: str, **_: Any) -> Handle:
        self.started.append((name, request, id, task_queue))
        return Handle(self.state)

    async def execute_workflow(self, name: str, request: Any, id: str, task_queue: str, **_: Any) -> Any:
        self.started.append((name, request, id, task_queue))
        return IncidentResult("i-1", request.text, True, 1, "vpn")

    def get_workflow_handle(self, run_id: str, **_: Any) -> Handle:
        return Handle(self.state)


class Backlog:
    def __init__(self, client: Any) -> None:
        pass

    async def backlog(self, queue: str) -> int:
        return 7


async def ticket(db, title: str, requester: str = "alice") -> str:
    async with db.connection() as conn:
        row = await (
            await conn.execute(
                "INSERT INTO tickets (title, description, priority, requester_id) "
                "VALUES (%s, 'It drops', 'high', %s) RETURNING ticket_id::text",
                (title, requester),
            )
        ).fetchone()
    return row[0]


async def call(name: str, arguments: dict, actor: UserContext, ops: McpOperations) -> str:
    message = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": name, "arguments": arguments}}
    return (await services.handle(message, actor, ops))["result"]["content"][0]["text"]


async def test_tickets_are_read_and_worked_with_the_same_rules_as_the_desk(db) -> None:
    ops = McpOperations(db, RecordingClient())
    vpn = await ticket(db, "VPN keeps dropping")
    await ticket(db, "Dock is dead", requester="bob")
    mine = await ops.my_requests(ALICE)
    assert [(item["kind"], item["ticket_id"]) for item in mine] == [("ticket", vpn)]
    with pytest.raises(desk.ForbiddenError):
        await ops.desk_queue(ALICE, "open")
    assert [row["title"] for row in await ops.desk_queue(SAM, "open")] == ["VPN keeps dropping", "Dock is dead"]
    taken = await ops.assign_ticket(SAM, vpn, "")
    assert (taken["status"], taken["assignee_id"]) == ("IN_PROGRESS", "sam")
    asked = await ops.reply_as_requester(ALICE, vpn, "Still dropping")
    assert asked["comments"][-1]["author_id"] == "alice"
    done = await ops.desk_reply(SAM, vpn, "New client fixed it", True)
    assert (done["status"], done["comments"][-1]["text"]) == ("RESOLVED", "New client fixed it")
    with pytest.raises(desk.ConflictError):
        await ops.reply_as_requester(ALICE, vpn, "Thanks")
    assert (await ops.ticket(ALICE, vpn))["reference"] == f"TKT-{vpn[:8]}"
    assert await call("get_ticket", {"ticket": f"TKT-{vpn[:8]}"}, ALICE, ops) == (
        f"TKT-{vpn[:8]}: VPN keeps dropping\n"
        "Status: resolved. Priority high.\n"
        "It drops\n"
        "Replies:\n"
        "- alice: Still dropping\n"
        "- sam: New client fixed it"
    )


async def test_a_new_ticket_is_made_by_the_assistants_ticket_tool_on_the_agent_queue(db) -> None:
    client = RecordingClient()
    ops = McpOperations(db, client)
    output = {"ticket_id": "1a2b3c4d-0000-4000-8000-000000000001", "status": "OPEN"}
    client.state = AgentRunState(
        status=RunStatus.COMPLETED, tool_results=[ToolResult("agent-1:0", "COMPLETED", output)]
    )
    made = await ops.create_ticket(ALICE, "VPN", "It drops", "high")
    name, request, run_id, queue = client.started[0]
    assert (name, queue, made["run_id"], made["ticket_id"]) == (Workflows.AGENT_RUN, AGENT, run_id, output["ticket_id"])
    assert isinstance(request, AgentRunRequest) and request.user == ALICE
    assert (request.preset.name, request.preset.arguments) == (
        "create_ticket",
        {"title": "VPN", "description": "It drops", "priority": "high"},
    )
    client.state = AgentRunState(status=RunStatus.DENIED, answer="You are not allowed to use create_ticket.")
    assert (await ops.create_ticket(ALICE, "VPN", "It drops", "high"))["ticket_id"] is None
    client.state = TimeoutError()
    assert (await ops.create_ticket(ALICE, "VPN", "It drops", "high"))["status"] == RunStatus.RUNNING


async def test_incidents_are_listed_read_and_updated_like_the_ops_console(db) -> None:
    ops = McpOperations(db, RecordingClient())
    async with db.connection() as conn:
        row = await (
            await conn.execute(
                "INSERT INTO incidents (title, embedding, system, reporter_count) VALUES ('VPN is down', %s::vector, "
                "'vpn', 1) RETURNING incident_id::text",
                (str(vector(1)),),
            )
        ).fetchone()
        await conn.execute(
            "INSERT INTO incident_reports (report_id, incident_id, reporter_id, text) "
            "VALUES ('r1', %s, 'alice', 'Down')",
            (row[0],),
        )
    incident_id = row[0]
    assert [item["incident_id"] for item in await ops.my_incidents(ALICE)] == [incident_id]
    assert [(item["title"], item["system"]) for item in await ops.open_incidents()] == [("VPN is down", "vpn")]
    assert (await ops.incident(incident_id))["reports"][0]["reporter_id"] == "alice"
    with pytest.raises(IncidentNotFoundError):
        await ops.incident("not-an-id")
    updated = await ops.update_incident(ERIN, incident_id, "Failover started", True)
    assert (updated["status"], updated["updates"][0]["author_id"]) == ("RESOLVED", "erin")
    assert await ops.open_incidents() == []
    assert (await ops.my_incidents(ALICE))[0]["latest"]["text"] == "Failover started"


async def test_reports_run_the_incident_workflow_on_the_tools_queue(db) -> None:
    client = RecordingClient()
    result = await McpOperations(db, client).report_incident(ALICE, "VPN is down")
    name, report, workflow_id, queue = client.started[0]
    assert (name, queue, result.title) == (Workflows.INCIDENT_REPORT, TOOLS, "VPN is down")
    assert (report.reporter, workflow_id) == (ALICE, f"{report.report_id}-incident")


async def test_questions_pass_the_agent_backlog_gate_then_start_a_run(db, monkeypatch) -> None:
    client = RecordingClient()
    ops = McpOperations(db, client)
    monkeypatch.setattr(operations, "TemporalBacklogReader", Backlog)
    monkeypatch.setattr(operations, "agent_gate", BacklogGate(AGENT, 10, operations.PrometheusAdmissionMetrics()))
    run_id = await ops.ask(ALICE, "How do I reset my VPN token?")
    name, request, started_id, queue = client.started[0]
    assert (name, queue, started_id, request.question, request.preset) == (
        Workflows.AGENT_RUN,
        AGENT,
        run_id,
        "How do I reset my VPN token?",
        None,
    )
    monkeypatch.setattr(operations, "agent_gate", BacklogGate(AGENT, 5, operations.PrometheusAdmissionMetrics()))
    with pytest.raises(Overloaded):
        await ops.ask(ALICE, "Again?")
    client.state = AgentRunState(status=RunStatus.COMPLETED, answer="Use the portal.", requester_id="alice")
    assert (await ops.run_state(run_id)).answer == "Use the portal."


async def test_a_handover_puts_the_delegators_approvals_in_the_delegates_inbox(db) -> None:
    ops = McpOperations(db, RecordingClient())
    call = ToolCall("request_access", {"system": "payroll", "role": "read", "reason": "audit"}, True)
    route = ApprovalRoute("carol", "managers", "high", "payroll-db", "Payroll database", False, "first")
    approval_id, _ = await PostgresApprovalStore(db).open("run-mcp:0", "run-mcp", "alice", call, route)
    chains = PostgresApprovalChains(db)
    plan = StepPlan("manager", "carol", "managers", "Carol is Alice's manager.")
    await chains.create(ApprovalChain(approval_id, "access", "alice", "alice", "Payroll"), [plan])
    await chains.activate(approval_id, 1, "carol", "managers", "manager", None, 120)
    assert await ops.approvals(JUN) == []
    assert (await ops.hand_over(CAROL, "jun", 2, "Annual leave"))["delegate_name"] == "Jun Park"
    assert (await ops.delegation(JUN))["acting_for"][0]["delegator_id"] == "carol"
    assert [item["approval_id"] for item in await ops.approvals(JUN)] == [approval_id]
    decided = await ops.decide(JUN, approval_id, True, "Fine for the audit")
    assert decided == {"approval_id": approval_id, "status": "approved"}
    assert await ops.end_hand_over(CAROL) is True
    assert (await ops.delegation(CAROL))["delegation"] is None


async def test_governance_goes_through_the_governance_operations_and_their_rules(db) -> None:
    client = RecordingClient()
    ops = McpOperations(db, client)
    dave = UserContext("dave", ["employees", "managers", "security-leads"])
    uma = UserContext("uma", ["employees", "auditors"])
    assert await ops.recommendations(uma, "open", "drift") == []
    with pytest.raises(GovernanceForbiddenError):
        await ops.recommendations(ALICE, "open", None)
    with pytest.raises(GovernanceForbiddenError):
        await ops.governance_scan(uma)
    assert await ops.governance_scan(dave) == {"status": "started"}
    assert client.started[-1][0] == Workflows.GOVERNANCE_SCAN
    assert [row["event"] for row in await ops.audit_trail(uma, 1, "dave", "governance")] != []
    with pytest.raises(GovernanceForbiddenError):
        await ops.audit_trail(CAROL, 30, None, None)
    assert await ops.reviews(uma) == []
    with pytest.raises(GovernanceError, match="nothing to review"):
        await ops.start_review(dave, "Q4 access", "Nowhere", 7)


async def test_alerts_channels_and_notifications_keep_their_role_checks(db) -> None:
    ops = McpOperations(db, RecordingClient())
    assert (await ops.alerts(ERIN, "firing"))["alerts"] == []
    with pytest.raises(AlertsForbiddenError):
        await ops.acknowledge_alert(ALICE, 1)
    assert (await ops.channels(ERIN))["dispatchers"] == []
    with pytest.raises(IntegrationsForbiddenError):
        await ops.channels(ALICE)
    sent = await ops.send_test(ERIN, "email")
    assert (sent["channel"], sent["previewed"]) == ("preview", True)
    async with db.connection() as conn:
        await conn.execute(
            "INSERT INTO notifications (user_id, kind, title, body, link) "
            "VALUES ('alice', 'ticket', 'TKT-1 resolved', 'Fixed', '#requests')"
        )
    feed = await ops.notifications(ALICE)
    assert ([item["title"] for item in feed["items"]], feed["unread"]) == (["TKT-1 resolved"], 1)
