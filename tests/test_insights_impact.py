from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from api.insights import impact
from common.models import UserContext
from tests import test_insights_services as base

NOW = datetime(2026, 12, 7, 18, 30, tzinfo=UTC)
S = timedelta(seconds=1)
M = timedelta(minutes=1)
H = timedelta(hours=1)
D = timedelta(days=1)
MONTH = impact.window("30d")
QUARTER = impact.window("90d")


def ago(offset: timedelta) -> datetime:
    return NOW - offset


class Store(base.Store):
    async def question_runs(self, since: datetime) -> list[dict[str, Any]]:
        return self._give("question_runs", since)

    async def asks(self, since: datetime) -> list[dict[str, Any]]:
        return self._give("asks", since)

    async def ticket_lifecycles(self, since: datetime) -> list[dict[str, Any]]:
        return self._give("ticket_lifecycles", since)

    async def access_requests(self, since: datetime) -> list[dict[str, Any]]:
        return self._give("access_requests", since)

    async def members(self) -> frozenset[str]:
        return frozenset(self.data.get("members", ()))

    async def synthetic_rows(self, since: datetime) -> dict[str, int]:
        self.calls.append(("synthetic_rows", (since,)))
        return self.data.get("synthetic_rows", {"synthetic": 0, "total": 0})


def question(run_id: str, when: timedelta, event: str, handed_off: bool, desk_resolved: bool = False) -> dict[str, Any]:
    return {"run_id": run_id, "at": ago(when), "event": event, "handed_off": handed_off, "desk_resolved": desk_resolved}


def asked(actor: str, when: timedelta, query: str | None) -> dict[str, Any]:
    return {"actor_id": actor, "at": ago(when), "query": query}


def ticket(who: str, title: str, created: timedelta, resolved: timedelta | None, handoff: bool) -> dict[str, Any]:
    return {
        "requester_id": who,
        "title": title,
        "created_at": ago(created),
        "resolved_at": None if resolved is None else ago(created) + resolved,
        "handoff": handoff,
    }


def request(
    who: str,
    system: str,
    role: str,
    risk: str | None,
    status: str,
    decided_by: str | None,
    created: timedelta,
    decided: timedelta | None = None,
    granted: timedelta | None = None,
    lease: timedelta | None = None,
    revoked: timedelta | None = None,
) -> dict[str, Any]:
    start = ago(created)
    granted_at = None if granted is None else start + granted
    expires_at = None if granted_at is None or lease is None else granted_at + lease
    return {
        "requester_id": who,
        "system": system,
        "role": role,
        "risk": risk,
        "approver_group": "policy" if decided_by == "policy" else "managers",
        "status": status,
        "decided_by": decided_by,
        "escalated": False,
        "created_at": start,
        "decided_at": None if decided is None else start + decided,
        "granted_at": granted_at,
        "expires_at": expires_at,
        "revoked_at": None if granted_at is None or revoked is None else granted_at + revoked,
    }


def grant(key: str, role: str, granted: datetime, lease: timedelta | None, revoked: datetime | None):
    return {
        "grant_id": key,
        "system": "prod-db",
        "role": role,
        "requester_id": "alice",
        "granted_at": granted,
        "expires_at": None if lease is None else granted + lease,
        "revoked_at": revoked,
    }


