import httpx
import pytest

from api import app as api_app
from api import auth
from api.insights import router as insights
from tests.fakes import FakeDirectory
from tests.test_insights_impact import everything

CAROL = {"X-User-Id": "carol", "X-User-Groups": "managers,employees"}
SAM = {"X-User-Id": "sam", "X-User-Groups": "service-desk"}
ALICE = {"X-User-Id": "alice", "X-User-Groups": "employees"}
MAYA = {"X-User-Id": "maya", "X-User-Groups": "employees,executives"}
UMA = {"X-User-Id": "uma", "X-User-Groups": "employees,auditors"}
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


@pytest.mark.parametrize("page", PAGES)
async def test_auditors_read_approvals_access_and_the_audit_log_but_not_operations(
    client: httpx.AsyncClient, page: str
) -> None:
    response = await client.get(f"/insights/{page}", headers=UMA)
    assert response.status_code == (200 if page in ("approvals", "access", "activity") else 403)


async def test_only_the_listed_windows_and_real_time_zones_are_accepted(client: httpx.AsyncClient) -> None:
    wrong = await client.get("/insights/overview", params={"window": "1y"}, headers=CAROL)
    assert wrong.status_code == 422 and "24h, 7d, 30d" in wrong.json()["detail"]
    assert (await client.get("/insights/activity", params={"tz": 900}, headers=CAROL)).status_code == 422
    shifted = await client.get("/insights/activity", params={"tz": -480}, headers=CAROL)
    assert shifted.json()["heatmap"]["grid"][0][9] == 4


async def test_impact_answers_with_the_window_and_the_assumptions_it_used(client: httpx.AsyncClient) -> None:
    params = {"window": "30d", "minutes_per_ticket": 30, "hourly_cost": 100}
    response = await client.get("/insights/impact", params=params, headers=CAROL)
    body = response.json()
    assert response.status_code == 200 and body["window"] == "30d" and body["generated_at"].endswith("+00:00")
    assert body["assumptions"] == {
        "minutes_per_ticket": 30,
        "minutes_per_approval": 12,
        "minutes_per_provision": 25,
        "hourly_cost": 100,
        "approval_sla_hours": 4,
    }
    default = (await client.get("/insights/impact", headers=MAYA)).json()
    assert (
        default["window"] == "90d"
        and default["synthetic_share"] == 0.25
        and len(default["trends"]["rates"]["buckets"]) == 13
    )


async def test_impact_is_for_leaders_not_the_desk_or_employees(client: httpx.AsyncClient) -> None:
    assert (await client.get("/insights/impact")).status_code == 401
    for headers in (SAM, ALICE):
        denied = await client.get("/insights/impact", headers=headers)
        assert denied.status_code == 403 and "auditors" in denied.json()["detail"]


async def test_impact_rejects_other_windows_and_impossible_assumptions(client: httpx.AsyncClient) -> None:
    wrong = await client.get("/insights/impact", params={"window": "7d"}, headers=CAROL)
    assert wrong.status_code == 422 and "30d, 90d" in wrong.json()["detail"]
    for name, value in (("hourly_cost", -1), ("minutes_per_ticket", 9999), ("approval_sla_hours", 0)):
        assert (await client.get("/insights/impact", params={name: value}, headers=CAROL)).status_code == 422


async def test_the_headline_numbers_answer_the_desk_and_leaders_but_not_employees(client: httpx.AsyncClient) -> None:
    for headers in (SAM, CAROL, MAYA, UMA):
        response = await client.get("/insights/now", headers=headers)
        assert response.status_code == 200
        assert {"period", "solved_without_ticket", "time_to_access_seconds", "weekly_active", "people"} <= set(
            response.json()
        )
    assert (await client.get("/insights/now", headers=ALICE)).status_code == 403
