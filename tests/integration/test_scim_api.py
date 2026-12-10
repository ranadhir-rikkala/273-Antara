from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest

from api import app as api_app
from common.config import settings
from common.names import Workflows

pytestmark = pytest.mark.integration

TOKEN = {"Authorization": "Bearer scim-test-token"}
ENTERPRISE = "urn:ietf:params:scim:schemas:extension:enterprise:2.0:User"


class RecordingClient:
    def __init__(self) -> None:
        self.started: list[tuple[str, Any]] = []

    async def start_workflow(self, name: str, request: Any, id: str, task_queue: str) -> None:
        self.started.append((name, request))


@pytest.fixture
async def scim(db, monkeypatch) -> AsyncIterator[httpx.AsyncClient]:
    monkeypatch.setattr(settings, "scim_token", "scim-test-token")
    client = RecordingClient()
    api_app.app.state.temporal = client
    transport = httpx.ASGITransport(app=api_app.app)
    async with httpx.AsyncClient(transport=transport, base_url="https://antara.test") as http:
        http.temporal = client
        yield http
    api_app.app.state.temporal = None
    async with db.connection() as conn:
        await conn.execute("DELETE FROM directory_users WHERE user_id LIKE 'scimtest%'")
        await conn.execute("UPDATE directory_users SET user_name = NULL WHERE user_id = 'frank'")
        await conn.execute("DELETE FROM scim_groups WHERE role = ''")


async def test_scim_needs_the_bearer_token(scim: httpx.AsyncClient) -> None:
    refused = await scim.get("/scim/v2/Users")
    assert refused.status_code == 401 and refused.headers["content-type"].startswith("application/scim+json")
    assert refused.json()["schemas"] == ["urn:ietf:params:scim:api:messages:2.0:Error"]
    assert (await scim.get("/scim/v2/Users", headers={"Authorization": "Bearer wrong"})).status_code == 401
    config = await scim.get("/scim/v2/ServiceProviderConfig", headers=TOKEN)
    assert config.json()["patch"]["supported"] is True
    assert (await scim.get("/scim/v2/ResourceTypes", headers=TOKEN)).json()["totalResults"] == 2
    assert (await scim.get("/scim/v2/Schemas", headers=TOKEN)).json()["totalResults"] == 3


async def test_entra_provisioning_creates_moves_and_disables_a_person(db, scim: httpx.AsyncClient) -> None:
    new = {
        "schemas": ["urn:ietf:params:scim:schemas:core:2.0:User", ENTERPRISE],
        "userName": "scimtest.nina@northwind.example",
        "externalId": "aad-1",
        "active": True,
        "displayName": "Nina Shah",
        "emails": [{"value": "scimtest.nina@northwind.example", "type": "work", "primary": True}],
        ENTERPRISE: {"department": "Finance", "manager": {"value": "fiona"}},
    }
    created = await scim.post("/scim/v2/Users", json=new, headers={**TOKEN, "content-type": "application/scim+json"})
    assert created.status_code == 201
    user_id = created.json()["id"]
    assert user_id == "scimtest.nina" and created.json()["meta"]["location"].endswith(f"/Users/{user_id}")
    duplicate = await scim.post("/scim/v2/Users", json=new, headers=TOKEN)
    assert (duplicate.status_code, duplicate.json()["scimType"]) == (409, "uniqueness")
    found = await scim.get(
        "/scim/v2/Users", params={"filter": 'userName eq "scimtest.nina@northwind.example"'}, headers=TOKEN
    )
    assert found.json()["Resources"][0]["id"] == user_id
    move = {"Operations": [{"op": "Replace", "path": f"{ENTERPRISE}:department", "value": "Sales"}]}
    moved = await scim.patch(f"/scim/v2/Users/{user_id}", json=move, headers=TOKEN)
    assert moved.json()[ENTERPRISE]["department"] == "Sales"
    off = {"Operations": [{"op": "Replace", "path": "active", "value": "False"}]}
    assert (await scim.patch(f"/scim/v2/Users/{user_id}", json=off, headers=TOKEN)).json()["active"] is False
    assert [name for name, _ in scim.temporal.started] == [Workflows.JOINER, Workflows.MOVER, Workflows.LEAVER]
    assert (await scim.delete(f"/scim/v2/Users/{user_id}", headers=TOKEN)).status_code == 204
    assert (await scim.get(f"/scim/v2/Users/{user_id}", headers=TOKEN)).status_code == 404
    again = await scim.post("/scim/v2/Users", json=new, headers=TOKEN)
    assert again.json()["id"] == "scimtest.nina2"
    async with db.connection() as conn:
        events = await (
            await conn.execute(
                "SELECT kind, source FROM lifecycle_events WHERE user_id = %s ORDER BY created_at", (user_id,)
            )
        ).fetchall()
    assert events == [("joiner", "scim"), ("mover", "scim"), ("leaver", "scim")]
    bad = await scim.post("/scim/v2/Users", content=b"[1]", headers=TOKEN)
    assert bad.status_code == 400
    broken = await scim.post("/scim/v2/Users", content=b"{", headers=TOKEN)
    assert broken.status_code == 400


