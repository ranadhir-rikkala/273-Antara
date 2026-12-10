from collections.abc import Mapping
from typing import Any

from api.mcp.ports import Governance, Row
from api.mcp.tooling import Clarify, McpTool, described, pick, plural, resolve_person, short, text_of, whole_number
from common.models import UserContext
from governance.inbox import (
    TRAIL_KINDS,
    GovernanceError,
    GovernanceForbiddenError,
    actor_name,
    is_admin,
    sees_all,
    trail_days,
)

STATUSES = ("open", "decided")
CATEGORIES = ("access", "drift")
VERDICTS = ("accept", "dismiss")
CERTIFICATIONS = ("keep", "revoke", "read")
AUDIT_DAYS = 30
AUDIT_SHOWN = 50
AUDIT_KEPT = 200
NEEDS = {
    "recommendation": "a finding id from list_recommendations or list_drift",
    "review": "a review id from list_access_reviews",
    "items": "grant ids from get_access_review, or all",
}
FINDING = described("A finding id (the first 8 characters are enough)")
REVIEW = described("A review id from list_access_reviews (the first 8 characters are enough)")
STATUS = described("open (default) or decided", enum=list(STATUSES))

TOOLS = (
    McpTool(
        "list_recommendations",
        "Governance findings",
        "Findings from the governance agent, such as unused, risky or conflicting access, each with a suggested "
        "fix. Security leads and auditors see all; managers see their reports' access.",
        {"status": STATUS, "category": described("access or drift; both if left out", enum=list(CATEGORIES))},
    ),
    McpTool(
        "decide_recommendation",
        "Decide a finding",
        "Accept a finding to apply its fix, or dismiss it with a reason. Security leads decide any finding; "
        "managers decide findings about their reports. Auditors only read.",
        {
            "recommendation": FINDING,
            "decision": described("accept or dismiss", enum=list(VERDICTS)),
            "note": described("Why; required to dismiss, kept in the audit log"),
        },
        ("recommendation", "decision"),
        read_only=False,
        destructive=True,
        hints={"decision": "accept or dismiss"},
    ),
    McpTool(
        "list_drift",
        "Configuration drift",
        "Where a real system no longer matches Antara, such as a binding on Google Cloud or Kubernetes that nobody "
        "granted. Security leads and auditors only.",
        {"status": STATUS},
    ),
    McpTool(
        "resolve_drift",
        "Resolve drift",
        "Security leads only: apply the fix for a drift finding, for example remove a binding nobody granted.",
        {"recommendation": FINDING, "note": described("Optional note for the audit log")},
        ("recommendation",),
        read_only=False,
        destructive=True,
    ),
    McpTool(
        "run_governance_scan",
        "Run a governance scan",
        "Security leads only: run the governance agent now instead of waiting for its schedule.",
        read_only=False,
    ),
    McpTool(
        "list_access_reviews",
        "Access reviews",
        "Access review campaigns, how far each has got and how many grants wait on you.",
    ),
    McpTool(
        "get_access_review",
        "Show an access review",
        "The grants in one access review, who certifies each, and what was decided.",
        {"review": REVIEW},
        ("review",),
    ),
    McpTool(
        "decide_review_item",
        "Certify access",
        "Keep, revoke or change to read the grants you certify in an access review. Never your own grants.",
        {
            "review": REVIEW,
            "items": described(
                "Grant ids from get_access_review, or all for every grant waiting on you",
                "array",
                items={"type": "string"},
            ),
            "decision": described("keep, revoke or read (change write to read)", enum=list(CERTIFICATIONS)),
            "note": described("Why; required to revoke or change, and the person is told"),
        },
        ("review", "items", "decision"),
        read_only=False,
        destructive=True,
        hints={"decision": "keep, revoke or read"},
    ),
    McpTool(
        "start_access_review",
        "Start an access review",
        "Security leads only: ask each manager to certify their reports' live access by a deadline.",
        {
            "name": described("A short name, for example Q4 finance access"),
            "department": described("Limit it to one department; everyone if left out"),
            "days": described("Days until the deadline; the default if left out", "integer"),
        },
        ("name",),
        read_only=False,
        hints={"name": "the review's name"},
    ),
    McpTool(
        "search_audit",
        "Search the audit trail",
        "Security leads and auditors: who did what, newest first, for governance, reviews, access, approvals "
        "and people changes.",
        {
            "days": described(f"How far back, in days; {AUDIT_DAYS} if left out", "integer"),
            "person": described("Only actions by this person, by name or user id"),
            "kind": described("Only one kind of event", enum=list(TRAIL_KINDS)),
        },
    ),
)


