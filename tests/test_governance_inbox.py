from datetime import timedelta

import pytest

from common import names
from common.models import DirectoryEntry, GovernanceFinding, UserContext
from governance import inbox
from tests.fakes import FakeAudit, FakeDirectory, FakeGovernance
from tests.test_governance_services import NOW, PEOPLE, RULES

DAVE = UserContext("dave", ["employees", "managers", "security-leads"])
CAROL = UserContext("carol", ["employees", "managers"])
FIONA = UserContext("fiona", ["employees", "managers"])
UMA = UserContext("uma", ["employees", "auditors"])
ALICE = UserContext("alice", ["employees"])
ERIN = UserContext("erin", ["employees", "operators"])
DIRECTORY = FakeDirectory((*PEOPLE, DirectoryEntry("uma", "Uma Rao", "Counsel", "Executive", None, ["auditors"])))


def finding(kind: str, holder: str | None, category: str = "access", action: str = "revoke", **extra):
    return GovernanceFinding(
        f"{kind}:{holder}",
        kind,
        extra.pop("severity", "medium"),
        action,
        f"{kind} for {holder}",
        f"Rule words about {holder}.",
        category=category,
        grant_id=f"g-{holder}",
        holder_id=holder,
        **extra,
    )


async def seeded() -> FakeGovernance:
    store = FakeGovernance(grants=[{"grant_id": "g-alice"}], rules=RULES)
    await store.add(finding("unused", "alice", severity="low"), "OPEN", "scan-1")
    await store.add(finding("sod-conflict", "frank", severity="high"), "OPEN", "scan-1")
    await store.add(finding("drift-unknown", None, "drift", "remove-binding"), "OPEN", None)
    await store.add(finding("unused", "dave"), "OPEN", "scan-1")
    await store.add(finding("expired-lease", "alice", action="cleanup"), "AUTO_APPLIED", "scan-1")
    return store


async def test_each_role_sees_the_findings_it_answers_for() -> None:
    store = await seeded()
    everything = await inbox.recommendations(DAVE, store, DIRECTORY)
    assert [row["recommendation_id"] for row in everything] == ["rec-1", "rec-2", "rec-3", "rec-4"]
    assert [row["can_act"] for row in everything] == [True, True, True, False]
    team = await inbox.recommendations(CAROL, store, DIRECTORY)
    assert [(row["holder_name"], row["can_act"]) for row in team] == [("Alice Wong", True)]
    assert team[0]["action_label"] == "Revoke access" and team[0]["explanation"] == "Rule words about alice."
    assert [row["can_act"] for row in await inbox.recommendations(UMA, store, DIRECTORY)] == [False] * 4
    decided = await inbox.recommendations(DAVE, store, DIRECTORY, "decided", "access")
    assert [(row["status"], row["action_label"], row["decided_at"]) for row in decided] == [
        ("AUTO_APPLIED", "Removed expired access", "2026-12-01T00:00:00+00:00")
    ]
    with pytest.raises(inbox.GovernanceForbiddenError):
        await inbox.recommendations(ALICE, store, DIRECTORY)
    with pytest.raises(inbox.GovernanceError, match="open or decided"):
        await inbox.recommendations(DAVE, store, DIRECTORY, "maybe")
    with pytest.raises(inbox.GovernanceError):
        await inbox.recommendations(DAVE, store, DIRECTORY, "open", "cost")


async def test_the_overview_counts_what_is_open_and_says_what_the_viewer_may_do() -> None:
    store = await seeded()
    empty = await inbox.overview(CAROL, FakeGovernance(), DIRECTORY)
    assert (empty["open"], empty["last_scan"], empty["permissions"]["scan"]) == (0, None, False)
    await store.start_scan("schedule")
    await store.finish_scan("scan-1", {"opened": 3})
    view = await inbox.overview(DAVE, store, DIRECTORY)
    assert view["open"] == 4
    assert view["access"] == {"open": 3, "actionable": 2, "by_severity": {"high": 1, "medium": 1, "low": 1}}
    assert view["drift"] == {"open": 1, "actionable": 1, "by_severity": {"high": 0, "medium": 1, "low": 0}}
    assert "by_severity" not in view and "actionable" not in view
    assert view["last_scan"]["finished_at"] == "2026-12-01T00:00:00+00:00"
    assert view["permissions"] == {"act": True, "scan": True, "start_review": True, "export": True}
    assert (await inbox.overview(UMA, store, DIRECTORY))["permissions"]["act"] is False


