import ast
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from api.insights import services
from common.models import UserContext

NOW = datetime(2026, 12, 7, 18, 30, tzinfo=UTC)
H = timedelta(hours=1)
M = timedelta(minutes=1)
DAY = services.window("24h")
ROOT = Path(__file__).resolve().parents[1]


def at(offset: timedelta) -> datetime:
    return NOW + offset


class Store:
    def __init__(self, **data: Any) -> None:
        self.data = data
        self.calls: list[tuple[str, tuple]] = []

    def _give(self, name: str, *args: Any) -> Any:
        self.calls.append((name, args))
        return self.data.get(name, [])

    async def outcomes(self, since: datetime, step: timedelta) -> list[dict[str, Any]]:
        return self._give("outcomes", since, step)

    async def searches(self, since: datetime, step: timedelta) -> list[dict[str, Any]]:
        return self._give("searches", since, step)

    async def tool_runs(self, since: datetime) -> list[dict[str, Any]]:
        return self._give("tool_runs", since)

    async def askers(self, since: datetime) -> dict[str, int]:
        return self.data.get("askers", {})

    async def cache_totals(self) -> dict[str, Any]:
        return self.data.get("cache_totals", {"entries": 0, "hits": 0})

    async def handoffs(self, since: datetime) -> int:
        return self.data.get("handoffs", 0)

    async def open_tickets(self) -> list[dict[str, Any]]:
        return self._give("open_tickets")

    async def opened_tickets(self, since: datetime) -> list[datetime]:
        return self._give("opened_tickets", since)

    async def resolved_tickets(self, since: datetime) -> list[dict[str, Any]]:
        return self._give("resolved_tickets", since)

    async def first_responses(self, since: datetime) -> list[float]:
        return self._give("first_responses", since)

    async def approvals_since(self, since: datetime) -> list[dict[str, Any]]:
        return self._give("approvals_since", since)

    async def grants_since(self, since: datetime) -> list[dict[str, Any]]:
        return self._give("grants_since", since)

    async def incidents_since(self, since: datetime) -> list[dict[str, Any]]:
        return self._give("incidents_since", since)

    async def reports_since(self, since: datetime) -> list[datetime]:
        return self._give("reports_since", since)

    async def documents(self) -> list[dict[str, Any]]:
        return self._give("documents")

    async def versions_since(self, since: datetime) -> list[dict[str, Any]]:
        return self._give("versions_since", since)

    async def retrievals(self, since: datetime) -> dict[str, int]:
        return self.data.get("retrievals", {})

    async def unanswered(self, since: datetime, limit: int) -> list[dict[str, Any]]:
        return self._give("unanswered", since, limit)

    async def cache_top(self, limit: int) -> list[dict[str, Any]]:
        return self._give("cache_top", limit)

    async def deletions_since(self, since: datetime) -> list[dict[str, Any]]:
        return self._give("deletions_since", since)

    async def audit_hourly(self, since: datetime) -> list[dict[str, Any]]:
        return self._give("audit_hourly", since)

    async def audit_actions(self, since: datetime) -> dict[str, int]:
        return self.data.get("audit_actions", {})

    async def audit_actors(self, since: datetime) -> dict[str, int]:
        return self.data.get("audit_actors", {})

    async def ops_events(self, since: datetime, limit: int) -> list[dict[str, Any]]:
        return self._give("ops_events", since, limit)