def _finding_line(row: Row) -> str:
    line = f"- {short(row['recommendation_id'])} [{row['severity']}] {row['title']}"
    if row["status"] != "OPEN":
        decider = (
            actor_name(row["decided_by"], {row["decided_by"]: row["decided_by_name"]}) if row["decided_by"] else ""
        )
        return line + f": {str(row['status']).lower()}" + (f" by {decider}" if decider else "")
    return line + f". Suggested: {row['action_label']}" + ("" if row["can_act"] else " (you can only read this)")


def _choose(arguments: Mapping[str, Any], options: tuple[str, ...], key: str, default: str) -> str:
    value = text_of(arguments, key).lower() or default
    if value not in options:
        raise Clarify(f"{key} must be one of {', '.join(options)}.")
    return value


async def _findings(
    arguments: Mapping[str, Any], actor: UserContext, ops: Governance, category: str | None, empty: str
) -> tuple[str, Row]:
    status = _choose(arguments, STATUSES, "status", "open")
    rows = await ops.recommendations(actor, status, category)
    if not rows:
        return empty.format(status=status), {"items": []}
    header = f"{plural(len(rows), f'{status} finding', f'{status} findings')}:\n"
    return header + "\n".join(_finding_line(row) for row in rows), {"items": rows}


async def list_recommendations(arguments: Mapping[str, Any], actor: UserContext, ops: Governance) -> tuple[str, Row]:
    category = text_of(arguments, "category").lower() or None
    if category is not None and category not in CATEGORIES:
        raise Clarify("category must be access or drift.")
    return await _findings(arguments, actor, ops, category, "No {status} findings.")


async def list_drift(arguments: Mapping[str, Any], actor: UserContext, ops: Governance) -> tuple[str, Row]:
    if not sees_all(actor):
        raise GovernanceForbiddenError("Drift findings are for security leads and auditors")
    return await _findings(arguments, actor, ops, "drift", "No {status} drift: the real systems match Antara.")


async def _open_finding(arguments: Mapping[str, Any], actor: UserContext, ops: Governance, category: str | None) -> Row:
    rows = await ops.recommendations(actor, "open", category)
    what = "open drift finding" if category else "open finding"
    chosen = pick(text_of(arguments, "recommendation"), [row["recommendation_id"] for row in rows], what)
    return next(row for row in rows if row["recommendation_id"] == chosen)


async def _accept(row: Row, note: str, actor: UserContext, ops: Governance) -> tuple[str, Row]:
    outcome = await ops.accept_recommendation(actor, row["recommendation_id"], note)
    if outcome["status"] == "FAILED":
        raise GovernanceError(f"The fix for {short(row['recommendation_id'])} failed: {outcome.get('error')}")
    return f"Done: {row['action_label']} for {short(row['recommendation_id'])} ({row['title']}).", outcome


async def decide_recommendation(arguments: Mapping[str, Any], actor: UserContext, ops: Governance) -> tuple[str, Row]:
    verdict = _choose(arguments, VERDICTS, "decision", "")
    row = await _open_finding(arguments, actor, ops, None)
    if verdict == "accept":
        return await _accept(row, text_of(arguments, "note"), actor, ops)
    outcome = await ops.dismiss_recommendation(actor, row["recommendation_id"], text_of(arguments, "note"))
    return f"Dismissed {short(row['recommendation_id'])} ({row['title']}).", outcome


async def resolve_drift(arguments: Mapping[str, Any], actor: UserContext, ops: Governance) -> tuple[str, Row]:
    if not is_admin(actor):
        raise GovernanceForbiddenError("Only security leads resolve drift")
    row = await _open_finding(arguments, actor, ops, "drift")
    return await _accept(row, text_of(arguments, "note"), actor, ops)


async def run_governance_scan(arguments: Mapping[str, Any], actor: UserContext, ops: Governance) -> tuple[str, Row]:
    scan = await ops.governance_scan(actor)
    if scan["status"] == "running":
        return "A governance scan is already running.", scan
    return "The governance agent is scanning now; list_recommendations shows new findings in a minute.", scan


def _headline(review: Row) -> str:
    progress = review["progress"]
    state = f"{str(review['status']).lower()}, due {str(review['deadline'])[:10]}"
    return f"{review['name']} ({state}): {progress['decided']} of {progress['total']} decided"


