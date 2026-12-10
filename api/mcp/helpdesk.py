import re
from collections.abc import Mapping
from dataclasses import asdict
from typing import Any

from agent.summary import incident_message
from agent.tools import may_use
from api import services as desk
from api.mcp.ports import Incidents, Row, Tickets
from api.mcp.tooling import Clarify, McpTool, described, flag, plural, text_of
from api.ops import services as operations
from common.models import RunStatus, UserContext
from common.names import ticket_reference

PRIORITIES = ("low", "medium", "high")
QUEUE_VIEWS = ("open", "mine", "all")
TICKET_STATES = ("in_progress", "open", "resolved")
SCOPES = ("mine", "open")
FULL_ID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
STATUS_NAMES = {"OPEN": "open, waiting on the service desk", "IN_PROGRESS": "in progress", "RESOLVED": "resolved"}
NEEDS = {
    "title": "a short summary of the problem",
    "description": "what is broken and since when",
    "ticket": "a ticket reference such as TKT-1a2b3c4d",
    "text": "what to say",
    "status": "in_progress, open or resolved",
    "incident": "an incident reference such as INC-1a2b3c4d",
}
TICKET = described("A ticket reference such as TKT-1a2b3c4d, from list_my_tickets or list_queue")
INCIDENT = described("An incident reference such as INC-1a2b3c4d, from list_incidents")

TOOLS = (
    McpTool("list_my_tickets", "My tickets", "Tickets you raised and where each one stands."),
    McpTool(
        "create_ticket",
        "Create a ticket",
        "Report a problem IT must fix, such as broken hardware or software. For access use request_access.",
        {
            "title": described("A short summary, for example Laptop will not boot"),
            "description": described("What is broken, since when, and what you tried"),
            "priority": described("How urgent; medium if left out", enum=list(PRIORITIES)),
        },
        ("title", "description"),
        read_only=False,
    ),
    McpTool(
        "get_ticket",
        "Show a ticket",
        "A ticket's details and every reply. You see your own tickets; the service desk sees all of them.",
        {"ticket": TICKET},
        ("ticket",),
    ),
    McpTool(
        "reply_ticket",
        "Reply on a ticket",
        "Add a reply to a ticket. The service desk can also resolve it in the same step.",
        {
            "ticket": TICKET,
            "text": described("The reply; the other side is notified"),
            "resolve": described("Service desk only: true to resolve the ticket with this reply", "boolean"),
        },
        ("ticket", "text"),
        read_only=False,
    ),
    McpTool(
        "list_queue",
        "Service desk queue",
        "Service desk only: tickets with priority, owner and whether they are overdue.",
        {"show": described("open (default), mine or all", enum=list(QUEUE_VIEWS))},
    ),
    McpTool(
        "update_ticket_status",
        "Update a ticket's status",
        "Service desk only: take a ticket or hand it to a colleague (in_progress), put it back in the queue "
        "(open), or resolve it with a closing note the requester reads.",
        {
            "ticket": TICKET,
            "status": described("The new status", enum=list(TICKET_STATES)),
            "assignee": described("For in_progress: who on the desk takes it; you if left out"),
            "note": described("For resolved: what fixed it"),
        },
        ("ticket", "status"),
        read_only=False,
    ),
    McpTool(
        "list_incidents",
        "List incidents",
        "Incidents you reported and the latest update on each. Operators can ask for every open incident.",
        {"scope": described("mine (default), or open for every open incident (operators)", enum=list(SCOPES))},
    ),
    McpTool(
        "report_incident",
        "Report an incident",
        "Report an outage, such as VPN down for everyone. Reports of the same problem join one incident, so the "
        "on-call team sees how many people are affected.",
        {"text": described("What is broken and what you see")},
        ("text",),
        read_only=False,
    ),
    McpTool(
        "get_incident",
        "Show an incident",
        "Operators only: an incident's reports and status updates.",
        {"incident": INCIDENT},
        ("incident",),
    ),
    McpTool(
        "update_incident",
        "Update an incident",
        "Operators only: post a status update the reporters see, or resolve the incident.",
        {
            "incident": INCIDENT,
            "text": described("The update the reporters read"),
            "resolve": described("true to resolve the incident with this update", "boolean"),
        },
        ("incident", "text"),
        read_only=False,
    ),
)


def _status(row: Row) -> str:
    if row["status"] == "IN_PROGRESS" and row.get("assignee_id"):
        return f"in progress with {row['assignee_id']}"
    return STATUS_NAMES.get(row["status"], str(row["status"]).lower())


