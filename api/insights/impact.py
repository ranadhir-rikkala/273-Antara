import re
from collections import Counter
from collections.abc import Iterable
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta
from statistics import fmean
from typing import Any

from api.insights.ports import ImpactStats, Row
from api.insights.services import OUTCOMES, UnknownWindowError, floor_time, ratio, spread
from common.models import UserContext
from common.names import POLICY_APPROVER

VIEWERS = frozenset({"managers", "security-leads", "operators", "executives", "auditors"})
DAY = timedelta(days=1)
WEEK = timedelta(days=7)
COMPARE = WEEK
LEASE_GRACE = timedelta(minutes=5)
PRIVILEGED_ROLES = frozenset({"write", "admin", "owner"})
APPROVED = frozenset({"APPROVED", "GRANTED"})
SETTLED = APPROVED | {"DENIED", "EXPIRED"}
RISKS = {"low": 0, "medium": 1, "high": 2}
UNRATED = "unrated"
OTHER = "Other"
TOP_TOPICS = 8
TOPICS = tuple(
    (name, re.compile(pattern, re.IGNORECASE))
    for name, pattern in (
        ("VPN", r"\bvpn|remote access|globalprotect|tunnel"),
        ("MFA", r"\bmfa\b|\b2fa\b|two-factor|authenticator|\botp\b|push notification"),
        ("Password", r"password|locked out|passphrase|unlock"),
        ("Access", r"\baccess\b|permission|\bgrant|\brole\b|\brepo(s|sitory)?\b|database|\bdb\b"),
        ("Software", r"\binstall|software|licen[cs]e|\bupgrade|\bupdate\b"),
        ("Laptop", r"laptop|macbook|battery|screen|keyboard|\bdock\b|monitor|charger"),
        ("Wi-Fi", r"wi-?fi|wireless"),
        ("Email", r"e-?mail|outlook|calendar|mailbox|gmail"),
        ("Security", r"phish|suspicious|malware|\bvirus|lost (my|a)\b|stolen"),
        ("Policy", r"polic(y|ies)|expense|travel|\bleave\b|holiday"),
    )
)
COMPARED = (
    ("deflection_rate", "percent", "up"),
    ("time_to_access_seconds", "seconds", "down"),
    ("auto_approval_rate", "percent", "up"),
    ("within_sla_rate", "percent", "up"),
    ("resolve_seconds", "seconds", "down"),
    ("time_boxed_share", "percent", "up"),
    ("standing_privileged", "count", "down"),
    ("weekly_active", "count", "up"),
    ("questions_per_active_user", "number", "up"),
    ("hours_saved_per_week", "hours", "up"),
)
SAVING_KEYS = ("tickets", "approvals", "provisioning")


@dataclass(frozen=True)
class ImpactWindow:
    name: str
    buckets: int
    step: timedelta

    @property
    def span(self) -> timedelta:
        return self.step * self.buckets


WINDOWS = {"30d": ImpactWindow("30d", 30, DAY), "90d": ImpactWindow("90d", 13, WEEK)}


@dataclass(frozen=True)
class Assumptions:
    minutes_per_ticket: float = 18
    minutes_per_approval: float = 12
    minutes_per_provision: float = 25
    hourly_cost: float = 65
    approval_sla_hours: float = 4


DEFAULTS = Assumptions()


@dataclass(frozen=True)
class Period:
    start: datetime
    end: datetime

    def holds(self, moment: datetime | None) -> bool:
        return moment is not None and self.start <= moment < self.end

    @property
    def weeks(self) -> float:
        return (self.end - self.start) / WEEK

    def dated(self) -> dict[str, str]:
        return {"start": self.start.isoformat(), "end": self.end.isoformat()}


@dataclass(frozen=True)
class Evidence:
    runs: list[Row]
    asks: list[Row]
    tickets: list[Row]
    requests: list[Row]
    grants: list[Row]
    members: frozenset[str] = frozenset()


def can_view(user: UserContext) -> bool:
    return bool(VIEWERS.intersection(user.groups))


def window(name: str) -> ImpactWindow:
    if name not in WINDOWS:
        raise UnknownWindowError(f"window must be one of {', '.join(WINDOWS)}")
    return WINDOWS[name]


def bounds(win: ImpactWindow, now: datetime) -> Period:
    end = floor_time(now, DAY) + DAY
    return Period(end - win.span, end)


def topic_of(text: str) -> str:
    return next((name for name, pattern in TOPICS if pattern.search(text)), OTHER)


