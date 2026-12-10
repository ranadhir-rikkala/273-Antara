import httpx
import pytest

from api import app as api_app
from api import auth
from api.access import router as access_router
from api.access.services import AccessError, AccessNotFoundError
from api.mcp import router as mcp_router
from common.models import UserContext
from tests.fakes import FakeDirectory
from tests.test_mcp_services import FakeOperations

DAVE = {"X-User-Id": "dave", "X-User-Groups": "employees,security-leads"}
CAROL = {"X-User-Id": "carol", "X-User-Groups": "employees,managers"}
REASON = {"reason": "Left the finance project"}


class GoneOperations(FakeOperations):
    async def revoke(self, actor: UserContext, grant_id: str, reason: str) -> dict:
        raise AccessNotFoundError("That access grant does not exist")

    async def change(self, actor: UserContext, grant_id: str, role: str, reason: str) -> dict:
        raise AccessError("Alice Wong already has write access")


@pytest.fixture
async def client():
    ops = FakeOperations()
    api_app.app.dependency_overrides = {
        access_router.operations: lambda: ops,
        mcp_router.operations: lambda: ops,
        auth.directory_lookup: lambda: FakeDirectory(()),
    }
    transport = httpx.ASGITransport(app=api_app.app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as http:
        http.ops = ops
        yield http
    api_app.app.dependency_overrides = {}


async def test_a_persons_and_a_resources_access_are_served_with_the_callers_rights(client: httpx.AsyncClient) -> None:
    assert (await client.get("/access/people/alice")).status_code == 401
    alice = await client.get("/access/people/alice", headers=DAVE)
    assert [grant["grant_id"] for grant in alice.json()["grants"]] == ["g-1"]
    assert (await client.get("/access/people/maya", headers=CAROL)).status_code == 403
    holders = await client.get("/access/resources/finance-ledger", headers=DAVE)
    assert holders.json()["holders"][0]["requester_id"] == "alice"


async def test_requests_changes_and_removals_go_through_the_operations(client: httpx.AsyncClient) -> None:
    asked = await client.post(
        "/access/people/alice/requests",
        json={"resource_id": "finance-ledger", "role": "read", "reason": "Quarter close"},
        headers=DAVE,
    )
    assert asked.json()["status"] == "approved"
    changed = await client.post("/access/grants/g-1/change", json={"role": "write", **REASON}, headers=DAVE)
    assert changed.json()["replaces"] == "g-1"
    removed = await client.post("/access/grants/g-1/revoke", json=REASON, headers=DAVE)
    assert removed.json()["status"] == "revoked"
    checked = await client.post("/access/grants/g-1/verify", headers=DAVE)
    assert checked.json()["live"] is True
    assert client.ops.calls[-4:] == [
        ("request", "dave", "alice", "finance-ledger", "read", "Quarter close"),
        ("change", "g-1", "write", "Left the finance project"),
        ("revoke", "g-1", "Left the finance project"),
        ("verify", "g-1"),
    ]


async def test_missing_grants_and_bad_changes_are_explained(client: httpx.AsyncClient) -> None:
    api_app.app.dependency_overrides[access_router.operations] = GoneOperations
    assert (await client.post("/access/grants/g-9/revoke", json=REASON, headers=DAVE)).status_code == 404
    bad = await client.post("/access/grants/g-1/change", json={"role": "write", **REASON}, headers=DAVE)
    assert (bad.status_code, bad.json()["detail"]) == (400, "Alice Wong already has write access")


async def test_mcp_speaks_json_rpc_over_http_as_the_signed_in_person(client: httpx.AsyncClient) -> None:
    hello = {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}}
    assert (await client.post("/mcp", json=hello)).status_code == 401
    started = await client.post("/mcp", json=hello, headers=DAVE)
    assert started.json()["result"]["serverInfo"]["name"] == "antara"
    ready = await client.post("/mcp", json={"jsonrpc": "2.0", "method": "notifications/initialized"}, headers=DAVE)
    assert (ready.status_code, ready.content) == (202, b"")
    call = {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "whoami", "arguments": {}}}
    whoami = await client.post("/mcp", json=call, headers=DAVE)
    assert whoami.json()["result"]["content"][0]["text"].startswith("You are Dave Okafor (dave)")
    broken = await client.post("/mcp", content=b"{not json", headers={**DAVE, "Content-Type": "application/json"})
    assert (broken.status_code, broken.json()["error"]["code"]) == (400, -32700)
    listen = await client.get("/mcp", headers=DAVE)
    assert (listen.status_code, listen.headers["allow"]) == (405, "POST")