OUTCOMES = [
    {"at": at(-H), "event": "answered-from-sources", "count": 3},
    {"at": at(0 * H), "event": "refused-ungrounded", "count": 1},
    {"at": at(0 * H), "event": "unsafe-answer-blocked", "count": 1},
    {"at": at(0 * H), "event": "secrets-redacted", "count": 2},
    {"at": at(-2 * H), "event": "injection-stripped", "count": 1},
    {"at": at(-30 * H), "event": "answered-from-sources", "count": 4},
]
SEARCHES = [{"at": at(-H), "count": 3}, {"at": at(0 * H), "count": 1}]
OPEN_TICKETS = [
    {
        "ticket_id": "t1",
        "title": "Laptop",
        "priority": "high",
        "status": "OPEN",
        "assignee_id": None,
        "created_at": at(-5 * H),
    },
    {
        "ticket_id": "t2",
        "title": "Dock",
        "priority": "medium",
        "status": "IN_PROGRESS",
        "assignee_id": "sam",
        "created_at": at(-2 * H),
    },
    {
        "ticket_id": "t3",
        "title": "Badge",
        "priority": "low",
        "status": "OPEN",
        "assignee_id": None,
        "created_at": at(-96 * H),
    },
    {
        "ticket_id": "t4",
        "title": "Chair",
        "priority": "urgent",
        "status": "OPEN",
        "assignee_id": None,
        "created_at": at(-30 * M),
    },
]
RESOLVED_TICKETS = [
    {"priority": "high", "assignee_id": "sam", "created_at": at(-10 * H), "resolved_at": at(-8 * H)},
    {"priority": "medium", "assignee_id": "sam", "created_at": at(-40 * H), "resolved_at": at(-H)},
]


def approval(key: str, status: str, created: timedelta, **extra: Any) -> dict[str, Any]:
    row = {
        "approval_id": key,
        "requester_id": "alice",
        "system": "prod-db",
        "role": "read",
        "status": status,
        "escalated": False,
        "decided_by": None,
        "created_at": at(created),
        "decided_at": None,
    }
    return {**row, **extra}


APPROVALS = [
    approval("a1", "PENDING", -3 * H),
    approval("a2", "PENDING", -30 * H, escalated=True, requester_id="bob"),
    approval("a3", "GRANTED", -5 * H, role="write", decided_at=at(-4 * H), decided_by="carol"),
    approval("a4", "DENIED", -2 * H, system="vpn", escalated=True, decided_at=at(-90 * M), decided_by="dave"),
    approval("a5", "EXPIRED", -20 * H, system="wiki", decided_at=at(-8 * H)),
    approval("a6", "APPROVED", -40 * H, system="vpn", decided_at=at(-10 * H), decided_by="carol"),
]


def grant(key: str, system: str, role: str, who: str, granted: timedelta, **extra: Any) -> dict[str, Any]:
    row = {
        "grant_id": key,
        "system": system,
        "role": role,
        "requester_id": who,
        "granted_at": at(granted),
        "expires_at": None,
        "revoked_at": None,
    }
    return {**row, **extra}


GRANTS = [
    grant("g1", "wiki", "read", "alice", -50 * H),
    grant("g2", "prod-db", "read", "bob", -H, expires_at=at(2 * H)),
    grant("g3", "prod-db", "write", "alice", -3 * H, expires_at=at(-H)),
    grant("g4", "prod-db", "read", "alice", -5 * H, expires_at=at(-4 * H), revoked_at=at(-4 * H)),
    grant("g5", "vpn", "admin", "carol", -2 * H, expires_at=at(30 * H)),
    grant("g6", "prod-db", "read", "dave", -H, expires_at=at(-M)),
]


def incident(key: str, status: str, system: str | None, reporters: int, created: timedelta, **extra: Any):
    row = {
        "incident_id": key,
        "title": f"{system or 'Something'} is down",
        "system": system,
        "status": status,
        "reporter_count": reporters,
        "created_at": at(created),
        "resolved_at": None,
        "first_update_at": None,
    }
    return {**row, **extra}