def questions(runs: list[Row], period: Period) -> dict[str, Any]:
    inside = [row for row in runs if period.holds(row["at"])]
    answered = [row for row in inside if OUTCOMES.get(row["event"]) == "answered"]
    resolved = sum(not row["handed_off"] for row in answered)
    return {
        "questions": len(inside),
        "answered": len(answered),
        "ai_resolved": resolved,
        "handoffs": sum(bool(row["handed_off"]) for row in inside),
        "deflection_rate": ratio(resolved, len(inside)),
    }


def solved_without_ticket(runs: list[Row], period: Period) -> dict[str, Any]:
    asked = questions(runs, period)
    return {
        "rate": asked["deflection_rate"],
        "solved": asked["ai_resolved"],
        "questions": asked["questions"],
        "handoffs": asked["handoffs"],
        "unresolved": asked["questions"] - asked["ai_resolved"] - asked["handoffs"],
    }


def time_to_access(requests: list[Row], period: Period) -> dict[str, Any]:
    granted = [row for row in requests if period.holds(row["created_at"]) and row["granted_at"] is not None]
    return spread([(row["granted_at"] - row["created_at"]).total_seconds() for row in granted])


def tickets(rows: list[Row], period: Period) -> dict[str, Any]:
    opened = [row for row in rows if period.holds(row["created_at"])]
    resolved = [row for row in rows if period.holds(row["resolved_at"])]
    return {
        "opened": len(opened),
        "resolved": len(resolved),
        "handoffs_resolved": sum(bool(row["handoff"]) and row["resolved_at"] is not None for row in opened),
        "resolve_seconds": spread([(row["resolved_at"] - row["created_at"]).total_seconds() for row in resolved]),
    }


def _auto(row: Row) -> bool:
    return row["status"] in APPROVED and row["decided_by"] == POLICY_APPROVER


def _on_time(row: Row, limit: timedelta) -> bool:
    decided = row["decided_at"]
    return row["status"] != "EXPIRED" and decided is not None and decided - row["created_at"] <= limit


def _lease_ended(row: Row) -> bool:
    revoked, expires = row["revoked_at"], row["expires_at"]
    return revoked is not None and expires is not None and revoked >= expires - LEASE_GRACE


def access(rows: list[Row], period: Period, sla: timedelta) -> dict[str, Any]:
    inside = [row for row in rows if period.holds(row["created_at"])]
    auto = sum(_auto(row) for row in inside)
    granted = [row for row in inside if row["granted_at"] is not None]
    settled = [row for row in inside if row["status"] in SETTLED]
    status = Counter(row["status"] for row in inside)
    return {
        "requests": len(inside),
        "auto_approved": auto,
        "human_approved": sum(row["status"] in APPROVED for row in inside) - auto,
        "denied": status["DENIED"],
        "expired": status["EXPIRED"],
        "granted": len(granted),
        "auto_removed": sum(_lease_ended(row) for row in granted),
        "auto_approval_rate": ratio(auto, len(inside)),
        "within_sla_rate": ratio(sum(_on_time(row, sla) for row in settled), len(settled)),
        "time_to_access_seconds": time_to_access(rows, period),
    }


def policies(rows: list[Row], period: Period) -> list[dict[str, Any]]:
    tiers: dict[tuple[str, str], list[Row]] = {}
    for row in rows:
        if period.holds(row["created_at"]):
            tiers.setdefault((row["risk"] or UNRATED, row["role"] or "read"), []).append(row)
    ordered = sorted(tiers.items(), key=lambda item: (RISKS.get(item[0][0], len(RISKS)), item[0][1]))
    summary = []
    for (risk, role), items in ordered:
        auto = sum(_auto(row) for row in items)
        summary.append(
            {
                "key": f"{risk} · {role}",
                "risk": risk,
                "role": role,
                "requests": len(items),
                "auto": auto,
                "rate": ratio(auto, len(items)),
            }
        )
    return summary


def standing(grants: list[Row], moment: datetime) -> int:
    return sum(
        row["expires_at"] is None
        and row["role"] in PRIVILEGED_ROLES
        and row["granted_at"] <= moment
        and (row["revoked_at"] is None or row["revoked_at"] > moment)
        for row in grants
    )


def hygiene(grants: list[Row], period: Period) -> dict[str, Any]:
    issued = [row for row in grants if period.holds(row["granted_at"])]
    removed = [row for row in grants if period.holds(row["revoked_at"])]
    automatic = sum(_lease_ended(row) for row in removed)
    lifetimes = [(row["revoked_at"] - row["granted_at"]).total_seconds() for row in removed]
    return {
        "issued": len(issued),
        "time_boxed_share": ratio(sum(row["expires_at"] is not None for row in issued), len(issued)),
        "standing_privileged_start": standing(grants, period.start),
        "standing_privileged_end": standing(grants, period.end),
        "auto_removed": automatic,
        "removed_early": len(removed) - automatic,
        "mean_lifetime_seconds": round(fmean(lifetimes), 1) if lifetimes else None,
    }


