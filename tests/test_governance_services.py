from dataclasses import replace
from datetime import UTC, datetime, timedelta

from common.models import DirectoryEntry, GovernanceScanReport, LiveBinding, Resource, SodRule
from governance import services
from tests.fakes import (
    FakeAudit,
    FakeBindingConnector,
    FakeDirectory,
    FakeGovernance,
    FakeModel,
    FakeNotifier,
    FakeResources,
)

NOW = datetime(2026, 12, 9, 12, 0, tzinfo=UTC)
POLICY = services.Policy(unused_days=30, expiring_days=3)
LEDGER_SA = "persona-frank@demo.iam.gserviceaccount.com"

PEOPLE = (
    DirectoryEntry("dave", "Dave Okafor", "CISO", "Security", None, ["employees", "managers", "security-leads"]),
    DirectoryEntry("fiona", "Fiona Clarke", "CFO", "Finance", "dave", ["employees", "managers"]),
    DirectoryEntry("frank", "Frank Moore", "Analyst", "Finance", "fiona", ["employees"], cloud_principal=LEDGER_SA),
    DirectoryEntry("carol", "Carol Smith", "Eng manager", "Engineering", "dave", ["employees", "managers"]),
    DirectoryEntry("alice", "Alice Wong", "Engineer", "Engineering", "carol", ["employees"]),
    DirectoryEntry("omar", "Omar Haddad", "SRE", "Engineering", "carol", ["employees", "operators"]),
    DirectoryEntry("leo", "Leo Martin", "Engineer", "Engineering", "carol", ["employees"], active=False),
)
LEDGER = Resource(
    "finance-ledger",
    "Finance ledger (BigQuery)",
    "database",
    "high",
    connector="bigquery",
    locator="demo/finance_ledger/transactions",
    owner_id="fiona",
    owner_group="security-leads",
    read_audience=("dept:Finance",),
    write_audience=("dept:Finance",),
)
PAYROLL = Resource(
    "payroll-db",
    "Payroll database",
    "database",
    "high",
    owner_id="helen",
    owner_group="security-leads",
    read_audience=("dept:Finance",),
    write_audience=("dept:People",),
)
PROD = Resource(
    "prod-db",
    "Production database",
    "database",
    "medium",
    owner_id="omar",
    owner_group="operators",
    read_audience=("dept:Engineering",),
    write_audience=("group:operators",),
)
SANDBOX = Resource(
    "analytics-sandbox",
    "Analytics sandbox (BigQuery)",
    "database",
    "low",
    connector="bigquery",
    locator="demo/analytics_sandbox/daily",
    owner_id="carol",
    write_audience=("dept:Engineering",),
)
RESOURCES = (LEDGER, PAYROLL, PROD, SANDBOX)
RULES = (
    SodRule(
        "ledger-payroll",
        "Ledger write with payroll",
        "grant:finance-ledger:write",
        "grant:payroll-db:any",
        "high",
        "One person could pay someone and hide it.",
    ),
    SodRule(
        "prod-approver",
        "Prod write and its approver",
        "grant:prod-db:write",
        "approver:prod-db",
        "high",
        "Do not approve your own production access.",
    ),
    SodRule(
        "prod-security",
        "Prod read and security",
        "grant:prod-db:read",
        "group:security-leads",
        "medium",
        "Split production and security.",
    ),
    SodRule(
        "split-roles", "Security and approving prod", "group:security-leads", "approver:prod-db", "low", "Two hats."
    ),
    SodRule("broken", "Unknown kind", "badge:prod-db", "group:security-leads", "low", ""),
)


def grant(
    grant_id: str, who: str, resource: Resource, role: str = "read", age: float = 1, ends: float | None = 20, **extra
) -> dict:
    return {
        "grant_id": grant_id,
        "requester_id": who,
        "system": resource.name,
        "role": role,
        "connector": None,
        "locator": None,
        "principal": None,
        "granted_at": NOW - timedelta(days=age),
        "expires_at": None if ends is None else NOW + timedelta(days=ends),
        **extra,
    }


