import re
from collections import Counter
from datetime import UTC, datetime, timedelta
from pathlib import Path
from statistics import median

import pytest

from api.insights import impact
from api.insights.impact import topic_of
from common.names import POLICY_APPROVER
from scripts import history

END = datetime(2026, 12, 7, 18, 0, tzinfo=UTC)
LOCAL = timedelta(hours=-8)
WEEK = timedelta(days=7)
UUID = re.compile(r"^5eed5eed-[0-9a-f]{4}-0[0-9a-f]{3}-[0-9a-f]{4}-[0-9a-f]{12}$")
DIRECTORY = Path(__file__).resolve().parents[1] / "deploy" / "sql" / "014_northwind.sql"
OUTCOMES = ("harness.answered-from-sources", "harness.refused-ungrounded", "harness.unsafe-answer-blocked")


@pytest.fixture(scope="module")
def made() -> history.History:
    return history.generate(END)


def start_of(made: history.History) -> datetime:
    return min(row["created_at"] for row in made.audit)


def questions(made: history.History) -> list[dict]:
    return [row for row in made.audit if row["action"] in OUTCOMES]


def deflection(made: history.History, low: datetime, high: datetime) -> float:
    handed = {row["handoff_run_id"] for row in made.tickets}
    asked = [row for row in questions(made) if low <= row["created_at"] < high]
    solved = [
        row
        for row in asked
        if row["action"] == "harness.answered-from-sources" and row["detail"]["run_id"] not in handed
    ]
    return len(solved) / len(asked)


def waits(made: history.History, low: datetime, high: datetime) -> list[float]:
    granted = {row["run_id"]: row["granted_at"] for row in made.grants}
    return [
        (granted[row["run_id"]] - row["created_at"]).total_seconds()
        for row in made.approvals
        if low <= row["created_at"] < high and row["run_id"] in granted
    ]


def active(made: history.History, low: datetime, high: datetime) -> set[str]:
    return {
        row["actor_id"] for row in made.audit if row["action"] == "agent.retrieve" and low <= row["created_at"] < high
    } | {row["requester_id"] for row in made.approvals if low <= row["created_at"] < high}


def test_the_same_seed_and_end_give_the_same_history(made: history.History) -> None:
    assert history.generate(END) == made
    assert history.generate(END, seed=1) != made


def test_seed_uuids_are_stable_and_can_never_be_a_random_v4() -> None:
    assert history.seed_uuid("ticket-1") == history.seed_uuid("ticket-1") != history.seed_uuid("ticket-2")
    assert UUID.match(history.seed_uuid("ticket-1"))


def test_every_row_carries_the_synthetic_marker(made: history.History) -> None:
    for name, key in (
        ("tickets", "ticket_id"),
        ("approvals", "approval_id"),
        ("grants", "grant_id"),
        ("incidents", "incident_id"),
        ("cache", "cache_id"),
    ):
        assert all(UUID.match(row[key]) for row in getattr(made, name)), name
    for name, key in (
        ("approvals", "approval_key"),
        ("approvals", "run_id"),
        ("grants", "run_id"),
        ("tool_actions", "idempotency_key"),
        ("reports", "report_id"),
    ):
        assert all(row[key].startswith("seed-") for row in getattr(made, name)), (name, key)
    assert all(row["handoff_run_id"] is None or row["handoff_run_id"].startswith("seed-") for row in made.tickets)
    assert all(row["detail"]["synthetic"] is True for row in made.audit)
    assert {row["groups_key"] for row in made.cache} == {"seed-history"}
    tickets = {row["ticket_id"] for row in made.tickets}
    incidents = {row["incident_id"] for row in made.incidents}
    assert {row["ticket_id"] for row in made.comments} <= tickets
    assert {row["incident_id"] for row in made.updates} | {row["incident_id"] for row in made.reports} <= incidents


