from datetime import date

import pytest

from api.lifecycle import services
from common.models import (
    BirthrightPolicy,
    DirectoryEntry,
    LifecycleAsk,
    LifecyclePlan,
    LifecycleProgress,
    LifecycleRequest,
    LifecycleResult,
    PlannedRevoke,
    Resource,
    UserContext,
)
from tests.fakes import (
    FakeAudit,
    FakeBirthrights,
    FakeEvents,
    FakeLifecycleApprovals,
    FakeLiveGrants,
    FakeNotifier,
    FakeOwnedResources,
    FakePeopleStore,
)

PEOPLE = (
    DirectoryEntry("maya", "Maya Chen", "CEO", "Executive", None, ["employees", "managers"]),
    DirectoryEntry("dave", "Dave Okafor", "CISO", "Security", "maya", ["employees", "managers", "security-leads"]),
    DirectoryEntry("helen", "Helen Brooks", "Head of People", "People", "maya", ["employees", "people-ops"]),
    DirectoryEntry("ravi", "Ravi Menon", "VP Engineering", "Engineering", "maya", ["employees", "managers"]),
    DirectoryEntry("carol", "Carol Smith", "Eng manager", "Engineering", "ravi", ["employees", "managers"]),
    DirectoryEntry("alice", "Alice Wong", "Engineer", "Engineering", "carol", ["employees"]),
    DirectoryEntry("leo", "Leo Martin", "Engineer", "Engineering", "carol", ["employees"]),
    DirectoryEntry("fiona", "Fiona Clarke", "CFO", "Finance", "maya", ["employees", "managers"]),
    DirectoryEntry("bob", "Bob Taylor", "Contractor", "Engineering", "carol", ["contractors"]),
    DirectoryEntry("gone", "Gone Person", "Engineer", "Engineering", "carol", ["employees"], active=False),
)
RESOURCES = (
    Resource(
        "finance-reports", "Finance reports", "file-share", "medium", read_audience=("dept:Finance",), connector="gcs"
    ),
    Resource("analytics", "Analytics sandbox", "database", "low", connector="bigquery"),
    Resource(
        "eng-artifacts", "Eng artifacts", "file-share", "low", read_audience=("dept:Engineering",), owner_id="leo"
    ),
    Resource("wiki", "Wiki", "saas", "low"),
)
POLICIES = (
    BirthrightPolicy("fin-reports", "finance-reports", "read", department="Finance", description="Close books"),
    BirthrightPolicy("fin-analytics", "analytics", "read", department="Finance"),
    BirthrightPolicy("eng-artifacts", "eng-artifacts", "read", department="Engineering"),
    BirthrightPolicy("eng-analytics", "analytics", "read", department="Engineering"),
    BirthrightPolicy("wiki", "wiki", "read", group="employees"),
    BirthrightPolicy("wiki-again", "wiki", "read", department="Engineering"),
    BirthrightPolicy("ghost", "retired", "read", department="Engineering"),
    BirthrightPolicy("sales-reports", "finance-reports", "read", department="Sales"),
)
HELEN = UserContext("helen", ["employees", "people-ops"])
CAROL = UserContext("carol", ["employees", "managers"])
ALICE = UserContext("alice", ["employees"])
FIONA = UserContext("fiona", ["employees", "managers"])
DAVE = UserContext("dave", ["employees", "managers", "security-leads"])


def grant(grant_id: str, user: str, system: str, role: str = "read", connector: str | None = None) -> dict:
    return {"grant_id": grant_id, "requester_id": user, "system": system, "role": role, "connector": connector}


def world(grants=(), approvals=()):
    return {
        "store": FakePeopleStore(PEOPLE),
        "policies": FakeBirthrights(POLICIES),
        "resources": FakeOwnedResources(RESOURCES),
        "grants": FakeLiveGrants(grants),
        "approvals": FakeLifecycleApprovals(approvals),
        "events": FakeEvents(),
        "notifier": FakeNotifier(),
        "audit": FakeAudit(),
    }


def test_who_may_manage_and_onboard() -> None:
    people = {person.user_id: person for person in PEOPLE}
    assert services.may_manage(HELEN, "alice", people) is True
    assert services.may_manage(CAROL, "alice", people) is True
    assert services.may_manage(UserContext("ravi", ["managers"]), "alice", people) is True
    assert services.may_manage(FIONA, "alice", people) is False
    assert services.may_manage(DAVE, "dave", people) is False
    assert services.may_manage(UserContext("carol", ["employees"]), "alice", people) is False
    assert services.may_onboard(HELEN, "") and services.may_onboard(CAROL) and services.may_onboard(CAROL, "carol")
    assert not services.may_onboard(CAROL, "fiona") and not services.may_onboard(ALICE)


