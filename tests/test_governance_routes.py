import httpx
import pytest

from api import app as api_app
from api import auth
from api.governance import router as governance_router
from common.models import UserContext
from governance import inbox
from tests.fakes import FakeDirectory

DAVE = {"X-User-Id": "dave", "X-User-Groups": "employees,security-leads"}
UMA = {"X-User-Id": "uma", "X-User-Groups": "employees,auditors"}
ROW = {"created_at": "2026-12-09T12:00:00+00:00", "actor_id": "dave", "action": "review.closed", "detail": {}}


class FakeOperations:
    def __init__(self) -> None:
        self.calls: list[tuple] = []

    async def overview(self, user: UserContext) -> dict:
        if "auditors" not in user.groups and "security-leads" not in user.groups:
            raise inbox.GovernanceForbiddenError("Governance is for security leads, managers and auditors")
        return {"open": 2}

    async def recommendations(self, user: UserContext, status: str, category: str | None) -> list:
        if status == "maybe":
            raise inbox.GovernanceError("Choose open or decided")
        self.calls.append(("list", status, category))
        return [{"recommendation_id": "rec-1"}]

    async def accept(self, user: UserContext, recommendation_id: str, note: str) -> dict:
        if recommendation_id == "gone":
            raise inbox.GovernanceNotFoundError("That recommendation does not exist")
        if recommendation_id == "done":
            raise inbox.GovernanceConflictError("This recommendation has already been decided")
        self.calls.append(("accept", recommendation_id, note))
        return {"recommendation_id": recommendation_id, "status": "ACCEPTED"}

    async def dismiss(self, user: UserContext, recommendation_id: str, reason: str) -> dict:
        self.calls.append(("dismiss", recommendation_id, reason))
        return {"recommendation_id": recommendation_id, "status": "DISMISSED"}

    async def rules(self, user: UserContext) -> list:
        return [{"rule_id": "ledger-payroll"}]

    async def scan(self, user: UserContext) -> dict:
        return {"status": "started"}

    async def record_use(self, user: UserContext, grant_id: str, source: str, used_at) -> None:
        self.calls.append(("use", grant_id, source, used_at))

    async def trail(self, user: UserContext, days: int, actor: str | None = None, kind: str | None = None) -> list:
        if kind == "chat":
            raise inbox.GovernanceError("Choose a kind")
        self.calls.append(("trail", days, actor, kind))
        return [ROW]

    async def reviews(self, user: UserContext) -> list:
        return [{"review_id": "rev-1"}]

    async def start_review(self, user: UserContext, name: str, department, days, auto_revoke: bool) -> dict:
        self.calls.append(("start", name, department, days, auto_revoke))
        return {"review_id": "rev-1", "items": 4}

    async def review(self, user: UserContext, review_id: str) -> dict:
        return {"review": {"review_id": review_id}, "items": []}

    async def decide(self, user: UserContext, review_id: str, item_ids: list, decision: str, note: str) -> dict:
        self.calls.append(("decide", review_id, tuple(item_ids), decision, note))
        return {"decided": len(item_ids), "results": []}

    async def close_review(self, user: UserContext, review_id: str) -> dict:
        return {"review_id": review_id, "status": "closing"}


