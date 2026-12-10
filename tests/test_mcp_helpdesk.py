import copy
from datetime import UTC, datetime, timedelta
from typing import Any

from api import services as desk
from api.mcp import services
from common.models import RunStatus, UserContext

NOW = datetime(2026, 12, 9, 12, 0, tzinfo=UTC)
ALICE = UserContext("alice", ["employees"])
SAM = UserContext("sam", ["employees", "service-desk"])
ERIN = UserContext("erin", ["operators"])
VPN = "1a2b3c4d-0000-4000-8000-000000000001"
DOCK = "1a2b9999-0000-4000-8000-000000000002"
PRINTER = "5eed5eed-0000-4000-8000-00000000beef"


def ticket(ticket_id: str, title: str, requester: str, **extra: Any) -> dict[str, Any]:
    return {
        "ticket_id": ticket_id,
        "title": title,
        "priority": "high",
        "status": "OPEN",
        "requester_id": requester,
        "assignee_id": None,
        "created_at": NOW - timedelta(hours=1),
        "updated_at": NOW - timedelta(hours=1),
        "description": "It drops every ten minutes",
        "comments": [],
        **extra,
    }


class Board:
    def __init__(self) -> None:
        self.rows = {
            VPN: ticket(VPN, "VPN keeps dropping", "alice"),
            DOCK: ticket(DOCK, "Dock is dead", "bob", created_at=NOW - timedelta(hours=9)),
            PRINTER: ticket(PRINTER, "Printer jams", "alice", status="RESOLVED"),
        }

    async def tickets(self, open_only: bool, assignee_id: str | None, limit: int) -> list[dict[str, Any]]:
        return [
            copy.deepcopy(row)
            for row in self.rows.values()
            if (not open_only or row["status"] != "RESOLVED") and assignee_id in (None, row["assignee_id"])
        ]

    async def ticket(self, ticket_id: str) -> dict[str, Any] | None:
        return copy.deepcopy(self.rows.get(ticket_id))

    async def matching(self, key: str, requester_id: str | None, limit: int) -> list[str]:
        return [
            ticket_id
            for ticket_id, row in self.rows.items()
            if (ticket_id.startswith(key) or ticket_id.endswith(key)) and requester_id in (None, row["requester_id"])
        ]

    async def assign(self, ticket_id: str, assignee_id: str | None) -> None:
        row = self.rows[ticket_id]
        row["assignee_id"] = assignee_id
        row["status"] = "IN_PROGRESS" if assignee_id else "OPEN"

    async def comment(self, ticket_id: str, author_id: str, text: str, status: str | None) -> None:
        row = self.rows[ticket_id]
        row["comments"].append({"author_id": author_id, "text": text, "created_at": NOW})
        row["status"] = status or row["status"]

    async def tickets_of(self, requester_id: str, limit: int) -> list[dict[str, Any]]:
        return [row for row in self.rows.values() if row["requester_id"] == requester_id]

    async def access_of(self, requester_id: str, limit: int) -> list[dict[str, Any]]:
        return []

    async def reported_by(self, reporter_id: str, limit: int) -> list[dict[str, Any]]:
        return []