async def _known_tickets(actor: UserContext, ops: Tickets) -> list[str]:
    known = [item["ticket_id"] for item in await ops.my_requests(actor) if item["kind"] == "ticket"]
    if desk.DESK_GROUP in actor.groups:
        known += [row["ticket_id"] for row in await ops.desk_queue(actor, "all")]
    return known


async def ticket_id(arguments: Mapping[str, Any], actor: UserContext, ops: Tickets) -> str:
    given = text_of(arguments, "ticket")
    key = given.lower().removeprefix("tkt-")
    if FULL_ID.match(key):
        return key
    found = sorted(
        {
            known
            for known in await _known_tickets(actor, ops)
            if known.startswith(key) or ticket_reference(known).lower() == f"tkt-{key}"
        }
    )
    if not found:
        raise Clarify(f"I could not find ticket {given}. list_my_tickets shows yours.")
    if len(found) > 1:
        raise Clarify(f"Which ticket? {', '.join(ticket_reference(known) for known in found)}")
    return found[0]


def ticket_text(row: Row) -> str:
    lines = [
        f"{row['reference']}: {row['title']}",
        f"Status: {_status(row)}. Priority {row['priority']}." + (" Overdue." if row.get("overdue") else ""),
    ]
    if row.get("description"):
        lines.append(str(row["description"]))
    replies = row.get("comments") or []
    if replies:
        lines += ["Replies:"] + [f"- {reply['author_id']}: {reply['text']}" for reply in replies]
    return "\n".join(lines)


async def list_my_tickets(arguments: Mapping[str, Any], actor: UserContext, ops: Tickets) -> tuple[str, Row]:
    tickets = [item for item in await ops.my_requests(actor) if item["kind"] == "ticket"]
    if not tickets:
        return "You have no tickets.", {"items": []}
    lines = [f"- {item['id']}: {item['title']} ({item['status']})" for item in tickets]
    return f"You have {plural(len(tickets), 'ticket', 'tickets')}:\n" + "\n".join(lines), {"items": tickets}


async def create_ticket(arguments: Mapping[str, Any], actor: UserContext, ops: Tickets) -> tuple[str, Row]:
    if not may_use("create_ticket", actor.groups):
        raise desk.ForbiddenError("Your account cannot open tickets; ask your manager or the IT helpdesk")
    priority = text_of(arguments, "priority").lower() or "medium"
    if priority not in PRIORITIES:
        raise Clarify(f"How urgent is it: {', '.join(PRIORITIES)}?")
    title = desk.clean_question(str(arguments["title"]))
    made = await ops.create_ticket(actor, title, desk.clean_question(str(arguments["description"])), priority)
    if made.get("ticket_id"):
        reference = ticket_reference(made["ticket_id"])
        return f"Created {reference}: {title}. The service desk picks it up from the queue.", made
    if made["status"] == RunStatus.RUNNING:
        return f"The ticket is being created (run {made['run_id']}); list_my_tickets shows it in a moment.", made
    raise desk.ConflictError(made.get("answer") or "The ticket could not be created")


async def get_ticket(arguments: Mapping[str, Any], actor: UserContext, ops: Tickets) -> tuple[str, Row]:
    row = await ops.ticket(actor, await ticket_id(arguments, actor, ops))
    return ticket_text(row), row


async def reply_ticket(arguments: Mapping[str, Any], actor: UserContext, ops: Tickets) -> tuple[str, Row]:
    key = await ticket_id(arguments, actor, ops)
    resolve = flag(arguments, "resolve")
    if (await ops.ticket(actor, key))["requester_id"] == actor.user_id and not resolve:
        row = await ops.reply_as_requester(actor, key, str(arguments["text"]))
    else:
        row = await ops.desk_reply(actor, key, str(arguments["text"]), resolve)
    return f"{'Resolved' if resolve else 'Replied on'} {row['reference']}. It is {_status(row)}.", row


async def list_queue(arguments: Mapping[str, Any], actor: UserContext, ops: Tickets) -> tuple[str, Row]:
    show = text_of(arguments, "show").lower() or "open"
    rows = await ops.desk_queue(actor, show)
    if not rows:
        return f"Nothing in the {show} view of the queue.", {"items": []}
    lines = [
        f"- {row['reference']} [{row['priority']}] {row['title']}: {_status(row)}"
        + (", overdue" if row["overdue"] else "")
        for row in rows
    ]
    return f"{plural(len(rows), 'ticket', 'tickets')} in the {show} view:\n" + "\n".join(lines), {"items": rows}