def test_a_cloud_identity_comes_from_the_template() -> None:
    assert services.principal_for("nina", "persona-{user_id}@p.iam.gserviceaccount.com") == (
        "persona-nina@p.iam.gserviceaccount.com"
    )
    assert services.principal_for("nina", "") == ""


async def test_a_joiner_gets_each_birthright_once_through_the_normal_request_path() -> None:
    w = world(grants=[grant("g-0", "nina", "Wiki")])
    nina = DirectoryEntry("nina", "Nina Shah", "Analyst", "Finance", "fiona", ["employees"])
    plan = await services.plan_joiner(nina, w["policies"], w["resources"], w["grants"])
    assert [(g.resource_id, g.role, g.live) for g in plan.grants] == [
        ("finance-reports", "read", True),
        ("analytics", "read", True),
    ]
    assert plan.grants[0].why == "Birthright access for the Finance department: Close books"
    run = plan.runs[0]
    assert (run.user.user_id, run.user.groups, run.preset.name, run.preset.requires_approval) == (
        "nina",
        ["employees"],
        "request_access",
        True,
    )
    assert run.preset.arguments == {
        "system": "Finance reports",
        "role": "read",
        "reason": plan.grants[0].why,
        "birthright": "fin-reports",
    }
    assert "runs" not in services.describe(plan) and services.describe(plan)["grants"][0]["name"] == "Finance reports"


async def test_a_joiner_plan_skips_unknown_resources_closed_audiences_and_held_write_access() -> None:
    w = world(grants=[grant("g-1", "ed", "Analytics sandbox", "write")])
    engineer = DirectoryEntry("ed", "Ed", "Engineer", "Engineering", "carol", ["employees"])
    plan = await services.plan_joiner(engineer, w["policies"], w["resources"], w["grants"])
    assert [g.resource_id for g in plan.grants] == ["eng-artifacts", "wiki"]
    assert plan.notes == ["Policy ghost names retired, which is not in the catalog"]
    seller = DirectoryEntry("sy", "Sy", "Seller", "Sales", None, ["employees"])
    sales = await services.plan_joiner(seller, w["policies"], w["resources"], w["grants"])
    assert sales.notes == ["Finance reports read is not open to Sales, so it is skipped"]


async def test_a_contractor_gets_no_automatic_access() -> None:
    w = world()
    plan = await services.plan_joiner(PEOPLE[8], w["policies"], w["resources"], w["grants"])
    assert plan.grants == [] and plan.runs == [] and "contractor" in plan.notes[0]


async def test_a_mover_gains_the_new_baseline_loses_the_old_and_keeps_requested_access_for_review() -> None:
    w = world(
        grants=[
            grant("g-1", "alice", "Eng artifacts", connector="gcs"),
            grant("g-2", "alice", "Analytics sandbox"),
            grant("g-3", "alice", "Wiki"),
            grant("g-4", "alice", "Payroll"),
        ],
        approvals=[
            {"approval_id": "a-1", "run_id": "r-1", "requester_id": "alice", "approver_id": "carol"},
            {"approval_id": "a-2", "run_id": "r-2", "requester_id": "alice", "approver_id": None},
        ],
    )
    before = PEOPLE[5]
    after = DirectoryEntry("alice", "Alice Wong", "Analyst", "Finance", "fiona", ["employees"])
    plan = await services.plan_mover(before, after, w["policies"], w["resources"], w["grants"], w["approvals"], 300)
    assert [g.resource_id for g in plan.grants] == ["finance-reports"]
    assert [(r.grant_id, r.live, r.why) for r in plan.revokes] == [
        ("g-1", True, "Only the Engineering baseline justified it")
    ]
    assert [k.grant_id for k in plan.keeps] == ["g-4"]
    assert (plan.reroutes, plan.overlap_seconds, plan.handover_to) == (1, 300, "fiona")


async def test_a_manager_change_inside_the_team_revokes_nothing_and_waits_for_nothing() -> None:
    w = world(grants=[grant("g-4", "alice", "Payroll")])
    after = DirectoryEntry("alice", "Alice Wong", "Engineer", "Engineering", "ravi", ["employees"])
    plan = await services.plan_mover(PEOPLE[5], after, w["policies"], w["resources"], w["grants"], w["approvals"], 300)
    assert (plan.revokes, plan.keeps, plan.overlap_seconds, plan.reroutes) == ([], [], 0, 0)
    same = await services.plan_mover(
        PEOPLE[5], PEOPLE[5], w["policies"], w["resources"], w["grants"], w["approvals"], 9
    )
    assert same.reroutes == 0