class Helpdesk:
    def __init__(self) -> None:
        self.board = Board()
        self.made: dict[str, Any] = {"run_id": "agent-9", "status": RunStatus.COMPLETED, "ticket_id": VPN}
        self.created: list[tuple[str, str, str, str]] = []

    async def my_requests(self, actor: UserContext) -> list[dict[str, Any]]:
        return await desk.requests_for(actor, self.board, self.board, NOW)

    async def ticket(self, actor: UserContext, ticket_id: str) -> dict[str, Any]:
        return await desk.my_ticket(actor, self.board, ticket_id, NOW)

    async def find_tickets(self, actor: UserContext, key: str) -> list[str]:
        return await desk.tickets_matching(actor, self.board, key)

    async def create_ticket(self, actor: UserContext, title: str, description: str, priority: str) -> dict[str, Any]:
        self.created.append((actor.user_id, title, description, priority))
        return self.made

    async def reply_as_requester(self, actor: UserContext, ticket_id: str, text: str) -> dict[str, Any]:
        await desk.reply_as_requester(actor, self.board, ticket_id, text)
        return await desk.my_ticket(actor, self.board, ticket_id, NOW)

    async def desk_queue(self, actor: UserContext, show: str) -> list[dict[str, Any]]:
        return await desk.desk_queue(actor, self.board, show, NOW)

    async def desk_reply(self, actor: UserContext, ticket_id: str, text: str, resolve: bool) -> dict[str, Any]:
        await desk.reply_to_ticket(actor, self.board, ticket_id, text, resolve)
        return await desk.desk_ticket(actor, self.board, ticket_id, NOW)

    async def assign_ticket(self, actor: UserContext, ticket_id: str, assignee_id: str | None) -> dict[str, Any]:
        agents = desk.desk_agents(actor, ["sam", "tara"], {})
        await desk.assign_ticket(actor, self.board, ticket_id, assignee_id, agents)
        return await desk.desk_ticket(actor, self.board, ticket_id, NOW)


async def call(name: str, arguments: dict, actor: UserContext, ops: Any = None) -> dict:
    message = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": name, "arguments": arguments}}
    return (await services.handle(message, actor, ops or Helpdesk()))["result"]


def text(result: dict) -> str:
    return result["content"][0]["text"]


async def test_ticket_tools_are_listed_with_their_required_inputs() -> None:
    listed = await services.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/list"}, ALICE, None)
    tools = {tool["name"]: tool for tool in listed["result"]["tools"]}
    assert tools["create_ticket"]["inputSchema"]["required"] == ["title", "description"]
    assert tools["create_ticket"]["inputSchema"]["properties"]["priority"]["enum"] == ["low", "medium", "high"]
    assert tools["update_ticket_status"]["inputSchema"]["required"] == ["ticket", "status"]
    assert tools["list_queue"]["annotations"]["readOnlyHint"] is True
    assert tools["reply_ticket"]["annotations"]["readOnlyHint"] is False


async def test_people_list_their_own_tickets() -> None:
    mine = await call("list_my_tickets", {}, ALICE)
    assert text(mine) == (
        "You have 2 tickets:\n"
        "- TKT-1a2b3c4d: VPN keeps dropping (Waiting on the service desk)\n"
        "- TKT-0000beef: Printer jams (Resolved)"
    )
    assert text(await call("list_my_tickets", {}, SAM)) == "You have no tickets."


async def test_creating_a_ticket_goes_through_the_assistants_ticket_tool() -> None:
    ops = Helpdesk()
    asked = {"title": " VPN keeps dropping ", "description": "Since Monday", "priority": "HIGH"}
    made = await call("create_ticket", asked, ALICE, ops)
    assert ops.created == [("alice", "VPN keeps dropping", "Since Monday", "high")]
    assert text(made) == "Created TKT-1a2b3c4d: VPN keeps dropping. The service desk picks it up from the queue."
    await call("create_ticket", {"title": "Dock", "description": "Dead"}, ALICE, ops)
    assert ops.created[-1][3] == "medium"
    ops.made = {"run_id": "agent-9", "status": RunStatus.RUNNING, "ticket_id": None}
    slow = await call("create_ticket", {"title": "Dock", "description": "Dead"}, ALICE, ops)
    assert text(slow) == "The ticket is being created (run agent-9); list_my_tickets shows it in a moment."
    ops.made = {"run_id": "agent-9", "status": RunStatus.FAILED, "ticket_id": None, "answer": "Tools are down"}
    failed = await call("create_ticket", {"title": "Dock", "description": "Dead"}, ALICE, ops)
    assert (failed["isError"], text(failed)) == (True, "Tools are down")
    ops.made = {"run_id": "agent-9", "status": RunStatus.FAILED, "ticket_id": None}
    assert text(await call("create_ticket", {"title": "Dock", "description": "Dead"}, ALICE, ops)) == (
        "The ticket could not be created"
    )
    odd = await call("create_ticket", {"title": "Dock", "description": "Dead", "priority": "asap"}, ALICE, ops)
    assert text(odd) == "How urgent is it: low, medium, high?"