INCIDENTS = [
    incident("i1", "OPEN", "vpn", 5, -2 * H, first_update_at=at(-H)),
    incident("i2", "RESOLVED", "email", 1, -10 * H, resolved_at=at(-6 * H), first_update_at=at(-9 * H)),
    incident("i3", "RESOLVED", "vpn", 2, -40 * H, resolved_at=at(-20 * H), first_update_at=at(-39 * H)),
    incident("i4", "OPEN", None, 12, -50 * H),
]
REPORTS = [at(-2 * H)] * 4 + [at(-90 * M), at(-10 * H), at(-5 * H)]
DOCUMENTS = [
    {
        "document_id": "d1",
        "title": "vpn.md",
        "status": "READY",
        "groups": ["employees", "contractors"],
        "chunks": 4,
        "embedded": 4,
        "updated_at": at(-9 * H),
    },
    {
        "document_id": "d2",
        "title": "runbook.md",
        "status": "READY",
        "groups": ["security-leads"],
        "chunks": 3,
        "embedded": 1,
        "updated_at": at(-8 * H),
    },
    {
        "document_id": "d3",
        "title": "new.pdf",
        "status": "PROCESSING",
        "groups": ["employees"],
        "chunks": 0,
        "embedded": 0,
        "updated_at": at(-9 * M),
    },
    {
        "document_id": "d4",
        "title": "broken.pdf",
        "status": "FAILED",
        "groups": ["operators"],
        "chunks": 0,
        "embedded": 0,
        "updated_at": at(-59 * M),
    },
]
VERSIONS = [
    {"status": "READY", "created_at": at(-3 * H), "updated_at": at(-3 * H + timedelta(seconds=20))},
    {"status": "READY", "created_at": at(-2 * H), "updated_at": at(-2 * H + timedelta(seconds=40))},
    {"status": "PROCESSING", "created_at": at(-10 * M), "updated_at": at(-9 * M)},
    {"status": "FAILED", "created_at": at(-H), "updated_at": at(-59 * M)},
]


def everything() -> Store:
    return Store(
        outcomes=OUTCOMES,
        searches=SEARCHES,
        tool_runs=[
            {"tool": "request_access", "status": "COMPLETED", "seconds": 2.0},
            {"tool": "request_access", "status": "COMPLETED", "seconds": 4.0},
            {"tool": "create_ticket", "status": "PENDING", "seconds": None},
        ],
        askers={"alice": 3, "bob": 1},
        cache_totals={"entries": 187, "hits": 13},
        handoffs=1,
        open_tickets=OPEN_TICKETS,
        opened_tickets=[at(-5 * H), at(-2 * H), at(-30 * M)],
        resolved_tickets=RESOLVED_TICKETS,
        first_responses=[600.0, 1200.0, 3000.0],
        approvals_since=APPROVALS,
        grants_since=GRANTS,
        incidents_since=INCIDENTS,
        reports_since=REPORTS,
        documents=DOCUMENTS,
        versions_since=VERSIONS,
        retrievals={"d1": 5, "gone": 2},
        unanswered=[{"run_id": "agent-1", "at": at(-H), "query": "What is HP?", "asked_by": "alice"}],
        cache_top=[{"question": "How do I reset MFA?", "hits": 7, "created_at": at(-H)}],
        deletions_since=[
            {"status": "DONE", "started_at": at(-H), "finished_at": at(-H + timedelta(seconds=5))},
            {"status": "RUNNING", "started_at": at(-M), "finished_at": None},
        ],
        audit_hourly=[
            {"at": datetime(2026, 12, 7, 17, tzinfo=UTC), "count": 4},
            {"at": datetime(2026, 12, 7, 2, tzinfo=UTC), "count": 1},
        ],
        audit_actions={
            "agent.retrieve": 5,
            "harness.answered-from-sources": 4,
            "tool.request_access": 1,
            "approval.opened": 1,
        },
        audit_actors={"alice": 6, "agent": 4, "bob": 1},
        ops_events=[
            {"kind": "chaos.kill-worker", "actor": "erin", "at": at(-H), "detail": {"target": "agent"}},
            {"kind": "chaos.kill-worker", "actor": "erin", "at": at(-2 * H), "detail": {}},
            {"kind": "ops.reconcile", "actor": "erin", "at": at(-3 * H), "detail": {}},
        ],
    )