STAFF = ("alice", "bob", "carol", "dave", "erin", "frank", "leo", "maya", "ravi", "sam")
RUNS = [
    question("r1", H, "answered-from-sources", False),
    question("r2", 2 * D, "answered-from-sources", False),
    question("r3", 3 * D, "answered-from-sources", True, True),
    question("r4", 4 * D, "refused-ungrounded", True),
    question("r5", 5 * D, "unsafe-answer-blocked", False),
    question("r6", 25 * D, "refused-ungrounded", False),
    question("r7", 26 * D, "answered-from-sources", False),
    question("r0", 35 * D, "answered-from-sources", False),
]
ASKS = [
    asked("alice", H, "How do I reset my MFA?"),
    asked("alice", 2 * D, "VPN keeps disconnecting"),
    asked("bob", 3 * D, "Install Figma on my laptop"),
    asked("frank", 4 * D, "I need to reset my password"),
    asked("leo", 5 * D, None),
    asked("carol", 26 * D, "What is the VPN policy?"),
    asked("erin", 35 * D, "wifi is slow"),
]
TICKETS = [
    ticket("alice", "Help with: VPN keeps disconnecting", 3 * D - 5 * M, 4 * H, True),
    ticket("frank", "Help with: I need to reset my password", 4 * D, None, True),
    ticket("bob", "Laptop screen flickers", 10 * D, D, False),
    ticket("leo", "Need GitHub access", 40 * D, 12 * D, False),
]
REQUESTS = [
    request(
        "alice", "Analytics sandbox", "read", "low", "GRANTED", "policy", 2 * D, 2 * S, 5 * S, 8 * H, 8 * H + 30 * S
    ),
    request(
        "alice", "Production database", "write", "medium", "GRANTED", "carol", 3 * D, 20 * M, 20 * M + 10 * S, D, 2 * H
    ),
    request("frank", "Payroll database", "read", "high", "DENIED", "dave", 4 * D, 6 * H),
    request("leo", "GitHub organization", "write", "medium", "EXPIRED", None, 6 * D, D),
    request("bob", "VPN", "read", "medium", "PENDING", None, H),
    request("carol", "Jira", "read", "low", "GRANTED", "policy", 25 * D, S, 3 * S, D, D + 10 * S),
    request("erin", "Production database", "write", None, "GRANTED", "carol", 26 * D, 30 * H, 30 * H + 20 * S),
    request("maya", "CRM", "read", "medium", "GRANTED", "ravi", 40 * D, H, H, D, D),
]
GRANTS = [
    grant("g1", "read", ago(2 * D) + 5 * S, 8 * H, ago(2 * D) + 5 * S + 8 * H + 30 * S),
    grant("g2", "write", ago(3 * D) + 20 * M + 10 * S, D, ago(3 * D) + 20 * M + 10 * S + 2 * H),
    grant("g6", "read", ago(25 * D) + 3 * S, D, ago(25 * D) + 3 * S + D + 10 * S),
    grant("g7", "write", ago(26 * D) + 30 * H + 20 * S, None, None),
    grant("legacy-admin", "admin", ago(200 * D), None, ago(20 * D)),
    grant("legacy-write", "write", ago(300 * D), None, None),
    grant("legacy-read", "read", ago(100 * D), None, None),
]


def northwind(**extra: Any) -> Store:
    data: dict[str, Any] = {
        "question_runs": RUNS,
        "asks": ASKS,
        "ticket_lifecycles": TICKETS,
        "access_requests": REQUESTS,
        "grants_since": GRANTS,
        "members": STAFF,
        "synthetic_rows": {"synthetic": 30, "total": 40},
    }
    return Store(**{**data, **extra})


async def month(store: Store | None = None, assume: impact.Assumptions | None = None) -> dict[str, Any]:
    return await impact.impact(store or northwind(), MONTH, NOW, assume or impact.Assumptions())


@pytest.mark.parametrize(
    ("groups", "allowed"),
    [
        (["managers"], True),
        (["security-leads"], True),
        (["operators"], True),
        (["executives"], True),
        (["auditors"], True),
        (["service-desk"], False),
        (["service-desk", "employees"], False),
        (["employees"], False),
        (["contractors"], False),
    ],
)
def test_impact_is_for_leaders_and_auditors_never_the_service_desk(groups: list[str], allowed: bool) -> None:
    assert impact.can_view(UserContext(user_id="someone", groups=groups)) is allowed


def test_impact_windows_end_at_midnight_tonight_and_step_by_day_or_week() -> None:
    assert impact.bounds(MONTH, NOW) == impact.Period(
        datetime(2026, 11, 8, tzinfo=UTC), datetime(2026, 12, 8, tzinfo=UTC)
    )
    assert impact.bounds(QUARTER, NOW).start == datetime(2026, 9, 8, tzinfo=UTC)
    assert (MONTH.buckets, MONTH.step, QUARTER.buckets, QUARTER.step) == (30, D, 13, 7 * D)
    with pytest.raises(impact.UnknownWindowError, match="30d, 90d"):
        impact.window("24h")


async def test_reads_a_week_before_the_window_so_rolling_figures_start_full() -> None:
    store = northwind()
    await month(store)
    since = datetime(2026, 11, 1, tzinfo=UTC)
    for name in ("question_runs", "asks", "ticket_lifecycles", "access_requests", "grants_since"):
        assert (name, (since,)) in store.calls
    assert ("synthetic_rows", (datetime(2026, 11, 8, tzinfo=UTC),)) in store.calls


async def test_deflection_is_the_share_of_questions_answered_without_a_ticket() -> None:
    view = await month()
    resolution = view["resolution"]
    assert {key: resolution[key] for key in ("questions", "answered", "ai_resolved", "handoffs")} == {
        "questions": 7,
        "answered": 4,
        "ai_resolved": 3,
        "handoffs": 2,
    }
    assert resolution["deflection_rate"] == 0.4286 and view["hero"]["deflection_rate"] == 0.4
    assert [(step["key"], step["count"]) for step in view["funnels"]["resolution"]] == [
        ("questions", 7),
        ("answered", 4),
        ("ai_resolved", 3),
        ("handoffs", 2),
        ("desk_resolved", 1),
    ]


