from datetime import timedelta

import pytest

from common.models import DirectoryEntry, UserContext
from governance import reviews
from governance.inbox import (
    GovernanceConflictError,
    GovernanceError,
    GovernanceForbiddenError,
    GovernanceNotFoundError,
)
from tests.fakes import FakeAudit, FakeGovernance, FakeNotifier, FakeResources, FakeReviews
from tests.test_governance_inbox import ALICE, CAROL, DAVE, DIRECTORY, FIONA, UMA
from tests.test_governance_services import LEDGER, NOW, PEOPLE, PROD, RESOURCES, SANDBOX, grant

JUN = UserContext("jun", ["employees", "managers"])
GRANTS = [
    grant("g-alice", "alice", PROD, "write"),
    grant("g-omar", "omar", PROD, "write"),
    grant("g-frank", "frank", LEDGER, "write"),
    grant("g-sandbox", "frank", SANDBOX),
    grant("g-dave", "dave", SANDBOX, ends=None),
    grant("g-old", "alice", SANDBOX, ends=-1),
    grant("g-ghost", "ghost", SANDBOX),
    grant("g-gone", "alice", PROD) | {"system": "Retired wiki"},
]


async def started(department: str | None = None, auto_revoke: bool = True, days: int = 14):
    store, audit, notifier = FakeReviews(), FakeAudit(), FakeNotifier()
    outcome = await reviews.start(
        DAVE,
        " Q4 access ",
        department,
        days,
        auto_revoke,
        DIRECTORY,
        FakeResources(RESOURCES),
        FakeGovernance(grants=GRANTS),
        store,
        audit,
        notifier,
        NOW,
    )
    return outcome, store, audit, notifier


async def test_a_security_lead_starts_a_review_of_every_live_grant_with_each_holder_s_manager() -> None:
    outcome, store, audit, notifier = await started()
    assert outcome == {"review_id": "rev-1", "deadline": (NOW + timedelta(days=14)).isoformat(), "items": 6}
    by_grant = {item["grant_id"]: item for item in store.entries.values()}
    assert {gid: item["reviewer_id"] for gid, item in by_grant.items()} == {
        "g-alice": "carol",
        "g-omar": "carol",
        "g-frank": "fiona",
        "g-sandbox": "fiona",
        "g-dave": None,
        "g-gone": "carol",
    }
    assert (by_grant["g-frank"]["resource_id"], by_grant["g-gone"]["resource_id"]) == ("finance-ledger", None)
    assert store.campaigns["rev-1"]["name"] == "Q4 access"
    assert audit.entries[0][:2] == ("dave", "review.started")
    sent = {(to if isinstance(to, str) else to[0]): (title, body) for to, _, title, body, _ in notifier.sent}
    assert sent["carol"][0] == "Access review: 3 grants to certify"
    assert sent["group:security-leads"][0] == "Access review: 1 grant to certify"
    assert sent["group:security-leads"][1].endswith("These people have no manager.")
    assert "unreviewed access is removed then" in sent["fiona"][1]


async def test_a_review_can_cover_one_department_and_only_report_what_nobody_reviewed() -> None:
    outcome, store, _, notifier = await started("Finance", auto_revoke=False)
    assert outcome["items"] == 2
    assert "unreviewed access is reported then" in notifier.sent[0][3]


async def test_starting_a_review_is_checked() -> None:
    store, args = FakeReviews(), (FakeResources(RESOURCES), FakeGovernance(grants=GRANTS))
    rest = (store, FakeAudit(), FakeNotifier(), NOW)
    with pytest.raises(GovernanceForbiddenError):
        await reviews.start(CAROL, "Q4", None, 14, True, DIRECTORY, *args, *rest)
    with pytest.raises(GovernanceError, match="short name"):
        await reviews.start(DAVE, "Q", None, 14, True, DIRECTORY, *args, *rest)
    with pytest.raises(GovernanceError, match="1 to 90 days"):
        await reviews.start(DAVE, "Q4 access", None, 91, True, DIRECTORY, *args, *rest)
    with pytest.raises(GovernanceError, match="nothing to review"):
        await reviews.start(DAVE, "Q4 access", "Sales", 14, True, DIRECTORY, *args, *rest)


