from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from typing import Any

from agent.routing import match_resource
from api.access.services import AccessError
from api.mcp.ports import Operations, Row
from common.models import DirectoryEntry, Resource, UserContext

PROTOCOL_VERSIONS = ("2025-06-18", "2025-03-26", "2024-11-05")
SERVER = {"name": "antara", "title": "Antara access and helpdesk", "version": "1.0.0"}
INSTRUCTIONS = (
    "Antara grants, changes, removes and verifies time-limited access to real systems for the signed-in person. "
    "Every action follows the company's approval rules and is audited. Ask the user for any missing detail."
)
ROLES = ("read", "write")
APPROVE = frozenset({"approve", "approved", "yes"})
DENY = frozenset({"deny", "denied", "no", "reject"})
NEEDS = {
    "query": "a name, title or department",
    "resource": "a resource id or name from list_resources",
    "role": "read or write",
    "reason": "why it is needed; the approver reads it",
    "approval_id": "from list_approvals",
    "decision": "approve or deny",
}
GROUP_NAMES = {"security-leads": "a security lead", "managers": "a manager"}
INVALID_REQUEST, METHOD_NOT_FOUND, INVALID_PARAMS = -32600, -32601, -32602


class Clarify(Exception):
    pass


Handler = Callable[[Mapping[str, Any], UserContext, Operations], Awaitable[tuple[str, Row]]]


def _text(value: str, kind: str = "string", **extra: Any) -> dict[str, Any]:
    return {"type": kind, "description": value, **extra}


PERSON = _text("A person's name or user id; leave out for yourself")
RESOURCE = _text("A resource id, name or alias, for example finance-ledger")
REASON = _text("Why, in a sentence; the approver and the person read it")
GRANT_ID = _text("The grant id from get_access or who_has_access")


@dataclass(frozen=True)
class McpTool:
    name: str
    title: str
    description: str
    properties: dict[str, Any] = field(default_factory=dict)
    required: tuple[str, ...] = ()
    read_only: bool = True
    destructive: bool = False

    def describe(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "title": self.title,
            "description": self.description,
            "inputSchema": {"type": "object", "properties": self.properties, "required": list(self.required)},
            "annotations": {"readOnlyHint": self.read_only, "destructiveHint": self.destructive, "title": self.title},
        }


TOOLS = (
    McpTool("whoami", "Who am I", "Your name, title, department, roles and manager."),
    McpTool(
        "find_people",
        "Find people",
        "Search the company directory by name, title or department.",
        {"query": _text("Part of a name, title or department")},
        ("query",),
    ),
    McpTool(
        "list_resources",
        "List resources",
        "Systems you can ask for, their risk, and whether access is real (on Google Cloud or Kubernetes).",
        {"kind": _text("Optional kind filter, for example storage or data")},
    ),
    McpTool(
        "get_access", "Show access", "A person's live access grants; yours if no person is given.", {"person": PERSON}
    ),
    McpTool(
        "who_has_access",
        "Who has access",
        "Everyone holding live access to a resource.",
        {"resource": RESOURCE},
        ("resource",),
    ),
    McpTool(
        "request_access",
        "Request access",
        "Ask for read or write access for yourself or, as their manager or a security lead, for someone else. "
        "It is routed for approval, or approved at once when you are the approver or a policy allows it.",
        {"resource": RESOURCE, "role": _text("read or write", enum=list(ROLES)), "reason": REASON, "person": PERSON},
        ("resource", "role", "reason"),
        read_only=False,
    ),
    McpTool(
        "change_access",
        "Change access",
        "Switch a live grant to another role. The new role is requested first; the old grant ends once it is granted.",
        {
            "grant_id": GRANT_ID,
            "person": PERSON,
            "resource": RESOURCE,
            "role": _text("The new role", enum=list(ROLES)),
            "reason": REASON,
        },
        ("role", "reason"),
        read_only=False,
    ),
    McpTool(
        "remove_access",
        "Remove access",
        "End a live grant now and remove the binding on the real system.",
        {
            "grant_id": GRANT_ID,
            "person": PERSON,
            "resource": RESOURCE,
            "role": _text("Which role, if they hold both", enum=list(ROLES)),
            "reason": REASON,
        },
        ("reason",),
        read_only=False,
        destructive=True,
    ),
    McpTool(
        "verify_access",
        "Verify access",
        "Ask the real system, right now, whether a grant gives access.",
        {"grant_id": GRANT_ID, "person": PERSON, "resource": RESOURCE, "role": _text("Which role", enum=list(ROLES))},
    ),
    McpTool("list_approvals", "List approvals", "Access requests waiting for your decision."),
    McpTool(
        "decide_approval",
        "Decide an approval",
        "Approve or deny an access request routed to you.",
        {
            "approval_id": _text("The approval id from list_approvals"),
            "decision": _text("approve or deny", enum=["approve", "deny"]),
            "comment": _text("Optional note for the requester"),
        },
        ("approval_id", "decision"),
        read_only=False,
    ),
)
BY_NAME = {tool.name: tool for tool in TOOLS}


