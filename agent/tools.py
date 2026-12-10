import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from agent.ports import ToolWorkspace
from common.models import ToolRequest


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    parameters: dict[str, Any]
    allowed_groups: frozenset[str]
    requires_approval: bool
    clarify: dict[str, str] = field(default_factory=dict)
    defaults: dict[str, Any] = field(default_factory=dict)
    needs_description: bool = False
    extract: dict[str, re.Pattern[str]] = field(default_factory=dict)
    justification: str | None = None
    stated: frozenset[str] = frozenset()
    synonyms: dict[str, tuple[str, ...]] = field(default_factory=dict)
    uses_catalog: bool = False


TICKET_REFERENCE = re.compile(
    r"\b((?:tkt-)?[0-9a-f]{8}(?:-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})?)\b", re.IGNORECASE
)
TICKET_KEY = re.compile(r"^(?:tkt-)?([0-9a-f]{8}(?:-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})?)$")

ACCESS_TARGET = re.compile(r"access to (?:the |our )?(.+?)(?:\s+(?:for|so|because|since|to)\b|[.,?!]|$)", re.IGNORECASE)

FILLER_WORDS = frozenset(
    {
        "please",
        "can",
        "could",
        "you",
        "i",
        "we",
        "need",
        "want",
        "would",
        "like",
        "to",
        "create",
        "open",
        "file",
        "make",
        "raise",
        "log",
        "a",
        "an",
        "the",
        "new",
        "for",
        "me",
        "my",
        "ticket",
        "tickets",
        "help",
    }
)
MIN_DESCRIPTION_WORDS = 3


async def _create_ticket(workspace: ToolWorkspace, request: ToolRequest) -> dict[str, Any]:
    args = request.call.arguments
    return await workspace.tickets.create(
        args["title"], args["description"], args.get("priority", "medium"), request.user.user_id
    )


async def _get_ticket_status(workspace: ToolWorkspace, request: ToolRequest) -> dict[str, Any]:
    key = TICKET_KEY.match(str(request.call.arguments["ticket_id"]).strip().lower())
    if key is None:
        return {"found": False}
    ticket = await workspace.tickets.find_for_requester(key.group(1), request.user.user_id)
    if ticket is None:
        return {"found": False}
    return {"found": True, **ticket}


def granted_lease(policy: dict[str, int], role: str, requested: int | None) -> int:
    allowed = policy.get(role, min(policy.values()))
    return min(allowed, requested) if requested and requested > 0 else allowed


async def _request_access(workspace: ToolWorkspace, request: ToolRequest) -> dict[str, Any]:
    args = request.call.arguments
    lease = granted_lease(workspace.lease_seconds, args["role"], args.get("lease_seconds"))
    grant_id = await workspace.grants.grant(request.run_id, request.user.user_id, args["system"], args["role"], lease)
    return {
        "grant_id": grant_id,
        "system": args["system"],
        "role": args["role"],
        "status": "GRANTED",
        "lease_seconds": lease,
    }


Handler = Callable[[ToolWorkspace, ToolRequest], Awaitable[dict[str, Any]]]

_EVERYONE = frozenset({"employees", "contractors", "managers"})

