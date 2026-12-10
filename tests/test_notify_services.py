from datetime import UTC, datetime

import pytest

from notify import services
from notify.models import ChannelError, ChannelStatus, Notice, Outgoing, Person
from tests.fakes import FakeChannel, FakeDeliveryQueue, FakeOutbox

NOW = datetime(2026, 12, 7, 14, 5, tzinfo=UTC)
BASE = "https://antara.example"
LEADS = (
    Person("dave", "Dave Okafor", "dave@northwind.example"),
    Person("priya", "Priya Nair", "priya@northwind.example"),
)
SLACK_ROOMS = ChannelStatus(slack_rooms=frozenset({"security", "ops"}))
POLICY = services.RetryPolicy(base_seconds=10, cap_seconds=60, max_attempts=3)


def escalation(notification_id: int, user_id: str) -> Notice:
    return Notice(notification_id, user_id, "approval", "Escalated: alice's read access to VPN", "", "#approvals", NOW)


def outgoing(delivery_id: int = 1, channel: str = "slack", attempts: int = 1) -> Outgoing:
    return Outgoing(delivery_id, channel, "#ops", attempts, {"text": "hi"})


def half() -> float:
    return 0.5


async def test_a_group_escalation_fans_out_to_each_lead_and_once_to_the_security_room() -> None:
    outbox = FakeOutbox((escalation(1, "dave"), escalation(2, "priya")), LEADS)
    assert await services.fan_out(outbox, SLACK_ROOMS, BASE, 10) == 2
    keys = sorted((channel, target) for channel, target, _ in outbox.deliveries)
    assert keys == [
        ("preview", "dm:dave@northwind.example"),
        ("preview", "dm:priya@northwind.example"),
        ("preview", "email:dave@northwind.example"),
        ("preview", "email:priya@northwind.example"),
        ("slack", "#security"),
    ]
    room = next(delivery for delivery in outbox.deliveries.values() if delivery.channel == "slack")
    assert (room.category, room.title, room.notification_id) == (
        "security_escalation",
        "Escalated: alice's read access to VPN",
        1,
    )
    assert room.payload["blocks"][0]["type"] == "header"
    assert outbox.done == {1, 2}
    assert await services.fan_out(outbox, SLACK_ROOMS, BASE, 10) == 0


async def test_fan_out_honours_each_persons_preferences_and_skips_unknown_kinds() -> None:
    waiting = Notice(3, "dave", "approval", "Alice asks for read access to VPN", "", "#approvals", NOW)
    digest = Notice(4, "dave", "digest", "Weekly digest", "", "", NOW)
    outbox = FakeOutbox((waiting, digest), LEADS, {"dave": {("approval_waiting", "email"): False}})
    await services.fan_out(outbox, ChannelStatus(), BASE, 10)
    assert [(channel, target) for channel, target, _ in outbox.deliveries] == [("preview", "dm:dave@northwind.example")]
    assert outbox.done == {3, 4}


async def test_a_crash_before_commit_leaves_the_notice_for_the_next_pass() -> None:
    outbox = FakeOutbox((escalation(1, "dave"),), LEADS, crash_before_commit=True)
    with pytest.raises(ConnectionError):
        await services.fan_out(outbox, SLACK_ROOMS, BASE, 10)
    assert (outbox.deliveries, outbox.done) == ({}, set())
    assert await services.fan_out(outbox, SLACK_ROOMS, BASE, 10) == 1
    assert outbox.done == {1}


def test_plan_without_a_category_is_empty() -> None:
    assert services.plan(Notice(1, "dave", "digest", "x", "", "", NOW), LEADS[0], {}, ChannelStatus(), BASE) == []


def test_backoff_doubles_up_to_a_cap_with_jitter_and_respects_retry_after() -> None:
    assert [POLICY.delay(attempt, 0.0) for attempt in (1, 2, 3, 4, 5)] == [5.0, 10.0, 20.0, 30.0, 30.0]
    assert POLICY.delay(1, 1.0) == 10.0
    assert POLICY.delay(1, 0.0, retry_after=42) == 42
    assert services.RetryPolicy().delay(0, 0.0) == 2.5