def recommend(*grants: dict, used: dict | None = None, rules=(), people=PEOPLE, resources=RESOURCES):
    return services.recommend(people, resources, grants, used or {}, rules, NOW, POLICY)


def kinds(findings) -> list[tuple[str, str | None]]:
    return [(finding.kind, finding.grant_id) for finding in findings]


def test_access_nobody_used_for_the_window_is_flagged_and_recent_use_clears_it() -> None:
    old = grant("g-old", "alice", SANDBOX, age=40)
    used_long_ago = grant("g-stale", "frank", SANDBOX, age=90)
    fresh = grant("g-fresh", "frank", SANDBOX, age=40)
    young = grant("g-young", "alice", SANDBOX, age=5, ends=None)
    used = {"g-stale": NOW - timedelta(days=45), "g-fresh": NOW - timedelta(days=2)}
    found = recommend(old, used_long_ago, fresh, young, used=used, resources=(SANDBOX,))
    assert kinds(found) == [("unused", "g-old"), ("unused", "g-stale")]
    never, stale = found
    assert (never.severity, never.action, never.fingerprint) == ("low", "revoke", "unused:g-old")
    assert never.summary == "The access was never used since it was granted 40 days ago."
    assert stale.summary == "The access was last used 45 days ago."
    assert stale.evidence["last_used_at"] == (NOW - timedelta(days=45)).isoformat()
    assert never.title == "Alice Wong has not used read access to Analytics sandbox (BigQuery) in 30 days"
    assert recommend(grant("g-x", "alice", SANDBOX, age=40) | {"granted_at": None}, resources=(SANDBOX,)) == []


def test_write_beyond_what_the_department_needs_is_a_downgrade_and_moved_people_lose_it() -> None:
    excess, moved = recommend(
        grant("g-prod", "alice", PROD, "write"),
        grant("g-ledger", "alice", LEDGER),
        grant("g-ok", "omar", PROD, "write"),
        grant("g-fin", "frank", LEDGER, "write"),
        resources=(PROD, LEDGER),
    )
    assert (excess.kind, excess.action, excess.severity) == ("excessive-privilege", "downgrade", "medium")
    assert excess.title == "Alice Wong has write access to Production database where read is enough"
    assert excess.evidence["audience"] == "operators"
    assert (moved.kind, moved.action, moved.severity) == ("no-longer-eligible", "revoke", "high")
    assert moved.summary.endswith("is for the Finance department, and Alice Wong no longer qualifies.")
    unknown = Resource("wiki", "Wiki", "saas", "low")
    nobody = DirectoryEntry("x", "X", groups=["employees"])
    found = recommend(grant("g-w", "x", unknown, "write") | {"system": "Old wiki"}, people=(nobody,), resources=())
    assert found == []
    [odd] = recommend(grant("g-q", "x", PROD, "write"), people=(nobody,), resources=(replace(PROD, owner_id=""),))
    assert (odd.kind, odd.severity) == ("no-longer-eligible", "medium")
    assert "no department" not in odd.summary


def test_expired_leases_are_cleaned_up_after_a_grace_period_and_ended_ones_are_skipped() -> None:
    late = grant("g-late", "alice", SANDBOX, ends=-1 / 24)
    just = grant("g-just", "alice", SANDBOX, ends=-1 / 1440)
    found = recommend(late, just, resources=(SANDBOX,))
    [cleanup] = found
    assert (cleanup.kind, cleanup.action, cleanup.grant_id) == ("expired-lease", "cleanup", "g-late")
    assert cleanup.summary.startswith("The lease ended 1 hour ago")
    assert cleanup.evidence["overdue_minutes"] == 60
    days = recommend(grant("g-d", "alice", SANDBOX, ends=-2), resources=(SANDBOX,))[0]
    assert "2 days ago" in days.summary
    minutes = services.expired_lease(
        grant("g-m", "alice", SANDBOX, ends=-10 / 1440), services.Context({}, {}, NOW, POLICY)
    )
    assert "10 minutes ago" in minutes.summary and minutes.title.startswith("alice's read access")