async def update_ticket_status(arguments: Mapping[str, Any], actor: UserContext, ops: Tickets) -> tuple[str, Row]:
    status = text_of(arguments, "status").lower().replace(" ", "_").replace("-", "_")
    if status not in TICKET_STATES:
        raise Clarify("Which status: in_progress, open or resolved?")
    if status == "resolved" and not text_of(arguments, "note"):
        raise Clarify("What fixed it? Resolving sends the requester that note.")
    key = await ticket_id(arguments, actor, ops)
    if status == "resolved":
        row = await ops.desk_reply(actor, key, text_of(arguments, "note"), True)
    else:
        assignee = text_of(arguments, "assignee").lower() if status == "in_progress" else None
        row = await ops.assign_ticket(actor, key, assignee)
    return f"{row['reference']} is now {_status(row)}.", row


def incident_reference(incident_id: str) -> str:
    return f"INC-{incident_id[:8]}"


def _operator(actor: UserContext) -> None:
    if not operations.can_operate(actor):
        raise desk.ForbiddenError("Only operators see every incident and post updates")


async def incident_id(arguments: Mapping[str, Any], ops: Incidents) -> str:
    given = text_of(arguments, "incident")
    key = given.lower().removeprefix("inc-")
    if FULL_ID.match(key):
        return key
    found = sorted({row["incident_id"] for row in await ops.open_incidents() if row["incident_id"].startswith(key)})
    if not found:
        raise Clarify(f"I could not find an open incident {given}. list_incidents with scope open shows them.")
    if len(found) > 1:
        raise Clarify(f"Which incident? {', '.join(incident_reference(found_id) for found_id in found)}")
    return found[0]


async def list_incidents(arguments: Mapping[str, Any], actor: UserContext, ops: Incidents) -> tuple[str, Row]:
    scope = text_of(arguments, "scope").lower() or "mine"
    if scope not in SCOPES:
        raise Clarify("Which incidents: mine or open?")
    if scope == "open":
        _operator(actor)
        rows = await ops.open_incidents()
        lines = [
            f"- {incident_reference(row['incident_id'])}: {row['title']} ({row['system']}), "
            f"{plural(row['reporters'], 'reporter', 'reporters')}"
            for row in rows
        ]
        header = f"{plural(len(rows), 'incident is', 'incidents are')} open"
        return header + (":\n" + "\n".join(lines) if rows else "."), {"items": rows}
    rows = await ops.my_incidents(actor)
    if not rows:
        return "You have not reported any incidents.", {"items": []}
    lines = [
        f"- {incident_reference(row['incident_id'])}: {row['title']} ({str(row['status']).lower()})"
        + (f". Latest: {row['latest']['text']}" if row.get("latest") else "")
        for row in rows
    ]
    return "Incidents you reported:\n" + "\n".join(lines), {"items": rows}


async def report_incident(arguments: Mapping[str, Any], actor: UserContext, ops: Incidents) -> tuple[str, Row]:
    result = await ops.report_incident(actor, desk.clean_question(str(arguments["text"])))
    if result is None:
        return "Your report is being filed; list_incidents shows it in a moment.", {"filed": False}
    return incident_message(result), asdict(result)


async def get_incident(arguments: Mapping[str, Any], actor: UserContext, ops: Incidents) -> tuple[str, Row]:
    _operator(actor)
    row = await ops.incident(await incident_id(arguments, ops))
    lines = [
        f"{incident_reference(row['incident_id'])}: {row['title']}",
        f"Status: {str(row['status']).lower()}. System: {row['system']}. "
        f"{plural(row['reporters'], 'person', 'people')} reported it.",
    ]
    if row["updates"]:
        lines += ["Updates:"] + [f"- {update['author_id']}: {update['text']}" for update in row["updates"]]
    lines += ["Reports:"] + [f"- {report['reporter_id']}: {report['text']}" for report in row["reports"]]
    return "\n".join(lines), row


async def update_incident(arguments: Mapping[str, Any], actor: UserContext, ops: Incidents) -> tuple[str, Row]:
    _operator(actor)
    key = await incident_id(arguments, ops)
    resolve = flag(arguments, "resolve")
    row = await ops.update_incident(actor, key, str(arguments["text"]), resolve)
    verb = "Resolved" if resolve else "Posted an update on"
    return f"{verb} {incident_reference(row['incident_id'])}. Its reporters see it in their requests.", row


HANDLERS = {
    "list_my_tickets": list_my_tickets,
    "create_ticket": create_ticket,
    "get_ticket": get_ticket,
    "reply_ticket": reply_ticket,
    "list_queue": list_queue,
    "update_ticket_status": update_ticket_status,
    "list_incidents": list_incidents,
    "report_incident": report_incident,
    "get_incident": get_incident,
    "update_incident": update_incident,
}