def test_a_reviewer_is_an_active_manager_who_is_not_the_holder() -> None:
    people = {p.user_id: p for p in PEOPLE}
    loner = DirectoryEntry("x", "X", manager_id="x", groups=["managers"])
    assert reviews.reviewer_for(loner, {**people, "x": loner}) is None
    assert reviews.reviewer_for(DirectoryEntry("y", "Y", manager_id="leo"), people) is None
    assert reviews.reviewer_for(DirectoryEntry("y", "Y", manager_id="alice"), people) is None


async def test_managers_see_their_team_and_overseers_see_everything() -> None:
    _, store, _, _ = await started()
    [carols] = await reviews.campaigns(CAROL, store, DIRECTORY)
    assert (carols["progress"]["total"], carols["waiting_on_me"]) == (3, 3)
    assert carols["deadline"] == (NOW + timedelta(days=14)).isoformat()
    [audited] = await reviews.campaigns(UMA, store, DIRECTORY)
    assert (audited["progress"]["total"], audited["waiting_on_me"]) == (6, 0)
    assert await reviews.campaigns(JUN, store, DIRECTORY) == []
    with pytest.raises(GovernanceForbiddenError):
        await reviews.campaigns(ALICE, store, DIRECTORY)
    view = await reviews.campaign(CAROL, "rev-1", store, DIRECTORY)
    assert [(i["holder_name"], i["can_decide"], i["reviewer_name"]) for i in view["items"]] == [
        ("Alice Wong", True, "Carol Smith"),
        ("Omar Haddad", True, "Carol Smith"),
        ("Alice Wong", True, "Carol Smith"),
    ]
    assert view["can_close"] is False
    dave_view = await reviews.campaign(DAVE, "rev-1", store, DIRECTORY)
    assert dave_view["can_close"] is True
    assert [i["can_decide"] for i in dave_view["items"] if i["holder_id"] == "dave"] == [False]
    assert [i["reviewer_name"] for i in dave_view["items"] if i["holder_id"] == "dave"] == ["Security leads"]
    with pytest.raises(GovernanceNotFoundError):
        await reviews.campaign(JUN, "rev-1", store, DIRECTORY)
    with pytest.raises(GovernanceNotFoundError):
        await reviews.campaign(DAVE, "rev-9", store, DIRECTORY)
    store.entries["item-1"]["holder_id"] = "ghost"
    assert (await reviews.campaign(DAVE, "rev-1", store, DIRECTORY))["items"][0]["holder_name"] == "ghost"


async def test_decisions_are_recorded_once_and_need_a_reason_to_take_access_away() -> None:
    _, store, _, _ = await started()
    audit = FakeAudit()
    kept = await reviews.decide(CAROL, "rev-1", ["item-2"], "keep", "", store, DIRECTORY, audit)
    assert [item["decision"] for item in kept] == ["keep"]
    with pytest.raises(GovernanceError, match="Say briefly why"):
        await reviews.decide(CAROL, "rev-1", ["item-1"], "revoke", "no", store, DIRECTORY, audit)
    changed = await reviews.decide(
        CAROL, "rev-1", ["item-1", "item-1", "item-2"], "read", "Reads only", store, DIRECTORY, audit
    )
    assert [item["item_id"] for item in changed] == ["item-1"]
    assert audit.entries[-1][2] == {
        "review_id": "rev-1",
        "item_id": "item-1",
        "grant_id": "g-alice",
        "decision": "read",
        "note": "Reads only",
    }
    with pytest.raises(GovernanceError, match="keep, revoke or read"):
        await reviews.decide(CAROL, "rev-1", ["item-1"], "maybe", "", store, DIRECTORY, audit)