def test_access_held_by_someone_who_left_is_an_orphan_and_nothing_else() -> None:
    gone = grant("g-leo", "leo", SANDBOX, age=60)
    stranger = grant("g-ghost", "ghost", SANDBOX, age=60)
    leaver, ghost = recommend(gone, stranger, resources=(SANDBOX,))
    assert (leaver.kind, leaver.severity, leaver.action) == ("orphaned-holder", "high", "revoke")
    assert leaver.summary == "The holder has left the company, so nobody should be using this access."
    assert ghost.evidence["holder_state"] == "is no longer in the directory"
    assert ghost.title == "ghost still holds read access to Analytics sandbox (BigQuery)"


def test_access_ending_soon_is_a_reminder() -> None:
    [soon] = recommend(grant("g-soon", "alice", SANDBOX, ends=2), resources=(SANDBOX,))
    assert (soon.kind, soon.action, soon.severity) == ("expiring-soon", "remind", "low")
    assert soon.title == "Alice Wong's read access to Analytics sandbox (BigQuery) ends in 2 days"
    [hours] = recommend(grant("g-h", "alice", SANDBOX, ends=0.25), resources=(SANDBOX,))
    assert hours.title.endswith("ends in 6 hours")
    assert recommend(grant("g-later", "alice", SANDBOX, ends=10), resources=(SANDBOX,)) == []


def test_toxic_pairs_target_one_grant_and_say_why() -> None:
    ledger = grant("g-ledger", "frank", LEDGER, "write", age=10)
    payroll = grant("g-payroll", "frank", PAYROLL, age=3)
    prod = grant("g-prod", "omar", PROD, "write")
    found = [f for f in recommend(ledger, payroll, prod, rules=RULES) if f.kind == "sod-conflict"]
    pay, own = found
    assert (pay.grant_id, pay.action, pay.fingerprint) == ("g-payroll", "revoke", "sod:ledger-payroll:frank:g-payroll")
    assert (
        pay.title == "Frank Moore combines write access to Finance ledger (BigQuery) and any access to Payroll database"
    )
    assert pay.evidence["conflicting_grants"] == ["g-payroll", "g-ledger"]
    assert pay.summary.endswith("Removing read access to Payroll database breaks the conflict.")
    assert (own.grant_id, own.evidence["right"]) == ("g-prod", "approving access to Production database")


def test_group_rules_and_rules_without_a_grant_to_remove_ask_a_person_to_split_duties() -> None:
    dave = grant("g-dave", "dave", PROD)
    found = [f for f in recommend(dave, rules=RULES, resources=(PROD,)) if f.kind == "sod-conflict"]
    [group] = found
    assert (group.grant_id, group.evidence["right"]) == ("g-dave", "membership of security-leads")
    both = DirectoryEntry("pat", "Pat", "", "Security", None, ["security-leads", "operators"])
    [split] = [f for f in recommend(people=(both,), rules=RULES, resources=(PROD,)) if f.kind == "sod-conflict"]
    assert (split.action, split.grant_id, split.fingerprint) == ("acknowledge", None, "sod:split-roles:pat")
    assert split.summary.endswith("so a security lead should split the duties.")
    assert services.describe("grant:missing:write", services.Context({}, {}, NOW, POLICY)) == "write access to missing"


def test_resources_whose_owner_left_need_a_new_owner() -> None:
    gone = Resource("wiki", "Wiki", "saas", "low", owner_id="leo")
    nobody = Resource("chat", "Chat", "saas", "low")
    found = recommend(resources=(PAYROLL, gone, nobody, PROD))
    assert [(f.kind, f.resource_id, f.action) for f in found] == [
        ("orphaned-owner", "payroll-db", "acknowledge"),
        ("orphaned-owner", "wiki", "acknowledge"),
    ]
    assert found[0].summary == "Its owner helen is not in the directory, so nobody answers for who holds it."
    assert found[1].evidence["owner_state"] == "has left the company"