async def test_the_desk_step_counts_only_questions_handed_off_in_the_window() -> None:
    late = northwind(
        question_runs=[*RUNS, question("r9", 40 * D, "answered-from-sources", True, True)],
        ticket_lifecycles=[
            *TICKETS,
            ticket("leo", "Help with: printer offline", 2 * D, H, True),
            ticket("ravi", "Help with: an old question", D, H, True),
        ],
    )
    steps = [step["count"] for step in (await month(late))["funnels"]["resolution"]]
    assert steps == [7, 4, 3, 2, 1]
    assert steps[-1] <= steps[-2]


async def test_ticket_resolution_times_cover_tickets_resolved_in_the_window() -> None:
    tickets = (await month())["resolution"]["tickets"]
    assert (tickets["opened"], tickets["resolved"]) == (3, 3)
    assert tickets["resolve_seconds"] == {"median": 86400.0, "p90": 846720.0, "count": 3}


async def test_access_measures_policy_approvals_sla_and_time_from_request_to_grant() -> None:
    view = await month()
    access = view["access"]
    assert {
        key: access[key]
        for key in ("requests", "auto_approved", "human_approved", "denied", "expired", "granted", "auto_removed")
    } == {
        "requests": 7,
        "auto_approved": 2,
        "human_approved": 2,
        "denied": 1,
        "expired": 1,
        "granted": 4,
        "auto_removed": 2,
    }
    assert (access["auto_approval_rate"], access["within_sla_rate"]) == (0.2857, 0.5)
    assert access["time_to_access_seconds"] == {"median": 607.5, "p90": 75977.0, "count": 4}
    assert view["hero"]["time_to_access_seconds"] == 607.5
    assert [(step["key"], step["count"]) for step in view["funnels"]["access"]] == [
        ("requested", 7),
        ("auto_approved", 2),
        ("human_approved", 2),
        ("granted", 4),
        ("auto_removed", 2),
    ]


async def test_auto_approval_is_broken_down_by_policy_tier_in_risk_order() -> None:
    policies = (await month())["access"]["by_policy"]
    assert [(row["key"], row["requests"], row["auto"], row["rate"]) for row in policies] == [
        ("low · read", 2, 2, 1.0),
        ("medium · read", 1, 0, 0.0),
        ("medium · write", 2, 0, 0.0),
        ("high · read", 1, 0, 0.0),
        ("unrated · write", 1, 0, 0.0),
    ]


async def test_a_longer_approval_sla_counts_more_decisions_as_on_time() -> None:
    view = await month(assume=impact.Assumptions(approval_sla_hours=48))
    assert view["access"]["within_sla_rate"] == 0.8333
    assert view["assumptions"]["approval_sla_hours"] == 48


async def test_access_hygiene_tracks_leases_standing_privilege_and_how_grants_end() -> None:
    hygiene = (await month())["hygiene"]
    assert hygiene == {
        "issued": 4,
        "time_boxed_share": 0.75,
        "standing_privileged_start": 2,
        "standing_privileged_end": 2,
        "auto_removed": 2,
        "removed_early": 2,
        "mean_lifetime_seconds": 3918610.0,
    }


async def test_hours_and_money_saved_follow_the_stated_assumptions() -> None:
    view = await month()
    assert view["savings"] == {
        "tickets_avoided": 3,
        "auto_approvals": 2,
        "access_provisioned": 4,
        "hours": {"tickets": 0.9, "approvals": 0.4, "provisioning": 1.7},
        "hours_total": 3.0,
        "money": 193,
    }
    assert view["hero"]["hours_saved"] == 3.0 and view["hero"]["money_saved"] == 193
    assert view["assumptions"] == {
        "minutes_per_ticket": 18,
        "minutes_per_approval": 12,
        "minutes_per_provision": 25,
        "hourly_cost": 65,
        "approval_sla_hours": 4,
    }
    custom = impact.Assumptions(
        minutes_per_ticket=30, minutes_per_approval=0, minutes_per_provision=60, hourly_cost=100
    )
    assert (await month(assume=custom))["savings"]["money"] == 550


