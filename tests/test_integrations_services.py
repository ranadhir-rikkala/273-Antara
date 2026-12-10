from datetime import UTC, datetime

import pytest

from api.integrations import services
from common.models import UserContext
from notify.models import Person
from tests.fakes import FakeContacts, FakeDeliveryLog, FakeDispatchers, FakePreferenceStore

NOW = datetime(2026, 12, 7, 14, 5, tzinfo=UTC)
ERIN = UserContext("erin", ["employees", "operators"])
DAVE = UserContext("dave", ["employees", "security-leads"])
ALICE = UserContext("alice", ["employees"])
PEOPLE = FakeContacts([Person("erin", "Erin Walsh", "erin@northwind.example")])
SLACK_ONLY = {
    "slack": {"configured": True, "dm": True, "rooms": ["ops"], "hints": ["Bot token xoxb-…wxyz"]},
    "teams": {"configured": False, "dm": False, "rooms": [], "hints": []},
    "email": {"configured": False, "dm": False, "rooms": [], "hints": []},
    "webhook": {"configured": False, "dm": False, "rooms": [], "hints": []},
}
REPLICAS = FakeDispatchers(
    [
        {"replica_id": "notifier-a", "host": "node-1", "channels": SLACK_ONLY},
        {"replica_id": "notifier-b", "host": "node-2", "channels": SLACK_ONLY},
    ]
)
ROWS = (
    {"delivery_id": 1, "channel": "slack", "status": "SENT"},
    {"delivery_id": 2, "channel": "preview", "status": "SENT"},
    {"delivery_id": 3, "channel": "email", "status": "FAILED"},
)


def probe(channel: str) -> services.Probe:
    return services.Probe(channel, "https://antara.example", NOW, "test:abc")


def test_only_operators_and_security_leads_manage_integrations() -> None:
    assert services.can_manage(ERIN) and services.can_manage(DAVE)
    assert not services.can_manage(ALICE)


async def test_the_overview_shows_each_channel_its_reach_setup_and_last_day() -> None:
    log = FakeDeliveryLog(stats={"slack": {"SENT": 4, "FAILED": 1, "last_sent_at": "t", "last_error": "HTTP 503"}})
    view = await services.overview(ERIN, REPLICAS, log)
    assert [replica["replica_id"] for replica in view["dispatchers"]] == ["notifier-a", "notifier-b"]
    cards = {card["key"]: card for card in view["channels"]}
    assert list(cards) == ["slack", "teams", "email", "sms", "webhook", "preview"]
    slack = cards["slack"]
    assert (slack["configured"], slack["live"], slack["reach"]) == (True, True, ["Direct messages", "#ops"])
    assert slack["stats"] == {
        "PENDING": 0,
        "SENT": 4,
        "FAILED": 1,
        "SKIPPED": 0,
        "last_sent_at": "t",
        "last_error": "HTTP 503",
    }
    assert slack["hints"] == ["Bot token xoxb-…wxyz"]
    assert "chat:write, users:read.email and im:write" in " ".join(step["detail"] for step in slack["steps"])
    assert slack["command"].startswith("kubectl -n antara create secret generic antara-channels \\\n")
    assert "--from-literal=SLACK_BOT_TOKEN='xoxb-" in slack["command"]
    assert slack["command"].endswith("kubectl -n antara rollout restart deployment/notifier")
    assert "Post to a channel when a webhook request is received" in str(cards["teams"]["steps"])
    assert (cards["teams"]["configured"], cards["teams"]["reach"]) == (False, [])
    assert (cards["preview"]["configured"], cards["preview"]["command"]) == (True, "")
    assert cards["preview"]["reach"] == ["Everything that is not connected"]
    assert "SMTP_PASSWORD" in view["command"] and "WEBHOOK_SECRET" in view["command"]
    assert [row["key"] for row in view["routing"] if row["mandatory"]] == ["security_escalation"]
    assert [row["key"] for row in view["routing"] if row["webhook"]] == ["incident"]
    assert [(row["key"], row["room"]) for row in view["routing"] if row["room"]] == [
        ("security_escalation", "security"),
        ("incident", "ops"),
    ]
    assert view["rooms"] == {"security": "Security leads", "ops": "Operations"}
    assert "PEOPLE" not in view["command"]
    assert "private channel only security leads belong to" in str(slack["steps"])