async def test_a_scan_opens_new_findings_once_cleans_expired_leases_and_resolves_cleared_ones() -> None:
    store = FakeGovernance(
        grants=[
            grant("g-old", "alice", SANDBOX, age=40),
            grant("g-late", "alice", SANDBOX, ends=-1),
            grant("g-moved", "alice", LEDGER),
        ]
    )
    audit = FakeAudit()

    async def scan():
        return await services.scan_access(
            store, FakeDirectory(PEOPLE), FakeResources(RESOURCES), audit, "manual", NOW, POLICY
        )

    first = await scan()
    assert (first.scan_id, first.opened, first.cleanup, first.resolved) == ("scan-1", 3, ["g-late"], 0)
    statuses = {row["fingerprint"]: row["status"] for row in store.rows.values()}
    assert statuses["expired-lease:g-late"] == "AUTO_APPLIED"
    assert statuses["unused:g-old"] == "OPEN"
    assert [entry[1] for entry in audit.entries].count("governance.recommended") == 3
    assert ("governance-agent", "governance.auto-applied") in [entry[:2] for entry in audit.entries]
    store.grants = [grant("g-old", "alice", SANDBOX, age=40)]
    second = await scan()
    assert (second.opened, second.cleanup, second.resolved) == (0, [], 1)


async def test_a_scan_never_flags_what_test_accounts_hold() -> None:
    store = FakeGovernance(
        grants=[
            grant("g-eval", "eval-alice", LEDGER),
            grant("g-warm", "warm-alice", SANDBOX, ends=-1),
            grant("g-real", "alice", LEDGER),
        ]
    )
    outcome = await services.scan_access(
        store, FakeDirectory(PEOPLE), FakeResources((LEDGER, SANDBOX)), FakeAudit(), "manual", NOW, POLICY
    )
    assert outcome.opened > 0 and outcome.cleanup == []
    assert {row["holder_id"] for row in store.rows.values()} == {"alice"}


async def test_dismissed_findings_stay_quiet_and_accepted_ones_wait_a_day() -> None:
    store = FakeGovernance(grants=[grant("g-old", "alice", SANDBOX, age=40), grant("g-m", "alice", LEDGER)])
    args = (FakeDirectory(PEOPLE), FakeResources((SANDBOX, LEDGER)), FakeAudit(), "schedule")
    await services.scan_access(store, *args, NOW, POLICY)
    for row in store.rows.values():
        await store.decide(
            row["recommendation_id"], "DISMISSED" if row["kind"] == "unused" else "ACCEPTED", "dave", "ok", None
        )
        store.rows[row["recommendation_id"]]["decided_at"] = NOW
    assert (await services.scan_access(store, *args, NOW, POLICY)).opened == 0
    later = await services.scan_access(store, *args, NOW + timedelta(days=9), POLICY)
    assert later.opened == 1
    assert services.suppressed(("ACCEPTED", None), NOW, POLICY) is False
    assert services.suppressed(("FAILED", NOW), NOW, POLICY) is False


async def test_a_scan_cleans_at_most_the_limit_and_skips_findings_another_scan_opened() -> None:
    store = FakeGovernance(grants=[grant(f"g-{n}", "alice", SANDBOX, ends=-1) for n in range(3)])
    args = (FakeDirectory(PEOPLE), FakeResources(RESOURCES), FakeAudit(), "schedule", NOW)
    outcome = await services.scan_access(store, *args, services.Policy(cleanup_limit=2))
    assert outcome.cleanup == ["g-0", "g-1"]

    class Racing(FakeGovernance):
        async def add(self, finding, status, scan_id):
            return None

    raced = Racing(grants=[grant("g-old", "alice", SANDBOX, age=40)])
    assert (await services.scan_access(raced, *args, POLICY)).opened == 0


def drifting(**extra) -> dict:
    return grant(
        "g-frank",
        "frank",
        LEDGER,
        connector="bigquery",
        locator=LEDGER.locator,
        principal=LEDGER_SA,
        **extra,
    )


async def drift(store, connector, people=PEOPLE, resources=RESOURCES, now=NOW):
    return await services.detect_drift(
        store, FakeDirectory(people), FakeResources(resources), {"bigquery": connector}, FakeAudit(), now, POLICY
    )