async def test_adoption_counts_people_who_asked_the_assistant_or_requested_access() -> None:
    adoption = (await month())["adoption"]
    assert adoption == {
        "people": 10,
        "weekly_active": 4,
        "adoption_rate": 0.4,
        "active_people": 6,
        "questions_per_active_user": 1.2,
    }
    unlisted = (await month(northwind(members=())))["adoption"]
    assert (unlisted["people"], unlisted["weekly_active"], unlisted["adoption_rate"]) == (6, 4, 0.6667)
    walk_in = northwind(ticket_lifecycles=[*TICKETS, ticket("nina", "Printer jammed", 2 * D, None, False)])
    assert (await month(walk_in))["adoption"]["active_people"] == 6


async def test_adoption_counts_only_people_in_the_directory() -> None:
    gone = northwind(asks=[*ASKS, asked("nina", D, "Where is the VPN guide?"), asked("eval-bot", D, "VPN")])
    adoption = (await month(gone))["adoption"]
    assert (adoption["people"], adoption["weekly_active"], adoption["active_people"]) == (10, 4, 6)
    few = (await month(northwind(members=("alice", "bob"))))["adoption"]
    assert (few["people"], few["weekly_active"], few["adoption_rate"], few["active_people"]) == (2, 2, 1.0, 2)
    now = await impact.current(northwind(members=("alice", "bob", "carol")), NOW)
    assert (now["weekly_active"], now["people"]) == (2, 3)


async def test_topics_group_questions_and_tickets_by_what_they_are_about() -> None:
    topics = (await month())["topics"]
    assert topics == [
        {"key": "VPN", "count": 2, "tickets": 1},
        {"key": "MFA", "count": 1, "tickets": 0},
        {"key": "Password", "count": 1, "tickets": 1},
        {"key": "Software", "count": 1, "tickets": 0},
        {"key": "Other", "count": 1, "tickets": 1},
    ]


@pytest.mark.parametrize(
    ("text", "topic"),
    [
        ("My VPN drops every hour", "VPN"),
        ("reset my MFA authenticator", "MFA"),
        ("I am locked out of my account", "Password"),
        ("Need read access to the prod database", "Access"),
        ("Please install Slack", "Software"),
        ("My MacBook battery is swollen", "Laptop"),
        ("The office wifi is down", "Wi-Fi"),
        ("Outlook calendar will not sync", "Email"),
        ("I clicked a phishing link", "Security"),
        ("What is the travel expense policy?", "Policy"),
        ("Where is the cafeteria?", "Other"),
    ],
)
def test_a_question_is_filed_under_the_first_topic_it_mentions(text: str, topic: str) -> None:
    assert impact.topic_of(text) == topic


async def test_topics_past_the_top_eight_fold_into_other() -> None:
    words = ["vpn", "mfa", "password", "access", "install", "laptop", "wifi", "outlook", "phishing", "policy"]
    asks = [asked("alice", H, word) for index, word in enumerate(words) for _ in range(len(words) - index)]
    topics = (await month(northwind(asks=asks, ticket_lifecycles=[])))["topics"]
    assert [item["key"] for item in topics] == [
        "VPN",
        "MFA",
        "Password",
        "Access",
        "Software",
        "Laptop",
        "Wi-Fi",
        "Email",
        "Other",
    ]
    assert topics[-1] == {"key": "Other", "count": 3, "tickets": 0}


async def test_before_and_after_compare_the_first_and_last_week() -> None:
    compared = (await month())["before_after"]
    assert compared["before"] == {"start": "2026-11-08T00:00:00+00:00", "end": "2026-11-15T00:00:00+00:00"}
    assert compared["after"] == {"start": "2026-11-30T18:30:00+00:00", "end": "2026-12-07T18:30:00+00:00"}
    rows = {row["key"]: (row["before"], row["after"], row["unit"], row["better"]) for row in compared["metrics"]}
    assert rows == {
        "deflection_rate": (0.5, 0.4, "percent", "up"),
        "time_to_access_seconds": (54011.5, 607.5, "seconds", "down"),
        "auto_approval_rate": (0.5, 0.2, "percent", "up"),
        "within_sla_rate": (0.5, 0.5, "percent", "up"),
        "resolve_seconds": (1036800.0, 14400.0, "seconds", "down"),
        "time_boxed_share": (0.5, 1.0, "percent", "up"),
        "standing_privileged": (3, 2, "count", "down"),
        "weekly_active": (2, 4, "count", "up"),
        "questions_per_active_user": (1.0, 1.2, "number", "up"),
        "hours_saved_per_week": (1.3, 1.6, "hours", "up"),
    }


