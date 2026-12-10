import httpx
import pytest

from api import app as api_app
from api import auth
from api.alerts.models import Contact
from api.integrations import router as integrations
from notify.models import Person
from tests.fakes import (
    FakeContacts,
    FakeDeliveryLog,
    FakeDirectory,
    FakeDispatchers,
    FakeOnCallBook,
    FakePreferenceStore,
)

ERIN = {"X-User-Id": "erin", "X-User-Groups": "operators,employees"}
ALICE = {"X-User-Id": "alice", "X-User-Groups": "employees"}
ROWS = (
    {"delivery_id": 1, "channel": "slack", "status": "SENT"},
    {"delivery_id": 2, "channel": "preview", "status": "SENT"},
    {"delivery_id": 3, "channel": "email", "status": "FAILED"},
)


@pytest.fixture
async def setup():
    log, store = FakeDeliveryLog(ROWS, failed=[3]), FakePreferenceStore()
    people = FakeContacts([Person("erin", "Erin Walsh", "erin@northwind.example")])
    api_app.app.dependency_overrides = {
        integrations.delivery_log: lambda: log,
        integrations.dispatchers: lambda: FakeDispatchers(),
        integrations.preference_store: lambda: store,
        integrations.contacts: lambda: people,
        integrations.oncall_book: lambda: FakeOnCallBook([Contact(1, "sms", "+14155550100")]),
        integrations.public_url: lambda: "https://antara.example",
        auth.directory_lookup: lambda: FakeDirectory(()),
    }
    transport = httpx.ASGITransport(app=api_app.app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as http:
        yield http, log, store
    api_app.app.dependency_overrides = {}


async def test_operators_see_the_integrations_overview(setup) -> None:
    http, _, _ = setup
    response = await http.get("/integrations", headers=ERIN)
    assert response.status_code == 200
    assert [card["key"] for card in response.json()["channels"]] == [
        "slack",
        "teams",
        "email",
        "sms",
        "webhook",
        "preview",
    ]
    denied = await http.get("/integrations", headers=ALICE)
    assert denied.status_code == 403 and "operators and security leads" in denied.json()["detail"]
    assert (await http.get("/integrations")).status_code == 401


async def test_a_test_send_is_queued_for_the_notifier(setup) -> None:
    http, log, _ = setup
    response = await http.post("/integrations/email/test", headers=ERIN)
    assert response.status_code == 202
    assert response.json()["channel"] == "preview" and response.json()["previewed"] is True
    [delivery] = log.enqueued
    assert delivery.dedupe_key.startswith("test:") and len(delivery.dedupe_key) == 37
    assert "https://antara.example/#integrations" in delivery.payload["renders"]["email"]["html"]
    assert (await http.post("/integrations/pager/test", headers=ERIN)).status_code == 404


async def test_an_sms_test_is_addressed_to_the_first_on_call_phone(setup) -> None:
    http, log, _ = setup
    response = await http.post("/integrations/sms/test", headers=ERIN)
    assert response.json()["target"] == "sms:+14155550100"
    assert log.enqueued[0].payload["renders"]["sms"]["to"] == "+14155550100"


async def test_the_delivery_log_and_preview_gallery_answer_with_filters(setup) -> None:
    http, _, _ = setup
    failed = await http.get("/integrations/deliveries", params={"status": "FAILED"}, headers=ERIN)
    assert [row["delivery_id"] for row in failed.json()] == [3]
    assert (await http.get("/integrations/deliveries", params={"status": "LOST"}, headers=ERIN)).status_code == 422
    assert (await http.get("/integrations/deliveries", params={"limit": 0}, headers=ERIN)).status_code == 422
    previews = await http.get("/integrations/preview", headers=ERIN)
    assert [row["delivery_id"] for row in previews.json()] == [2]


async def test_a_dead_letter_can_be_sent_again_once(setup) -> None:
    http, _, _ = setup
    assert (await http.post("/integrations/deliveries/3/retry", headers=ERIN)).json() == {"delivery_id": 3}
    assert (await http.post("/integrations/deliveries/3/retry", headers=ERIN)).status_code == 404


async def test_every_person_reads_and_changes_their_own_preferences(setup) -> None:
    http, _, store = setup
    mine = await http.get("/me/notification-preferences", headers=ALICE)
    assert mine.status_code == 200 and mine.json()["email"] == ""
    body = {"changes": [{"category": "incident", "channel": "chat", "enabled": False}]}
    changed = await http.put("/me/notification-preferences", json=body, headers=ALICE)
    rows = {row["key"]: row for row in changed.json()["categories"]}
    assert rows["incident"]["channels"]["chat"]["enabled"] is False
    assert store.saved == {"alice": {("incident", "chat"): False}}
    locked = {"changes": [{"category": "security_escalation", "channel": "email", "enabled": False}]}
    assert (await http.put("/me/notification-preferences", json=locked, headers=ALICE)).status_code == 422


def test_links_point_at_the_configured_public_address(monkeypatch) -> None:
    monkeypatch.setenv("ANTARA_PUBLIC_URL", "https://helpdesk.northwind.example")
    assert integrations.public_url() == "https://helpdesk.northwind.example"
