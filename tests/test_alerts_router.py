from datetime import UTC, datetime

import httpx
import pytest

from api import app as api_app
from api import auth
from api.alerts import router as alerts
from api.alerts.models import Contact
from tests.fakes import FakeAlertDesk, FakeDirectory, FakeDispatchers, FakeOnCallBook

NOW = datetime(2026, 12, 9, 10, 0, tzinfo=UTC)
ERIN = {"X-User-Id": "erin", "X-User-Groups": "operators,employees"}
DAVE = {"X-User-Id": "dave", "X-User-Groups": "security-leads,employees"}
ALICE = {"X-User-Id": "alice", "X-User-Groups": "employees"}
SIGNOZ = {"Authorization": "Bearer s3cret"}
CONNECTED = [{"channels": {"email": {"configured": True}, "sms": {"configured": True}}}]
MESSAGE = {
    "receiver": "antara-api",
    "status": "firing",
    "alerts": [
        {
            "status": "firing",
            "labels": {"alertname": "Queue backlog high", "severity": "critical", "system": "queues"},
            "annotations": {"summary": "agent queue has 140 waiting tasks"},
            "startsAt": "2026-12-09T09:55:00Z",
            "fingerprint": "fp-agent",
        }
    ],
}


@pytest.fixture
async def setup():
    desk = FakeAlertDesk()
    book = FakeOnCallBook([Contact(1, "sms", "+14155550100", "Erin", "critical")])
    secret = {"value": "s3cret"}
    api_app.app.dependency_overrides = {
        alerts.alert_desk: lambda: desk,
        alerts.oncall_book: lambda: book,
        alerts.dispatchers: lambda: FakeDispatchers(CONNECTED),
        alerts.webhook_secret: lambda: secret["value"],
        alerts.public_url: lambda: "https://antara.example",
        alerts.now: lambda: NOW,
        auth.directory_lookup: lambda: FakeDirectory(()),
    }
    transport = httpx.ASGITransport(app=api_app.app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as http:
        yield http, desk, book, secret
    api_app.app.dependency_overrides = {}


async def test_signoz_posts_alerts_with_the_shared_secret_and_they_page_on_call(setup) -> None:
    http, desk, _, _ = setup
    response = await http.post("/alerts/signoz", json=MESSAGE, headers=SIGNOZ)
    assert response.status_code == 202
    assert response.json() == {"received": 1, "outcomes": {"fired": 1}}
    assert [(item.channel, item.target) for item in desk.enqueued] == [("sms", "+14155550100")]
    again = await http.post("/alerts/signoz", json=MESSAGE, headers={"X-Antara-Alert-Token": "s3cret"})
    assert again.json()["outcomes"] == {"repeated": 1}


async def test_the_webhook_refuses_wrong_secrets_bad_bodies_and_works_only_once_configured(setup) -> None:
    http, desk, _, secret = setup
    assert (await http.post("/alerts/signoz", json=MESSAGE)).status_code == 401
    assert (await http.post("/alerts/signoz", json=MESSAGE, headers={"Authorization": "Bearer x"})).status_code == 401
    assert (await http.post("/alerts/signoz", json={"nope": 1}, headers=SIGNOZ)).status_code == 422
    secret["value"] = ""
    unset = await http.post("/alerts/signoz", json=MESSAGE, headers=SIGNOZ)
    assert unset.status_code == 503 and "ALERT_WEBHOOK_SECRET" in unset.json()["detail"]
    assert desk.alerts == {}


async def test_responders_list_triage_and_open_incidents(setup) -> None:
    http, _, _, _ = setup
    await http.post("/alerts/signoz", json=MESSAGE, headers=SIGNOZ)
    listed = await http.get("/alerts", params={"show": "firing"}, headers=DAVE)
    assert listed.status_code == 200 and listed.json()["summary"]["firing"] == 1
    assert (await http.get("/alerts", params={"show": "open"}, headers=DAVE)).status_code == 422
    assert (await http.get("/alerts/summary", headers=ERIN)).json()["top"][0]["name"] == "Queue backlog high"
    acked = await http.post("/alerts/1/ack", headers=DAVE)
    assert acked.json()["acked_by"] == "dave"
    assigned = await http.post("/alerts/1/assign", json={"assignee": "erin"}, headers=ERIN)
    assert assigned.json()["assignee"] == "erin"
    silenced = await http.post("/alerts/1/silence", json={"minutes": 60}, headers=ERIN)
    assert silenced.json()["silenced"] is True
    opened = await http.post("/alerts/1/incident", headers=ERIN)
    assert opened.json()["created"] is True
    detail = await http.get("/alerts/1", headers=ERIN)
    assert [event["kind"] for event in detail.json()["events"]] == [
        "fired",
        "paged",
        "acknowledged",
        "assigned",
        "silenced",
        "incident",
    ]
    assert (await http.get("/alerts/9", headers=ERIN)).status_code == 404
    assert (await http.get("/alerts", headers=ALICE)).status_code == 403
    assert (await http.get("/alerts")).status_code == 401


async def test_operators_manage_who_is_on_call_and_send_a_test_page(setup) -> None:
    http, _, book, _ = setup
    view = await http.get("/alerts/oncall", headers=DAVE)
    assert view.json()["channels"] == {"email": True, "sms": True} and view.json()["can_edit"] is False
    added = await http.post(
        "/alerts/oncall",
        json={"channel": "email", "target": "oncall@northwind.example", "min_severity": "warning"},
        headers=ERIN,
    )
    assert added.status_code == 201 and added.json()["contact_id"] == 2
    denied = await http.post("/alerts/oncall", json={"channel": "email", "target": "a@b.example"}, headers=DAVE)
    assert denied.status_code == 403
    changed = await http.patch("/alerts/oncall/2", json={"enabled": False}, headers=ERIN)
    assert changed.json()["enabled"] is False
    tested = await http.post("/alerts/oncall/test", headers=ERIN)
    assert tested.status_code == 202 and tested.json() == {"queued": 1, "previewed": 0}
    assert book.enqueued[0].target == "+14155550100"
    assert (await http.delete("/alerts/oncall/2", headers=ERIN)).status_code == 204
    assert (await http.delete("/alerts/oncall/2", headers=ERIN)).status_code == 404