async def test_a_due_delivery_is_sent_and_recorded_with_its_receipt() -> None:
    queue, slack = FakeDeliveryQueue([outgoing()]), FakeChannel()
    report = await services.send_due(queue, {"slack": slack}, POLICY, "notifier-a", 60, 10, half)
    assert report == {"SENT": 1}
    assert queue.outcomes[1] == ("SENT", "notifier-a", {"ok": True, "target": "#ops"})
    assert queue.claims == [("notifier-a", 10, 60, 3)]


async def test_a_retryable_failure_is_rescheduled_with_backoff() -> None:
    queue = FakeDeliveryQueue([outgoing(attempts=2)])
    slack = FakeChannel(ChannelError("rate limited", retry_after=1))
    assert await services.send_due(queue, {"slack": slack}, POLICY, "a", 60, 10, half) == {"RETRIED": 1}
    assert queue.outcomes[1] == ("RETRY", "a", 15.0, "rate limited")


async def test_the_last_attempt_and_permanent_errors_go_to_the_dead_letter_state() -> None:
    queue = FakeDeliveryQueue([outgoing(1, attempts=3), outgoing(2, attempts=1)])
    slack = FakeChannel(ChannelError("server error"), ChannelError("invalid_payload", retryable=False))
    assert await services.send_due(queue, {"slack": slack}, POLICY, "a", 60, 10, half) == {"FAILED": 2}
    assert queue.outcomes[1] == ("FAILED", "a", "server error")
    assert queue.outcomes[2] == ("FAILED", "a", "invalid_payload")


async def test_unreachable_people_and_unconfigured_channels_are_skipped() -> None:
    queue = FakeDeliveryQueue([outgoing(1), outgoing(2, channel="teams")])
    slack = FakeChannel(ChannelError("users_not_found", retryable=False, unreachable=True))
    assert await services.send_due(queue, {"slack": slack}, POLICY, "a", 60, 10, half) == {"SKIPPED": 2}
    assert queue.outcomes[1] == ("SKIPPED", "a", "users_not_found")
    assert queue.outcomes[2] == ("SKIPPED", "a", "teams is not configured on this notifier")


async def test_an_unexpected_adapter_error_is_retried_rather_than_lost() -> None:
    queue = FakeDeliveryQueue([outgoing()])
    slack = FakeChannel(RuntimeError("socket closed"))
    assert await services.send_due(queue, {"slack": slack}, POLICY, "a", 60, 10, half) == {"RETRIED": 1}
    assert queue.outcomes[1][3] == "RuntimeError: socket closed"


async def test_long_errors_are_cut_before_they_are_stored() -> None:
    queue = FakeDeliveryQueue([outgoing()])
    slack = FakeChannel(ChannelError("x" * 2000, retryable=False))
    await services.send_due(queue, {"slack": slack}, POLICY, "a", 60, 10, half)
    assert len(queue.outcomes[1][2]) == services.ERROR_LIMIT


async def test_nothing_due_means_nothing_sent() -> None:
    assert await services.send_due(FakeDeliveryQueue(), {}, POLICY, "a", 60, 10, half) == {}


@pytest.mark.parametrize(
    ("secret", "hint"),
    [
        ("", "••••"),
        ("short", "••••"),
        ("https://hooks.slack.com/services/T000/B000/abcdefgh1234", "https://hooks.slack.com/…1234"),
        ("xoxb-1234-5678-abcdefghwxyz", "xoxb-…wxyz"),
        ("plain-secret-value", "…alue"),
    ],
)
def test_secrets_are_shown_only_as_a_masked_hint(secret: str, hint: str) -> None:
    assert services.mask(secret) == hint


def test_addresses_keep_their_domain() -> None:
    assert services.mask_address("it-alerts@northwind.example") == "i…@northwind.example"
    assert services.mask_address("AKIAEXAMPLEKEY1234") == "…1234"


def test_nothing_configured_describes_every_channel_as_off() -> None:
    described = services.describe({})
    assert {name: entry["configured"] for name, entry in described.items()} == {
        "slack": False,
        "teams": False,
        "email": False,
        "sms": False,
        "webhook": False,
    }
    assert all(entry["hints"] == [] for entry in described.values())