def values(chart: dict[str, Any], key: str) -> list[int]:
    return next(item["values"] for item in chart["series"] if item["key"] == key)


@pytest.mark.parametrize(
    ("groups", "allowed"),
    [
        (["managers"], True),
        (["operators"], True),
        (["security-leads", "employees"], True),
        (["service-desk"], True),
        (["employees"], False),
        (["contractors"], False),
        ([], False),
    ],
)
def test_insights_are_for_managers_operators_security_leads_and_the_service_desk(groups, allowed) -> None:
    assert services.can_view(UserContext(user_id="someone", groups=groups)) is allowed


@pytest.mark.parametrize(
    ("page", "allowed"),
    [
        ("approvals", True),
        ("access", True),
        ("activity", True),
        ("overview", False),
        ("desk", False),
        ("assistant", False),
    ],
)
def test_auditors_read_the_evidence_pages_only(page, allowed) -> None:
    auditor = UserContext(user_id="uma", groups=["employees", "auditors"])
    assert services.can_view(auditor, page) is allowed
    assert services.can_view(UserContext(user_id="carol", groups=["managers"]), page) is True


def test_windows_come_from_an_allowlist_with_a_fixed_bucket_size() -> None:
    assert [(w.name, w.size, w.step) for w in services.WINDOWS.values()] == [
        ("24h", 24, H),
        ("7d", 28, 6 * H),
        ("30d", 30, 24 * H),
    ]
    with pytest.raises(services.UnknownWindowError, match="24h, 7d, 30d"):
        services.window("1y")


def test_buckets_line_up_on_the_step_and_end_with_the_current_one() -> None:
    hours = services.bucket_starts(DAY, NOW)
    assert (len(hours), hours[0], hours[-1]) == (24, datetime(2026, 12, 6, 19, tzinfo=UTC), at(-30 * M))
    days = services.bucket_starts(services.window("30d"), NOW)
    assert (days[0], days[-1]) == (datetime(2026, 11, 8, tzinfo=UTC), datetime(2026, 12, 7, tzinfo=UTC))
    quarters = services.bucket_starts(services.window("7d"), NOW)
    assert quarters[-1] == datetime(2026, 12, 7, 18, tzinfo=UTC) and quarters[-2] == datetime(
        2026, 12, 7, 12, tzinfo=UTC
    )


def test_a_series_fills_empty_buckets_with_zero_and_drops_points_outside_the_window() -> None:
    starts = services.bucket_starts(DAY, NOW)
    chart = services.series(
        starts,
        H,
        ("opened", "resolved"),
        [(at(-M), "opened", 2), (at(-61 * M), "resolved", 1), (at(-48 * H), "opened", 9), (at(-M), "other", 5)],
    )
    assert chart["buckets"][0] == "2026-12-06T19:00:00+00:00" and len(chart["buckets"]) == 24
    assert values(chart, "opened")[-1] == 2 and sum(values(chart, "opened")) == 2
    assert values(chart, "resolved")[-2] == 1 and sum(values(chart, "resolved")) == 1


def test_rates_and_percentiles_say_nothing_when_there_is_nothing_to_measure() -> None:
    assert services.ratio(1, 0) is None and services.ratio(1, 3) == 0.3333
    assert services.percentile([], 0.5) is None and services.percentile([10], 0.9) == 10
    assert services.percentile([4, 1, 3, 2], 0.5) == 2.5
    assert services.percentile([float(n) for n in range(1, 11)], 0.9) == 9.1
    assert services.spread([]) == {"median": None, "p90": None, "count": 0}
    assert services.seconds_between(at(-H), None) is None and services.seconds_between(at(-H), NOW) == 3600