async def test_a_leaver_plan_lists_everything_that_will_end_and_who_takes_over() -> None:
    w = world(
        grants=[grant("g-1", "leo", "Eng artifacts", connector="gcs"), grant("g-2", "leo", "Wiki")],
        approvals=[
            {"approval_id": "a-1", "run_id": "r-1", "requester_id": "leo", "approver_id": "carol"},
            {"approval_id": "a-2", "run_id": "r-2", "requester_id": "bob", "approver_id": "leo"},
        ],
    )
    plan = await services.plan_leaver(PEOPLE[6], w["store"], w["grants"], w["approvals"], w["resources"])
    assert [r.grant_id for r in plan.revokes] == ["g-1", "g-2"]
    assert (plan.cancels, plan.owed, plan.owned, plan.disable) == (1, 1, ["Eng artifacts"], True)
    assert (plan.handover_to, plan.handover_name) == ("carol", "Carol Smith")
    boss = await services.plan_leaver(PEOPLE[0], w["store"], w["grants"], w["approvals"], w["resources"])
    assert (boss.handover_to, boss.handover_name) == (None, "the security leads")
    assert "Dave Okafor" in boss.reports


async def test_a_new_person_is_validated_before_anything_is_written() -> None:
    store = FakePeopleStore(PEOPLE)
    args = ("Nina Shah", "Analyst", "Finance", "fiona", "employees", "persona-{user_id}@x.iam.gserviceaccount.com")
    nina = await services.new_person(HELEN, store, " Nina ", *args)
    assert (nina.user_id, nina.groups, nina.cloud_principal) == (
        "nina",
        ["employees"],
        "persona-nina@x.iam.gserviceaccount.com",
    )
    with pytest.raises(services.LifecycleForbiddenError):
        await services.new_person(CAROL, store, "nina", *args)
    assert (await services.new_person(FIONA, store, "nina", *args)).manager_id == "fiona"
    problems = [
        ("N", *args),
        ("alice", *args),
        ("nina", "Nina", "Analyst", "Finance", "fiona", "security-leads", ""),
        ("nina", "", "Analyst", "Finance", "fiona", "employees", ""),
        ("nina", "x" * 81, "Analyst", "Finance", "fiona", "employees", ""),
        ("nina", "Nina", "Analyst", " ", "fiona", "employees", ""),
        ("nina", "Nina", "Analyst", "Finance", "gone", "employees", ""),
        ("nina", "Nina", "Analyst", "Finance", "nobody", "employees", ""),
    ]
    for problem in problems:
        with pytest.raises(services.LifecycleError):
            await services.new_person(HELEN, store, *problem)
    with pytest.raises(services.LifecycleError, match="reports to"):
        await services.new_person(HELEN, store, "nina", "Nina", "", "Finance", None, "contractors", "")
    with pytest.raises(services.LifecycleError, match="department from the directory"):
        await services.new_person(HELEN, store, "nina", "Nina", "", "Finanse", "fiona", "employees", "")


TODAY = date(2026, 12, 10)


def test_a_chosen_day_becomes_a_moment_in_utc() -> None:
    assert services.effective_at("", TODAY, end_of_day=True) == ""
    assert services.effective_at("2026-12-11", TODAY, end_of_day=True) == "2026-12-12T00:00:00+00:00"
    assert services.effective_at("2026-12-10", TODAY, end_of_day=True) == "2026-12-11T00:00:00+00:00"
    assert services.effective_at("2026-12-10", TODAY, end_of_day=False) == ""
    assert services.effective_at("2026-12-14", TODAY, end_of_day=False) == "2026-12-14T00:00:00+00:00"
    for day, problem in [("Friday", "YYYY-MM-DD"), ("2026-12-09", "past"), ("2028-01-01", "within")]:
        with pytest.raises(services.LifecycleError, match=problem):
            services.effective_at(day, TODAY, end_of_day=True)


def test_a_joiner_starts_on_a_day_and_only_a_contractor_has_an_end_day() -> None:
    assert services.joiner_dates("employees", "", "", TODAY) == ("", "")
    assert services.joiner_dates("employees", "2026-12-14", "", TODAY) == ("2026-12-14T00:00:00+00:00", "")
    assert services.joiner_dates("contractors", "", "2027-03-31", TODAY) == ("", "2027-04-01T00:00:00+00:00")
    problems = [
        ("employees", "", "2027-03-31", "Only a contractor"),
        ("contractors", "", "", "needs an end date"),
        ("contractors", "2027-01-05", "2027-01-04", "after the start"),
    ]
    for group, start, end, problem in problems:
        with pytest.raises(services.LifecycleError, match=problem):
            services.joiner_dates(group, start, end, TODAY)


