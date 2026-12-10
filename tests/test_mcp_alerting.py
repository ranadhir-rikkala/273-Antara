import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from api import services as desk
from api.alerts import services as alerts
from api.alerts.models import Alert
from api.integrations import services as integrations
from api.mcp import services
from common.models import UserContext
from notify.models import Person
from tests.fakes import FakeAlertDesk, FakeContacts, FakeDeliveryLog, FakeDispatchers, FakeNotificationFeed

NOW = datetime(2026, 12, 9, 10, 0, tzinfo=UTC)
ERIN = UserContext("erin", ["employees", "operators"])
DAVE = UserContext("dave", ["employees", "security-leads"])
ALICE = UserContext("alice", ["employees"])


def alert(alert_id: int, name: str, status: str = "firing", severity: str = "critical", **extra: Any) -> Alert:
    return Alert(
        alert_id=alert_id,
        fingerprint=f"fp-{alert_id}",
        name=name,
        status=status,
        severity=severity,
        starts_at=NOW - timedelta(minutes=30),
        fired_at=NOW - timedelta(minutes=30),
        last_seen_at=NOW - timedelta(minutes=1),
        summary=f"{name} for 30 minutes",
        system="queues",
        labels=extra.pop("labels", {"queue": "agent"}),
        **extra,
    )


class Alerting:
    def __init__(self) -> None:
        self.desk = FakeAlertDesk(
            [
                alert(12, "Queue backlog high"),
                alert(
                    13,
                    "Disk filling",
                    severity="warning",
                    acked_by="dave",
                    incident_id="7f3e2a10-0000-4000-8000-000000000001",
                ),
                alert(9, "Model slow", status="resolved", ends_at=NOW - timedelta(hours=1), labels={}),
            ]
        )
        self.replicas = FakeDispatchers([{"channels": {"email": {"configured": True}}}])
        self.log = FakeDeliveryLog(stats={"email": {"SENT": 4, "FAILED": 1, "last_error": "Mailbox full"}})
        self.people = FakeContacts([Person("erin", "Erin Walsh", "erin@northwind.example")])
        self.feed = FakeNotificationFeed(
            [
                {"notification_id": 2, "kind": "access", "title": "Payroll access approved", "read": False},
                {"notification_id": 1, "kind": "ticket", "title": "TKT-1a2b3c4d resolved", "read": True},
            ]
        )

    async def alerts(self, actor: UserContext, show: str) -> dict:
        return await alerts.listing(actor, self.desk, NOW, show)

    async def acknowledge_alert(self, actor: UserContext, alert_id: int) -> dict:
        return await alerts.acknowledge(actor, self.desk, alert_id, NOW)

    async def silence_alert(self, actor: UserContext, alert_id: int, minutes: int) -> dict:
        return await alerts.silence(actor, self.desk, alert_id, minutes, NOW)

    async def alert_incident(self, actor: UserContext, alert_id: int) -> dict:
        return await alerts.open_incident(actor, self.desk, alert_id, NOW)

    async def channels(self, actor: UserContext) -> dict:
        return await integrations.overview(actor, self.replicas, self.log)

    async def send_test(self, actor: UserContext, channel: str) -> dict:
        probe = integrations.Probe(channel, "https://antara.example", NOW, f"test:{uuid.uuid4().hex}")
        return await integrations.send_test(actor, probe, self.replicas, self.people, self.log)

    async def notifications(self, actor: UserContext) -> dict:
        return await desk.notifications_for(actor, self.feed)


async def call(name: str, arguments: dict, actor: UserContext = ERIN, ops: Any = None) -> dict:
    message = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": name, "arguments": arguments}}
    return (await services.handle(message, actor, ops or Alerting()))["result"]


def text(result: dict) -> str:
    return result["content"][0]["text"]


async def test_responders_list_firing_alerts_by_default() -> None:
    assert text(await call("list_alerts", {})) == (
        "2 firing, 1 not acknowledged.\n"
        "- #12 [critical] Queue backlog high on agent (firing): Queue backlog high for 30 minutes\n"
        "- #13 [warning] Disk filling on agent (firing, acknowledged by dave, incident INC-00000001): "
        "Disk filling for 30 minutes"
    )
    resolved = await call("list_alerts", {"show": "resolved"}, DAVE)
    assert text(resolved).endswith("- #9 [critical] Model slow (resolved): Model slow for 30 minutes")
    ops = Alerting()
    ops.desk.alerts.clear()
    assert (
        text(await call("list_alerts", {}, ops=ops))
        == "0 firing, 0 not acknowledged. No firing alerts in the last 7 days."
    )
    odd = await call("list_alerts", {"show": "loud"})
    assert (odd["isError"], text(odd)) == (True, "Show must be one of firing, resolved, all")