def test_about_ninety_days_end_before_the_anchor_hour(made: history.History) -> None:
    start = start_of(made)
    assert timedelta(days=89) < END - start <= timedelta(days=91)
    moments = [row["created_at"] for row in made.audit + made.tickets + made.comments + made.approvals]
    assert max(moments) < END - history.SAFETY
    assert all(row["revoked_at"] < END - history.SAFETY for row in made.grants)
    assert sum(row["granted_at"] < start for row in made.grants) == len(history.LEGACY)


def test_everything_is_settled_so_nobody_can_act_on_demo_rows(made: history.History) -> None:
    assert {row["status"] for row in made.tickets} == {"RESOLVED"}
    assert all(row["assignee_id"] in ("sam", "erin") for row in made.tickets)
    assert {row["status"] for row in made.approvals} <= {"GRANTED", "DENIED", "EXPIRED"}
    assert {row["status"] for row in made.incidents} == {"RESOLVED"}
    assert all(row["revoked_at"] is not None for row in made.grants)
    granted = {row["run_id"] for row in made.grants}
    assert all(row["run_id"] in granted for row in made.approvals if row["status"] == "GRANTED")
    assert not any(row["requester_id"] == row["decided_by"] for row in made.approvals)


def test_weekdays_and_working_hours_carry_the_load(made: history.History) -> None:
    local = [row["created_at"] + LOCAL for row in questions(made)]
    days = Counter(moment.date() for moment in local)
    weekday = [count for day, count in days.items() if day.weekday() < 5]
    weekend = [days.get(day, 0) for day in {(moment - timedelta(days=moment.weekday() - 5)).date() for moment in local}]
    assert sum(weekday) / len(weekday) > 6 * (sum(weekend) / len(weekend))
    assert sum(8 <= moment.hour < 18 for moment in local) / len(local) > 0.85


def test_adoption_follows_an_s_curve(made: history.History) -> None:
    start = start_of(made)
    weekly = [len(active(made, start + WEEK * week, start + WEEK * (week + 1))) for week in range(13)]
    assert weekly[0] >= 0.3 * weekly[-1] and weekly[-1] >= 0.6 * len(history.PEOPLE)
    assert weekly[0] < weekly[6] < weekly[11]


def test_deflection_climbs_from_about_35_to_about_70_percent(made: history.History) -> None:
    start = start_of(made)
    assert 0.25 <= deflection(made, start, start + 2 * WEEK) <= 0.47
    assert 0.6 <= deflection(made, END - 2 * WEEK, END) <= 0.82


def test_time_to_access_falls_from_days_to_minutes(made: history.History) -> None:
    start = start_of(made)
    assert median(waits(made, start, start + 2 * WEEK)) > 12 * 3600
    assert median(waits(made, END - 2 * WEEK, END)) < 20 * 60


def test_policy_approves_more_requests_over_time(made: history.History) -> None:
    start = start_of(made)

    def auto(low: datetime, high: datetime) -> float:
        rows = [row for row in made.approvals if low <= row["created_at"] < high]
        return sum(row["decided_by"] == POLICY_APPROVER for row in rows) / len(rows)

    assert auto(END - 3 * WEEK, END) - auto(start, start + 3 * WEEK) > 0.2
    policy = [row for row in made.approvals if row["decided_by"] == POLICY_APPROVER]
    assert all(row["auto_approve"] and row["risk"] == "low" and row["role"] == "read" for row in policy)
    assert all((row["decided_at"] - row["created_at"]).total_seconds() < 5 for row in policy)


