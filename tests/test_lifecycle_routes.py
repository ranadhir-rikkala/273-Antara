import httpx
import pytest

from api import app as api_app
from api import auth
from api.lifecycle import router as lifecycle_router
from api.lifecycle.services import LifecycleError, LifecycleForbiddenError, LifecycleNotFoundError
from common.models import LifecycleAsk, UserContext
from tests.fakes import FakeDirectory

HELEN = {"X-User-Id": "helen", "X-User-Groups": "employees,people-ops"}


class FakeLifecycleOps:
    def __init__(self) -> None:
        self.calls: list[tuple] = []

    async def view(self, actor: UserContext) -> dict:
        return {"events": [], "can_onboard": "people-ops" in actor.groups}

    async def preview(self, actor: UserContext, ask: LifecycleAsk) -> dict:
        self.calls.append(("preview", actor.user_id, ask))
        if ask.user_id == "nobody":
            raise LifecycleNotFoundError("No one called nobody")
        return {"person": ask.user_id, "plan": {"kind": ask.kind}}

    async def start(self, actor: UserContext, ask: LifecycleAsk) -> dict:
        self.calls.append(("start", actor.user_id, ask))
        if ask.user_id == "maya":
            raise LifecycleForbiddenError("not yours")
        if ask.user_id == "gone":
            raise LifecycleError("already left")
        return {"event_id": "evt-1", "workflow_id": "lifecycle-evt-1"}

    async def timeline(self, actor: UserContext, user_id: str) -> list:
        return [{"event_id": "evt-1", "user_id": user_id, "steps": []}]


@pytest.fixture
async def client():
    ops = FakeLifecycleOps()
    api_app.app.dependency_overrides = {
        lifecycle_router.operations: lambda: ops,
        auth.directory_lookup: lambda: FakeDirectory(()),
    }
    transport = httpx.ASGITransport(app=api_app.app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as http:
        http.ops = ops
        yield http
    api_app.app.dependency_overrides = {}


async def test_the_lifecycle_overview_and_timeline_need_a_signed_in_person(client: httpx.AsyncClient) -> None:
    assert (await client.get("/lifecycle")).status_code == 401
    assert (await client.get("/lifecycle", headers=HELEN)).json()["can_onboard"] is True
    assert (await client.get("/lifecycle/people/leo", headers=HELEN)).json()[0]["user_id"] == "leo"


async def test_previews_and_starts_pass_the_ask_through_and_explain_refusals(client: httpx.AsyncClient) -> None:
    body = {"kind": "leaver", "user_id": "leo", "reason": "Last day is Friday", "effective_date": "2026-12-11"}
    assert (await client.post("/lifecycle/preview", json=body, headers=HELEN)).json()["plan"] == {"kind": "leaver"}
    started = await client.post("/lifecycle/events", json=body, headers=HELEN)
    assert (started.status_code, started.json()["workflow_id"]) == (202, "lifecycle-evt-1")
    assert client.ops.calls[-1] == (
        "start",
        "helen",
        LifecycleAsk("leaver", "leo", reason="Last day is Friday", effective_date="2026-12-11"),
    )
    missing = await client.post("/lifecycle/preview", json={**body, "user_id": "nobody"}, headers=HELEN)
    assert missing.status_code == 404
    assert (await client.post("/lifecycle/events", json={**body, "user_id": "maya"}, headers=HELEN)).status_code == 403
    assert (await client.post("/lifecycle/events", json={**body, "user_id": "gone"}, headers=HELEN)).status_code == 422
    assert (await client.post("/lifecycle/events", json={**body, "kind": "fired"}, headers=HELEN)).status_code == 422