def test_ranking_keeps_the_biggest_and_folds_the_tail_into_other() -> None:
    counts = {"b": 2, "a": 2, "c": 5, "d": 1, "e": 1, "zero": 0}
    assert services.ranked(counts, 3) == [
        {"key": "c", "count": 5},
        {"key": "a", "count": 2},
        {"key": "b", "count": 2},
        {"key": "Other", "count": 2},
    ]
    assert services.ranked({"a": 1, "zero": 0}, 3) == [{"key": "a", "count": 1}]


def test_binning_counts_values_into_ordered_ranges() -> None:
    assert services.binned([1, 2, 5, 20], [("< 2", 2), ("2–9", 10), ("10+", float("inf"))]) == [
        {"key": "< 2", "count": 1},
        {"key": "2–9", "count": 2},
        {"key": "10+", "count": 1},
    ]


def test_the_heatmap_places_hours_in_the_viewers_own_time_zone() -> None:
    rows = [
        {"at": datetime(2026, 12, 7, 17, tzinfo=UTC), "count": 4},
        {"at": datetime(2026, 12, 7, 2, tzinfo=UTC), "count": 1},
    ]
    grid = services.heatmap(rows, -480)
    assert grid["days"][0] == "Mon" and grid["max"] == 4
    assert grid["grid"][0][9] == 4 and grid["grid"][6][18] == 1
    assert sum(map(sum, grid["grid"])) == 5
    assert services.heatmap([], 0)["max"] == 0


async def test_assistant_counts_outcomes_per_run_and_estimates_cache_hits_from_runs_without_a_search() -> None:
    store = everything()
    view = await services.assistant(store, DAY, NOW)
    assert view["tiles"] == {
        "questions": 5,
        "answered": 3,
        "refused": 1,
        "blocked": 1,
        "grounded_rate": 0.6,
        "searches": 4,
        "cache_served": 1,
        "cache_hit_rate": 0.2,
        "handoffs": 1,
        "handoff_rate": 0.2,
        "interventions": 3,
        "cache_entries": 187,
        "cache_hits_lifetime": 13,
    }
    assert values(view["outcomes"], "answered")[-2] == 3 and values(view["outcomes"], "refused")[-1] == 1
    assert values(view["searches"], "searches")[-2:] == [3, 1]
    assert view["guardrails"] == [{"key": "secrets-redacted", "count": 2}, {"key": "injection-stripped", "count": 1}]
    assert view["tools"] == [
        {"tool": "request_access", "runs": 2, "completed": 2, "median_seconds": 3.0},
        {"tool": "create_ticket", "runs": 1, "completed": 0, "median_seconds": None},
    ]
    assert view["askers"] == [{"key": "alice", "count": 3}, {"key": "bob", "count": 1}]
    assert ("outcomes", (datetime(2026, 12, 6, 19, tzinfo=UTC), H)) in store.calls


async def test_assistant_never_reports_negative_cache_hits_while_tool_runs_wait() -> None:
    view = await services.assistant(Store(searches=SEARCHES), DAY, NOW)
    assert (view["tiles"]["cache_served"], view["tiles"]["cache_hit_rate"], view["tiles"]["grounded_rate"]) == (
        0,
        None,
        None,
    )


async def test_the_service_desk_measures_flow_sla_ageing_and_load() -> None:
    view = await services.desk(everything(), DAY, NOW)
    assert view["tiles"] == {
        "open": 4,
        "unassigned": 3,
        "overdue": 2,
        "opened": 3,
        "resolved": 2,
        "within_sla_rate": 0.5,
        "handoffs": 1,
    }
    assert view["resolve_seconds"] == {"median": 73800.0, "p90": 127080.0, "count": 2}
    assert view["first_response_seconds"]["median"] == 1200.0
    assert sum(values(view["flow"], "opened")) == 3 and values(view["flow"], "resolved")[-2] == 1
    assert view["by_priority"] == [
        {"key": "high", "count": 1},
        {"key": "medium", "count": 1},
        {"key": "low", "count": 1},
        {"key": "urgent", "count": 1},
    ]
    assert view["by_status"] == [{"key": "OPEN", "count": 3}, {"key": "IN_PROGRESS", "count": 1}]
    assert [row["count"] for row in view["ageing"]] == [2, 1, 0, 1, 0]
    assert view["load"] == [{"key": "Unassigned", "open": 3, "resolved": 0}, {"key": "sam", "open": 1, "resolved": 2}]
    assert [(row["ticket_id"], row["overdue"]) for row in view["attention"]] == [
        ("t3", True),
        ("t1", True),
        ("t2", False),
        ("t4", False),
    ]
    assert view["attention"][1]["due_at"] == at(-H).isoformat()
    assert view["attention"][0]["reference"] == "TKT-t3"


