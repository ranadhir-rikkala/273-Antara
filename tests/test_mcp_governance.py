from datetime import timedelta
from typing import Any

from api.mcp import services
from common.models import UserContext
from governance import inbox, reviews
from governance.inbox import GovernanceForbiddenError
from tests.fakes import FakeAudit, FakeGovernance, FakeNotifier, FakeResources, FakeReviews
from tests.test_governance_inbox import ALICE, CAROL, DAVE, DIRECTORY, UMA, seeded
from tests.test_governance_reviews import GRANTS
from tests.test_governance_services import NOW, RESOURCES


class Oversight:
    def __init__(self, store: FakeGovernance) -> None:
        self.store = store
        self.review_store = FakeReviews()
        self.audit = FakeAudit()
        self.notifier = FakeNotifier()
        self.scans: list[str] = []
        self.failure = ""

    async def people(self) -> list:
        return await DIRECTORY.all()

    async def recommendations(self, actor: UserContext, status: str, category: str | None) -> list[dict]:
        return await inbox.recommendations(actor, self.store, DIRECTORY, status, category)

    async def accept_recommendation(self, actor: UserContext, recommendation_id: str, note: str) -> dict:
        row = await inbox.accept(actor, recommendation_id, note, self.store, DIRECTORY, self.audit)
        outcome = {"error": self.failure} if self.failure else {"grant_id": row["grant_id"]}
        await inbox.settle(actor.user_id, row, not self.failure, outcome, self.store, self.audit)
        return {"recommendation_id": recommendation_id, "status": "FAILED" if self.failure else "ACCEPTED", **outcome}

    async def dismiss_recommendation(self, actor: UserContext, recommendation_id: str, reason: str) -> dict:
        await inbox.dismiss(actor, recommendation_id, reason, self.store, DIRECTORY, self.audit)
        return {"recommendation_id": recommendation_id, "status": "DISMISSED"}

    async def governance_scan(self, actor: UserContext) -> dict:
        if not inbox.is_admin(actor):
            raise GovernanceForbiddenError("Only security leads run the governance agent on demand")
        self.scans.append(actor.user_id)
        return {"status": "running" if len(self.scans) > 1 else "started"}

    async def reviews(self, actor: UserContext) -> list[dict]:
        return await reviews.campaigns(actor, self.review_store, DIRECTORY)

    async def review(self, actor: UserContext, review_id: str) -> dict:
        return await reviews.campaign(actor, review_id, self.review_store, DIRECTORY)

    async def decide_review(
        self, actor: UserContext, review_id: str, item_ids: list[str], decision: str, note: str
    ) -> dict:
        recorded = await reviews.decide(
            actor, review_id, item_ids, decision, note, self.review_store, DIRECTORY, self.audit
        )
        changed = [
            {"item_id": item["item_id"], "outcome": "revoked"} for item in recorded if item["decision"] != "keep"
        ]
        return {"decided": len(recorded), "results": changed}

    async def start_review(self, actor: UserContext, name: str, department: str | None, days: int | None) -> dict:
        catalog, ledger = FakeResources(RESOURCES), FakeGovernance(grants=GRANTS)
        rest = (self.review_store, self.audit, self.notifier, NOW)
        return await reviews.start(actor, name, department, days or 14, True, DIRECTORY, catalog, ledger, *rest)

    async def audit_trail(self, actor: UserContext, days: int, person_id: str | None, kind: str | None) -> list:
        return await inbox.trail(actor, self.store, days, NOW, 5000, person_id, kind, DIRECTORY)


async def oversight() -> Oversight:
    return Oversight(await seeded())


async def call(name: str, arguments: dict, actor: UserContext, ops: Any) -> dict:
    message = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": name, "arguments": arguments}}
    return (await services.handle(message, actor, ops))["result"]


def text(result: dict) -> str:
    return result["content"][0]["text"]


async def test_findings_are_listed_for_the_roles_that_answer_for_them() -> None:
    ops = await oversight()
    assert text(await call("list_recommendations", {}, DAVE, ops)) == (
        "4 open findings:\n"
        "- rec-1 [low] unused for alice. Suggested: Revoke access\n"
        "- rec-2 [high] sod-conflict for frank. Suggested: Revoke access\n"
        "- rec-3 [medium] drift-unknown for None. Suggested: Remove binding\n"
        "- rec-4 [medium] unused for dave. Suggested: Revoke access (you can only read this)"
    )
    assert text(await call("list_recommendations", {"category": "access"}, CAROL, ops)) == (
        "1 open finding:\n- rec-1 [low] unused for alice. Suggested: Revoke access"
    )
    decided = await call("list_recommendations", {"status": "decided"}, UMA, ops)
    assert (
        text(decided)
        == "1 decided finding:\n- rec-5 [medium] expired-lease for alice: auto_applied by Governance agent"
    )
    refused = await call("list_recommendations", {}, ALICE, ops)
    assert (refused["isError"], text(refused)) == (True, "Governance is for security leads, managers and auditors")
    assert text(await call("list_recommendations", {"category": "cost"}, DAVE, ops)) == (
        "category must be access or drift."
    )
    assert text(await call("list_recommendations", {"status": "later"}, DAVE, ops)) == (
        "status must be one of open, decided."
    )