def test_a_moment_reads_as_a_day_and_time_in_utc() -> None:
    assert services.when("2026-12-12T00:00:00+00:00") == "12 Dec 2026, 00:00 UTC"


async def test_a_scheduled_offboarding_keeps_the_account_until_the_effective_time() -> None:
    w = world()
    moment = "2026-12-12T00:00:00+00:00"
    left = await services.offboard(PEOPLE[6], CAROL, "Last day is Friday", w["store"], w["events"], w["audit"], moment)
    assert (left.kind, left.effective_at, w["store"].entries["leo"].active) == ("leaver", moment, True)
    assert w["events"].events[left.event_id]["summary"]["effective_at"] == moment
    assert (
        w["events"].steps[left.event_id]["scheduled"]["title"]
        == "Scheduled: sign-in and access end 12 Dec 2026, 00:00 UTC"
    )


async def test_a_joiner_who_starts_later_gets_access_on_their_first_day() -> None:
    w = world()
    nina = DirectoryEntry("nina", "Nina Shah", "Analyst", "Finance", "fiona", ["employees"])
    moment = "2026-12-14T00:00:00+00:00"
    joined = await services.onboard(nina, HELEN, "Starts Monday", w["store"], w["events"], w["audit"], moment)
    assert joined.effective_at == moment
    assert w["events"].steps[joined.event_id]["scheduled"]["title"] == "Scheduled: access starts 14 Dec 2026, 00:00 UTC"


async def test_a_contractor_is_offboarded_on_the_day_their_contract_ends() -> None:
    w = world()
    sam = DirectoryEntry("sam", "Sam Lee", "Designer", "Engineering", "carol", ["contractors"])
    assert await services.schedule_contract_end(sam, CAROL, "", w["events"], w["audit"]) is None
    moment = "2027-04-01T00:00:00+00:00"
    ending = await services.schedule_contract_end(sam, CAROL, moment, w["events"], w["audit"])
    assert (ending.kind, ending.user_id, ending.effective_at, ending.before.active) == ("leaver", "sam", moment, True)
    event = w["events"].events[ending.event_id]
    assert (event["reason"], w["events"].steps[ending.event_id]["scheduled"]["title"]) == (
        "The contract ends",
        "Scheduled: sign-in and access end 1 Apr 2027, 00:00 UTC",
    )


async def test_a_move_is_validated_and_changes_only_what_was_asked() -> None:
    store = FakePeopleStore(PEOPLE)
    before, after = await services.moved_person(CAROL, store, "alice", "Finance", "", "fiona")
    assert (after.department, after.title, after.manager_id, before.department) == (
        "Finance",
        "Engineer",
        "fiona",
        "Engineering",
    )
    _, retitled = await services.moved_person(HELEN, store, "alice", "", "Staff engineer", None)
    assert (retitled.department, retitled.title) == ("Engineering", "Staff engineer")
    _, top = await services.moved_person(HELEN, store, "maya", "", "Chief executive", None)
    assert (top.title, top.manager_id) == ("Chief executive", None)
    with pytest.raises(services.LifecycleError, match="Nothing changes"):
        await services.moved_person(HELEN, store, "alice", "Engineering", "", "carol")
    with pytest.raises(services.LifecycleError, match="themselves"):
        await services.moved_person(HELEN, store, "carol", "", "", "alice")
    with pytest.raises(services.LifecycleNotFoundError):
        await services.moved_person(HELEN, store, "nobody", "Finance", "", None)
    with pytest.raises(services.LifecycleForbiddenError):
        await services.moved_person(FIONA, store, "alice", "Finance", "", None)
    with pytest.raises(services.LifecycleError, match="already left"):
        await services.leaving_person(HELEN, store, "gone")
    assert (await services.leaving_person(CAROL, store, "leo")).user_id == "leo"


@pytest.mark.parametrize(
    ("before", "after", "kind"),
    [
        (None, PEOPLE[5], "joiner"),
        (None, PEOPLE[9], None),
        (PEOPLE[9], PEOPLE[5], "joiner"),
        (PEOPLE[5], PEOPLE[9], "leaver"),
        (PEOPLE[5], DirectoryEntry("alice", "Alice", "Lead", "Engineering", "carol", ["employees"]), None),
        (PEOPLE[5], DirectoryEntry("alice", "Alice", "Engineer", "Finance", "carol", ["employees"]), "mover"),
        (PEOPLE[5], DirectoryEntry("alice", "Alice", "Engineer", "Engineering", "carol", ["managers"]), "mover"),
    ],
)
def test_a_directory_change_is_classified_as_a_lifecycle_event(before, after, kind) -> None:
    assert services.lifecycle_kind(before, after) == kind