async def test_a_recorded_grant_missing_on_the_live_system_is_put_back() -> None:
    store = FakeGovernance(grants=[drifting(), grant("g-sim", "alice", PROD)])
    connector = FakeBindingConnector({})
    outcome = await drift(store, connector)
    assert (outcome.repaired, outcome.close, outcome.flagged) == (1, [], 0)
    [put_back] = connector.granted
    assert (put_back.grant_id, put_back.principal, put_back.role) == ("g-frank", LEDGER_SA, "read")
    [row] = store.rows.values()
    assert (row["kind"], row["status"], row["action"], row["category"]) == (
        "drift-missing",
        "AUTO_APPLIED",
        "reapply",
        "drift",
    )
    assert row["summary"].startswith("Someone removed the binding outside Antara")
    assert row["fingerprint"] == "drift-missing:g-frank"


async def test_a_missing_grant_the_verify_check_still_confirms_is_left_alone() -> None:
    connector = FakeBindingConnector({}, live=["g-frank"])
    outcome = await drift(FakeGovernance(grants=[drifting()]), connector)
    assert (outcome.repaired, connector.granted) == (0, [])


async def test_a_missing_grant_nobody_should_hold_is_closed_instead() -> None:
    store = FakeGovernance(grants=[drifting(), drifting(ends=-1) | {"grant_id": "g-old"}])
    leaver = [p if p.user_id != "frank" else DirectoryEntry("frank", "Frank", active=False) for p in PEOPLE]
    outcome = await drift(store, FakeBindingConnector({}), people=leaver)
    assert outcome.close == ["g-frank", "g-old"]
    assert {row["action"] for row in store.rows.values()} == {"close"}


async def test_a_binding_antara_made_after_its_grant_ended_is_removed() -> None:
    ended = [{"connector": "bigquery", "locator": LEDGER.locator, "principal": LEDGER_SA, "role": "write"}]
    store = FakeGovernance(grants=[drifting()], ended=ended)
    leftover = LiveBinding(LEDGER_SA, "write", "WRITER")
    connector = FakeBindingConnector({LEDGER.locator: [LiveBinding(LEDGER_SA, "read", "READER"), leftover]})
    outcome = await drift(store, connector)
    assert (outcome.repaired, connector.removed) == (1, [(LEDGER.locator, leftover)])
    [row] = store.rows.values()
    assert (row["kind"], row["status"]) == ("drift-orphan", "AUTO_APPLIED")


async def test_a_binding_added_by_hand_is_flagged_once_and_resolved_when_it_goes() -> None:
    store = FakeGovernance()
    hand = LiveBinding("kim@corp.com", "write", "WRITER")
    connector = FakeBindingConnector({LEDGER.locator: [hand]})
    first = await drift(store, connector)
    assert (first.flagged, connector.removed) == (1, [])
    [row] = store.rows.values()
    assert (row["fingerprint"], row["status"], row["severity"]) == (
        "drift-unknown:finance-ledger:kim@corp.com:write",
        "OPEN",
        "high",
    )
    assert row["evidence"]["binding"] == "WRITER"
    assert (await drift(store, connector)).flagged == 0
    connector.held = {}
    assert (await drift(store, connector)).resolved == 1
    connector.held = {LEDGER.locator: [hand]}
    assert (await drift(store, connector)).flagged == 1
    [reopened] = (await store.open_fingerprints("drift")).values()
    await store.decide(reopened, "DISMISSED", "dave", "Break-glass account", None)
    assert (await drift(store, connector)).flagged == 0

    class Racing(FakeGovernance):
        async def add(self, finding, status, scan_id):
            return None

    assert (await drift(Racing(), connector)).flagged == 0


async def test_a_resource_that_cannot_be_read_is_reported_and_its_findings_kept() -> None:
    store = FakeGovernance()
    await drift(store, FakeBindingConnector({LEDGER.locator: [LiveBinding("kim@corp.com", "read", "READER")]}))
    broken = await drift(store, FakeBindingConnector({}, broken=True))
    assert broken.errors == ["finance-ledger: policy read failed", "analytics-sandbox: policy read failed"]
    assert broken.resolved == 0
    nowhere = Resource("x", "X", "database", "low", connector="bigquery")
    assert (await drift(FakeGovernance(), FakeBindingConnector({}, broken=True), resources=(nowhere,))).errors == []


