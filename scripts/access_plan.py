from collections import Counter
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

GRANT, WAIT, MIDWAY = "grant", "wait", "midway"
UPTO = {GRANT: 99, WAIT: 0, MIDWAY: 1}
DONE, REQUEST, DECIDE, LEAVE, PAUSE = "done", "request", "decide", "leave", "pause"
SECURITY_LEADS = ("priya", "dave")
DAY = 86400
LEASES = {"read": 30 * DAY, "write": 7 * DAY}
OPEN_STEPS = frozenset({"PENDING", "WAITING"})
CLOSED_STEPS = frozenset({"DENIED", "EXPIRED", "CANCELLED"})
REVIEW = {"name": "Q4 Finance access review", "department": "Finance", "days": 14, "auto_revoke": False}
Row = Mapping[str, Any]


@dataclass(frozen=True)
class Ask:
    persona: str
    resource_id: str
    role: str
    goal: str
    reason: str
    note: str = ""
    lease_days: float | None = None

    @property
    def lease_seconds(self) -> int:
        return int(self.lease_days * DAY) if self.lease_days else LEASES[self.role]

    @property
    def upto(self) -> int:
        return UPTO[self.goal]


@dataclass(frozen=True)
class Action:
    kind: str
    text: str = ""
    approval_id: str = ""
    approver: str = ""
    position: int = 0


PLAN: tuple[Ask, ...] = (
    Ask("alice", "k8s-northwind-apps", "read", GRANT, "Watching the checkout pods during the release"),
    Ask("alice", "eng-artifacts", "read", GRANT, "Pulling the signed build to test locally"),
    Ask("alice", "prod-db", "read", GRANT, "Debugging a customer billing mismatch", "Read only, fine"),
    Ask("erin", "prod-db", "write", GRANT, "Backfilling the customer plan column", "Go ahead, one week"),
    Ask("erin", "k8s-northwind-apps", "write", GRANT, "Rolling out the payments hotfix", "Approved for the hotfix"),
    Ask("omar", "payments-events", "write", GRANT, "Replaying failed payment events", "Approved for the replay"),
    Ask("omar", "vm-bastion", "read", GRANT, "On-call access to the private network", "On call this week, approved"),
    Ask("leo", "vm-build-runner", "read", GRANT, "Investigating a flaky integration build", "Two days", 2),
    Ask("frank", "finance-ledger", "write", GRANT, "Booking the Q4 close adjustments", "Approved for the close"),
    Ask("frank", "payroll-db", "read", GRANT, "Reconciling payroll accruals for Q4", "Approved for the close"),
    Ask("grace", "finance-reports", "write", GRANT, "Publishing the Q4 close workbook", "Approved"),
    Ask("owen", "finance-reports", "read", GRANT, "Reading the close workbook for vendor accruals"),
    Ask("zoe", "analytics-sandbox", "write", GRANT, "Loading the new signup funnel table", "Approved"),
    Ask("leo", "prod-db", "read", WAIT, "Checking slow customer queries from support"),
    Ask("owen", "finance-ledger", "read", MIDWAY, "Matching vendor invoices to ledger entries", "Fine by me"),
    Ask("frank", "finance-reports", "write", WAIT, "Adding the Q4 variance tab to the workbook"),
    Ask("ivan", "payroll-db", "write", WAIT, "Correcting the December bonus run"),
)


def title(name: str, role: str) -> str:
    return f"{role.capitalize()} access to {name}"


def holds(grants: Sequence[Row], name: str, role: str) -> bool:
    return any(grant["system"] == name and grant["role"] == role for grant in grants)


def steps(item: Row) -> list[Row]:
    return list((item.get("chain") or {}).get("steps") or [])


def waiting(item: Row, name: str, role: str) -> bool:
    found = steps(item)
    return (
        item.get("kind") == "access"
        and item.get("title") == title(name, role)
        and any(step["status"] in OPEN_STEPS for step in found)
        and not any(step["status"] in CLOSED_STEPS for step in found)
    )


def decider(step: Row, item: Row, persona: str) -> str:
    if step["approver_id"]:
        return str(step["approver_id"])
    busy = {persona} | {
        person for other in steps(item) for person in (other["approver_id"], other["decided_by"]) if person
    }
    return next(lead for lead in SECURITY_LEADS if lead not in busy)


def next_action(
    ask: Ask, name: str, grants: Sequence[Row], items: Sequence[Row], requested: bool, decided: Collection[int]
) -> Action:
    if holds(grants, name, ask.role):
        return Action(DONE, "granted" if requested or decided else "already granted")
    item = next((entry for entry in items if waiting(entry, name, ask.role)), None)
    if item is None:
        return Action(PAUSE) if requested or decided else Action(REQUEST)
    step = next((entry for entry in steps(item) if entry["status"] == "PENDING"), None)
    if step is None or step["position"] in decided:
        return Action(PAUSE)
    who = decider(step, item, ask.persona)
    if step["position"] > ask.upto:
        holder = step["approver_id"] or step["approver_group"]
        return Action(LEAVE, f"waiting on {holder} (step {step['position']} of {step['total']})", approver=who)
    return Action(DECIDE, approval_id=str(item["id"]), approver=who, position=step["position"])


def review_open(reviews: Sequence[Row]) -> bool:
    return any(review["name"] == REVIEW["name"] and review.get("status") == "OPEN" for review in reviews)


def summary(results: Sequence[tuple[Ask, str]]) -> list[str]:
    lines = [f"{ask.persona:<6} {ask.role:<5} {ask.resource_id:<19} {outcome}" for ask, outcome in results]
    tally = Counter(
        "granted" if "granted" in outcome else "pending" if outcome.startswith("waiting") else "other"
        for _, outcome in results
    )
    return [*lines, f"{tally['granted']} granted, {tally['pending']} pending for approvers, {tally['other']} other"]