async def test_findings_are_accepted_or_dismissed_with_the_same_rules_as_the_inbox() -> None:
    ops = await oversight()
    accepted = await call("decide_recommendation", {"recommendation": "rec-1", "decision": "accept"}, CAROL, ops)
    assert text(accepted) == "Done: Revoke access for rec-1 (unused for alice)."
    assert ops.store.rows["rec-1"]["status"] == "ACCEPTED"
    note = {"recommendation": "REC-2", "decision": "dismiss", "note": "Approved exception"}
    assert text(await call("decide_recommendation", note, DAVE, ops)) == "Dismissed rec-2 (sod-conflict for frank)."
    decided = await call("list_recommendations", {"status": "decided", "category": "access"}, DAVE, ops)
    assert "- rec-2 [high] sod-conflict for frank: dismissed by Dave Okafor" in text(decided)
    curt = await call("decide_recommendation", {"recommendation": "rec-4", "decision": "dismiss"}, DAVE, ops)
    assert text(curt) == "Say why you are dismissing it; the reason is kept in the audit log"
    own = {"recommendation": "rec-4", "decision": "dismiss", "note": "Still needed"}
    assert text(await call("decide_recommendation", own, DAVE, ops)) == "Someone else must decide on your own access"
    ops.failure = "BigQuery said no"
    failed = await call("decide_recommendation", {"recommendation": "rec-3", "decision": "accept"}, DAVE, ops)
    assert (failed["isError"], text(failed)) == (True, "The fix for rec-3 failed: BigQuery said no")


async def test_auditors_read_findings_but_cannot_decide_them() -> None:
    ops = await oversight()
    refused = await call("decide_recommendation", {"recommendation": "rec-1", "decision": "accept"}, UMA, ops)
    assert (refused["isError"], text(refused)) == (True, "Auditors can read recommendations but not act on them")
    hidden = await call("decide_recommendation", {"recommendation": "rec-2", "decision": "accept"}, CAROL, ops)
    assert text(hidden) == "I could not find open finding rec-2."
    vague = await call("decide_recommendation", {"recommendation": "rec", "decision": "accept"}, DAVE, ops)
    assert text(vague) == "Which open finding? rec-1, rec-2, rec-3, rec-4"


async def test_drift_is_listed_and_resolved_by_security_leads() -> None:
    ops = await oversight()
    assert text(await call("list_drift", {}, UMA, ops)) == (
        "1 open finding:\n- rec-3 [medium] drift-unknown for None. Suggested: Remove binding (you can only read this)"
    )
    hidden = await call("list_drift", {}, CAROL, ops)
    assert (hidden["isError"], text(hidden)) == (True, "Drift findings are for security leads and auditors")
    wrong = await call("resolve_drift", {"recommendation": "rec-1"}, DAVE, ops)
    assert text(wrong) == "I could not find open drift finding rec-1."
    for actor in (UMA, CAROL):
        refused = await call("resolve_drift", {"recommendation": "rec-3"}, actor, ops)
        assert (refused["isError"], text(refused)) == (True, "Only security leads resolve drift")
    assert ops.store.rows["rec-3"]["status"] == "OPEN"
    fixed = await call("resolve_drift", {"recommendation": "rec-3", "note": "Nobody granted it"}, DAVE, ops)
    assert text(fixed) == "Done: Remove binding for rec-3 (drift-unknown for None)."
    assert text(await call("list_drift", {}, DAVE, ops)) == "No open drift: the real systems match Antara."


async def test_only_security_leads_run_a_scan() -> None:
    ops = await oversight()
    refused = await call("run_governance_scan", {}, CAROL, ops)
    assert (refused["isError"], text(refused)) == (True, "Only security leads run the governance agent on demand")
    assert text(await call("run_governance_scan", {}, DAVE, ops)).startswith("The governance agent is scanning now")
    assert text(await call("run_governance_scan", {}, DAVE, ops)) == "A governance scan is already running."