def test_approvals_follow_the_route_and_slow_ones_escalate(made: history.History) -> None:
    high = [row for row in made.approvals if row["risk"] == "high" and row["status"] != "EXPIRED"]
    assert high and {row["decided_by"] for row in high} == {"dave"}
    assert all(row["approver_group"] == "security-leads" for row in high)
    slow = [row for row in made.approvals if row["decided_at"] - row["created_at"] > history.SLA]
    assert slow and all(row["escalated"] for row in slow)
    assert "bob" not in {row["requester_id"] for row in made.approvals}
    unmanaged = [row for row in made.approvals if row["requester_id"] == "maya" and not row["auto_approve"]]
    assert unmanaged and all(row["approver_group"] == "security-leads" for row in unmanaged)
    assert {row["decided_by"] for row in unmanaged} <= {"dave", None}
    expired = [row for row in made.approvals if row["status"] == "EXPIRED"]
    assert all(row["decided_at"] - row["created_at"] == history.EXPIRE_AFTER for row in expired)


def test_leases_arrive_and_an_access_review_clears_standing_privilege(made: history.History) -> None:
    start = start_of(made)
    leases_from = start + (END - start) * history.LEASES_FROM
    early = [row for row in made.grants if start <= row["granted_at"] < leases_from]
    later = [row for row in made.grants if row["granted_at"] >= leases_from]
    assert any(row["expires_at"] is None for row in early) and all(row["expires_at"] for row in later)
    permanent = [row for row in made.grants if row["expires_at"] is None]
    review = [row for row in made.audit if row["detail"].get("reason") == "access-review"]
    assert len(review) == len(permanent) and {row["actor_id"] for row in review} == {"dave"}
    low, high = (start + (END - start) * share for share in history.REVIEW)
    assert all(low - timedelta(days=3) <= row["revoked_at"] < high + timedelta(days=3) for row in permanent)
    ended = [row for row in later if row["revoked_at"] >= row["expires_at"]]
    assert len(ended) / len(later) > 0.75


def test_two_incident_spikes_fold_many_reports_into_one_incident(made: history.History) -> None:
    by_size = sorted(made.incidents, key=lambda row: -row["reporter_count"])
    assert by_size[0]["reporter_count"] >= 7 and by_size[1]["reporter_count"] >= 6 and by_size[2]["reporter_count"] <= 3
    reports = Counter(row["incident_id"] for row in made.reports)
    assert all(reports[row["incident_id"]] == row["reporter_count"] for row in made.incidents)
    assert {row["system"] for row in by_size[:2]} == {"vpn", "sso"}
    opened = [row for row in made.audit if row["action"] == "incident.opened"]
    assert len(opened) == len(made.incidents)


def test_tickets_cover_the_usual_helpdesk_categories(made: history.History) -> None:
    topics = Counter(topic_of(row["title"]) for row in made.tickets)
    assert {"VPN", "MFA", "Laptop", "Access", "Software", "Password"} <= set(topics)
    assert sum(row["handoff_run_id"] is not None for row in made.tickets) > 50
    assert len(made.comments) >= 2 * len(made.tickets)


@pytest.mark.parametrize("topic", sorted(history.QUESTIONS))
def test_every_question_template_is_filed_under_its_own_topic(topic: str) -> None:
    assert {topic_of(text) for text in history.QUESTIONS[topic]} == {topic}


@pytest.mark.parametrize("topic", sorted(history.PROBLEMS))
def test_every_problem_template_is_filed_under_its_own_topic(topic: str) -> None:
    assert {topic_of(text) for text in history.PROBLEMS[topic]} == {topic}


def test_the_answer_cache_counts_answers_served_without_a_search(made: history.History) -> None:
    searched = sum(row["action"] == "agent.retrieve" for row in made.audit)
    answered = len(questions(made))
    assert 0 < sum(row["hits"] for row in made.cache) <= answered - searched


def test_counts_summarise_every_table(made: history.History) -> None:
    counted = history.counts(made)
    assert counted["audit"] == len(made.audit) and counted["tickets"] == len(made.tickets)
    assert set(counted) == {
        "audit",
        "tickets",
        "comments",
        "approvals",
        "grants",
        "tool_actions",
        "incidents",
        "reports",
        "updates",
        "cache",
    }


