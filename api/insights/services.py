from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from api.insights.ports import (
    AccessStats,
    ActivityStats,
    ApprovalStats,
    AssistantStats,
    DeskStats,
    IncidentStats,
    KnowledgeStats,
    OverviewStats,
    Row,
)
from api.services import SLA
from common.models import UserContext
from common.names import event_name, ticket_reference

VIEWER_GROUPS = frozenset({"managers", "operators", "security-leads", "service-desk"})
AUDITORS = "auditors"
AUDIT_PAGES = frozenset({"approvals", "access", "activity"})
OUTCOMES = {"answered-from-sources": "answered", "refused-ungrounded": "refused", "unsafe-answer-blocked": "blocked"}
OUTCOME_KEYS = ("answered", "refused", "blocked")
PRIORITIES = ("high", "medium", "low")
TICKET_STATUSES = ("OPEN", "IN_PROGRESS")
DOCUMENT_STATUSES = ("READY", "PROCESSING", "UPLOADED", "FAILED")
IN_FLIGHT = frozenset({"PROCESSING", "UPLOADED"})
DECISIONS = {"APPROVED": "approved", "GRANTED": "approved", "DENIED": "denied", "EXPIRED": "expired"}
DECISION_KEYS = ("approved", "denied", "expired")
INF = float("inf")
HOUR = 3600
AGE_BINS = [("< 4 h", 4 * HOUR), ("4–24 h", 24 * HOUR), ("1–3 d", 72 * HOUR), ("3–7 d", 168 * HOUR), ("> 7 d", INF)]
REPORT_BINS = [("1", 2), ("2", 3), ("3–5", 6), ("6–10", 11), ("11+", INF)]
DAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
EXPIRING_WITHIN = timedelta(hours=24)
REVOKE_GRACE = timedelta(minutes=2)
STALE_AFTER = timedelta(minutes=5)
TOP = 8
LIST_LIMIT = 8
ATTENTION_LIMIT = 12
ATTENTION_PER_KIND = 3
UNANSWERED_LIMIT = 10
TONE_ORDER = {"bad": 0, "warn": 1, "": 2}


class UnknownWindowError(ValueError):
    pass


@dataclass(frozen=True)
class Window:
    name: str
    span: timedelta
    step: timedelta

    @property
    def size(self) -> int:
        return int(self.span / self.step)


WINDOWS = {
    "24h": Window("24h", timedelta(hours=24), timedelta(hours=1)),
    "7d": Window("7d", timedelta(days=7), timedelta(hours=6)),
    "30d": Window("30d", timedelta(days=30), timedelta(days=1)),
}


def can_view(user: UserContext, page: str = "overview") -> bool:
    return bool(VIEWER_GROUPS.intersection(user.groups)) or (AUDITORS in user.groups and page in AUDIT_PAGES)


def window(name: str) -> Window:
    if name not in WINDOWS:
        raise UnknownWindowError(f"window must be one of {', '.join(WINDOWS)}")
    return WINDOWS[name]