async def test_each_counter_matches_the_list_its_tab_shows() -> None:
    store = await seeded()
    for user in (DAVE, CAROL, UMA):
        view = await inbox.overview(user, store, DIRECTORY)
        for category in inbox.CATEGORIES:
            shown = await inbox.recommendations(user, store, DIRECTORY, "open", category)
            assert view[category]["open"] == len(shown)
            assert view[category]["actionable"] == sum(row["can_act"] for row in shown)
            assert sum(view[category]["by_severity"].values()) == len(shown)


async def test_accepting_claims_the_recommendation_once_and_records_who_did() -> None:
    store, audit = await seeded(), FakeAudit()
    row = await inbox.accept(CAROL, "rec-1", " Not needed ", store, DIRECTORY, audit)
    assert row["grant_id"] == "g-alice"
    assert store.rows["rec-1"]["status"] == "ACCEPTED"
    assert audit.entries[-1][:2] == ("carol", "governance.accepted")
    with pytest.raises(inbox.GovernanceConflictError, match="already been decided"):
        await inbox.accept(DAVE, "rec-1", "", store, DIRECTORY, audit)
    await inbox.settle("carol", row, True, {"status": "revoked"}, store, audit)
    assert (store.rows["rec-1"]["status"], audit.entries[-1][1]) == ("ACCEPTED", "governance.applied")
    await inbox.settle("carol", row, False, {"error": "boom"}, store, audit)
    assert (store.rows["rec-1"]["status"], audit.entries[-1][1]) == ("FAILED", "governance.failed")


async def test_nobody_decides_on_their_own_access_auditors_only_read_and_others_do_not_see_it() -> None:
    store, audit = await seeded(), FakeAudit()
    with pytest.raises(inbox.GovernanceForbiddenError, match="your own access"):
        await inbox.accept(DAVE, "rec-4", "", store, DIRECTORY, audit)
    with pytest.raises(inbox.GovernanceForbiddenError, match="Auditors"):
        await inbox.accept(UMA, "rec-1", "", store, DIRECTORY, audit)
    with pytest.raises(inbox.GovernanceNotFoundError):
        await inbox.accept(CAROL, "rec-2", "", store, DIRECTORY, audit)
    with pytest.raises(inbox.GovernanceNotFoundError):
        await inbox.accept(DAVE, "rec-99", "", store, DIRECTORY, audit)
    await store.add(finding("drift-missing", "frank", "drift", "reapply"), "OPEN", None)
    with pytest.raises(inbox.GovernanceForbiddenError, match="already handled"):
        await inbox.accept(DAVE, "rec-6", "", store, DIRECTORY, audit)


async def test_a_lost_race_is_a_conflict() -> None:
    class Racing(FakeGovernance):
        async def decide(self, *args) -> bool:
            return False

    store = Racing()
    await store.add(finding("unused", "alice"), "OPEN", None)
    with pytest.raises(inbox.GovernanceConflictError, match="a moment ago"):
        await inbox.accept(DAVE, "rec-1", "", store, DIRECTORY, FakeAudit())
    with pytest.raises(inbox.GovernanceConflictError, match="a moment ago"):
        await inbox.dismiss(DAVE, "rec-1", "Known exception", store, DIRECTORY, FakeAudit())


async def test_dismissing_needs_a_reason_that_goes_to_the_audit_log() -> None:
    store, audit = await seeded(), FakeAudit()
    with pytest.raises(inbox.GovernanceError, match="Say why"):
        await inbox.dismiss(DAVE, "rec-3", "no", store, DIRECTORY, audit)
    await inbox.dismiss(DAVE, "rec-3", " Break-glass account ", store, DIRECTORY, audit)
    assert (store.rows["rec-3"]["status"], store.rows["rec-3"]["decision_note"]) == ("DISMISSED", "Break-glass account")
    assert audit.entries[-1] == (
        "dave",
        "governance.dismissed",
        {"recommendation_id": "rec-3", "kind": "drift-unknown", "grant_id": "g-None", "reason": "Break-glass account"},
    )