async def test_alerts_are_for_operators_and_security_leads_only() -> None:
    for name, arguments in (
        ("list_alerts", {}),
        ("acknowledge_alert", {"alert": 12}),
        ("silence_alert", {"alert": 12, "minutes": 60}),
        ("alert_to_incident", {"alert": 12}),
    ):
        refused = await call(name, arguments, ALICE)
        assert (refused["isError"], text(refused)) == (True, "Alerts are for operators and security leads")


async def test_responders_acknowledge_silence_and_escalate_alerts() -> None:
    ops = Alerting()
    acked = await call("acknowledge_alert", {"alert": "#12"}, ops=ops)
    assert text(acked) == "Alert #12 (Queue backlog high) is acknowledged by erin."
    silenced = await call("silence_alert", {"alert": 12, "minutes": 240}, ops=ops)
    assert text(silenced) == "Alert #12 is silenced until 2026-12-09 14:00 UTC."
    assert "(firing, acknowledged by erin, silenced)" in text(await call("list_alerts", {}, ops=ops))
    lifted = await call("silence_alert", {"alert": 12, "minutes": 0}, ops=ops)
    assert text(lifted) == "Alert #12 pages again: the silence is lifted."
    odd = await call("silence_alert", {"alert": 12, "minutes": 30}, ops=ops)
    assert text(odd) == "Silence for 60, 240 or 1440 minutes, or 0 to lift it"
    vague = await call("silence_alert", {"alert": 12, "minutes": "a while"}, ops=ops)
    assert text(vague) == "For how long? 60, 240 or 1440 minutes, or 0 to lift the silence."
    opened = await call("alert_to_incident", {"alert": 12}, ops=ops)
    assert text(opened) == "Opened incident INC-inc-1 for alert #12."
    linked = await call("alert_to_incident", {"alert": 12}, ops=ops)
    assert text(linked) == "Alert #12 is linked to the open incident INC-inc-1."
    gone = await call("acknowledge_alert", {"alert": 99}, ops=ops)
    assert (gone["isError"], text(gone)) == (True, "No such alert")
    named = await call("acknowledge_alert", {"alert": "the queue one"}, ops=ops)
    assert text(named) == "Which alert? Give its number from list_alerts, for example 12."


async def test_channel_status_and_test_sends_are_for_operators_and_security_leads() -> None:
    ops = Alerting()
    listed = text(await call("list_channels_status", {}, ops=ops))
    assert listed.startswith("1 notifier is running. Last 24 hours:\n- Slack: not set up, 0 sent, 0 failed\n")
    assert "- Email: connected, 4 sent, 1 failed (last error: Mailbox full)" in listed
    ops.replicas = FakeDispatchers()
    assert text(await call("list_channels_status", {}, ops=ops)).startswith(
        "No notifier is running, so messages wait in the queue."
    )
    refused = await call("list_channels_status", {}, ALICE)
    assert (refused["isError"], text(refused)) == (True, "Integrations are for operators and security leads")
    denied = await call("send_test_notification", {"channel": "email"}, ALICE)
    assert text(denied) == "Integrations are for operators and security leads"


async def test_a_test_send_goes_to_the_channel_or_to_the_preview_sink() -> None:
    ops = Alerting()
    sent = await call("send_test_notification", {"channel": "Email"}, ops=ops)
    assert text(sent) == "Queued a test on email to erin@northwind.example (delivery 101)."
    previewed = await call("send_test_notification", {"channel": "slack"}, ops=ops)
    assert text(previewed) == "That channel is not connected, so the test went to the preview sink (delivery 102)."
    preview = await call("send_test_notification", {"channel": "preview"}, ops=ops)
    assert text(preview) == "Queued a test on the preview sink (delivery 103)."
    unknown = await call("send_test_notification", {"channel": "pager"}, ops=ops)
    assert (unknown["isError"], text(unknown)) == (True, "There is no channel called pager")


async def test_everyone_reads_their_own_notifications() -> None:
    assert text(await call("list_notifications", {}, ALICE)) == (
        "1 unread:\n- (unread) Payroll access approved\n- TKT-1a2b3c4d resolved"
    )
    ops = Alerting()
    ops.feed = FakeNotificationFeed()
    assert text(await call("list_notifications", {}, ALICE, ops)) == "You have no notifications."


async def test_an_incident_opened_from_an_alert_uses_the_same_reference_as_everywhere_else() -> None:
    ops = Alerting()
    ops.alert_incident = _seeded_incident
    opened = await call("alert_to_incident", {"alert": 12}, ops=ops)
    assert text(opened) == "Opened incident INC-000000a1 for alert #12."


async def _seeded_incident(actor: UserContext, alert_id: int) -> dict:
    return {"incident_id": "5eed5eed-0000-4000-8000-0000000000a1", "created": True}