async def test_decisions_are_limited_to_your_team_never_your_own_and_to_open_reviews() -> None:
    _, store, _, _ = await started()
    audit = FakeAudit()
    with pytest.raises(GovernanceNotFoundError):
        await reviews.decide(CAROL, "rev-1", ["item-3"], "keep", "", store, DIRECTORY, audit)
    with pytest.raises(GovernanceNotFoundError):
        await reviews.decide(CAROL, "rev-1", [], "keep", "", store, DIRECTORY, audit)
    dave_item = next(k for k, v in store.entries.items() if v["holder_id"] == "dave")
    with pytest.raises(GovernanceForbiddenError, match="never your own"):
        await reviews.decide(DAVE, "rev-1", [dave_item], "keep", "", store, DIRECTORY, audit)
    with pytest.raises(GovernanceForbiddenError):
        await reviews.decide(UMA, "rev-1", ["item-1"], "keep", "", store, DIRECTORY, audit)
    with pytest.raises(GovernanceError, match="changed to read"):
        await reviews.decide(FIONA, "rev-1", ["item-4"], "read", "Reads only", store, DIRECTORY, audit)
    gone = next(k for k, v in store.entries.items() if v["grant_id"] == "g-gone")
    with pytest.raises(GovernanceError, match="changed to read"):
        await reviews.decide(CAROL, "rev-1", [gone], "read", "Reads only", store, DIRECTORY, audit)
    store.campaigns["rev-1"]["status"] = "CLOSED"
    with pytest.raises(GovernanceConflictError):
        await reviews.decide(CAROL, "rev-1", ["item-1"], "keep", "", store, DIRECTORY, audit)


async def test_closing_revokes_what_nobody_reviewed_and_tells_everyone() -> None:
    _, store, _, _ = await started()
    audit, notifier = FakeAudit(), FakeNotifier()
    await reviews.decide(CAROL, "rev-1", ["item-1"], "keep", "", store, DIRECTORY, audit)
    await reviews.decide(CAROL, "rev-1", ["item-2"], "revoke", "Left the team", store, DIRECTORY, audit)
    await reviews.applied({"item_id": "item-2"}, "revoked", store)
    assert store.entries["item-2"]["outcome"] == "revoked"
    with pytest.raises(GovernanceForbiddenError):
        await reviews.request_close(CAROL, "rev-1", store)
    with pytest.raises(GovernanceNotFoundError):
        await reviews.request_close(DAVE, "rev-9", store)
    assert (await reviews.request_close(DAVE, "rev-1", store))["status"] == "OPEN"
    removed = await reviews.close("rev-1", "dave", store, audit, notifier)
    assert removed == ["g-frank", "g-sandbox", "g-dave", "g-gone"]
    assert store.campaigns["rev-1"]["status"] == "CLOSED"
    assert store.entries["item-3"]["decided_by"] == "deadline"
    assert audit.entries[-1][1:] == (
        "review.closed",
        {
            "review_id": "rev-1",
            "revoked_unreviewed": 4,
            "total": 6,
            "decided": 6,
            "pending": 0,
            "keep": 1,
            "revoke": 5,
            "read": 0,
        },
    )
    holders = [to for to, *_ in notifier.sent[:-1]]
    assert holders == [("frank",), ("frank",), ("dave",), ("alice",)]
    assert notifier.sent[-1][0] == ("dave",) and notifier.sent[-1][3].startswith("1 kept, 0 changed to read, 5 revoked")
    assert await reviews.close("rev-1", "deadline", store, audit, notifier) == []
    assert await reviews.close("rev-9", "deadline", store, audit, notifier) == []
    with pytest.raises(GovernanceConflictError):
        await reviews.request_close(DAVE, "rev-1", store)


async def test_a_report_only_review_leaves_unreviewed_access_in_place() -> None:
    _, store, _, _ = await started("Finance", auto_revoke=False)
    audit = FakeAudit()
    assert await reviews.close("rev-1", "deadline", store, audit, FakeNotifier()) == []
    assert {item["outcome"] for item in store.entries.values()} == {"not reviewed"}
    assert audit.entries[-1][2]["pending"] == 2


async def test_a_grant_decided_while_the_review_closes_is_left_to_that_decision() -> None:
    _, store, _, _ = await started("Finance")

    class Racing(FakeReviews):
        async def record_decision(self, item_id, decision, actor_id, note):
            return False

    racing = Racing()
    racing.campaigns, racing.entries = store.campaigns, store.entries
    assert await reviews.close("rev-1", "deadline", racing, FakeAudit(), FakeNotifier()) == []