async def test_the_separation_of_duties_policy_is_readable_by_viewers() -> None:
    rules = await inbox.rules(UMA, await seeded())
    assert rules[0]["rule_id"] == "ledger-payroll" and rules[0]["left"] == "grant:finance-ledger:write"


async def test_operators_report_use_of_live_grants_and_never_in_the_future() -> None:
    store = FakeGovernance(grants=[{"grant_id": "g-1"}])
    await inbox.record_use(ERIN, "g-1", " ", NOW + timedelta(days=3), store, NOW)
    assert store.used == {"g-1": NOW}
    await inbox.record_use(DAVE, "g-1", "audit-log", None, store, NOW)
    with pytest.raises(inbox.GovernanceNotFoundError):
        await inbox.record_use(ERIN, "g-2", "audit-log", None, store, NOW)
    with pytest.raises(inbox.GovernanceForbiddenError):
        await inbox.record_use(CAROL, "g-1", "audit-log", None, store, NOW)


async def test_the_audit_trail_exports_to_csv_for_security_leads_and_auditors() -> None:
    store = FakeGovernance()
    store.audit = [
        {
            "created_at": NOW,
            "actor_id": "dave",
            "action": "governance.dismissed",
            "detail": {"recommendation_id": "r1"},
        },
        {"created_at": NOW, "actor_id": "carol", "action": "review.decided", "detail": {"review_id": "v", "x": 1}},
        {"created_at": NOW, "actor_id": "system", "action": "access.revoked", "detail": {}},
        {"created_at": NOW - timedelta(days=40), "actor_id": "dave", "action": "access.revoked", "detail": {}},
        {"created_at": NOW, "actor_id": "alice", "action": "chat.asked", "detail": {}},
    ]
    rows = await inbox.trail(UMA, store, 30, NOW, 100)
    assert [row["action"] for row in rows] == ["governance.dismissed", "review.decided", "access.revoked"]
    assert [row["event"] for row in rows] == ["Recommendation dismissed", "Access review decision", "Access revoked"]
    assert [row["kind"] for row in rows] == ["governance", "reviews", "access"]
    assert len(await inbox.trail(DAVE, store, 9999, NOW, 100)) == 4
    text = inbox.trail_csv(rows)
    lines = text.splitlines()
    assert lines[0] == "time,actor,who,event,action,about,subject,detail"
    assert lines[1] == (
        "2026-12-09T12:00:00+00:00,dave,dave,Recommendation dismissed,governance.dismissed,Recommendation r1,"
        'recommendation_id=r1,"{""recommendation_id"": ""r1""}"'
    )
    assert lines[3].endswith(",system,Antara,Access revoked,access.revoked,,,{}")
    with pytest.raises(inbox.GovernanceForbiddenError):
        await inbox.trail(CAROL, store, 30, NOW, 100)


async def test_the_audit_trail_carries_approval_and_people_evidence_and_filters_by_actor_and_kind() -> None:
    store = FakeGovernance()
    store.audit = [
        {"created_at": NOW, "actor_id": "carol", "action": "approval.approved", "detail": {"request_id": "q-1"}},
        {"created_at": NOW, "actor_id": "system", "action": "approval.opened", "detail": {"approval_id": "a-1"}},
        {"created_at": NOW, "actor_id": "dave", "action": "directory.role-change-approved", "detail": {}},
        {"created_at": NOW, "actor_id": "carol", "action": "lifecycle.leaver-started", "detail": {"user_id": "kim"}},
        {"created_at": NOW, "actor_id": "carol", "action": "review.decided", "detail": {}},
    ]
    everything = await inbox.trail(UMA, store, 30, NOW, 100)
    assert [row["subject"] for row in everything[:2]] == ["request_id=q-1", "approval_id=a-1"]
    assert [row["kind"] for row in everything] == ["approvals", "approvals", "people", "people", "reviews"]
    carol = await inbox.trail(UMA, store, 30, NOW, 100, actor=" carol ")
    assert [row["action"] for row in carol] == ["approval.approved", "lifecycle.leaver-started", "review.decided"]
    approvals = await inbox.trail(UMA, store, 30, NOW, 100, actor="carol", kind="approvals")
    assert [row["event"] for row in approvals] == ["Approver approved a request"]
    people = await inbox.trail(UMA, store, 30, NOW, 100, actor="", kind="people")
    assert len(people) == 2
    with pytest.raises(inbox.GovernanceError):
        await inbox.trail(UMA, store, 30, NOW, 100, kind="chat")