async def test_onboarding_moving_and_offboarding_write_the_directory_and_open_an_event() -> None:
    w = world()
    nina = DirectoryEntry("nina", "Nina Shah", "Analyst", "Finance", "fiona", ["employees"])
    joined = await services.onboard(nina, HELEN, " hired ", w["store"], w["events"], w["audit"])
    assert (joined.kind, joined.user_id, joined.before, joined.overlap_seconds) == ("joiner", "nina", None, 0)
    assert w["events"].events[joined.event_id]["reason"] == "hired"
    with pytest.raises(services.LifecycleError, match="already"):
        await services.onboard(nina, HELEN, "", w["store"], w["events"], w["audit"])
    before, after = await services.moved_person(CAROL, w["store"], "alice", "Finance", "", "fiona")
    moved = await services.move(before, after, CAROL, "Joining the close team", w["store"], w["events"], w["audit"], 60)
    assert (moved.before.department, moved.overlap_seconds, w["store"].entries["alice"].department) == (
        "Engineering",
        60,
        "Finance",
    )
    with pytest.raises(services.LifecycleError, match="reason"):
        await services.move(before, after, CAROL, "short", w["store"], w["events"], w["audit"], 60)
    left = await services.offboard(PEOPLE[6], CAROL, "Last day is today", w["store"], w["events"], w["audit"])
    assert (left.kind, w["store"].entries["leo"].active, left.before.active) == ("leaver", False, True)
    assert [entry[1] for entry in w["audit"].entries] == [
        "lifecycle.joiner-started",
        "lifecycle.mover-started",
        "lifecycle.leaver-started",
    ]


def request(kind: str, user: str = "alice", before: DirectoryEntry | None = None, actor: str = "carol"):
    return LifecycleRequest("evt-1", kind, user, actor, before, 300 if kind == "mover" else 0)


async def test_planning_inside_the_workflow_records_a_step_for_each_kind() -> None:
    w = world(grants=[grant("g-1", "leo", "Eng artifacts")])
    await w["events"].open("alice", "joiner", "helen", "people", "", {})
    args = (w["store"], w["policies"], w["resources"], w["grants"], w["approvals"], w["events"])
    joiner = await services.plan(request("joiner"), *args)
    assert joiner.kind == "joiner" and [g.resource_id for g in joiner.grants] == ["eng-artifacts", "analytics", "wiki"]
    moved = DirectoryEntry("alice", "Alice", "Analyst", "Finance", "fiona", ["employees"])
    mover = await services.plan(request("mover", before=moved), *args)
    assert mover.kind == "mover"
    same = await services.plan(LifecycleRequest("evt-1", "mover", "alice", "carol"), *args)
    assert same.revokes == []
    leaver = await services.plan(request("leaver", "leo"), *args)
    assert [r.grant_id for r in leaver.revokes] == ["g-1"]
    assert w["events"].steps["evt-1"]["planned"]["title"] == "Planned 3 birthright grants"
    with pytest.raises(services.LifecycleNotFoundError):
        await services.plan(request("joiner", "nobody"), *args)


def test_planned_titles_read_naturally() -> None:
    assert services._planned_title(LifecyclePlan("mover", "a", "A")) == "Planned 0 new grants and 0 removals"
    leaver = LifecyclePlan("leaver", "a", "A", handover_name="Carol", revokes=[PlannedRevoke("g", "s", "read", "")])
    assert services._planned_title(leaver) == "Planned 1 removal and a handover to Carol"


async def test_disabling_an_account_is_safe_to_repeat() -> None:
    w = world()
    assert await services.disable_account(request("leaver", "leo"), w["store"], w["events"], w["audit"]) is True
    assert await services.disable_account(request("leaver", "leo"), w["store"], w["events"], w["audit"]) is False
    assert w["audit"].entries == [("lifecycle", "lifecycle.account-disabled", {"user_id": "leo"})]