@pytest.fixture
async def client():
    ops = FakeOperations()
    api_app.app.dependency_overrides = {
        governance_router.operations: lambda: ops,
        auth.directory_lookup: lambda: FakeDirectory(()),
    }
    transport = httpx.ASGITransport(app=api_app.app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as http:
        http.ops = ops
        yield http
    api_app.app.dependency_overrides = {}


async def test_the_inbox_is_served_and_errors_keep_their_meaning(client: httpx.AsyncClient) -> None:
    assert (await client.get("/governance/overview")).status_code == 401
    assert (await client.get("/governance/overview", headers=DAVE)).json() == {"open": 2}
    alice = {"X-User-Id": "alice", "X-User-Groups": "employees"}
    assert (await client.get("/governance/overview", headers=alice)).status_code == 403
    listed = await client.get("/governance/recommendations?status=decided&category=drift", headers=UMA)
    assert listed.json() == [{"recommendation_id": "rec-1"}]
    assert client.ops.calls[-1] == ("list", "decided", "drift")
    assert (await client.get("/governance/recommendations?status=maybe", headers=DAVE)).status_code == 400
    assert (await client.post("/governance/recommendations/gone/accept", json={}, headers=DAVE)).status_code == 404
    assert (await client.post("/governance/recommendations/done/accept", json={}, headers=DAVE)).status_code == 409
    accepted = await client.post("/governance/recommendations/rec-1/accept", json={"note": "ok"}, headers=DAVE)
    assert accepted.json()["status"] == "ACCEPTED"
    dismissed = await client.post(
        "/governance/recommendations/rec-1/dismiss", json={"reason": "Known exception"}, headers=DAVE
    )
    assert dismissed.json()["status"] == "DISMISSED"
    assert (await client.get("/governance/rules", headers=UMA)).json()[0]["rule_id"] == "ledger-payroll"
    scanned = await client.post("/governance/scan", headers=DAVE)
    assert (scanned.status_code, scanned.json()) == (202, {"status": "started"})


async def test_usage_and_the_audit_trail_export(client: httpx.AsyncClient) -> None:
    used = await client.post("/governance/usage", json={"grant_id": "g-1", "source": "audit-log"}, headers=DAVE)
    assert used.status_code == 204
    assert client.ops.calls[-1] == ("use", "g-1", "audit-log", None)
    assert (await client.get("/governance/audit?days=7", headers=UMA)).json() == [ROW]
    assert client.ops.calls[-1] == ("trail", 7, None, None)
    await client.get("/governance/audit?days=7&actor=carol&kind=approvals", headers=UMA)
    assert client.ops.calls[-1] == ("trail", 7, "carol", "approvals")
    assert (await client.get("/governance/audit?kind=chat", headers=UMA)).status_code == 400
    exported = await client.get("/governance/audit.csv?days=90&actor=dave&kind=reviews", headers=UMA)
    assert client.ops.calls[-1] == ("trail", 90, "dave", "reviews")
    assert exported.headers["content-type"].startswith("text/csv")
    assert 'filename="antara-governance-audit-90d.csv"' in exported.headers["content-disposition"]
    row = "2026-12-09T12:00:00+00:00,dave,dave,Access review closed,review.closed,,,{}"
    assert exported.text.splitlines()[1] == row
    assert (await client.get("/governance/audit?days=999", headers=UMA)).status_code == 422


async def test_review_campaigns_are_started_read_certified_and_closed(client: httpx.AsyncClient) -> None:
    assert (await client.get("/governance/reviews", headers=DAVE)).json() == [{"review_id": "rev-1"}]
    started = await client.post("/governance/reviews", json={"name": "Q4 access", "days": 7}, headers=DAVE)
    assert (started.status_code, client.ops.calls[-1]) == (201, ("start", "Q4 access", None, 7, True))
    assert (await client.post("/governance/reviews", json={"name": "Q4", "days": 400}, headers=DAVE)).status_code == 422
    assert (await client.get("/governance/reviews/rev-1", headers=DAVE)).json()["review"]["review_id"] == "rev-1"
    body = {"item_ids": ["i-1", "i-2"], "decision": "revoke", "note": "Left the team"}
    decided = await client.post("/governance/reviews/rev-1/decisions", json=body, headers=DAVE)
    assert decided.json()["decided"] == 2
    bad = {"item_ids": ["i-1"], "decision": "maybe"}
    assert (await client.post("/governance/reviews/rev-1/decisions", json=bad, headers=DAVE)).status_code == 422
    closing = await client.post("/governance/reviews/rev-1/close", headers=DAVE)
    assert (closing.status_code, closing.json()["status"]) == (202, "closing")
