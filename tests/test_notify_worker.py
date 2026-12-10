import asyncio
from datetime import UTC, datetime

from notify.config import ChannelSettings, NotifierSettings
from notify.models import Notice, Outgoing, Person
from notify.worker import Dispatcher, replica_name
from tests.fakes import FakeChannel, FakeDeliveryQueue, FakeOutbox

NOW = datetime(2026, 12, 7, 14, 5, tzinfo=UTC)
FAST = NotifierSettings(notify_poll_seconds=0.01, notify_heartbeat_seconds=0.01, notify_batch=1)


class Heartbeats:
    def __init__(self) -> None:
        self.beats: list[tuple[str, str, dict]] = []

    async def beat(self, replica: str, host: str, channels: dict) -> None:
        self.beats.append((replica, host, channels))


class FlakyOutbox(FakeOutbox):
    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self.broken = True

    def begin(self):
        if self.broken:
            self.broken = False
            raise ConnectionError("database restarting")
        return super().begin()


async def until(condition, timeout: float = 2.0) -> None:
    async def wait() -> None:
        while not condition():
            await asyncio.sleep(0.005)

    await asyncio.wait_for(wait(), timeout)


async def test_the_dispatcher_fans_out_sends_and_beats_until_it_is_stopped() -> None:
    notices = [Notice(n, "dave", "approval", f"Request {n}", "", "#approvals", NOW) for n in (1, 2)]
    outbox = FlakyOutbox(notices, [Person("dave", "Dave", "dave@x")])
    queue = FakeDeliveryQueue([Outgoing(5, "slack", "#ops", 1, {}), Outgoing(6, "slack", "#ops", 1, {})])
    heartbeats, slack = Heartbeats(), FakeChannel()
    described = {"slack": {"configured": True, "dm": False, "rooms": ["ops"]}}
    dispatcher = Dispatcher(outbox, queue, heartbeats, {"slack": slack}, described, FAST, "notifier-a", "node-1")
    running = asyncio.create_task(dispatcher.run())
    await until(lambda: outbox.done == {1, 2} and len(queue.outcomes) == 2 and heartbeats.beats)
    await dispatcher.shutdown()
    await asyncio.wait_for(running, 1)
    assert [message.delivery_id for message in slack.sent] == [5, 6]
    assert heartbeats.beats[0] == ("notifier-a", "node-1", described)
    assert {key[0] for key in outbox.deliveries} == {"preview"}


def test_each_process_gets_its_own_replica_name() -> None:
    assert replica_name() != replica_name()


def test_only_configured_channels_are_built_and_the_preview_is_always_there() -> None:
    assert set(ChannelSettings().channels()) == {"preview"}
    everything = ChannelSettings(
        slack_webhook_url="https://hooks.slack.com/services/T/B/abcdefgh1234",
        teams_webhook_url="https://flow.example/a/abcdefgh1234",
        smtp_host="smtp.example",
        smtp_from="it@northwind.example",
        webhook_url="https://siem.example/in",
        webhook_secret="s3cret",
        sms_account_sid="AC123",
        sms_auth_token="token",
        sms_from_number="+14155550199",
    )
    assert set(everything.channels()) == {"preview", "slack", "teams", "email", "sms", "webhook"}
    assert everything.env()["SMTP_PORT"] == "587"
    assert everything.described()["slack"]["rooms"] == ["ops"]
    assert ChannelSettings(slack_channel_people="C0PEOPLE").env().get("SLACK_CHANNEL_PEOPLE") is None