async def test_a_leavers_open_requests_are_cancelled_and_their_approvers_told() -> None:
    w = world(
        approvals=[
            {"approval_id": "a-1", "run_id": "r-1", "requester_id": "leo", "approver_id": "carol"},
            {"approval_id": "a-2", "run_id": "r-2", "requester_id": "leo", "approver_id": None},
        ]
    )
    runs = await services.cancel_requests(
        request("leaver", "leo"), w["store"], w["approvals"], w["events"], w["notifier"]
    )
    assert runs == ["r-1", "r-2"]
    again = await services.cancel_requests(
        request("leaver", "leo"), w["store"], w["approvals"], w["events"], w["notifier"]
    )
    assert again == ["r-1", "r-2"]
    assert [sent[0] for sent in w["notifier"].sent] == [("carol",)]
    assert w["approvals"].rows[0]["note"] == "Cancelled because Leo Martin left the company"


async def test_a_movers_open_requests_follow_them_to_their_new_manager() -> None:
    w = world(
        approvals=[
            {"approval_id": "a-1", "run_id": "r-1", "requester_id": "alice", "approver_id": "carol"},
            {"approval_id": "a-2", "run_id": "r-2", "requester_id": "alice", "approver_id": None},
        ]
    )
    w["store"].entries["alice"].manager_id = "fiona"
    moved = request("mover", before=PEOPLE[5])
    args = (w["store"], w["approvals"], w["events"], w["notifier"])
    assert await services.reroute_approvals(moved, *args) == 1
    assert (w["approvals"].rows[0]["approver_id"], w["notifier"].sent[0][0]) == ("fiona", ("fiona",))
    assert await services.reroute_approvals(moved, *args) == 0
    assert len(w["notifier"].sent) == 1
    assert await services.reroute_approvals(request("mover", before=None), *args) == 0
    w["store"].entries["alice"].manager_id = None
    assert await services.reroute_approvals(request("mover", before=PEOPLE[5]), *args) == 0


async def test_requests_go_to_the_security_leads_when_the_new_manager_cannot_approve() -> None:
    w = world(approvals=[{"approval_id": "a-1", "run_id": "r-1", "requester_id": "alice", "approver_id": "carol"}])
    w["store"].entries["alice"].manager_id = "helen"
    await services.reroute_approvals(
        request("mover", before=PEOPLE[5]), w["store"], w["approvals"], w["events"], w["notifier"]
    )
    assert (w["approvals"].rows[0]["approver_group"], w["notifier"].sent[0][0]) == (
        "security-leads",
        "group:security-leads",
    )


async def test_revokes_are_confirmed_after_the_overlap_window() -> None:
    w = world(grants=[grant("g-1", "alice", "Eng artifacts"), grant("g-2", "alice", "Analytics sandbox")])
    planned = LifecyclePlan(
        "mover",
        "alice",
        "Alice",
        revokes=[
            PlannedRevoke("g-1", "Eng artifacts", "read", ""),
            PlannedRevoke("g-2", "Analytics sandbox", "read", ""),
            PlannedRevoke("g-9", "Wiki", "read", ""),
        ],
    )
    w["store"].entries["alice"].department = "Finance"
    args = (w["store"], w["policies"], w["resources"], w["grants"])
    kept = await services.confirm_revokes(request("mover"), planned, *args)
    assert [r.grant_id for r in kept] == ["g-1"]
    w["store"].entries["alice"].department = "Engineering"
    assert await services.confirm_revokes(request("mover"), planned, *args) == []


async def test_a_leaver_hands_approvals_resources_and_reports_to_their_manager() -> None:
    w = world(approvals=[{"approval_id": "a-2", "run_id": "r-2", "requester_id": "bob", "approver_id": "leo"}])
    w["store"].entries["bob"].manager_id = "leo"
    args = (w["store"], w["approvals"], w["resources"], w["events"], w["notifier"])
    handed = await services.hand_over(request("leaver", "leo"), *args)
    assert handed == {"approvals": 1, "resources": ["Eng artifacts"], "reports": ["bob"], "to": "carol"}
    assert (
        w["notifier"].sent[0][2]
        == "Leo Martin left; you now have 1 approval, ownership of Eng artifacts, 1 direct report"
    )
    again = await services.hand_over(request("leaver", "leo"), *args)
    assert again == {"approvals": 0, "resources": [], "reports": [], "to": "carol"}
    assert len(w["notifier"].sent) == 1


async def test_a_leaver_without_a_manager_hands_over_to_the_security_leads() -> None:
    w = world(approvals=[{"approval_id": "a-2", "run_id": "r-2", "requester_id": "dave", "approver_id": "maya"}])
    handed = await services.hand_over(
        request("leaver", "maya"), w["store"], w["approvals"], w["resources"], w["events"], w["notifier"]
    )
    assert handed["to"] is None and "dave" in handed["reports"]
    assert w["approvals"].rows[0]["approver_group"] == "security-leads"
    assert w["notifier"].sent[0][0] == "group:security-leads"


