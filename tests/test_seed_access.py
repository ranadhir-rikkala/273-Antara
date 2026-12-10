import json
from typing import Any

import httpx
import pytest

from scripts import seed_access
from scripts.access_plan import GRANT, MIDWAY, WAIT, Ask

LEDGER = "Finance ledger (BigQuery)"
REPORTS = "Finance reports bucket"
NAMES = {"finance-ledger": LEDGER, "finance-reports": REPORTS}


class FakeApi:
    def __init__(self, chains: dict[str, list[str]], refuse: int | None = None) -> None:
        self.chains = chains
        self.refuse = refuse
        self.grants: dict[str, list[dict[str, Any]]] = {}
        self.items: dict[str, list[dict[str, Any]]] = {}
        self.calls: list[tuple[str, str, str]] = []
        self.reviews: list[dict[str, Any]] = []

    def handle(self, request: httpx.Request) -> httpx.Response:
        user, path = request.headers["X-User-Id"], request.url.path
        self.calls.append((request.method, path, user))
        body = json.loads(request.content) if request.content else {}
        if path == "/catalog":
            return httpx.Response(200, json={"resources": [{"resource_id": k, "name": v} for k, v in NAMES.items()]})
        if path == "/catalog/grants":
            return httpx.Response(200, json=self.grants.get(user, []))
        if path == "/me/requests":
            return httpx.Response(200, json=self.items.get(user, []))
        if path.startswith("/catalog/resources/"):
            return self.request(user, path.split("/")[3], body)
        if path.startswith("/approvals/"):
            return self.decide(user, path.split("/")[2])
        if path == "/governance/reviews" and request.method == "GET":
            return httpx.Response(200, json=self.reviews)
        if path == "/governance/reviews":
            self.reviews.append({"name": body["name"], "status": "OPEN"})
            return httpx.Response(201, json={"items": 3})
        return httpx.Response(202, json={"status": "started"})

    def request(self, user: str, resource_id: str, body: dict[str, Any]) -> httpx.Response:
        if self.refuse:
            return httpx.Response(self.refuse, json={"detail": "Write access is for the Finance department"})
        name, approvers = NAMES[resource_id], self.chains[resource_id]
        if not approvers:
            self.grants.setdefault(user, []).append({"system": name, "role": body["role"]})
            return httpx.Response(202, json={"run_id": "agent-1"})
        steps = [
            {
                "position": index + 1,
                "total": len(approvers),
                "status": "PENDING" if index == 0 else "WAITING",
                "approver_id": approver,
                "approver_group": "managers",
                "decided_by": None,
            }
            for index, approver in enumerate(approvers)
        ]
        item = {"kind": "access", "id": f"ap-{resource_id}", "title": f"{body['role'].capitalize()} access to {name}"}
        self.items.setdefault(user, []).append({**item, "role": body["role"], "chain": {"steps": steps}})
        return httpx.Response(202, json={"run_id": "agent-1"})

    def decide(self, user: str, approval_id: str) -> httpx.Response:
        for requester, items in self.items.items():
            for item in items:
                if item["id"] != approval_id:
                    continue
                steps = item["chain"]["steps"]
                current = next(step for step in steps if step["status"] == "PENDING")
                if current["approver_id"] != user:
                    return httpx.Response(403, json={"detail": "This step was routed to someone else"})
                current.update(status="APPROVED", decided_by=user)
                later = [step for step in steps if step["status"] == "WAITING"]
                if later:
                    later[0]["status"] = "PENDING"
                else:
                    self.grants.setdefault(requester, []).append({"system": LEDGER, "role": item["role"]})
                return httpx.Response(202, json={"final": not later})
        return httpx.Response(404, json={"detail": "missing"})


def client(api: FakeApi) -> httpx.AsyncClient:
    return httpx.AsyncClient(base_url="http://api:8000", transport=httpx.MockTransport(api.handle))


def ask(goal: str = GRANT, resource_id: str = "finance-ledger", role: str = "write") -> Ask:
    return Ask("frank", resource_id, role, goal, "Booking the Q4 close adjustments", "Approved for the close")


async def test_a_two_step_chain_is_approved_by_each_approver_in_turn() -> None:
    api = FakeApi({"finance-ledger": ["grace", "fiona"]})
    async with client(api) as http:
        assert await seed_access.drive(http, ask(), timeout=5, pause=0) == "granted"
        assert await seed_access.drive(http, ask(), timeout=5, pause=0) == "already granted"
    deciders = [user for method, path, user in api.calls if path.startswith("/approvals/")]
    assert deciders == ["grace", "fiona"]