def active(evidence: Evidence, period: Period) -> set[str]:
    people = {row["actor_id"] for row in evidence.asks if period.holds(row["at"])} | {
        row["requester_id"] for row in evidence.requests if period.holds(row["created_at"])
    }
    return people & evidence.members if evidence.members else people


def weekly_active(evidence: Evidence, moment: datetime) -> int:
    return len(active(evidence, Period(moment - WEEK, moment)))


def minutes_saved(asked: dict[str, Any], granted: dict[str, Any], assume: Assumptions) -> dict[str, float]:
    return {
        "tickets": asked["ai_resolved"] * assume.minutes_per_ticket,
        "approvals": granted["auto_approved"] * assume.minutes_per_approval,
        "provisioning": granted["granted"] * assume.minutes_per_provision,
    }


def savings(minutes: dict[str, float], asked: dict[str, Any], granted: dict[str, Any], cost: float) -> dict[str, Any]:
    hours = sum(minutes.values()) / 60
    return {
        "tickets_avoided": asked["ai_resolved"],
        "auto_approvals": granted["auto_approved"],
        "access_provisioned": granted["granted"],
        "hours": {key: round(minutes[key] / 60, 1) for key in SAVING_KEYS},
        "hours_total": round(hours, 1),
        "money": round(hours * cost),
    }


def measure(evidence: Evidence, period: Period, assume: Assumptions) -> dict[str, Any]:
    asked = questions(evidence.runs, period)
    granted = access(evidence.requests, period, timedelta(hours=assume.approval_sla_hours))
    minutes = minutes_saved(asked, granted, assume)
    people = active(evidence, period)
    return {
        "questions": asked,
        "tickets": tickets(evidence.tickets, period),
        "access": granted,
        "hygiene": hygiene(evidence.grants, period),
        "savings": savings(minutes, asked, granted, assume.hourly_cost),
        "hours_per_week": round(sum(minutes.values()) / 60 / period.weeks, 1),
        "active": len(people),
        "per_person": round(asked["questions"] / len(people), 1) if people else None,
    }


def last_week(now: datetime) -> Period:
    return Period(now - WEEK, now)


def headline(evidence: Evidence, period: Period, assume: Assumptions) -> dict[str, Any]:
    figures = measure(evidence, period, assume)
    return {
        "deflection_rate": solved_without_ticket(evidence.runs, period)["rate"],
        "time_to_access_seconds": time_to_access(evidence.requests, period)["median"],
        "auto_approval_rate": figures["access"]["auto_approval_rate"],
        "within_sla_rate": figures["access"]["within_sla_rate"],
        "resolve_seconds": figures["tickets"]["resolve_seconds"]["median"],
        "time_boxed_share": figures["hygiene"]["time_boxed_share"],
        "standing_privileged": figures["hygiene"]["standing_privileged_end"],
        "weekly_active": weekly_active(evidence, period.end),
        "questions_per_active_user": figures["per_person"],
        "hours_saved_per_week": figures["hours_per_week"],
    }


def compare(evidence: Evidence, before: Period, after: Period, assume: Assumptions) -> dict[str, Any]:
    first = headline(evidence, before, assume)
    last = headline(evidence, after, assume)
    return {
        "before": before.dated(),
        "after": after.dated(),
        "metrics": [
            {"key": key, "unit": unit, "better": better, "before": first[key], "after": last[key]}
            for key, unit, better in COMPARED
        ],
    }


def topics(evidence: Evidence, period: Period) -> list[dict[str, Any]]:
    asked = Counter(topic_of(row["query"] or "") for row in evidence.asks if period.holds(row["at"]))
    ticketed = Counter(topic_of(row["title"] or "") for row in evidence.tickets if period.holds(row["created_at"]))
    named = sorted(((key, count) for key, count in asked.items() if key != OTHER), key=lambda item: (-item[1], item[0]))
    shown = [{"key": key, "count": count, "tickets": ticketed[key]} for key, count in named[:TOP_TOPICS]]
    rest = sum(asked.values()) - sum(item["count"] for item in shown)
    rest_tickets = sum(ticketed.values()) - sum(item["tickets"] for item in shown)
    return shown + ([{"key": OTHER, "count": rest, "tickets": rest_tickets}] if rest or rest_tickets else [])


def funnels(figures: dict[str, Any]) -> dict[str, list[dict[str, Any]]]:
    asked, desk, granted = figures["questions"], figures["tickets"], figures["access"]
    return {
        "resolution": [
            {"key": "questions", "count": asked["questions"]},
            {"key": "answered", "count": asked["answered"]},
            {"key": "ai_resolved", "count": asked["ai_resolved"]},
            {"key": "handoffs", "count": asked["handoffs"]},
            {"key": "desk_resolved", "count": desk["handoffs_resolved"]},
        ],
        "access": [
            {"key": key, "count": granted[name]}
            for key, name in (
                ("requested", "requests"),
                ("auto_approved", "auto_approved"),
                ("human_approved", "human_approved"),
                ("granted", "granted"),
                ("auto_removed", "auto_removed"),
            )
        ],
    }