async def test_without_a_running_dispatcher_nothing_counts_as_connected() -> None:
    view = await services.overview(DAVE, FakeDispatchers(), FakeDeliveryLog())
    assert view["dispatchers"] == []
    assert [card["configured"] for card in view["channels"]] == [False, False, False, False, False, True]
    assert all(not card["live"] for card in view["channels"])


async def test_connected_email_and_webhook_say_what_they_reach() -> None:
    channels = {"email": {"configured": True}, "webhook": {"configured": True}, "sms": {"configured": True}}
    view = await services.overview(ERIN, FakeDispatchers([{"channels": channels}]), FakeDeliveryLog())
    cards = {card["key"]: card for card in view["channels"]}
    assert cards["email"]["reach"] == ["Each person's directory address", "On-call alert addresses"]
    assert cards["webhook"]["reach"] == ["Incidents, signed"]
    assert cards["sms"]["reach"] == ["On-call phone numbers"]
    assert cards["sms"]["env"] == ["SMS_ACCOUNT_SID", "SMS_AUTH_TOKEN", "SMS_FROM_NUMBER", "SMS_API_URL"]
    assert "--from-literal=SMS_AUTH_TOKEN=" in cards["sms"]["command"]
    assert "Messaging" in str(cards["sms"]["steps"]) and "E.164" in str(cards["sms"]["steps"])


async def test_an_sms_test_goes_to_the_on_call_phone_when_sms_is_connected() -> None:
    log = FakeDeliveryLog()
    replicas = FakeDispatchers([{"channels": {"sms": {"configured": True}}}])
    texted = services.Probe("sms", "https://antara.example", NOW, "test:abc", "+14155550100")
    sent = await services.send_test(ERIN, texted, replicas, PEOPLE, log)
    assert (sent["channel"], sent["target"], sent["previewed"]) == ("sms", "+14155550100", False)
    assert log.enqueued[0].payload["body"].startswith("[Antara] Antara can reach you on SMS")


@pytest.mark.parametrize("call", ["overview", "deliveries", "previews", "redrive", "send_test"])
async def test_everyone_else_is_turned_away(call: str) -> None:
    log = FakeDeliveryLog()
    calls = {
        "overview": lambda: services.overview(ALICE, REPLICAS, log),
        "deliveries": lambda: services.deliveries(ALICE, log, None, None, 10),
        "previews": lambda: services.previews(ALICE, log, 10),
        "redrive": lambda: services.redrive(ALICE, log, 3),
        "send_test": lambda: services.send_test(ALICE, probe("slack"), REPLICAS, PEOPLE, log),
    }
    with pytest.raises(services.IntegrationsForbiddenError):
        await calls[call]()
    assert log.enqueued == []


async def test_a_test_send_goes_to_the_tester_on_a_connected_channel() -> None:
    log = FakeDeliveryLog()
    sent = await services.send_test(ERIN, probe("slack"), REPLICAS, PEOPLE, log)
    assert sent == {
        "delivery_id": 101,
        "channel": "slack",
        "target": "erin@northwind.example",
        "previewed": False,
        "dispatchers": 2,
    }
    [delivery] = log.enqueued
    assert (delivery.dedupe_key, delivery.category, delivery.notification_id) == ("test:abc", "test", None)
    assert delivery.title == "Antara can reach you on Slack"
    assert delivery.payload["blocks"][2]["elements"][0]["url"] == "https://antara.example/#integrations"


async def test_a_test_send_on_a_channel_that_is_not_connected_lands_in_the_preview() -> None:
    log = FakeDeliveryLog()
    sent = await services.send_test(ERIN, probe("email"), REPLICAS, PEOPLE, log)
    assert (sent["channel"], sent["target"], sent["previewed"]) == ("preview", "email:erin@northwind.example", True)
    assert log.enqueued[0].payload["renders"]["email"]["to"] == "erin@northwind.example"


async def test_a_tester_outside_the_directory_still_gets_a_preview() -> None:
    log = FakeDeliveryLog()
    sent = await services.send_test(DAVE, probe("teams"), FakeDispatchers(), PEOPLE, log)
    assert (sent["channel"], sent["target"], sent["dispatchers"]) == ("preview", "dm:", 0)
    assert log.enqueued[0].payload["audience"] == "dave"


async def test_an_unknown_channel_cannot_be_tested() -> None:
    with pytest.raises(services.IntegrationsNotFoundError, match="pager"):
        await services.send_test(ERIN, probe("pager"), REPLICAS, PEOPLE, FakeDeliveryLog())


