import httpx
import pytest

from api import app as api_app
from api import auth
from api.insights import router as insights
from tests.fakes import FakeDirectory
from tests.test_insights_services import everything

CAROL = {"X-User-Id": "carol", "X-User-Groups": "managers,employees"}
SAM = {"X-User-Id": "sam", "X-User-Groups": "service-desk"}
ALICE = {"X-User-Id": "alice", "X-User-Groups": "employees"}
PAGES = ("overview", "assistant", "desk", "approvals", "access", "incidents", "knowledge", "activity")


@pytest.fixture
async def client():
    api_app.app.dependency_overrides = {insights.store: everything, auth.directory_lookup: lambda: FakeDirectory(())}
    transport = httpx.ASGITransport(app=api_app.app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as http:
        yield http
    api_app.app.dependency_overrides = {}


@pytest.mark.parametrize("page", PAGES)
async def test_every_insights_page_answers_managers_and_the_desk_for_the_chosen_window(
    client: httpx.AsyncClient, page: str
) -> None:
    response = await client.get(f"/insights/{page}", params={"window": "7d"}, headers=CAROL)
    assert response.status_code == 200
    body = response.json()
    assert body["window"] == "7d" and body["generated_at"].endswith("+00:00") and "tiles" in body
    assert (await client.get(f"/insights/{page}", headers=SAM)).json()["window"] == "24h"


@pytest.mark.parametrize("page", PAGES)
async def test_insights_need_a_login_and_a_group_that_may_see_them(client: httpx.AsyncClient, page: str) -> None:
    assert (await client.get(f"/insights/{page}")).status_code == 401
    denied = await client.get(f"/insights/{page}", headers=ALICE)
    assert denied.status_code == 403 and "managers" in denied.json()["detail"]


async def test_only_the_listed_windows_and_real_time_zones_are_accepted(client: httpx.AsyncClient) -> None:
    wrong = await client.get("/insights/overview", params={"window": "1y"}, headers=CAROL)
    assert wrong.status_code == 422 and "24h, 7d, 30d" in wrong.json()["detail"]
    assert (await client.get("/insights/activity", params={"tz": 900}, headers=CAROL)).status_code == 422
    shifted = await client.get("/insights/activity", params={"tz": -480}, headers=CAROL)
    assert shifted.json()["heatmap"]["grid"][0][9] == 4