def test_sms_needs_an_account_a_token_and_a_sender_and_never_shows_the_token() -> None:
    env = {
        "SMS_ACCOUNT_SID": "AC0123456789abcdef",
        "SMS_AUTH_TOKEN": "auth-token-secret-9999",
        "SMS_FROM_NUMBER": "+14155550199",
    }
    described = services.describe(env)["sms"]
    assert described == {
        "configured": True,
        "dm": False,
        "rooms": [],
        "hints": ["Twilio-compatible API at api.twilio.com", "From +1…0199", "Account …cdef"],
    }
    assert "9999" not in str(described)
    other = services.describe({**env, "SMS_API_URL": "https://example.signalwire.com/api/laml"})["sms"]
    assert other["hints"][0] == "Twilio-compatible API at example.signalwire.com"
    assert services.describe({"SMS_ACCOUNT_SID": "AC1", "SMS_FROM_NUMBER": "+1"})["sms"]["configured"] is False


def test_a_slack_webhook_reaches_the_ops_room_and_only_a_named_channel_reaches_security() -> None:
    hook = services.describe({"SLACK_WEBHOOK_URL": "https://hooks.slack.com/services/T/B/abcdefgh1234"})
    assert hook["slack"] == {
        "configured": True,
        "dm": False,
        "rooms": ["ops"],
        "hints": ["Incoming webhook https://hooks.slack.com/…1234"],
    }
    bot = services.describe({"SLACK_BOT_TOKEN": "xoxb-1-2-abcdefghwxyz", "SLACK_CHANNEL_SECURITY": "C0SEC"})
    assert (bot["slack"]["dm"], bot["slack"]["rooms"]) == (True, ["security"])
    assert bot["slack"]["hints"] == ["Bot token xoxb-…wxyz", "#security posts to C0SEC"]


def test_teams_rooms_use_their_own_workflow_and_only_ops_falls_back_to_the_default() -> None:
    only_security = services.describe({"TEAMS_WEBHOOK_URL_SECURITY": "https://flow.example/workflows/abcdefgh9876"})
    assert only_security["teams"]["rooms"] == ["security"]
    assert only_security["teams"]["hints"] == ["#security workflow https://flow.example/…9876"]
    everything = services.describe(
        {
            "TEAMS_WEBHOOK_URL": "https://flow.example/a/abcdefgh1111",
            "TEAMS_DM_WEBHOOK_URL": "https://flow.example/d/abcdefgh2222",
        }
    )
    assert (everything["teams"]["dm"], everything["teams"]["rooms"]) == (True, ["ops"])
    assert everything["teams"]["hints"][-1] == "Direct-message workflow https://flow.example/…2222"


def test_email_needs_a_host_and_a_sender_and_never_shows_the_password() -> None:
    env = {
        "SMTP_HOST": "smtp.gmail.com",
        "SMTP_FROM": "it@northwind.example",
        "SMTP_USERNAME": "it@northwind.example",
        "SMTP_PASSWORD": "app-password-1234",
    }
    described = services.describe(env)["email"]
    assert described["configured"] is True
    assert described["hints"] == [
        "smtp.gmail.com:587 with STARTTLS",
        "From it@northwind.example",
        "Signs in as i…@northwind.example",
    ]
    assert "1234" not in str(described)
    assert services.describe({"SMTP_HOST": "smtp.gmail.com", "SMTP_PORT": "2525"})["email"]["configured"] is False


def test_the_webhook_needs_both_a_url_and_a_secret() -> None:
    unsigned = services.describe({"WEBHOOK_URL": "https://siem.example/hooks/abcdefgh5555"})["webhook"]
    assert unsigned["configured"] is False
    assert unsigned["hints"][-1] == "WEBHOOK_SECRET is missing, so nothing is sent"
    signed = services.describe({"WEBHOOK_URL": "https://siem.example/hooks/abcdefgh5555", "WEBHOOK_SECRET": "s"})
    assert signed["webhook"]["configured"] is True
    assert signed["webhook"]["hints"] == ["Posts to https://siem.example/…5555", "Signed with HMAC-SHA256"]