async def test_the_audit_trail_reads_as_people_resources_and_durations_not_ids() -> None:
    store = FakeGovernance()
    store.audit = [
        {
            "created_at": NOW,
            "actor_id": "system",
            "action": "approval.step-routed",
            "detail": {"request_id": "q-1", "step": 1, "approver": "carol"},
            "context": {"requester_id": "alice", "resource": "Corporate VPN", "role": "read", "seconds": 604_800},
        },
        {
            "created_at": NOW,
            "actor_id": "carol",
            "action": "approval.denied",
            "detail": {"request_id": "q-2", "summary": "for write access to Confluence", "requester_id": "alice"},
        },
        {"created_at": NOW, "actor_id": "policy", "action": "approval.auto-approved", "detail": {"approval_id": "a-9"}},
        {
            "created_at": NOW,
            "actor_id": "system",
            "action": "access.revoked",
            "detail": {"grant_id": "g-1"},
            "context": {"requester_id": "ghost", "resource": "Jira", "role": "write"},
        },
    ]
    rows = await inbox.trail(UMA, store, 30, NOW, 100, people=DIRECTORY)
    assert [row["actor_name"] for row in rows] == ["Antara", "Carol Smith", "Policy", "Antara"]
    assert [row["about"] for row in rows] == [
        "Alice Wong · read access to Corporate VPN · 7 days",
        "Alice Wong · write access to Confluence",
        "Approval a-9",
        "ghost · write access to Jira",
    ]
    assert rows[0]["facts"] == [
        {"label": "Requested by", "value": "Alice Wong"},
        {"label": "Resource", "value": "Corporate VPN"},
        {"label": "Role", "value": "read"},
        {"label": "Duration", "value": "7 days"},
        {"label": "Request", "value": "q-1"},
        {"label": "Approval step", "value": "1"},
        {"label": "Approver", "value": "Carol Smith"},
    ]
    assert {"label": "Requested by", "value": "Alice Wong"} in rows[1]["facts"]
    assert rows[1]["facts"].count({"label": "Requested by", "value": "Alice Wong"}) == 1
    bare = await inbox.trail(UMA, store, 30, NOW, 100)
    assert bare[1]["actor_name"] == "carol"


def test_audit_facts_spell_out_lists_flags_and_nested_detail() -> None:
    names = {"carol": "Carol Smith", "kim": "Kim Lee"}
    detail = {"still_needed_by": ["carol"], "auto_revoke": True, "kept": False, "output": {"b": 1}, "empty": ""}
    assert inbox.facts(detail, {}, names) == [
        {"label": "Still needed by", "value": "Carol Smith"},
        {"label": "Auto revoke", "value": "yes"},
        {"label": "Kept", "value": "no"},
        {"label": "Output", "value": '{"b": 1}'},
    ]
    assert inbox.about({"user_id": "kim"}, {}, names) == "Kim Lee"
    assert inbox.about({}, {}, names) == ""


def test_assistant_events_have_readable_names_too() -> None:
    assert inbox.event_name("harness.answered-from-sources") == "Answered from the documents"
    assert inbox.event_name("agent.retrieve") == "Searched the documents"
    assert inbox.event_name("harness.secrets-redacted") == "Secrets removed from an answer"


def test_every_audited_action_has_a_human_name_and_unknown_ones_still_read_as_words() -> None:
    assert inbox.event_name("governance.binding-removed") == "Live binding removed"
    assert inbox.event_name("governance.drift.flagged") == "Drift flagged"
    assert inbox.event_name("approval.denied") == "Approver denied a request"
    assert inbox.event_name("lifecycle.leaver-finished") == "Offboarding finished"
    assert inbox.event_name("scim.user-created") == "User created by SCIM"
    assert inbox.event_name("governance.something-new") == "Something new"
    assert inbox.event_name("plain") == "Plain"
    assert inbox.trail_kind("scim.user-created") == "people"
    assert inbox.trail_kind("chat.asked") == ""
    assert all(inbox.trail_kind(action) for action in names.EVENT_LABELS)