async def test_approvals_split_outcomes_time_decisions_and_list_the_oldest_waiting() -> None:
    view = await services.approvals(everything(), DAY, NOW)
    assert view["tiles"] == {
        "pending": 2,
        "escalated": 1,
        "requested": 4,
        "decided": 4,
        "approval_rate": 0.6667,
        "escalation_rate": 0.25,
        "expired": 1,
    }
    assert view["split"] == [
        {"key": "pending", "count": 1},
        {"key": "approved", "count": 1},
        {"key": "denied", "count": 1},
        {"key": "expired", "count": 1},
    ]
    assert sum(values(view["requested"], "requested")) == 4
    assert [sum(values(view["decisions"], key)) for key in ("approved", "denied", "expired")] == [2, 1, 1]
    assert view["decision_seconds"] == {"median": 3600.0, "p90": 87120.0, "count": 3}
    assert view["approvers"] == [
        {"key": "carol", "approved": 2, "denied": 0},
        {"key": "dave", "approved": 0, "denied": 1},
    ]
    assert view["systems"] == [{"key": "prod-db", "count": 2}, {"key": "vpn", "count": 1}, {"key": "wiki", "count": 1}]
    assert [(row["approval_id"], row["waiting_seconds"]) for row in view["pending"]] == [("a2", 108000), ("a1", 10800)]


async def test_access_shows_live_grants_expiring_leases_and_revocations_that_are_late() -> None:
    view = await services.access(everything(), DAY, NOW)
    assert view["tiles"] == {
        "active": 5,
        "leased": 4,
        "permanent": 1,
        "expiring": 2,
        "overdue": 1,
        "issued": 5,
        "revoked": 1,
    }
    assert view["by_access"] == [
        {"key": "prod-db · read", "count": 2},
        {"key": "prod-db · write", "count": 1},
        {"key": "vpn · admin", "count": 1},
        {"key": "wiki · read", "count": 1},
    ]
    assert (sum(values(view["flow"], "issued")), sum(values(view["flow"], "revoked"))) == (5, 1)
    assert [(row["grant_id"], row["seconds_left"]) for row in view["expiring"]] == [("g6", -60), ("g2", 7200)]
    assert [row["grant_id"] for row in view["overdue"]] == ["g3"]
    assert view["lease_seconds"]["median"] == 7200.0
    assert view["requesters"][0] == {"key": "alice", "count": 2}


async def test_incidents_measure_fan_in_mttr_and_the_affected_systems() -> None:
    view = await services.incidents(everything(), DAY, NOW)
    assert view["tiles"] == {
        "open": 2,
        "opened": 2,
        "resolved": 2,
        "reports": 7,
        "reports_per_incident": 3.5,
        "deduplicated": 5,
    }
    assert view["resolve_seconds"]["median"] == 43200.0 and view["first_update_seconds"]["median"] == 3600.0
    assert [row["count"] for row in view["reporters"]] == [1, 0, 1, 0, 0]
    assert view["systems"] == [
        {"key": "vpn", "open": 1, "total": 2},
        {"key": "email", "open": 0, "total": 1},
        {"key": "other", "open": 1, "total": 1},
    ]
    assert [(row["incident_id"], row["reporters"]) for row in view["open"]] == [("i4", 12), ("i1", 5)]
    assert sum(values(view["flow"], "opened")) == 2 and sum(values(view["flow"], "resolved")) == 2
    assert sum(values(view["reports"], "reports")) == 7