async def test_the_model_only_rephrases_and_ungrounded_text_falls_back_to_the_rule_s_words() -> None:
    store = FakeGovernance(grants=[grant("g-old", "alice", SANDBOX, age=40), grant("g-m", "alice", LEDGER)])
    await services.scan_access(
        store, FakeDirectory(PEOPLE), FakeResources((SANDBOX, LEDGER)), FakeAudit(), "schedule", NOW, POLICY
    )
    model = FakeModel(reply="Alice has not touched the sandbox in 30 days; consider removing it.")
    assert await services.explain(store, model, limit=1) == 1
    first, second = store.rows.values()
    assert (first["explanation"], first["explained_by"]) == (model.reply, "model")
    assert second["explanation"] is None
    model.reply = "Alice has not used it in 400 days."
    assert await services.explain(store, model, limit=5) == 0
    assert (second["explanation"], second["explained_by"]) == (second["summary"], "template")
    assert "remove the access" in model.chat_calls[0][1]["content"]


async def test_a_failing_or_rambling_model_never_blocks_the_scan() -> None:
    row = {"title": "t", "summary": "The rule's words.", "action": "revoke", "evidence": {}}

    class Down:
        async def generate(self, messages):
            raise RuntimeError("model busy")

    assert await services.phrase(row, Down()) == ("The rule's words.", "template")
    assert await services.phrase(row, FakeModel(reply="x" * 600)) == ("The rule's words.", "template")
    assert await services.phrase(row, FakeModel(reply="  ")) == ("The rule's words.", "template")
    assert await services.phrase(row | {"action": "odd"}, FakeModel(reply="Fine.")) == ("Fine.", "model")


async def test_finishing_a_scan_records_its_numbers_and_tells_security_leads_only_when_there_is_news() -> None:
    store, notifier = FakeGovernance(), FakeNotifier()
    scan_id = await store.start_scan("schedule")
    report = GovernanceScanReport(scan_id, "schedule", opened=2, cleaned=1, drift_flagged=1, drift_repaired=3)
    await services.finish(store, notifier, report)
    assert store.scans[scan_id]["stats"]["drift_repaired"] == 3
    [(to, kind, title, body, link)] = notifier.sent
    assert (to, kind, link) == ("group:security-leads", "access", "#governance")
    assert title == "Governance agent: 3 new findings to review"
    assert body.startswith("2 access recommendations and 1 drift findings")
    await services.finish(store, notifier, GovernanceScanReport(scan_id, "schedule", opened=1))
    assert notifier.sent[-1][2] == "Governance agent: 1 new finding to review"
    await services.finish(store, notifier, GovernanceScanReport(scan_id, "schedule"))
    assert len(notifier.sent) == 2


async def test_a_flagged_binding_a_person_chose_to_remove_is_unbound_on_the_live_system() -> None:
    store, audit = FakeGovernance(), FakeAudit()
    hand = LiveBinding("kim@corp.com", "write", "WRITER")
    connector = FakeBindingConnector({LEDGER.locator: [hand]})
    await drift(store, connector)
    connectors = {"bigquery": connector}
    outcome = await services.remove_flagged("rec-1", store, FakeResources(RESOURCES), connectors, audit, "dave")
    assert outcome == {"removed": True, "resource_id": "finance-ledger", "principal": "kim@corp.com", "role": "write"}
    assert connector.removed == [(LEDGER.locator, hand)]
    assert audit.entries[-1][:2] == ("dave", "governance.binding-removed")
    assert (await services.remove_flagged("rec-9", store, FakeResources(RESOURCES), connectors, audit, "dave")) == {
        "removed": False,
        "reason": "That finding is not a binding to remove",
    }
    gone = await services.remove_flagged("rec-1", store, FakeResources(RESOURCES), {}, audit, "dave")
    assert gone == {"removed": False, "reason": "There is no live connector for this resource"}
    nowhere = await services.remove_flagged("rec-1", store, FakeResources(()), connectors, audit, "dave")
    assert nowhere["removed"] is False