def _first(name: str) -> str:
    return name.split()[0]


def _until(moment: str | None) -> str:
    return f"until {moment[:10]} {moment[11:16]} UTC" if moment else "with no end date"


def _plural(count: int, one: str, many: str) -> str:
    return f"{count} {one if count == 1 else many}"


def resolve_person(query: str, people: list[DirectoryEntry]) -> DirectoryEntry:
    text = query.strip().lower()
    exact = [entry for entry in people if text in (entry.user_id.lower(), entry.display_name.lower())]
    found = exact or [entry for entry in people if text in entry.user_id.lower() or text in entry.display_name.lower()]
    if not found:
        raise Clarify(f"I could not find {query} in the directory.")
    if len(found) > 1:
        raise Clarify(f"Which {query}? " + ", ".join(f"{entry.display_name} ({entry.user_id})" for entry in found))
    return found[0]


def resolve_resource(query: str, resources: list[Resource]) -> Resource:
    text = query.strip().lower()
    exact = next((item for item in resources if item.resource_id == text), None) or match_resource(text, resources)
    if exact:
        return exact
    found = [
        item
        for item in resources
        if any(text in alias.lower() for alias in (item.resource_id, item.name, *item.aliases))
    ]
    if len(found) == 1:
        return found[0]
    if found:
        raise Clarify(f"Which {query}? " + ", ".join(item.resource_id for item in found))
    raise Clarify(f"I could not find {query}. Resources: " + ", ".join(item.resource_id for item in resources))


async def _person(arguments: Mapping[str, Any], actor: UserContext, ops: Operations) -> DirectoryEntry:
    people = await ops.people()
    query = str(arguments.get("person") or "").strip()
    if query:
        return resolve_person(query, people)
    return next(
        (entry for entry in people if entry.user_id == actor.user_id), DirectoryEntry(actor.user_id, actor.user_id)
    )


async def _locate(arguments: Mapping[str, Any], actor: UserContext, ops: Operations, by_role: bool) -> Row:
    if arguments.get("grant_id"):
        return {"grant_id": str(arguments["grant_id"])}
    if not arguments.get("resource"):
        raise Clarify("Which access? Give a grant_id, or a resource (and a person if not you).")
    resource = resolve_resource(str(arguments["resource"]), await ops.resources())
    person = await _person(arguments, actor, ops)
    view = await ops.person_access(actor, person.user_id)
    name = _first(view["person"]["display_name"])
    held = [grant for grant in view["grants"] if grant["resource_id"] == resource.resource_id]
    if by_role and arguments.get("role"):
        held = [grant for grant in held if grant["role"] == arguments["role"]]
    if not held:
        raise Clarify(f"{name} has no live access to {resource.name}.")
    if len(held) > 1:
        options = ", ".join(f"{grant['role']} ({grant['grant_id']})" for grant in held)
        raise Clarify(f"{name} has {len(held)} grants on {resource.name}: {options}. Which role?")
    return held[0]


def _role(arguments: Mapping[str, Any]) -> str:
    role = str(arguments["role"]).strip().lower()
    if role not in ROLES:
        raise Clarify(f"Read or write access? {role} is not a role here.")
    return role


async def _waiting_for(outcome: Row, ops: Operations) -> str:
    if outcome.get("approver_id"):
        people = {entry.user_id: entry.display_name for entry in await ops.people()}
        return people.get(outcome["approver_id"], outcome["approver_id"])
    group = outcome.get("approver_group") or "managers"
    return GROUP_NAMES.get(group, f"someone in {group}")


async def _outcome_text(outcome: Row, role: str, what: str, who: str, ops: Operations) -> str:
    status = outcome["status"]
    if status == "approved":
        return f"Done: {role} access to {what} for {who} is approved."
    if status == "pending":
        return f"Requested {role} access to {what} for {who}. Waiting for {await _waiting_for(outcome, ops)}."
    if status == "started":
        return f"Requested {role} access to {what} for {who}. It is being routed now; check get_access in a minute."
    return f"The request for {role} access to {what} for {who} was {status}."


