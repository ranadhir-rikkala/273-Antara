from collections.abc import Mapping
from typing import Any

from api.mcp.ports import Delegation, Row, Tickets
from api.mcp.tooling import Clarify, McpTool, described, plural, resolve_person, text_of
from common.models import UserContext

NEEDS = {"days": "how many days, 1 to 30"}

TOOLS = (
    McpTool(
        "approval_history",
        "Approval history",
        "Your access requests and how each was decided: who approved or denied it, and whether it is still active.",
    ),
    McpTool(
        "get_delegation",
        "Show approval handover",
        "Who you handed your approvals to while away, and whose approvals you hold.",
    ),
    McpTool(
        "delegate_approvals",
        "Hand over approvals",
        "Out of office: hand your approvals to another approver for 1 to 30 days. Their decisions are recorded as "
        "made on your behalf, and they are told.",
        {
            "person": described("Who takes them, by name or user id; they must approve what you approve"),
            "days": described("How many days, 1 to 30", "integer"),
            "reason": described("Optional note for them, for example Annual leave"),
        },
        ("person", "days"),
        read_only=False,
    ),
    McpTool(
        "end_delegation",
        "End approval handover",
        "Take your approvals back before the handover ends.",
        read_only=False,
    ),
)


async def approval_history(arguments: Mapping[str, Any], actor: UserContext, ops: Tickets) -> tuple[str, Row]:
    items = [item for item in await ops.my_requests(actor) if item["kind"] == "access"]
    if not items:
        return "You have not asked for any access.", {"items": []}
    lines = [
        f"- {item['title']}: {item['status']}"
        + (f" until {item['expires_at'][:10]}" if item.get("expires_at") else "")
        + (f". Note: {item['note']}" if item.get("note") else "")
        for item in items
    ]
    return f"{plural(len(items), 'access request', 'access requests')}:\n" + "\n".join(lines), {"items": items}


async def get_delegation(arguments: Mapping[str, Any], actor: UserContext, ops: Delegation) -> tuple[str, Row]:
    view = await ops.delegation(actor)
    current = view["delegation"]
    lines = [
        f"Your approvals go to {current['delegate_name']} until {str(current['ends_at'])[:10]}."
        if current
        else "You have not handed your approvals to anyone."
    ]
    lines += [f"You hold {entry['delegator_name']}'s approvals." for entry in view["acting_for"]]
    return " ".join(lines), view


def _days(arguments: Mapping[str, Any]) -> int:
    try:
        return int(str(arguments["days"]).strip())
    except ValueError as error:
        raise Clarify("For how many days? Give a whole number from 1 to 30.") from error


async def delegate_approvals(arguments: Mapping[str, Any], actor: UserContext, ops: Delegation) -> tuple[str, Row]:
    days = _days(arguments)
    delegate = resolve_person(text_of(arguments, "person"), await ops.people())
    handed = await ops.hand_over(actor, delegate.user_id, days, text_of(arguments, "reason"))
    return (
        f"Your approvals go to {handed['delegate_name']} for {plural(days, 'day', 'days')}. "
        "end_delegation takes them back sooner.",
        handed,
    )


async def end_delegation(arguments: Mapping[str, Any], actor: UserContext, ops: Delegation) -> tuple[str, Row]:
    ended = await ops.end_hand_over(actor)
    text = "Your approvals come back to you now." if ended else "You had not handed your approvals to anyone."
    return text, {"ended": ended}


HANDLERS = {
    "approval_history": approval_history,
    "get_delegation": get_delegation,
    "delegate_approvals": delegate_approvals,
    "end_delegation": end_delegation,
}