async def test_knowledge_covers_status_embeddings_retrieval_and_gaps() -> None:
    view = await services.knowledge(everything(), DAY, NOW)
    assert view["tiles"] == {
        "documents": 4,
        "ready": 2,
        "in_flight": 1,
        "failed": 1,
        "chunks": 7,
        "embedded": 5,
        "coverage": 0.7143,
        "missing": 1,
        "stuck": 1,
        "cold": 1,
        "uploads": 4,
    }
    assert view["stuck"] == [
        {"document_id": "d3", "title": "new.pdf", "status": "PROCESSING", "since": at(-9 * M).isoformat()}
    ]
    calmer = await services.knowledge(everything(), DAY, NOW, stale_after=10 * M)
    assert (calmer["tiles"]["stuck"], calmer["stuck"]) == (0, [])
    assert view["status"] == [
        {"key": "READY", "count": 2},
        {"key": "PROCESSING", "count": 1},
        {"key": "FAILED", "count": 1},
    ]
    assert view["missing"] == [{"document_id": "d2", "title": "runbook.md", "chunks": 3, "embedded": 1}]
    assert view["groups"][0] == {"key": "employees", "count": 2}
    assert view["ready_seconds"] == {"median": 30.0, "p90": 38.0, "count": 2}
    assert (sum(values(view["uploads"], "uploaded")), sum(values(view["uploads"], "ready"))) == (4, 2)
    assert view["top"] == [
        {"document_id": "d1", "title": "vpn.md", "count": 5},
        {"document_id": "gone", "title": None, "count": 2},
    ]
    assert view["cold"] == [{"document_id": "d2", "title": "runbook.md"}]
    assert view["unanswered"][0]["query"] == "What is HP?"
    assert view["cache_top"][0]["hits"] == 7
    assert view["deletions"] == {"requested": 2, "finished": 1, "median_seconds": 5.0}


async def test_one_kind_of_problem_cannot_crowd_the_attention_list() -> None:
    late = [{**OPEN_TICKETS[0], "ticket_id": f"t{n}", "created_at": at(-(10 + n) * H)} for n in range(5)]
    view = await services.overview(Store(open_tickets=late, approvals_since=APPROVALS), DAY, NOW)
    assert view["tiles"]["tickets_overdue"] == 5
    kinds = [item["kind"] for item in view["attention"]]
    assert kinds.count("ticket") == services.ATTENTION_PER_KIND and kinds.count("approval") == 2


async def test_activity_shows_when_and_who_with_families_and_operator_events() -> None:
    view = await services.activity(everything(), DAY, NOW, -480)
    assert view["heatmap"]["grid"][0][9] == 4
    assert sum(values(view["volume"], "events")) == 5
    assert view["families"] == [
        {"key": "agent", "count": 5},
        {"key": "harness", "count": 4},
        {"key": "approval", "count": 1},
        {"key": "tool", "count": 1},
    ]
    assert view["actions"][0] == {"key": "agent.retrieve", "count": 5, "label": "Searched the documents"}
    assert all(item["label"] and "." not in item["label"] for item in view["actions"])
    assert view["actors"] == [{"key": "alice", "count": 6}, {"key": "agent", "count": 4}, {"key": "bob", "count": 1}]
    assert view["ops_kinds"] == [{"key": "chaos.kill-worker", "count": 2}, {"key": "ops.reconcile", "count": 1}]
    assert view["ops_events"][0]["at"] == at(-H).isoformat()
    assert view["tiles"] == {"events": 11, "actors": 3, "ops_events": 3}