async def test_trends_use_daily_buckets_with_rolling_seven_day_rates() -> None:
    trends = (await month())["trends"]
    assert trends["step"] == "day"
    buckets = trends["rates"]["buckets"]
    assert len(buckets) == 30 and buckets[0] == "2026-11-08T00:00:00+00:00" and buckets[-1].startswith("2026-12-07")
    assert all(trends[name]["buckets"] == buckets for name in ("time_to_access", "hours", "questions", "active"))
    rates = {item["key"]: item["values"] for item in trends["rates"]["series"]}
    assert rates["deflection"][-1] == 0.4 and rates["deflection"][0] == 1.0 and rates["deflection"][12] is None
    assert rates["auto_approval"][-1] == 0.2 and rates["within_sla"][-1] == 0.5
    waits = {item["key"]: item["values"] for item in trends["time_to_access"]["series"]}
    assert waits["median"][-1] == 607.5 and waits["p90"][-1] == 1089.5
    hours = {item["key"]: item["values"] for item in trends["hours"]["series"]}
    assert (hours["tickets"][-3], hours["approvals"][-3], hours["provisioning"][-3]) == (0.3, 0.2, 0.4)
    asked_series = {item["key"]: item["values"] for item in trends["questions"]["series"]}
    assert [asked_series[key][-4] for key in ("ai_resolved", "handoffs", "unresolved")] == [0, 1, 0]
    assert [asked_series[key][-6] for key in ("ai_resolved", "handoffs", "unresolved")] == [0, 0, 1]
    assert trends["active"]["series"][0]["values"][-1] == 4


async def test_the_quarter_steps_by_week() -> None:
    trends = (await impact.impact(northwind(), QUARTER, NOW))["trends"]
    assert trends["step"] == "week" and len(trends["rates"]["buckets"]) == 13
    assert trends["rates"]["buckets"][0] == "2026-09-08T00:00:00+00:00"


async def test_synthetic_share_tells_the_page_how_much_history_is_demo_data() -> None:
    assert (await month())["synthetic_share"] == 0.75
    assert (await month(Store()))["synthetic_share"] == 0.0


async def test_an_empty_database_has_no_rates_and_nothing_saved() -> None:
    view = await month(Store())
    assert view["hero"] == {
        "hours_saved": 0.0,
        "money_saved": 0,
        "deflection_rate": None,
        "time_to_access_seconds": None,
        "period": {"start": "2026-11-30T18:30:00+00:00", "end": "2026-12-07T18:30:00+00:00"},
    }
    assert view["adoption"]["questions_per_active_user"] is None and view["adoption"]["adoption_rate"] is None
    assert view["hygiene"]["mean_lifetime_seconds"] is None and view["hygiene"]["time_boxed_share"] is None
    assert view["topics"] == [] and view["access"]["by_policy"] == []


def everything() -> Store:
    store = base.everything()
    return Store(
        **store.data,
        question_runs=RUNS,
        asks=ASKS,
        ticket_lifecycles=TICKETS,
        access_requests=REQUESTS,
        members=STAFF,
        synthetic_rows={"synthetic": 1, "total": 4},
    )


def test_solved_without_a_ticket_counts_answers_nobody_handed_to_the_desk() -> None:
    week = impact.Period(NOW - 7 * D, NOW)
    assert impact.solved_without_ticket(RUNS, week) == {
        "rate": 0.4,
        "solved": 2,
        "questions": 5,
        "handoffs": 2,
        "unresolved": 1,
    }
    assert impact.solved_without_ticket([], week) == {
        "rate": None,
        "solved": 0,
        "questions": 0,
        "handoffs": 0,
        "unresolved": 0,
    }


def test_time_to_access_is_the_spread_from_request_to_grant() -> None:
    week = impact.Period(NOW - 7 * D, NOW)
    assert impact.time_to_access(REQUESTS, week) == {"median": 607.5, "p90": 1089.5, "count": 2}


async def test_the_headline_numbers_cover_the_last_seven_days_on_every_page() -> None:
    store = northwind()
    now = await impact.current(store, NOW)
    view = await month(northwind())
    week = {"start": "2026-11-30T18:30:00+00:00", "end": "2026-12-07T18:30:00+00:00"}
    assert now["period"] == week == view["hero"]["period"]
    assert now["solved_without_ticket"]["rate"] == view["hero"]["deflection_rate"] == 0.4
    assert now["time_to_access_seconds"]["median"] == view["hero"]["time_to_access_seconds"] == 607.5
    assert (now["weekly_active"], now["people"]) == (view["adoption"]["weekly_active"], view["adoption"]["people"])
    after = {row["key"]: row["after"] for row in view["before_after"]["metrics"]}
    assert after["deflection_rate"] == 0.4 and after["time_to_access_seconds"] == 607.5
    assert view["before_after"]["after"] == week
    assert ("question_runs", (NOW - 7 * D,)) in store.calls