async def test_accounts_the_assistant_would_refuse_cannot_open_tickets() -> None:
    ops = Helpdesk()
    refused = await call("create_ticket", {"title": "Dock", "description": "Dead"}, ERIN, ops)
    assert (refused["isError"], text(refused)) == (
        True,
        "Your account cannot open tickets; ask your manager or the IT helpdesk",
    )
    assert ops.created == []
    missing = await call("create_ticket", {"title": "Dock"}, ALICE, ops)
    assert text(missing) == "Before I do that I need: description (what is broken and since when)."


async def test_a_ticket_is_found_by_its_reference_and_shown_with_replies() -> None:
    ops = Helpdesk()
    await ops.board.comment(VPN, "sam", "Try the new client", None)
    shown = await call("get_ticket", {"ticket": "tkt-1A2B3C4D"}, ALICE, ops)
    assert text(shown) == (
        "TKT-1a2b3c4d: VPN keeps dropping\n"
        "Status: open, waiting on the service desk. Priority high.\n"
        "It drops every ten minutes\n"
        "Replies:\n"
        "- sam: Try the new client"
    )
    assert text(await call("get_ticket", {"ticket": "TKT-0000beef"}, ALICE, ops)).startswith("TKT-0000beef: Printer")
    assert text(await call("get_ticket", {"ticket": VPN}, ALICE, ops)).startswith("TKT-1a2b3c4d")
    ops.board.rows[VPN]["description"] = ""
    bare = text(await call("get_ticket", {"ticket": "1a2b3c4d"}, ALICE, ops))
    assert bare.endswith("Priority high.\nReplies:\n- sam: Try the new client")


async def test_other_peoples_tickets_stay_hidden_unless_you_work_the_desk() -> None:
    hidden = await call("get_ticket", {"ticket": DOCK}, ALICE)
    assert (hidden["isError"], text(hidden)) == (True, "Ticket not found")
    unknown = await call("get_ticket", {"ticket": "TKT-1a2b9999"}, ALICE)
    assert text(unknown) == "I could not find ticket TKT-1a2b9999. list_my_tickets shows yours."
    assert text(await call("get_ticket", {"ticket": "TKT-1a2b9999"}, SAM)).startswith("TKT-1a2b9999: Dock is dead")
    vague = await call("get_ticket", {"ticket": "1a2b"}, SAM)
    assert text(vague) == "Which ticket? TKT-1a2b3c4d, TKT-1a2b9999"


async def test_older_tickets_beyond_the_listed_ones_are_still_found_by_reference() -> None:
    ops = Helpdesk()
    ops.board.tickets = _nothing_listed
    ops.board.tickets_of = _nothing_of
    assert text(await call("get_ticket", {"ticket": "TKT-1a2b3c4d"}, ALICE, ops)).startswith("TKT-1a2b3c4d: VPN")
    assert text(await call("get_ticket", {"ticket": "TKT-0000beef"}, ALICE, ops)).startswith("TKT-0000beef: Printer")
    assert text(await call("get_ticket", {"ticket": "TKT-1a2b9999"}, SAM, ops)).startswith("TKT-1a2b9999: Dock")
    assert text(await call("get_ticket", {"ticket": "TKT-0000beef"}, SAM, ops)).startswith("TKT-0000beef: Printer")
    missing = await call("get_ticket", {"ticket": "TKT-00001234"}, SAM, ops)
    assert text(missing) == "I could not find ticket TKT-00001234. list_my_tickets shows yours."


async def _nothing_listed(open_only: bool, assignee_id: str | None, limit: int) -> list[dict[str, Any]]:
    return []


async def _nothing_of(requester_id: str, limit: int) -> list[dict[str, Any]]:
    return []