async def test_a_midway_ask_stops_at_the_second_approver_and_a_rerun_does_not_ask_again() -> None:
    api = FakeApi({"finance-ledger": ["grace", "fiona"]})
    async with client(api) as http:
        assert await seed_access.drive(http, ask(MIDWAY), timeout=5, pause=0) == "waiting on fiona (step 2 of 2)"
        assert await seed_access.drive(http, ask(MIDWAY), timeout=5, pause=0) == "waiting on fiona (step 2 of 2)"
    requests = [path for method, path, user in api.calls if method == "POST" and path.startswith("/catalog")]
    assert len(requests) == 1


async def test_a_policy_grant_needs_no_approver() -> None:
    api = FakeApi({"finance-reports": []})
    async with client(api) as http:
        assert await seed_access.drive(http, ask(resource_id="finance-reports", role="read"), 5, 0) == "granted"


async def test_a_resource_outside_the_catalog_or_a_refused_request_is_reported() -> None:
    api = FakeApi({}, refuse=403)
    async with client(api) as http:
        missing = await seed_access.drive(http, ask(resource_id="payroll-db"), 5, 0)
        refused = await seed_access.drive(http, ask(), 5, 0)
    assert missing == "skipped: payroll-db is not in frank's catalog"
    assert refused == "refused (403): Write access is for the Finance department"


async def test_a_decision_the_api_refuses_is_reported() -> None:
    api = FakeApi({"finance-ledger": ["grace"]})

    def misroute(request: httpx.Request) -> httpx.Response:
        if request.url.path.startswith("/approvals/"):
            return httpx.Response(409, text="already decided")
        return api.handle(request)

    async with httpx.AsyncClient(base_url="http://api:8000", transport=httpx.MockTransport(misroute)) as http:
        assert await seed_access.drive(http, ask(), 5, 0) == "grace could not decide (409): already decided"


async def test_gives_up_when_the_request_never_settles() -> None:
    api = FakeApi({"finance-ledger": ["grace"]})
    api.items["frank"] = []
    async with client(api) as http:
        api.request = lambda *args: httpx.Response(202, json={"run_id": "agent-1"})
        assert await seed_access.drive(http, ask(WAIT), timeout=0.05, pause=0.01) == (
            "timed out: check the request in the Approvals page"
        )


async def test_starts_the_review_once_and_asks_for_a_scan() -> None:
    api = FakeApi({})
    async with client(api) as http:
        assert "started with 3 grants" in await seed_access.start_review(http)
        assert "already open" in await seed_access.start_review(http)
        assert await seed_access.scan(http) == "governance scan started"


async def test_reports_a_review_or_scan_the_api_refuses() -> None:
    def refuse(request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            return httpx.Response(200, json=[])
        return httpx.Response(403, json={"detail": "Only security leads"})

    async with httpx.AsyncClient(base_url="http://api:8000", transport=httpx.MockTransport(refuse)) as http:
        assert await seed_access.start_review(http) == "access review not started (403): Only security leads"
        assert await seed_access.scan(http) == "governance scan not started (403): Only security leads"


def test_sends_the_service_token_when_one_is_set(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("ANTARA_SERVICE_TOKEN", raising=False)
    monkeypatch.delenv("SERVICE_TOKEN", raising=False)
    assert "Authorization" not in seed_access.headers("frank")
    monkeypatch.setenv("SERVICE_TOKEN", "s3cret")
    assert seed_access.headers("frank")["Authorization"] == "Bearer s3cret"


async def test_seed_drives_the_whole_plan_and_summarises(monkeypatch: pytest.MonkeyPatch) -> None:
    api = FakeApi({"finance-ledger": ["grace", "fiona"], "finance-reports": []})
    plan = (ask(), ask(WAIT, "finance-reports", "read"))
    monkeypatch.setattr(seed_access, "PLAN", plan)
    real = httpx.AsyncClient

    def fake(**kwargs: Any) -> httpx.AsyncClient:
        return real(**kwargs, transport=httpx.MockTransport(api.handle))

    monkeypatch.setattr(seed_access.httpx, "AsyncClient", fake)
    lines = await seed_access.seed("http://api:8000", 5, 0, review=True, scanning=True)
    assert lines[-3] == "2 granted, 0 pending for approvers, 0 other"
    assert lines[-2].startswith("access review")
    assert lines[-1] == "governance scan started"