async def whoami(arguments: Mapping[str, Any], actor: UserContext, ops: Operations) -> tuple[str, Row]:
    people = {entry.user_id: entry for entry in await ops.people()}
    me = people.get(actor.user_id, DirectoryEntry(actor.user_id, actor.user_id))
    manager = people.get(me.manager_id or "")
    text = (
        f"You are {me.display_name} ({me.user_id}), {me.title} in {me.department}. Roles: {', '.join(actor.groups)}."
        + (f" Manager: {manager.display_name}." if manager else "")
    )
    return text, {"user_id": me.user_id, "display_name": me.display_name, "groups": list(actor.groups)}


async def find_people(arguments: Mapping[str, Any], actor: UserContext, ops: Operations) -> tuple[str, Row]:
    query = str(arguments["query"]).strip().lower()
    found = [
        entry
        for entry in await ops.people()
        if any(
            query in (value or "").lower()
            for value in (entry.user_id, entry.display_name, entry.title, entry.department)
        )
    ]
    items = [
        {"user_id": e.user_id, "display_name": e.display_name, "title": e.title, "department": e.department}
        for e in found
    ]
    if not found:
        return f"Nobody matches {arguments['query']}.", {"items": []}
    lines = [f"- {e.display_name} ({e.user_id}), {e.title}, {e.department}" for e in found]
    return f"{_plural(len(found), 'person matches', 'people match')} {arguments['query']}:\n" + "\n".join(lines), {
        "items": items
    }


async def list_resources(arguments: Mapping[str, Any], actor: UserContext, ops: Operations) -> tuple[str, Row]:
    kind = str(arguments.get("kind") or "").strip().lower()
    chosen = [item for item in await ops.resources() if not kind or item.kind == kind]
    lines = [
        f"- {item.resource_id}: {item.name}, {item.risk} risk, "
        + (f"live on {item.connector}" if item.connector != "simulated" else "simulated")
        for item in chosen
    ]
    items = [
        {"resource_id": i.resource_id, "name": i.name, "kind": i.kind, "risk": i.risk, "connector": i.connector}
        for i in chosen
    ]
    return "\n".join(lines), {"items": items}


async def get_access(arguments: Mapping[str, Any], actor: UserContext, ops: Operations) -> tuple[str, Row]:
    person = await _person(arguments, actor, ops)
    view = await ops.person_access(actor, person.user_id)
    name, grants = _first(view["person"]["display_name"]), view["grants"]
    if not grants:
        return f"{name} has no live access grants.", view
    lines = [
        f"- {grant['role']} on {grant['system']}, "
        + (f"real on {grant['connector']}" if grant["live_system"] else "simulated")
        + f", {_until(grant['expires_at'])} (grant {grant['grant_id']})"
        for grant in grants
    ]
    return f"{name} has {_plural(len(grants), 'live access grant', 'live access grants')}:\n" + "\n".join(lines), view


async def who_has_access(arguments: Mapping[str, Any], actor: UserContext, ops: Operations) -> tuple[str, Row]:
    resource = resolve_resource(str(arguments["resource"]), await ops.resources())
    view = await ops.resource_access(actor, resource.resource_id)
    holders = view["holders"]
    if not holders:
        return f"Nobody holds {resource.name} right now.", view
    lines = [f"- {grant['display_name']}: {grant['role']} (grant {grant['grant_id']})" for grant in holders]
    return f"{_plural(len(holders), 'person holds', 'people hold')} {resource.name}:\n" + "\n".join(lines), view


async def request_access(arguments: Mapping[str, Any], actor: UserContext, ops: Operations) -> tuple[str, Row]:
    resource = resolve_resource(str(arguments["resource"]), await ops.resources())
    role = _role(arguments)
    person = await _person(arguments, actor, ops)
    outcome = await ops.request(actor, person.user_id, resource.resource_id, role, str(arguments["reason"]))
    return await _outcome_text(outcome, role, resource.name, person.display_name, ops), outcome


async def change_access(arguments: Mapping[str, Any], actor: UserContext, ops: Operations) -> tuple[str, Row]:
    role = _role(arguments)
    grant = await _locate(arguments, actor, ops, by_role=False)
    outcome = await ops.change(actor, grant["grant_id"], role, str(arguments["reason"]))
    what, who = grant.get("system", "the resource"), grant.get("display_name", "them")
    tail = " The old access was removed." if outcome.get("old_removed") else " The old access stays until then."
    return await _outcome_text(outcome, role, what, who, ops) + tail, outcome