def floor_time(moment: datetime, step: timedelta) -> datetime:
    seconds = int(step.total_seconds())
    return datetime.fromtimestamp(int(moment.timestamp()) // seconds * seconds, UTC)


def bucket_starts(win: Window, now: datetime) -> list[datetime]:
    last = floor_time(now, win.step)
    return [last - win.step * (win.size - 1 - index) for index in range(win.size)]


def series(
    starts: list[datetime], step: timedelta, keys: Iterable[str], points: Iterable[tuple[datetime, str, int]]
) -> dict[str, Any]:
    slots = {start: index for index, start in enumerate(starts)}
    counts = {key: [0] * len(starts) for key in keys}
    for moment, key, count in points:
        slot = slots.get(floor_time(moment, step))
        if slot is not None and key in counts:
            counts[key][slot] += count
    return {
        "buckets": [start.isoformat() for start in starts],
        "series": [{"key": key, "values": values} for key, values in counts.items()],
    }


def totals(chart: dict[str, Any]) -> dict[str, int]:
    return {item["key"]: sum(item["values"]) for item in chart["series"]}


def ratio(part: float, whole: float) -> float | None:
    return round(part / whole, 4) if whole else None


def percentile(values: Iterable[float], share: float) -> float | None:
    ordered = sorted(values)
    if not ordered:
        return None
    position = (len(ordered) - 1) * share
    low = int(position)
    high = min(low + 1, len(ordered) - 1)
    return round(ordered[low] + (ordered[high] - ordered[low]) * (position - low), 1)


def spread(values: list[float]) -> dict[str, Any]:
    return {"median": percentile(values, 0.5), "p90": percentile(values, 0.9), "count": len(values)}


def seconds_between(start: datetime, end: datetime | None) -> float | None:
    return None if end is None else (end - start).total_seconds()


def ranked(counts: dict[str, int], limit: int, other: str = "Other") -> list[dict[str, Any]]:
    ordered = sorted(((key, count) for key, count in counts.items() if count), key=lambda item: (-item[1], item[0]))
    rest = sum(count for _, count in ordered[limit:])
    return [{"key": key, "count": count} for key, count in ordered[:limit]] + (
        [{"key": other, "count": rest}] if rest else []
    )


def binned(values: Iterable[float], bins: list[tuple[str, float]]) -> list[dict[str, Any]]:
    counts = dict.fromkeys((label for label, _ in bins), 0)
    for value in values:
        counts[next(label for label, bound in bins if value < bound)] += 1
    return [{"key": key, "count": count} for key, count in counts.items()]


def ordered_counts(counter: Counter, order: Iterable[str]) -> list[dict[str, Any]]:
    known = [key for key in order if counter[key]]
    extra = sorted(key for key in counter if key not in known and counter[key])
    return [{"key": key, "count": counter[key]} for key in known + extra]


def heatmap(rows: list[Row], offset_minutes: int) -> dict[str, Any]:
    grid = [[0] * 24 for _ in DAYS]
    for row in rows:
        local = row["at"] + timedelta(minutes=offset_minutes)
        grid[local.weekday()][local.hour] += row["count"]
    return {"days": list(DAYS), "grid": grid, "max": max(max(day) for day in grid)}


def _iso(moment: datetime | None) -> str | None:
    return None if moment is None else moment.isoformat()


def _in(moment: datetime | None, start: datetime) -> bool:
    return moment is not None and moment >= start


async def assistant(store: AssistantStats, win: Window, now: datetime) -> dict[str, Any]:
    starts = bucket_starts(win, now)
    events = await store.outcomes(starts[0], win.step)
    outcomes = series(
        starts, win.step, OUTCOME_KEYS, ((r["at"], OUTCOMES.get(r["event"], ""), r["count"]) for r in events)
    )
    guard_keys = sorted({r["event"] for r in events if r["event"] not in OUTCOMES})
    guards = series(starts, win.step, guard_keys, ((r["at"], r["event"], r["count"]) for r in events))
    searched = series(
        starts,
        win.step,
        ("searches",),
        ((r["at"], "searches", r["count"]) for r in await store.searches(starts[0], win.step)),
    )
    done = totals(outcomes)
    questions = sum(done.values())
    searches = totals(searched)["searches"]
    cached = max(0, questions - searches)
    handoffs = await store.handoffs(starts[0])
    cache = await store.cache_totals()
    guardrails = ranked(totals(guards), TOP)
    return {
        "tiles": {
            "questions": questions,
            **done,
            "grounded_rate": ratio(done["answered"], questions),
            "searches": searches,
            "cache_served": cached,
            "cache_hit_rate": ratio(cached, questions),
            "handoffs": handoffs,
            "handoff_rate": ratio(handoffs, questions),
            "interventions": sum(item["count"] for item in guardrails),
            "cache_entries": cache["entries"],
            "cache_hits_lifetime": cache["hits"],
        },
        "outcomes": outcomes,
        "searches": searched,
        "guardrails": guardrails,
        "tools": _tools(await store.tool_runs(starts[0])),
        "askers": ranked(await store.askers(starts[0]), TOP),
    }


def _tools(rows: list[Row]) -> list[dict[str, Any]]:
    by_tool: dict[str, list[Row]] = {}
    for row in rows:
        by_tool.setdefault(row["tool"], []).append(row)
    summary = [
        {
            "tool": tool,
            "runs": len(runs),
            "completed": sum(run["status"] == "COMPLETED" for run in runs),
            "median_seconds": percentile([run["seconds"] for run in runs if run["seconds"] is not None], 0.5),
        }
        for tool, runs in by_tool.items()
    ]
    return sorted(summary, key=lambda item: (-item["runs"], item["tool"]))


def _due(ticket: Row) -> datetime:
    return ticket["created_at"] + SLA.get(str(ticket["priority"]), SLA["medium"])


async def desk(store: DeskStats, win: Window, now: datetime) -> dict[str, Any]:
    starts = bucket_starts(win, now)
    open_rows = await store.open_tickets()
    opened = await store.opened_tickets(starts[0])
    resolved = [row for row in await store.resolved_tickets(starts[0]) if _in(row["resolved_at"], starts[0])]
    flow = series(
        starts,
        win.step,
        ("opened", "resolved"),
        [*((moment, "opened", 1) for moment in opened), *((row["resolved_at"], "resolved", 1) for row in resolved)],
    )
    load: dict[str, dict[str, int]] = {}
    for row in open_rows:
        load.setdefault(row["assignee_id"] or "Unassigned", {"open": 0, "resolved": 0})["open"] += 1
    for row in resolved:
        if row["assignee_id"]:
            load.setdefault(row["assignee_id"], {"open": 0, "resolved": 0})["resolved"] += 1
    attention = sorted(open_rows, key=_due)
    return {
        "tiles": {
            "open": len(open_rows),
            "unassigned": sum(row["assignee_id"] is None for row in open_rows),
            "overdue": sum(_due(row) < now for row in open_rows),
            "opened": len(opened),
            "resolved": len(resolved),
            "within_sla_rate": ratio(sum(row["resolved_at"] <= _due(row) for row in resolved), len(resolved)),
            "handoffs": await store.handoffs(starts[0]),
        },
        "resolve_seconds": spread([(row["resolved_at"] - row["created_at"]).total_seconds() for row in resolved]),
        "first_response_seconds": spread(await store.first_responses(starts[0])),
        "flow": flow,
        "by_priority": ordered_counts(Counter(str(row["priority"]) for row in open_rows), PRIORITIES),
        "by_status": ordered_counts(Counter(row["status"] for row in open_rows), TICKET_STATUSES),
        "ageing": binned(((now - row["created_at"]).total_seconds() for row in open_rows), AGE_BINS),
        "load": sorted(
            ({"key": key, **counts} for key, counts in load.items()),
            key=lambda item: (-item["open"], -item["resolved"], item["key"]),
        ),
        "attention": [
            {
                "ticket_id": row["ticket_id"],
                "reference": ticket_reference(row["ticket_id"]),
                "title": row["title"],
                "priority": row["priority"],
                "status": row["status"],
                "assignee_id": row["assignee_id"],
                "created_at": _iso(row["created_at"]),
                "due_at": _iso(_due(row)),
                "overdue": _due(row) < now,
            }
            for row in attention[:LIST_LIMIT]
        ],
    }


async def approvals(store: ApprovalStats, win: Window, now: datetime) -> dict[str, Any]:
    starts = bucket_starts(win, now)
    rows = await store.approvals_since(starts[0])
    requested = [row for row in rows if _in(row["created_at"], starts[0])]
    decided = [row for row in rows if row["status"] in DECISIONS and _in(row["decided_at"], starts[0])]
    pending = sorted((row for row in rows if row["status"] == "PENDING"), key=lambda row: row["created_at"])
    outcome = Counter(DECISIONS[row["status"]] for row in decided)
    split = Counter(DECISIONS.get(row["status"], "pending") for row in requested)
    by_approver: dict[str, dict[str, int]] = {}
    for row in decided:
        if row["decided_by"] and outcome_of(row) in ("approved", "denied"):
            by_approver.setdefault(row["decided_by"], {"approved": 0, "denied": 0})[outcome_of(row)] += 1
    return {
        "tiles": {
            "pending": len(pending),
            "escalated": sum(row["escalated"] for row in pending),
            "requested": len(requested),
            "decided": len(decided),
            "approval_rate": ratio(outcome["approved"], outcome["approved"] + outcome["denied"]),
            "escalation_rate": ratio(sum(row["escalated"] for row in requested), len(requested)),
            "expired": outcome["expired"],
        },
        "split": [{"key": key, "count": split[key]} for key in ("pending", *DECISION_KEYS)],
        "requested": series(
            starts, win.step, ("requested",), ((row["created_at"], "requested", 1) for row in requested)
        ),
        "decisions": series(
            starts, win.step, DECISION_KEYS, ((row["decided_at"], outcome_of(row), 1) for row in decided)
        ),
        "decision_seconds": spread(
            [(row["decided_at"] - row["created_at"]).total_seconds() for row in decided if row["decided_by"]]
        ),
        "approvers": sorted(
            ({"key": key, **counts} for key, counts in by_approver.items()),
            key=lambda item: (-(item["approved"] + item["denied"]), item["key"]),
        ),
        "systems": ranked(Counter(row["system"] for row in requested), TOP),
        "pending": [
            {
                "approval_id": row["approval_id"],
                "requester_id": row["requester_id"],
                "system": row["system"],
                "role": row["role"],
                "escalated": row["escalated"],
                "created_at": _iso(row["created_at"]),
                "waiting_seconds": int((now - row["created_at"]).total_seconds()),
            }
            for row in pending[:LIST_LIMIT]
        ],
    }


def outcome_of(row: Row) -> str:
    return DECISIONS[row["status"]]


def _grant(row: Row, now: datetime) -> dict[str, Any]:
    return {
        "grant_id": row["grant_id"],
        "requester_id": row["requester_id"],
        "system": row["system"],
        "role": row["role"],
        "granted_at": _iso(row["granted_at"]),
        "expires_at": _iso(row["expires_at"]),
        "seconds_left": int((row["expires_at"] - now).total_seconds()),
    }


def _lease_state(rows: list[Row], now: datetime) -> tuple[list[Row], list[Row], list[Row]]:
    active = [row for row in rows if row["revoked_at"] is None]
    leased = sorted((row for row in active if row["expires_at"] is not None), key=lambda row: row["expires_at"])
    overdue = [row for row in leased if row["expires_at"] <= now - REVOKE_GRACE]
    expiring = [row for row in leased if now - REVOKE_GRACE < row["expires_at"] <= now + EXPIRING_WITHIN]
    return active, expiring, overdue


async def access(store: AccessStats, win: Window, now: datetime) -> dict[str, Any]:
    starts = bucket_starts(win, now)
    rows = await store.grants_since(starts[0])
    active, expiring, overdue = _lease_state(rows, now)
    issued = [row for row in rows if _in(row["granted_at"], starts[0])]
    revoked = [row for row in rows if _in(row["revoked_at"], starts[0])]
    leased = sum(row["expires_at"] is not None for row in active)
    return {
        "tiles": {
            "active": len(active),
            "leased": leased,
            "permanent": len(active) - leased,
            "expiring": len(expiring),
            "overdue": len(overdue),
            "issued": len(issued),
            "revoked": len(revoked),
        },
        "by_access": ranked(Counter(f"{row['system']} · {row['role']}" for row in active), TOP),
        "flow": series(
            starts,
            win.step,
            ("issued", "revoked"),
            [
                *((row["granted_at"], "issued", 1) for row in issued),
                *((row["revoked_at"], "revoked", 1) for row in revoked),
            ],
        ),
        "expiring": [_grant(row, now) for row in expiring[:LIST_LIMIT]],
        "overdue": [_grant(row, now) for row in overdue[:LIST_LIMIT]],
        "lease_seconds": spread(
            [(row["expires_at"] - row["granted_at"]).total_seconds() for row in issued if row["expires_at"] is not None]
        ),
        "requesters": ranked(Counter(row["requester_id"] for row in issued), TOP),
    }


async def incidents(store: IncidentStats, win: Window, now: datetime) -> dict[str, Any]:
    starts = bucket_starts(win, now)
    rows = await store.incidents_since(starts[0])
    reports = [moment for moment in await store.reports_since(starts[0]) if moment >= starts[0]]
    opened = [row for row in rows if _in(row["created_at"], starts[0])]
    resolved = [row for row in rows if _in(row["resolved_at"], starts[0])]
    still_open = sorted((row for row in rows if row["status"] == "OPEN"), key=lambda row: -row["reporter_count"])
    systems: dict[str, dict[str, int]] = {}
    for row in rows:
        if row["status"] == "OPEN" or _in(row["created_at"], starts[0]) or _in(row["resolved_at"], starts[0]):
            counts = systems.setdefault(row["system"] or "other", {"open": 0, "total": 0})
            counts["total"] += 1
            counts["open"] += row["status"] == "OPEN"
    return {
        "tiles": {
            "open": len(still_open),
            "opened": len(opened),
            "resolved": len(resolved),
            "reports": len(reports),
            "reports_per_incident": ratio(len(reports), len(opened)),
            "deduplicated": max(0, len(reports) - len(opened)),
        },
        "flow": series(
            starts,
            win.step,
            ("opened", "resolved"),
            [
                *((row["created_at"], "opened", 1) for row in opened),
                *((row["resolved_at"], "resolved", 1) for row in resolved),
            ],
        ),
        "reports": series(starts, win.step, ("reports",), ((moment, "reports", 1) for moment in reports)),
        "resolve_seconds": spread([(row["resolved_at"] - row["created_at"]).total_seconds() for row in resolved]),
        "first_update_seconds": spread(
            [(row["first_update_at"] - row["created_at"]).total_seconds() for row in opened if row["first_update_at"]]
        ),
        "reporters": binned((row["reporter_count"] for row in opened), REPORT_BINS),
        "systems": sorted(
            ({"key": key, **counts} for key, counts in systems.items()), key=lambda item: (-item["total"], item["key"])
        ),
        "open": [
            {
                "incident_id": row["incident_id"],
                "title": row["title"],
                "system": row["system"],
                "reporters": row["reporter_count"],
                "created_at": _iso(row["created_at"]),
                "age_seconds": int((now - row["created_at"]).total_seconds()),
            }
            for row in still_open[:LIST_LIMIT]
        ],
    }


def _stuck(documents: list[Row], now: datetime, stale_after: timedelta) -> list[Row]:
    return [row for row in documents if row["status"] in IN_FLIGHT and row["updated_at"] <= now - stale_after]


def _coverage(documents: list[Row]) -> tuple[int, int, list[Row]]:
    chunks = sum(row["chunks"] for row in documents)
    embedded = sum(row["embedded"] for row in documents)
    missing = [row for row in documents if row["status"] == "READY" and row["embedded"] < row["chunks"]]
    return chunks, embedded, missing


async def knowledge(
    store: KnowledgeStats, win: Window, now: datetime, stale_after: timedelta = STALE_AFTER
) -> dict[str, Any]:
    starts = bucket_starts(win, now)
    documents = await store.documents()
    versions = await store.versions_since(starts[0])
    retrieved = await store.retrievals(starts[0])
    deletions = await store.deletions_since(starts[0])
    titles = {row["document_id"]: row["title"] for row in documents}
    status = Counter(row["status"] for row in documents)
    chunks, embedded, missing = _coverage(documents)
    cold = [row for row in documents if row["status"] == "READY" and not retrieved.get(row["document_id"])]
    stuck = _stuck(documents, now, stale_after)
    ready = [row for row in versions if row["status"] == "READY"]
    finished = [row for row in deletions if row["finished_at"] is not None]
    return {
        "tiles": {
            "documents": len(documents),
            "ready": status["READY"],
            "in_flight": sum(status[key] for key in IN_FLIGHT),
            "failed": status["FAILED"],
            "chunks": chunks,
            "embedded": embedded,
            "coverage": ratio(embedded, chunks),
            "missing": len(missing),
            "stuck": len(stuck),
            "cold": len(cold),
            "uploads": len(versions),
        },
        "status": ordered_counts(status, DOCUMENT_STATUSES),
        "missing": [
            {
                "document_id": row["document_id"],
                "title": row["title"],
                "chunks": row["chunks"],
                "embedded": row["embedded"],
            }
            for row in missing[:LIST_LIMIT]
        ],
        "stuck": [
            {
                "document_id": row["document_id"],
                "title": row["title"],
                "status": row["status"],
                "since": _iso(row["updated_at"]),
            }
            for row in stuck[:LIST_LIMIT]
        ],
        "groups": ranked(Counter(group for row in documents for group in row["groups"]), TOP),
        "uploads": series(
            starts,
            win.step,
            ("uploaded", "ready"),
            [
                *((row["created_at"], "uploaded", 1) for row in versions),
                *((row["updated_at"], "ready", 1) for row in ready),
            ],
        ),
        "ready_seconds": spread([(row["updated_at"] - row["created_at"]).total_seconds() for row in ready]),
        "top": [
            {"document_id": key, "title": titles.get(key), "count": count}
            for key, count in sorted(retrieved.items(), key=lambda item: (-item[1], item[0]))[: TOP + 2]
        ],
        "cold": [{"document_id": row["document_id"], "title": row["title"]} for row in cold[:LIST_LIMIT]],
        "unanswered": [{**row, "at": _iso(row["at"])} for row in await store.unanswered(starts[0], UNANSWERED_LIMIT)],
        "cache_top": [{**row, "created_at": _iso(row["created_at"])} for row in await store.cache_top(LIST_LIMIT)],
        "deletions": {
            "requested": len(deletions),
            "finished": len(finished),
            "median_seconds": percentile(
                [(row["finished_at"] - row["started_at"]).total_seconds() for row in finished], 0.5
            ),
        },
    }


async def activity(store: ActivityStats, win: Window, now: datetime, offset_minutes: int) -> dict[str, Any]:
    starts = bucket_starts(win, now)
    hourly = await store.audit_hourly(starts[0])
    actions = await store.audit_actions(starts[0])
    actors = await store.audit_actors(starts[0])
    events = await store.ops_events(starts[0], LIST_LIMIT * 3)
    families = Counter()
    for action, count in actions.items():
        families[action.split(".")[0]] += count
    return {
        "tiles": {"events": sum(actions.values()), "actors": len(actors), "ops_events": len(events)},
        "heatmap": heatmap(hourly, offset_minutes),
        "volume": series(starts, win.step, ("events",), ((row["at"], "events", row["count"]) for row in hourly)),
        "families": ranked(dict(families), TOP),
        "actions": [{**item, "label": event_name(item["key"])} for item in ranked(actions, TOP + 2)],
        "actors": ranked(actors, TOP),
        "ops_kinds": ranked(Counter(row["kind"] for row in events), TOP),
        "ops_events": [{**row, "at": _iso(row["at"])} for row in events],
    }


def _capped(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    shown: Counter = Counter()
    kept = []
    for item in sorted(items, key=lambda item: (TONE_ORDER[item["tone"]], item["at"])):
        group = (item["kind"], item["tone"])
        if shown[group] < ATTENTION_PER_KIND:
            shown[group] += 1
            kept.append(item)
    return kept[:ATTENTION_LIMIT]


def _plural(count: int, word: str) -> str:
    return f"{count} {word}{'' if count == 1 else 's'}"


def _item(kind: str, tone: str, title: str, detail: str, moment: datetime, href: str) -> dict[str, Any]:
    return {"kind": kind, "tone": tone, "title": title, "detail": detail, "at": moment, "href": href}


async def overview(
    store: OverviewStats, win: Window, now: datetime, stale_after: timedelta = STALE_AFTER
) -> dict[str, Any]:
    starts = bucket_starts(win, now)
    before = bucket_starts(win, now - win.span)
    events = await store.outcomes(before[0], win.step)
    points = [(row["at"], "answers", row["count"]) for row in events if row["event"] in OUTCOMES]
    trend = series(starts, win.step, ("answers",), points)
    previous = totals(series(before, win.step, ("answers",), points))["answers"]
    answers = totals(trend)["answers"]
    answered = sum(
        row["count"] for row in events if OUTCOMES.get(row["event"]) == "answered" and _in(row["at"], starts[0])
    )
    searches = sum(row["count"] for row in await store.searches(starts[0], win.step) if row["at"] >= starts[0])
    tickets = await store.open_tickets()
    overdue_tickets = sorted((row for row in tickets if _due(row) < now), key=_due)
    pending = [row for row in await store.approvals_since(starts[0]) if row["status"] == "PENDING"]
    active, expiring, overdue_grants = _lease_state(await store.grants_since(starts[0]), now)
    open_incidents = [row for row in await store.incidents_since(starts[0]) if row["status"] == "OPEN"]
    documents = await store.documents()
    chunks, embedded, missing = _coverage(documents)
    attention = [
        *(
            _item("ticket", "bad", row["title"], f"{row['priority']} priority · past its SLA", _due(row), "#desk")
            for row in overdue_tickets
        ),
        *(
            _item(
                "grant",
                "bad",
                f"{row['requester_id']} still holds {row['role']} on {row['system']}",
                "Lease ended but access is not revoked yet",
                row["expires_at"],
                "#operations",
            )
            for row in overdue_grants
        ),
        *(
            _item(
                "grant",
                "",
                f"{row['requester_id']} · {row['role']} on {row['system']}",
                "Lease ends soon",
                row["expires_at"],
                "#approvals",
            )
            for row in expiring
        ),
        *(
            _item(
                "approval",
                "bad" if row["escalated"] else "warn",
                f"{row['requester_id']} wants {row['role']} on {row['system']}",
                "Escalated and waiting" if row["escalated"] else "Waiting for a decision",
                row["created_at"],
                "#approvals",
            )
            for row in pending
        ),
        *(
            _item(
                "incident",
                "warn",
                row["title"],
                f"{_plural(row['reporter_count'], 'report')} · {row['system'] or 'other'}",
                row["created_at"],
                "#operations",
            )
            for row in open_incidents
        ),
        *(
            _item("document", "bad", row["title"], "Ingestion failed", row["updated_at"], "#documents")
            for row in documents
            if row["status"] == "FAILED"
        ),
        *(
            _item(
                "document",
                "warn",
                row["title"],
                f"{row['embedded']} of {row['chunks']} passages searchable · the reconciler should repair it",
                row["updated_at"],
                "#operations",
            )
            for row in missing
        ),
        *(
            _item(
                "document",
                "warn",
                row["title"],
                f"Stuck in {row['status']} · the reconciler should pick it up",
                row["updated_at"],
                "#operations",
            )
            for row in _stuck(documents, now, stale_after)
        ),
    ]
    return {
        "tiles": {
            "answers": answers,
            "answers_previous": previous,
            "answers_change": ratio(answers - previous, previous),
            "grounded_rate": ratio(answered, answers),
            "cache_hit_rate": ratio(max(0, answers - searches), answers),
            "tickets_open": len(tickets),
            "tickets_overdue": len(overdue_tickets),
            "tickets_unassigned": sum(row["assignee_id"] is None for row in tickets),
            "approvals_pending": len(pending),
            "approvals_escalated": sum(row["escalated"] for row in pending),
            "incidents_open": len(open_incidents),
            "incident_reports_open": sum(row["reporter_count"] for row in open_incidents),
            "grants_active": len(active),
            "grants_expiring": len(expiring),
            "grants_overdue": len(overdue_grants),
            "documents_ready": sum(row["status"] == "READY" for row in documents),
            "documents_total": len(documents),
            "embedding_coverage": ratio(embedded, chunks),
        },
        "trend": trend,
        "attention": [{**item, "at": _iso(item["at"])} for item in _capped(attention)],
    }