async def test_progress_steps_count_what_happened() -> None:
    events = FakeEvents()
    await services.record_progress(
        LifecycleProgress(request("joiner"), "granted", {"read on Wiki": "COMPLETED", "read on X": "PENDING"}), events
    )
    await services.record_progress(
        LifecycleProgress(request("leaver"), "removed", {"read on Wiki": "REVOKED", "read on X": "ENDED"}), events
    )
    assert events.steps["evt-1"]["granted"]["title"] == "Granted 1 of 2 birthrights"
    assert events.steps["evt-1"]["removed"]["title"] == "Removed 2 of 2 grants"


async def _finished(kind: str, user: str, plan: LifecyclePlan, granted=None, removed=None, live=()):
    w = world(grants=live)
    await w["events"].open(user, kind, "carol", "people", "", {})
    result = LifecycleResult(request(kind, user), plan, granted or {}, removed or {}, 8.96)
    outcome = await services.finish(result, w["store"], w["grants"], w["events"], w["notifier"], w["audit"])
    return outcome, w


async def test_a_joiner_finishes_with_a_welcome_that_explains_each_grant() -> None:
    w = world()
    nina = DirectoryEntry("alice", "Alice Wong", "", "Finance", "fiona", ["employees"])
    plan = await services.plan_joiner(nina, w["policies"], w["resources"], w["grants"])
    granted = {plan.grants[0].label: "COMPLETED", plan.grants[1].label: "PENDING", "read on Gone": "COMPLETED"}
    outcome, w = await _finished("joiner", "alice", plan, granted)
    assert (outcome["status"], outcome["waiting"], outcome["left"]) == (
        "COMPLETED",
        ["read on Analytics sandbox"],
        None,
    )
    welcome = w["notifier"].sent[0]
    assert welcome[:3] == (("alice",), "access", "Welcome, Alice: your access is ready")
    assert "read on Finance reports (Birthright access for the Finance department: Close books)" in welcome[3]
    assert "read on Gone (birthright)" in welcome[3] and "Still on the way: read on Analytics sandbox." in welcome[3]
    assert w["notifier"].sent[1][:3] == (("carol",), "role", "Alice Wong is set up with 2 birthright grants")
    assert w["events"].events["evt-1"]["status"] == "COMPLETED"
    plain, _ = await _finished("joiner", "alice", LifecyclePlan("joiner", "alice", "Alice"))
    assert plain["granted"] == []


async def test_a_mover_finishes_by_telling_the_person_and_asking_the_new_manager_to_review() -> None:
    plan = LifecyclePlan("mover", "alice", "Alice", keeps=[PlannedRevoke("g-4", "Payroll", "read", "")])
    outcome, w = await _finished(
        "mover", "alice", plan, {"read on Finance reports": "FAILED"}, {"read on Eng artifacts": "REVOKED"}
    )
    assert (outcome["status"], outcome["failed"], outcome["removed"]) == ("PARTIAL", ["read on Finance reports"], 1)
    assert [sent[0] for sent in w["notifier"].sent] == [("alice",), ("carol",), ("carol",)]
    assert w["notifier"].sent[1][2] == "Review Alice's access from their old team"
    quiet, w = await _finished("mover", "alice", LifecyclePlan("mover", "alice", "Alice"))
    assert len(w["notifier"].sent) == 2


async def test_a_leaver_report_proves_nothing_is_left() -> None:
    plan = LifecyclePlan("leaver", "leo", "Leo", cancels=1, handover_name="Carol Smith")
    outcome, w = await _finished("leaver", "leo", plan, removed={"read on Wiki": "REVOKED", "read on X": "ENDED"})
    assert (outcome["status"], outcome["removed"], outcome["left"], outcome["seconds"]) == ("COMPLETED", 2, 0, 9.0)
    report = w["notifier"].sent[0]
    assert report[0] == "group:security-leads"
    assert report[2] == "Leo Martin offboarded: 2 grants removed in 9.0 s, 0 left"
    assert report[3] == "Sign-in is off, 1 open request cancelled, handed over to Carol Smith."
    stuck, w = await _finished(
        "leaver", "leo", plan, removed={"read on Wiki": "FAILED"}, live=[grant("g-1", "leo", "Wiki")]
    )
    assert (stuck["status"], stuck["left"]) == ("PARTIAL", 1)
    assert w["notifier"].sent[0][3].endswith("Still retrying: read on Wiki.")