REGISTRY: dict[str, ToolSpec] = {
    spec.name: spec
    for spec in [
        ToolSpec(
            name="create_ticket",
            description=(
                "Report a problem that IT must fix, such as broken hardware or software. "
                "Never use it to request access."
            ),
            parameters={
                "type": "object",
                "properties": {
                    "title": {"type": "string"},
                    "description": {"type": "string"},
                    "priority": {"type": "string", "enum": ["low", "medium", "high"]},
                },
                "required": ["title", "description"],
            },
            allowed_groups=_EVERYONE,
            requires_approval=False,
            clarify={
                "title": "What is the problem? Describe what is broken and since when.",
                "description": "What is the problem? Describe what is broken and since when.",
            },
            defaults={"priority": "medium"},
            needs_description=True,
        ),
        ToolSpec(
            name="get_ticket_status",
            description="Look up the status of one of the current user's tickets.",
            parameters={
                "type": "object",
                "properties": {"ticket_id": {"type": "string"}},
                "required": ["ticket_id"],
            },
            allowed_groups=_EVERYONE,
            requires_approval=False,
            extract={"ticket_id": TICKET_REFERENCE},
            clarify={"ticket_id": "What is the ticket ID? It looks like TKT-1a2b3c4d."},
        ),
        ToolSpec(
            name="request_access",
            description=(
                "Request access to an internal system, database or tool. "
                "Use it whenever the user asks for access. A manager approves it."
            ),
            parameters={
                "type": "object",
                "properties": {
                    "system": {"type": "string"},
                    "role": {"type": "string", "enum": ["read", "write"]},
                    "reason": {"type": "string"},
                },
                "required": ["system", "role"],
            },
            allowed_groups=frozenset({"employees", "managers"}),
            requires_approval=True,
            extract={"system": ACCESS_TARGET},
            justification="reason",
            clarify={
                "system": "Which system do you need access to?",
                "role": "Which access level do you need: read or write?",
            },
            stated=frozenset({"role"}),
            synonyms={"read": ("read-only", "readonly", "view"), "write": ("edit", "modify", "upload")},
            uses_catalog=True,
        ),
    ]
}

HANDLERS: dict[str, Handler] = {
    "create_ticket": _create_ticket,
    "get_ticket_status": _get_ticket_status,
    "request_access": _request_access,
}


def schemas(names: list[str] | None = None) -> list[dict[str, Any]]:
    return [
        {
            "type": "function",
            "function": {"name": spec.name, "description": spec.description, "parameters": spec.parameters},
        }
        for spec in REGISTRY.values()
        if names is None or spec.name in names
    ]


def may_use(tool: str, groups: list[str]) -> bool:
    spec = REGISTRY.get(tool)
    return spec is not None and bool(spec.allowed_groups.intersection(groups))


def describes_problem(question: str) -> bool:
    words = re.findall(r"[a-z']+", question.lower())
    return sum(1 for word in words if word not in FILLER_WORDS) >= MIN_DESCRIPTION_WORDS


def genai_tool(name: str, call_id: str) -> dict[str, str]:
    return {
        "gen_ai.operation.name": "execute_tool",
        "gen_ai.tool.name": name,
        "gen_ai.tool.type": "function",
        "gen_ai.tool.call.id": call_id,
    }


def inferred_choice(text: str, choices: Any, synonyms: dict[str, tuple[str, ...]]) -> str | None:
    lowered = text.lower()
    for choice in choices:
        if any(re.search(rf"\b{re.escape(word)}\b", lowered) for word in (choice, *synonyms.get(choice, ()))):
            return choice
    return None


def prepare_arguments(spec: ToolSpec, arguments: Any, question: str) -> tuple[dict[str, Any], list[str]]:
    raw = arguments if isinstance(arguments, dict) else {}
    args = {key: value.strip() if isinstance(value, str) else value for key, value in raw.items()}
    for name in spec.stated:
        args.pop(name, None)
    for name, schema in spec.parameters["properties"].items():
        choices = schema.get("enum")
        if not choices or args.get(name) in choices:
            continue
        inferred = inferred_choice(question, choices, spec.synonyms)
        if inferred is not None:
            args[name] = inferred
        elif name in spec.defaults:
            args[name] = spec.defaults[name]
        else:
            args.pop(name, None)
    for name, pattern in spec.extract.items():
        found = pattern.search(question)
        if found:
            args[name] = found.group(1).strip()
    if spec.justification and not str(args.get(spec.justification, "")).strip():
        args[spec.justification] = question.strip()
    missing = [name for name in spec.parameters.get("required", []) if not str(args.get(name, "")).strip()]
    if spec.needs_description and not describes_problem(question) and "description" not in missing:
        missing.append("description")
    return args, missing


def clarifying_question(spec: ToolSpec, missing: list[str]) -> str:
    prompts = dict.fromkeys(spec.clarify.get(name, f"Please tell me the {name}.") for name in missing)
    return " ".join(prompts)