async def test_requesters_reply_and_the_desk_replies_or_resolves() -> None:
    ops = Helpdesk()
    replied = await call("reply_ticket", {"ticket": "TKT-1a2b3c4d", "text": "Still dropping"}, ALICE, ops)
    assert text(replied) == "Replied on TKT-1a2b3c4d. It is open, waiting on the service desk."
    assert ops.board.rows[VPN]["comments"][-1]["author_id"] == "alice"
    answered = await call("reply_ticket", {"ticket": VPN, "text": "Reinstalled the client"}, SAM, ops)
    assert text(answered) == "Replied on TKT-1a2b3c4d. It is in progress with sam."
    closed = await call("reply_ticket", {"ticket": VPN, "text": "Fixed by the new client", "resolve": True}, SAM, ops)
    assert text(closed) == "Resolved TKT-1a2b3c4d. It is resolved."
    late = await call("reply_ticket", {"ticket": VPN, "text": "Thanks"}, ALICE, ops)
    assert (late["isError"], text(late)) == (
        True,
        "This ticket is resolved; ask the assistant to open a new request",
    )


async def test_requesters_cannot_resolve_their_own_tickets() -> None:
    refused = await call("reply_ticket", {"ticket": VPN, "text": "Sorted", "resolve": "true"}, ALICE)
    assert (refused["isError"], text(refused)) == (True, "Only the service desk can work tickets")


async def test_the_queue_is_for_the_service_desk_only() -> None:
    refused = await call("list_queue", {}, ALICE)
    assert (refused["isError"], text(refused)) == (True, "Only the service desk can work tickets")
    queue = await call("list_queue", {}, SAM)
    assert text(queue) == (
        "2 tickets in the open view:\n"
        "- TKT-1a2b3c4d [high] VPN keeps dropping: open, waiting on the service desk\n"
        "- TKT-1a2b9999 [high] Dock is dead: open, waiting on the service desk, overdue"
    )
    assert text(await call("list_queue", {"show": "mine"}, SAM)) == "Nothing in the mine view of the queue."
    assert text(await call("list_queue", {"show": "later"}, SAM)) == "Show one of open, mine, all"


async def test_the_desk_takes_hands_over_releases_and_resolves_tickets() -> None:
    ops = Helpdesk()
    taken = await call("update_ticket_status", {"ticket": "TKT-1a2b9999", "status": "in progress"}, SAM, ops)
    assert text(taken) == "TKT-1a2b9999 is now in progress with sam."
    handed = await call("update_ticket_status", {"ticket": DOCK, "status": "in_progress", "assignee": "Tara"}, SAM, ops)
    assert text(handed) == "TKT-1a2b9999 is now in progress with tara."
    released = await call("update_ticket_status", {"ticket": DOCK, "status": "open"}, SAM, ops)
    assert text(released) == "TKT-1a2b9999 is now open, waiting on the service desk."
    unknown = await call("update_ticket_status", {"ticket": DOCK, "status": "in_progress", "assignee": "zed"}, SAM, ops)
    assert text(unknown) == "zed is not on the service desk"
    bare = await call("update_ticket_status", {"ticket": DOCK, "status": "resolved"}, SAM, ops)
    assert text(bare) == "What fixed it? Resolving sends the requester that note."
    done = await call("update_ticket_status", {"ticket": DOCK, "status": "resolved", "note": "New dock"}, SAM, ops)
    assert text(done) == "TKT-1a2b9999 is now resolved."
    assert ops.board.rows[DOCK]["comments"][-1]["text"] == "New dock"
    odd = await call("update_ticket_status", {"ticket": DOCK, "status": "parked"}, SAM, ops)
    assert text(odd) == "Which status: in_progress, open or resolved?"


async def test_only_the_desk_changes_a_tickets_status() -> None:
    refused = await call("update_ticket_status", {"ticket": VPN, "status": "open"}, ALICE)
    assert (refused["isError"], text(refused)) == (True, "Only the service desk can work tickets")