async def test_a_system_started_event_only_tells_the_manager() -> None:
    w = world()
    await w["events"].open("alice", "joiner", "scim", "scim", "", {})
    result = LifecycleResult(
        LifecycleRequest("evt-1", "joiner", "alice", "lifecycle"), LifecyclePlan("joiner", "a", "A")
    )
    await services.finish(result, w["store"], w["grants"], w["events"], w["notifier"], w["audit"])
    assert [sent[0] for sent in w["notifier"].sent] == [("alice",), ("carol",)]


async def test_the_lifecycle_view_shows_each_person_what_they_may_see() -> None:
    w = world()
    await w["events"].open("alice", "mover", "helen", "people", "", {})
    await w["events"].open("maya", "mover", "helen", "people", "", {})
    view = await services.lifecycle_view(CAROL, w["store"], w["events"], w["policies"], w["resources"])
    assert [event["user_id"] for event in view["events"]] == ["alice"]
    assert view["policies"][0]["resource"] == "Finance reports" and view["policies"][6]["resource"] is None
    assert "Finance" in view["departments"] and view["can_onboard"] is True
    assert view["manageable"] == ["alice", "bob", "leo"]
    admin = await services.lifecycle_view(HELEN, w["store"], w["events"], w["policies"], w["resources"])
    assert len(admin["events"]) == 2 and "maya" in admin["manageable"]


async def test_a_timeline_is_for_the_person_their_managers_and_admins() -> None:
    w = world()
    event_id = await w["events"].open("alice", "joiner", "helen", "people", "", {})
    await w["events"].step(event_id, "planned", "Planned", {})
    assert (await services.timeline(ALICE, "alice", w["store"], w["events"]))[0]["steps"][0]["key"] == "planned"
    assert len(await services.timeline(UserContext("ravi", ["managers"]), "alice", w["store"], w["events"])) == 1
    with pytest.raises(services.LifecycleForbiddenError):
        await services.timeline(FIONA, "alice", w["store"], w["events"])
    with pytest.raises(services.LifecycleNotFoundError):
        await services.timeline(HELEN, "nobody", w["store"], w["events"])


async def _prepared(ask, actor=HELEN):
    w = world(grants=[grant("g-1", "leo", "Eng artifacts")])
    args = (w["store"], w["policies"], w["resources"], w["grants"], w["approvals"], "persona-{user_id}@x", 120, TODAY)
    before, after, plan = await services.prepare(ask, actor, *args)
    request = await services.commit(
        ask, actor, before, after, w["store"], w["events"], w["audit"], 120, plan.effective_at
    )
    return before, after, plan, request, w


async def test_an_ask_is_prepared_and_committed_for_each_kind() -> None:
    join = LifecycleAsk("joiner", "nina", "Nina Shah", "Analyst", "Finance", "fiona", "employees", "")
    before, after, plan, started, w = await _prepared(join)
    assert (before, after.cloud_principal, plan.kind, started.kind) == (None, "persona-nina@x", "joiner", "joiner")
    assert "nina" in w["store"].entries
    move = LifecycleAsk("mover", "alice", department="Finance", manager_id="fiona", reason="Joins the close team")
    before, after, plan, started, w = await _prepared(move)
    assert (before.department, after.department, started.overlap_seconds) == ("Engineering", "Finance", 120)
    leave = LifecycleAsk("leaver", "leo", reason="Last day is Friday")
    before, after, plan, started, w = await _prepared(leave)
    assert (after.active, [r.grant_id for r in plan.revokes], w["store"].entries["leo"].active) == (
        False,
        ["g-1"],
        False,
    )
    with pytest.raises(services.LifecycleError, match="Choose"):
        await _prepared(LifecycleAsk("promote", "leo"))


async def test_an_ask_carries_its_dates_into_the_plan_and_the_request() -> None:
    join = LifecycleAsk(
        "joiner", "sam", "Sam Lee", "", "Engineering", "carol", "contractors", "", "2026-12-14", "2027-03-31"
    )
    _, after, plan, started, w = await _prepared(join)
    assert (plan.effective_at, plan.ends_at, started.effective_at, after.active) == (
        "2026-12-14T00:00:00+00:00",
        "2027-04-01T00:00:00+00:00",
        "2026-12-14T00:00:00+00:00",
        True,
    )
    leave = LifecycleAsk("leaver", "leo", reason="Last day is Friday", effective_date="2026-12-11")
    _, _, plan, started, w = await _prepared(leave)
    assert (plan.effective_at, started.effective_at, w["store"].entries["leo"].active) == (
        "2026-12-12T00:00:00+00:00",
        "2026-12-12T00:00:00+00:00",
        True,
    )