async def test_a_security_lead_starts_a_review_and_managers_certify_their_team() -> None:
    ops = await oversight()
    assert text(await call("list_access_reviews", {}, DAVE, ops)) == "There are no access reviews."
    refused = await call("start_access_review", {"name": "Q4 access"}, CAROL, ops)
    assert (refused["isError"], text(refused)) == (True, "Only security leads start access reviews")
    started = await call("start_access_review", {"name": "Q4 access", "days": "7"}, DAVE, ops)
    deadline = (NOW + timedelta(days=7)).date().isoformat()
    assert text(started) == f"Started review rev-1 of 6 grants, due {deadline}. Each reviewer has been told."
    assert text(await call("list_access_reviews", {}, CAROL, ops)) == (
        f"1 access review:\n- rev-1 Q4 access (open, due {deadline}): 0 of 3 decided, 3 waiting on you"
    )
    shown = text(await call("get_access_review", {"review": "rev-1"}, CAROL, ops))
    assert shown.startswith(f"Q4 access (open, due {deadline}): 0 of 3 decided\n- item-1: Alice Wong has write on")
    assert shown.count("waiting on you") == 3
    revoke = {"review": "rev", "items": ["item-1"], "decision": "revoke", "note": "Left the platform team"}
    assert (
        text(await call("decide_review_item", revoke, CAROL, ops)) == "Recorded revoke on 1 grant.\n- item-1: revoked"
    )
    kept = await call("decide_review_item", {"review": "rev-1", "items": "all", "decision": "keep"}, CAROL, ops)
    assert text(kept) == "Recorded keep on 2 grants."
    nothing = await call("decide_review_item", {"review": "rev-1", "items": ["all"], "decision": "keep"}, CAROL, ops)
    assert text(nothing) == "Nothing in this review is waiting on you."
    after = text(await call("get_access_review", {"review": "rev-1"}, DAVE, ops))
    assert "- item-1: Alice Wong has write on" in after and after.split("\n")[1].endswith(", revoke")
    assert "waiting on Security leads" in after


async def test_reviewers_are_held_to_the_review_rules() -> None:
    ops = await oversight()
    await call("start_access_review", {"name": "Q4 access"}, DAVE, ops)
    refused = await call("list_access_reviews", {}, ALICE, ops)
    assert (refused["isError"], text(refused)) == (True, "Access reviews are for security leads, managers and auditors")
    other = await call("decide_review_item", {"review": "rev-1", "items": "item-3", "decision": "keep"}, CAROL, ops)
    assert text(other) == "I could not find grant in this review item-3."
    curt = await call("decide_review_item", {"review": "rev-1", "items": "item-1", "decision": "revoke"}, CAROL, ops)
    assert text(curt) == "Say briefly why; the person is told when their access changes"
    odd = await call("decide_review_item", {"review": "rev-1", "items": "item-1", "decision": "maybe"}, CAROL, ops)
    assert text(odd) == "decision must be one of keep, revoke, read."
    bad_days = await call("start_access_review", {"name": "Q1 access", "days": "soon"}, DAVE, ops)
    assert text(bad_days) == "days must be a whole number."


async def test_the_audit_trail_is_for_security_leads_and_auditors() -> None:
    ops = await oversight()
    ops.store.audit = [
        {
            "actor_id": "dave",
            "action": "governance.dismissed",
            "detail": {"recommendation_id": "rec-2"},
            "created_at": NOW - timedelta(hours=2),
        },
        {
            "actor_id": "carol",
            "action": "access.removed-early",
            "detail": {"grant_id": "g-alice"},
            "created_at": NOW - timedelta(days=3),
        },
    ]
    listed = text(await call("search_audit", {}, UMA, ops))
    assert listed.startswith("2 audit events in the last 30 days:\n- 2026-12-09 10:00 Dave Okafor: ")
    only = await call("search_audit", {"person": "Dave", "days": 7, "kind": "governance"}, UMA, ops)
    assert only["structuredContent"]["total"] == 1
    assert text(await call("search_audit", {"days": 1, "kind": "access"}, DAVE, ops)) == (
        "No audit events in the last 1 day."
    )
    assert text(await call("search_audit", {"days": -5, "kind": "access"}, DAVE, ops)) == (
        "No audit events in the last 1 day."
    )
    assert text(await call("search_audit", {"days": 0, "kind": "access"}, DAVE, ops)) == (
        "No audit events in the last 1 day."
    )
    wide = await call("search_audit", {"days": 9999}, DAVE, ops)
    assert text(wide).startswith("2 audit events in the last 365 days:")
    refused = await call("search_audit", {}, CAROL, ops)
    assert (refused["isError"], text(refused)) == (True, "The audit trail is for security leads and auditors")
    ops.store.audit = ops.store.audit[:1] * 60
    many = await call("search_audit", {}, DAVE, ops)
    assert ", newest 50 shown:" in text(many) and len(text(many).split("\n")) == 51


async def test_missing_details_are_asked_for_in_the_words_of_each_tool() -> None:
    ops = await oversight()
    decision = await call("decide_recommendation", {"recommendation": "rec-1"}, DAVE, ops)
    assert text(decision) == "Before I do that I need: decision (accept or dismiss)."
    certify = await call("decide_review_item", {"review": "rev-1", "items": "all"}, DAVE, ops)
    assert text(certify) == "Before I do that I need: decision (keep, revoke or read)."
    named = await call("start_access_review", {}, DAVE, ops)
    assert text(named) == "Before I do that I need: name (the review's name)."
