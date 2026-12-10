from typing import Any

import pytest

from api import services as desk
from api.mcp import services
from api.mcp.operations import McpOperations
from common.models import AgentRunRequest, AgentRunState, RunStatus, ToolResult, UserContext
from common.names import Workflows
from common.queues import AGENT

pytestmark = pytest.mark.integration

ALICE = UserContext("alice", ["employees"])
SAM = UserContext("sam", ["employees", "service-desk"])


class Handle:
    def __init__(self, state: AgentRunState | Exception) -> None:
        self.state = state

    async def result(self) -> AgentRunState:
        if isinstance(self.state, Exception):
            raise self.state
        return self.state


class RecordingClient:
    def __init__(self) -> None:
        self.started: list[tuple[str, Any, str, str]] = []
        self.state: AgentRunState | Exception = AgentRunState(status=RunStatus.COMPLETED)

    async def start_workflow(self, name: str, request: Any, id: str, task_queue: str, **_: Any) -> Handle:
        self.started.append((name, request, id, task_queue))
        return Handle(self.state)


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