async def list_access_reviews(arguments: Mapping[str, Any], actor: UserContext, ops: Governance) -> tuple[str, Row]:
    rows = await ops.reviews(actor)
    if not rows:
        return "There are no access reviews.", {"items": []}
    lines = [f"- {short(row['review_id'])} {_headline(row)}, {row['waiting_on_me']} waiting on you" for row in rows]
    return f"{plural(len(rows), 'access review', 'access reviews')}:\n" + "\n".join(lines), {"items": rows}


async def _review_id(arguments: Mapping[str, Any], actor: UserContext, ops: Governance) -> str:
    known = [row["review_id"] for row in await ops.reviews(actor)]
    return pick(text_of(arguments, "review"), known, "access review")


def _item_line(item: Row) -> str:
    line = f"- {short(item['item_id'])}: {item['holder_name']} has {item['role']} on {item['system']}"
    if item["decision"]:
        return line + f", {item['decision']}" + (f" ({item['outcome']})" if item.get("outcome") else "")
    return line + (", waiting on you" if item["can_decide"] else f", waiting on {item['reviewer_name']}")


async def get_access_review(arguments: Mapping[str, Any], actor: UserContext, ops: Governance) -> tuple[str, Row]:
    view = await ops.review(actor, await _review_id(arguments, actor, ops))
    return "\n".join([_headline(view["review"]), *(_item_line(item) for item in view["items"])]), view


def _given_items(arguments: Mapping[str, Any]) -> list[str]:
    value = arguments["items"]
    given = value if isinstance(value, list) else str(value).split(",")
    return [str(item).strip() for item in given if str(item).strip()]


async def decide_review_item(arguments: Mapping[str, Any], actor: UserContext, ops: Governance) -> tuple[str, Row]:
    decision = _choose(arguments, CERTIFICATIONS, "decision", "")
    review_id = await _review_id(arguments, actor, ops)
    items = (await ops.review(actor, review_id))["items"]
    given = _given_items(arguments)
    if [item.lower() for item in given] == ["all"]:
        chosen = [item["item_id"] for item in items if item["can_decide"] and not item["decision"]]
    else:
        chosen = [pick(item, [entry["item_id"] for entry in items], "grant in this review") for item in given]
    if not chosen:
        raise Clarify("Nothing in this review is waiting on you.")
    result = await ops.decide_review(actor, review_id, chosen, decision, text_of(arguments, "note"))
    lines = [f"- {short(change['item_id'])}: {change['outcome']}" for change in result["results"]]
    text = f"Recorded {decision} on {plural(result['decided'], 'grant', 'grants')}."
    return "\n".join([text, *lines]), result


async def start_access_review(arguments: Mapping[str, Any], actor: UserContext, ops: Governance) -> tuple[str, Row]:
    days = whole_number(arguments, "days", 0) or None
    started = await ops.start_review(actor, text_of(arguments, "name"), text_of(arguments, "department") or None, days)
    return (
        f"Started review {short(started['review_id'])} of {plural(started['items'], 'grant', 'grants')}, due "
        f"{started['deadline'][:10]}. Each reviewer has been told.",
        started,
    )


async def search_audit(arguments: Mapping[str, Any], actor: UserContext, ops: Governance) -> tuple[str, Row]:
    days = trail_days(whole_number(arguments, "days", AUDIT_DAYS))
    kind = text_of(arguments, "kind").lower() or None
    person = text_of(arguments, "person")
    who = resolve_person(person, await ops.people()).user_id if person else None
    rows = await ops.audit_trail(actor, days, who, kind)
    if not rows:
        return f"No audit events in the last {plural(days, 'day', 'days')}.", {"items": [], "total": 0}
    lines = [
        f"- {str(row['created_at'])[:16].replace('T', ' ')} {row['actor_name']}: {row['event']}"
        + (f" ({row['about']})" if row.get("about") else "")
        for row in rows[:AUDIT_SHOWN]
    ]
    shown = f", newest {AUDIT_SHOWN} shown" if len(rows) > AUDIT_SHOWN else ""
    header = f"{plural(len(rows), 'audit event', 'audit events')} in the last {plural(days, 'day', 'days')}{shown}:"
    return "\n".join([header, *lines]), {"items": rows[:AUDIT_KEPT], "total": len(rows)}


HANDLERS = {
    "list_recommendations": list_recommendations,
    "decide_recommendation": decide_recommendation,
    "list_drift": list_drift,
    "resolve_drift": resolve_drift,
    "run_governance_scan": run_governance_scan,
    "list_access_reviews": list_access_reviews,
    "get_access_review": get_access_review,
    "decide_review_item": decide_review_item,
    "start_access_review": start_access_review,
    "search_audit": search_audit,
}