async def test_the_delivery_log_filters_by_status_and_channel_and_caps_the_size() -> None:
    log = FakeDeliveryLog(ROWS)
    assert [row["delivery_id"] for row in await services.deliveries(ERIN, log, "FAILED", None, 50)] == [3]
    assert [row["delivery_id"] for row in await services.deliveries(ERIN, log, "", "slack", 50)] == [1]
    await services.deliveries(ERIN, log, None, None, 10_000)
    assert log.asked[-1] == (None, None, services.LOG_LIMIT)
    with pytest.raises(services.IntegrationsError, match="PENDING, SENT, FAILED, SKIPPED"):
        await services.deliveries(ERIN, log, "LOST", None, 10)
    with pytest.raises(services.IntegrationsError, match="slack, teams"):
        await services.deliveries(ERIN, log, None, "fax", 10)


async def test_the_preview_gallery_lists_previews_only() -> None:
    log = FakeDeliveryLog(ROWS)
    assert [row["delivery_id"] for row in await services.previews(DAVE, log, 500)] == [2]
    assert log.asked[-1] == ("previews", services.PREVIEW_LIMIT)


async def test_only_failed_or_skipped_deliveries_can_be_sent_again() -> None:
    log = FakeDeliveryLog(ROWS, failed=[3])
    await services.redrive(ERIN, log, 3)
    with pytest.raises(services.IntegrationsNotFoundError):
        await services.redrive(ERIN, log, 3)


async def test_everyone_sees_their_preferences_with_the_mandatory_ones_locked() -> None:
    store = FakePreferenceStore({"erin": {("incident", "chat"): False}})
    view = await services.preferences_view(ERIN, store, PEOPLE)
    assert view["email"] == "erin@northwind.example"
    assert [channel["key"] for channel in view["channels"]] == ["chat", "email"]
    rows = {row["key"]: row for row in view["categories"]}
    assert rows["incident"]["channels"]["chat"] == {"enabled": False, "default": True, "locked": False}
    assert rows["approval_waiting"]["channels"]["chat"]["enabled"] is True
    assert rows["access_update"]["channels"]["email"]["enabled"] is False
    assert (await services.preferences_view(ALICE, store, PEOPLE))["email"] == ""
    lead = {row["key"]: row for row in (await services.preferences_view(DAVE, store, PEOPLE))["categories"]}
    assert lead["security_escalation"]["channels"]["email"] == {"enabled": True, "default": True, "locked": True}


async def test_people_only_see_the_notices_that_can_reach_them() -> None:
    store = FakePreferenceStore()

    async def keys(user: UserContext) -> list[str]:
        return [row["key"] for row in (await services.preferences_view(user, store, PEOPLE))["categories"]]

    everyone = ["incident", "access_update", "role_change"]
    assert await keys(ALICE) == everyone
    assert await keys(UserContext("bob", ["contractors"])) == everyone
    assert await keys(UserContext("carol", ["employees", "managers"])) == ["approval_waiting", *everyone]
    assert await keys(ERIN) == ["approval_waiting", *everyone]
    assert await keys(DAVE) == ["approval_waiting", "security_escalation", *everyone]


async def test_preferences_can_change_but_mandatory_ones_cannot_be_switched_off() -> None:
    store = FakePreferenceStore()
    view = await services.update_preferences(ALICE, store, PEOPLE, [("access_update", "email", True)])
    assert {row["key"]: row for row in view["categories"]}["access_update"]["channels"]["email"]["enabled"] is True
    await services.update_preferences(DAVE, store, PEOPLE, [("security_escalation", "chat", True)])
    with pytest.raises(services.IntegrationsError, match="always reaches you by Slack or Teams"):
        await services.update_preferences(DAVE, store, PEOPLE, [("security_escalation", "chat", False)])
    with pytest.raises(services.IntegrationsError, match="no setting for security_escalation by chat"):
        await services.update_preferences(ALICE, store, PEOPLE, [("security_escalation", "chat", True)])
    with pytest.raises(services.IntegrationsError, match="no setting for weather by chat"):
        await services.update_preferences(ALICE, store, PEOPLE, [("weather", "chat", True)])
    with pytest.raises(services.IntegrationsError, match="no setting for incident by sms"):
        await services.update_preferences(ALICE, store, PEOPLE, [("incident", "sms", True)])
    assert store.saved == {"alice": {("access_update", "email"): True}, "dave": {("security_escalation", "chat"): True}}