def _chart(buckets: list[str], items: Iterable[tuple[str, list[Any]]]) -> dict[str, Any]:
    return {"buckets": buckets, "series": [{"key": key, "values": values} for key, values in items]}


def trends(evidence: Evidence, win: ImpactWindow, span: Period, assume: Assumptions) -> dict[str, Any]:
    starts = [span.start + win.step * index for index in range(win.buckets)]
    rolling = [measure(evidence, Period(start + win.step - WEEK, start + win.step), assume) for start in starts]
    each = [measure(evidence, Period(start, start + win.step), assume) for start in starts]
    buckets = [start.isoformat() for start in starts]
    asked = [figures["questions"] for figures in each]
    return {
        "step": "week" if win.step == WEEK else "day",
        "rates": _chart(
            buckets,
            [
                ("deflection", [figures["questions"]["deflection_rate"] for figures in rolling]),
                ("auto_approval", [figures["access"]["auto_approval_rate"] for figures in rolling]),
                ("within_sla", [figures["access"]["within_sla_rate"] for figures in rolling]),
            ],
        ),
        "time_to_access": _chart(
            buckets,
            [
                (key, [figures["access"]["time_to_access_seconds"][key] for figures in rolling])
                for key in ("median", "p90")
            ],
        ),
        "hours": _chart(
            buckets, [(key, [figures["savings"]["hours"][key] for figures in each]) for key in SAVING_KEYS]
        ),
        "questions": _chart(
            buckets,
            [
                ("ai_resolved", [item["ai_resolved"] for item in asked]),
                ("handoffs", [item["handoffs"] for item in asked]),
                ("unresolved", [item["questions"] - item["ai_resolved"] - item["handoffs"] for item in asked]),
            ],
        ),
        "active": _chart(buckets, [("weekly_active", [figures["active"] for figures in rolling])]),
    }


async def impact(
    store: ImpactStats, win: ImpactWindow, now: datetime, assume: Assumptions = DEFAULTS
) -> dict[str, Any]:
    span = bounds(win, now)
    since = span.start - WEEK
    evidence = Evidence(
        runs=await store.question_runs(since),
        asks=await store.asks(since),
        tickets=await store.ticket_lifecycles(since),
        requests=await store.access_requests(since),
        grants=await store.grants_since(since),
        members=await store.members(),
    )
    marked = await store.synthetic_rows(span.start)
    whole = measure(evidence, span, assume)
    people = len(evidence.members) or whole["active"]
    weekly = weekly_active(evidence, now)
    recent = last_week(now)
    return {
        "assumptions": asdict(assume),
        "synthetic_share": ratio(marked["synthetic"], marked["total"]) or 0.0,
        "period": span.dated(),
        "hero": {
            "hours_saved": whole["savings"]["hours_total"],
            "money_saved": whole["savings"]["money"],
            "deflection_rate": solved_without_ticket(evidence.runs, recent)["rate"],
            "time_to_access_seconds": time_to_access(evidence.requests, recent)["median"],
            "period": recent.dated(),
        },
        "savings": whole["savings"],
        "resolution": {**whole["questions"], "tickets": whole["tickets"]},
        "access": {**whole["access"], "by_policy": policies(evidence.requests, span)},
        "adoption": {
            "people": people,
            "weekly_active": weekly,
            "adoption_rate": ratio(weekly, people),
            "active_people": whole["active"],
            "questions_per_active_user": whole["per_person"],
        },
        "hygiene": whole["hygiene"],
        "funnels": funnels(whole),
        "before_after": compare(evidence, Period(span.start, span.start + COMPARE), recent, assume),
        "topics": topics(evidence, span),
        "trends": trends(evidence, win, span, assume),
    }


async def current(store: ImpactStats, now: datetime) -> dict[str, Any]:
    period = last_week(now)
    evidence = Evidence(
        runs=await store.question_runs(period.start),
        asks=await store.asks(period.start),
        tickets=[],
        requests=await store.access_requests(period.start),
        grants=[],
        members=await store.members(),
    )
    weekly = weekly_active(evidence, now)
    return {
        "period": period.dated(),
        "solved_without_ticket": solved_without_ticket(evidence.runs, period),
        "time_to_access_seconds": time_to_access(evidence.requests, period),
        "weekly_active": weekly,
        "people": len(evidence.members) or weekly,
    }