async def test_the_overview_leads_with_headline_numbers_and_what_needs_attention() -> None:
    store = everything()
    view = await services.overview(store, DAY, NOW)
    assert view["tiles"] == {
        "answers": 5,
        "answers_previous": 4,
        "answers_change": 0.25,
        "grounded_rate": 0.6,
        "cache_hit_rate": 0.2,
        "tickets_open": 4,
        "tickets_overdue": 2,
        "tickets_unassigned": 3,
        "approvals_pending": 2,
        "approvals_escalated": 1,
        "incidents_open": 2,
        "incident_reports_open": 17,
        "grants_active": 5,
        "grants_expiring": 2,
        "grants_overdue": 1,
        "documents_ready": 2,
        "documents_total": 4,
        "embedding_coverage": 0.7143,
    }
    assert values(view["trend"], "answers")[-2:] == [3, 2]
    assert ("outcomes", (datetime(2026, 12, 5, 19, tzinfo=UTC), H)) in store.calls
    kinds = [(item["kind"], item["tone"], item["href"]) for item in view["attention"]]
    assert kinds[:5] == [
        ("approval", "bad", "#approvals"),
        ("ticket", "bad", "#desk"),
        ("ticket", "bad", "#desk"),
        ("grant", "bad", "#operations"),
        ("document", "bad", "#documents"),
    ]
    assert ("incident", "warn", "#operations") in kinds and ("grant", "", "#approvals") in kinds
    assert [item["detail"] for item in view["attention"] if item["kind"] == "document" and item["tone"] == "warn"] == [
        "1 of 3 passages searchable · the reconciler should repair it",
        "Stuck in PROCESSING · the reconciler should pick it up",
    ]
    assert len(view["attention"]) <= services.ATTENTION_LIMIT
    assert all(isinstance(item["at"], str) for item in view["attention"])


async def test_an_empty_system_has_no_rates_and_nothing_to_attend_to() -> None:
    view = await services.overview(Store(), services.window("7d"), NOW)
    assert view["tiles"]["answers_change"] is None and view["tiles"]["embedding_coverage"] is None
    assert view["attention"] == []
    desk = await services.desk(Store(), DAY, NOW)
    assert desk["tiles"]["within_sla_rate"] is None and desk["load"] == []
    knowledge = await services.knowledge(Store(), DAY, NOW)
    assert knowledge["deletions"] == {"requested": 0, "finished": 0, "median_seconds": None}


LOGIC = ["api/insights/ports.py", "api/insights/services.py", "api/insights/impact.py"]
ALLOWED = {
    "common.models",
    "common.names",
    "common.queues",
    "api.insights.ports",
    "api.insights.services",
    "api.services",
}


def imported(path: Path) -> list[str]:
    modules: list[str] = []
    for node in ast.walk(ast.parse(path.read_text())):
        if isinstance(node, ast.Import):
            modules += [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom) and node.module:
            modules.append(node.module)
    return modules


@pytest.mark.parametrize("path", LOGIC)
def test_insights_logic_imports_only_the_standard_library_contracts_and_ports(path: str) -> None:
    outside = [m for m in imported(ROOT / path) if m.split(".")[0] not in sys.stdlib_module_names and m not in ALLOWED]
    assert outside == []


async def test_load_by_person_shows_unassigned_as_only_the_open_queue() -> None:
    waiting = {"ticket_id": "t1", "title": "Dock", "priority": "medium", "status": "OPEN", "assignee_id": None}
    store = Store(
        open_tickets=[{**waiting, "created_at": at(-H)}],
        resolved_tickets=[
            {"priority": "medium", "assignee_id": None, "created_at": at(-3 * H), "resolved_at": at(-H)},
            {"priority": "medium", "assignee_id": "sam", "created_at": at(-3 * H), "resolved_at": at(-H)},
        ],
    )
    view = await services.desk(store, DAY, NOW)
    assert view["tiles"]["unassigned"] == 1 and view["tiles"]["resolved"] == 2
    assert view["load"] == [{"key": "Unassigned", "open": 1, "resolved": 0}, {"key": "sam", "open": 0, "resolved": 1}]