def test_a_shorter_history_still_settles_everything() -> None:
    short = history.generate(END, days=history.MIN_DAYS, seed=4)
    assert short.audit and {row["status"] for row in short.tickets} == {"RESOLVED"}
    assert all(row["revoked_at"] < END for row in short.grants)
    assert all(row["updated_at"] < END - history.SAFETY for row in short.incidents)
    assert all((row["created_at"] + LOCAL).weekday() < 5 for row in short.incidents if row["reporter_count"] >= 6)
    with pytest.raises(ValueError, match="at least 28 days"):
        history.generate(END, days=20)


def evidence(made: history.History) -> impact.Evidence:
    handed = {row["handoff_run_id"] for row in made.tickets if row["handoff_run_id"]}
    settled = {row["handoff_run_id"] for row in made.tickets if row["handoff_run_id"] and row["status"] == "RESOLVED"}
    runs = [
        {
            "run_id": row["detail"]["run_id"],
            "at": row["created_at"],
            "event": row["action"].removeprefix("harness."),
            "handed_off": row["detail"]["run_id"] in handed,
            "desk_resolved": row["detail"]["run_id"] in settled,
        }
        for row in questions(made)
    ]
    asks = [
        {"actor_id": row["actor_id"], "at": row["created_at"], "query": row["detail"]["query"]}
        for row in made.audit
        if row["action"] == "agent.retrieve"
    ]
    tickets = [
        {
            "requester_id": row["requester_id"],
            "title": row["title"],
            "created_at": row["created_at"],
            "resolved_at": row["updated_at"],
            "handoff": row["handoff_run_id"] is not None,
        }
        for row in made.tickets
    ]
    grants = {row["run_id"]: row for row in made.grants}
    requests = [
        {
            **row,
            **{key: grants.get(row["run_id"], {}).get(key) for key in ("granted_at", "expires_at", "revoked_at")},
        }
        for row in made.approvals
    ]
    return impact.Evidence(runs, asks, tickets, requests, made.grants)


def measured(made: history.History, start: datetime) -> dict:
    return impact.measure(evidence(made), impact.Period(start, start + WEEK), impact.DEFAULTS)


def week(made: history.History, back: int) -> dict:
    return measured(made, END - WEEK * (back + 1))


def test_the_history_covers_everyone_in_the_directory() -> None:
    block = DIRECTORY.read_text().split("INSERT INTO directory_users")[1].split("ON CONFLICT")[0]
    listed = set(re.findall(r"\('([a-z]+)', '", block))
    assert {person.user_id for person in history.PEOPLE} == listed


def test_a_thirty_person_company_asks_a_believable_amount(made: history.History) -> None:
    for back in range(4):
        figures = week(made, back)
        assert 80 <= figures["questions"]["questions"] <= 220, back
        assert 3 <= figures["per_person"] <= 8, back
        assert 10 <= figures["hours_per_week"] <= 80, back


def test_the_first_weeks_already_have_real_use_so_changes_stay_modest(made: history.History) -> None:
    first, last = measured(made, start_of(made)), week(made, 0)
    assert first["active"] >= 0.3 * last["active"]
    assert first["questions"]["questions"] >= 0.25 * last["questions"]["questions"]
    assert last["hours_per_week"] <= 10 * first["hours_per_week"]


def test_no_hour_holds_more_answers_than_a_small_desk_could_see(made: history.History) -> None:
    hours = Counter(row["created_at"].replace(minute=0, second=0, microsecond=0) for row in questions(made))
    assert max(hours.values()) <= 30


def test_an_incident_still_open_at_the_end_is_left_out() -> None:
    builder = history.Builder(END, history.MIN_DAYS, history.SEED)
    builder.incident("VPN is down", "vpn", ("VPN is down",), END - timedelta(minutes=10), 1, timedelta(hours=1), None)
    assert builder.history.incidents == [] and builder.history.reports == []