async def test_a_seeded_person_links_by_user_name_and_role_groups_change_roles(db, scim: httpx.AsyncClient) -> None:
    found = await scim.get("/scim/v2/Users", params={"filter": 'userName eq "frank@northwind.example"'}, headers=TOKEN)
    assert found.json()["totalResults"] == 1
    link = {"Operations": [{"op": "replace", "value": {"userName": "frank@northwind.example"}}]}
    linked = await scim.patch("/scim/v2/Users/frank", json=link, headers=TOKEN)
    assert linked.json()["userName"] == "frank@northwind.example" and scim.temporal.started == []
    groups = await scim.get(
        "/scim/v2/Groups",
        params={"filter": 'displayName eq "auditors"', "excludedAttributes": "members"},
        headers=TOKEN,
    )
    [auditors] = groups.json()["Resources"]
    assert auditors["id"] == "auditors" and "members" not in auditors
    add = {"Operations": [{"op": "Add", "path": "members", "value": [{"value": "frank"}]}]}
    added = await scim.patch("/scim/v2/Groups/auditors", json=add, headers=TOKEN)
    assert "frank" in [member["value"] for member in added.json()["members"]]
    remove = {"Operations": [{"op": "Remove", "path": 'members[value eq "frank"]'}]}
    await scim.patch("/scim/v2/Groups/auditors", json=remove, headers=TOKEN)
    async with db.connection() as conn:
        groups_now = await (await conn.execute("SELECT groups FROM directory_users WHERE user_id = 'frank'")).fetchone()
    assert "auditors" not in groups_now[0]
    assert [name for name, _ in scim.temporal.started] == [Workflows.MOVER, Workflows.MOVER]
    team = await scim.post(
        "/scim/v2/Groups", json={"displayName": "Finance Team", "members": [{"value": "frank"}]}, headers=TOKEN
    )
    team_id = team.json()["id"]
    assert team.status_code == 201 and team.json()["members"][0]["value"] == "frank"
    frank = await scim.get("/scim/v2/Users/frank", headers=TOKEN)
    assert "Finance Team" in [group["display"] for group in frank.json()["groups"]]
    renamed = await scim.put(f"/scim/v2/Groups/{team_id}", json={"displayName": "Finance people"}, headers=TOKEN)
    assert (renamed.json()["displayName"], renamed.json()["members"]) == ("Finance people", [])
    assert (await scim.get(f"/scim/v2/Groups/{team_id}", headers=TOKEN)).status_code == 200
    page = await scim.get("/scim/v2/Groups", params={"count": 2}, headers=TOKEN)
    assert page.json()["itemsPerPage"] == 2 and page.json()["totalResults"] >= 10
    assert (await scim.delete(f"/scim/v2/Groups/{team_id}", headers=TOKEN)).status_code == 204
    assert (await scim.get(f"/scim/v2/Groups/{team_id}", headers=TOKEN)).status_code == 404
    users = await scim.get("/scim/v2/Users", params={"startIndex": 1, "count": 3}, headers=TOKEN)
    assert users.json()["itemsPerPage"] == 3


async def test_a_change_saved_while_temporal_is_away_is_reported(db, scim: httpx.AsyncClient) -> None:
    api_app.app.state.temporal = None
    new = {"userName": "scimtest.omar@northwind.example", ENTERPRISE: {"department": "Sales"}}
    response = await scim.post("/scim/v2/Users", json=new, headers=TOKEN)
    assert response.status_code == 503 and "lifecycle could not start" in response.json()["detail"]
    off = {"Operations": [{"op": "replace", "path": "active", "value": False}]}
    assert (await scim.patch("/scim/v2/Users/scimtest.omar", json=off, headers=TOKEN)).status_code == 503
    assert (await scim.delete("/scim/v2/Users/scimtest.omar", headers=TOKEN)).status_code == 204
    revived = {"userName": "scimtest.pat@northwind.example"}
    await scim.post("/scim/v2/Users", json=revived, headers=TOKEN)
    assert (await scim.delete("/scim/v2/Users/scimtest.pat", headers=TOKEN)).status_code == 503