async def remove_access(arguments: Mapping[str, Any], actor: UserContext, ops: Operations) -> tuple[str, Row]:
    grant = await _locate(arguments, actor, ops, by_role=True)
    outcome = await ops.revoke(actor, grant["grant_id"], str(arguments["reason"]))
    return f"Removed access to {outcome['system']} (grant {grant['grant_id']}).", outcome


async def verify_access(arguments: Mapping[str, Any], actor: UserContext, ops: Operations) -> tuple[str, Row]:
    grant = await _locate(arguments, actor, ops, by_role=True)
    result = await ops.verify(actor, grant["grant_id"])
    verdict = "confirms grant {} is live right now." if result["live"] else "says grant {} gives no access right now."
    return f"{result['connector']} {verdict.format(grant['grant_id'])}", result


async def list_approvals(arguments: Mapping[str, Any], actor: UserContext, ops: Operations) -> tuple[str, Row]:
    items = await ops.approvals(actor)
    if not items:
        return "Nothing is waiting for you.", {"items": []}
    lines = [
        f"- {item['approval_id']}: {item['requester_id']} wants {item['role']} on {item['target']} "
        f"({item['risk']} risk)"
        for item in items
    ]
    header = f"{_plural(len(items), 'approval is', 'approvals are')} waiting for you:\n"
    return header + "\n".join(lines), {"items": items}


async def decide_approval(arguments: Mapping[str, Any], actor: UserContext, ops: Operations) -> tuple[str, Row]:
    decision = str(arguments["decision"]).strip().lower()
    if decision not in APPROVE | DENY:
        raise Clarify("Approve or deny?")
    approval_id = str(arguments["approval_id"])
    outcome = await ops.decide(actor, approval_id, decision in APPROVE, str(arguments.get("comment") or ""))
    return f"Approval {approval_id} is {outcome['status']}.", outcome


HANDLERS: dict[str, Handler] = {
    "whoami": whoami,
    "find_people": find_people,
    "list_resources": list_resources,
    "get_access": get_access,
    "who_has_access": who_has_access,
    "request_access": request_access,
    "change_access": change_access,
    "remove_access": remove_access,
    "verify_access": verify_access,
    "list_approvals": list_approvals,
    "decide_approval": decide_approval,
}


def _problem(text: str) -> dict[str, Any]:
    return {"content": [{"type": "text", "text": text}], "isError": True}


async def call_tool(name: str, arguments: Mapping[str, Any], actor: UserContext, ops: Operations) -> dict[str, Any]:
    missing = [key for key in BY_NAME[name].required if not str(arguments.get(key) or "").strip()]
    if missing:
        return _problem("Before I do that I need: " + ", ".join(f"{key} ({NEEDS[key]})" for key in missing) + ".")
    try:
        text, data = await HANDLERS[name](arguments, actor, ops)
    except (Clarify, AccessError) as problem:
        return _problem(str(problem))
    return {"content": [{"type": "text", "text": text}], "structuredContent": data, "isError": False}


def _reply(request_id: Any, result: Any) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": request_id, "result": result}


def _error(request_id: Any, code: int, message: str) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": request_id, "error": {"code": code, "message": message}}


async def handle(message: Any, actor: UserContext, ops: Operations) -> dict[str, Any] | None:
    if not isinstance(message, dict) or message.get("jsonrpc") != "2.0" or "method" not in message:
        return _error(message.get("id") if isinstance(message, dict) else None, INVALID_REQUEST, "Invalid request")
    request_id, method, params = message.get("id"), message["method"], message.get("params") or {}
    if request_id is None:
        return None
    if method == "initialize":
        asked = params.get("protocolVersion")
        version = asked if asked in PROTOCOL_VERSIONS else PROTOCOL_VERSIONS[0]
        capabilities = {"tools": {"listChanged": False}}
        result = {"protocolVersion": version, "capabilities": capabilities, "serverInfo": SERVER}
        return _reply(request_id, {**result, "instructions": INSTRUCTIONS})
    if method == "ping":
        return _reply(request_id, {})
    if method == "tools/list":
        return _reply(request_id, {"tools": [tool.describe() for tool in TOOLS]})
    if method == "tools/call":
        name = params.get("name")
        if name not in BY_NAME:
            return _error(request_id, INVALID_PARAMS, f"Unknown tool: {name}")
        return _reply(request_id, await call_tool(name, params.get("arguments") or {}, actor, ops))
    return _error(request_id, METHOD_NOT_FOUND, f"Method not found: {method}")
