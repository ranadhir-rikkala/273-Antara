import asyncio
from collections import Counter
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from notify import render, routing
from notify.models import (
    APPROVER_ROOMS,
    EMAIL,
    FAILED,
    RETRIED,
    ROOMS,
    SENT,
    SKIPPED,
    SLACK,
    SMS,
    TEAMS,
    WEBHOOK,
    ChannelError,
    ChannelStatus,
    Delivery,
    Notice,
    Outgoing,
    Person,
    Preferences,
)
from notify.ports import Channel, DeliveryQueue, Outbox

ERROR_LIMIT = 500
DEFAULT_SMTP_PORT = "587"
DEFAULT_SMS_API = "https://api.twilio.com"


@dataclass(frozen=True)
class RetryPolicy:
    base_seconds: float = 5.0
    cap_seconds: float = 600.0
    max_attempts: int = 8

    def delay(self, attempts: int, jitter: float, retry_after: float | None = None) -> float:
        ceiling = min(self.cap_seconds, self.base_seconds * 2 ** max(attempts - 1, 0))
        return max(ceiling / 2 * (1 + jitter), retry_after or 0.0)


def plan(
    notice: Notice, person: Person | None, preferences: Preferences, status: ChannelStatus, base_url: str
) -> list[Delivery]:
    category = routing.classify(notice)
    if category is None:
        return []
    deliveries = []
    for route in routing.route(notice, category, person, preferences, status):
        message = render.compose(notice, category, route.audience, base_url, route.dedupe_key)
        payload = render.payload(route, message)
        deliveries.append(
            Delivery(
                route.channel,
                route.target,
                route.dedupe_key,
                category.key,
                notice.title,
                payload,
                notice.notification_id,
            )
        )
    return deliveries


async def fan_out(outbox: Outbox, status: ChannelStatus, base_url: str, limit: int) -> int:
    async with outbox.begin() as batch:
        notices = await batch.claim(limit)
        if not notices:
            return 0
        user_ids = sorted({notice.user_id for notice in notices})
        people = await batch.people(user_ids)
        preferences = await batch.preferences(user_ids)
        deliveries = [
            delivery
            for notice in notices
            for delivery in plan(
                notice, people.get(notice.user_id), preferences.get(notice.user_id, {}), status, base_url
            )
        ]
        await batch.add(deliveries)
        await batch.done([notice.notification_id for notice in notices])
    return len(notices)


async def _failed(
    item: Outgoing,
    error: ChannelError,
    queue: DeliveryQueue,
    policy: RetryPolicy,
    replica: str,
    jitter: Callable[[], float],
) -> str:
    reason = str(error)[:ERROR_LIMIT]
    if error.unreachable:
        await queue.skip(item.delivery_id, replica, reason)
        return SKIPPED
    if not error.retryable or item.attempts >= policy.max_attempts:
        await queue.fail(item.delivery_id, replica, reason)
        return FAILED
    await queue.retry(item.delivery_id, replica, policy.delay(item.attempts, jitter(), error.retry_after), reason)
    return RETRIED


async def deliver(
    item: Outgoing,
    queue: DeliveryQueue,
    channels: Mapping[str, Channel],
    policy: RetryPolicy,
    replica: str,
    jitter: Callable[[], float],
) -> str:
    channel = channels.get(item.channel)
    if channel is None:
        await queue.skip(item.delivery_id, replica, f"{item.channel} is not configured on this notifier")
        return SKIPPED
    try:
        receipt = await channel.send(item)
    except ChannelError as error:
        return await _failed(item, error, queue, policy, replica, jitter)
    except Exception as error:
        unexpected = ChannelError(f"{type(error).__name__}: {error}")
        return await _failed(item, unexpected, queue, policy, replica, jitter)
    await queue.sent(item.delivery_id, replica, receipt.detail)
    return SENT


async def send_due(
    queue: DeliveryQueue,
    channels: Mapping[str, Channel],
    policy: RetryPolicy,
    replica: str,
    lease_seconds: float,
    limit: int,
    jitter: Callable[[], float],
) -> dict[str, int]:
    due = await queue.claim(replica, limit, lease_seconds, policy.max_attempts)
    outcomes = await asyncio.gather(*(deliver(item, queue, channels, policy, replica, jitter) for item in due))
    return dict(Counter(outcomes))


def mask(value: str, keep: int = 4) -> str:
    if len(value) <= keep * 2:
        return "••••"
    if "://" in value:
        scheme, rest = value.split("://", 1)
        return f"{scheme}://{rest.split('/', 1)[0]}/…{value[-keep:]}"
    prefix = value.split("-", 1)[0] + "-" if value.startswith("xox") else ""
    return f"{prefix}…{value[-keep:]}"


def mask_address(value: str) -> str:
    name, at, domain = value.partition("@")
    return f"{name[:1]}…@{domain}" if at else mask(value)


def _value(env: Mapping[str, str], name: str) -> str:
    return (env.get(name) or "").strip()


def _slack(env: Mapping[str, str]) -> dict[str, Any]:
    hook, bot = _value(env, "SLACK_WEBHOOK_URL"), _value(env, "SLACK_BOT_TOKEN")
    rooms = {room: _value(env, f"SLACK_CHANNEL_{room.upper()}") for room in ROOMS}
    hints = [f"Incoming webhook {mask(hook)}"] * bool(hook) + [f"Bot token {mask(bot)}"] * bool(bot)
    hints += [f"#{room} posts to {channel}" for room, channel in rooms.items() if bot and channel]
    return {
        "configured": bool(hook or bot),
        "dm": bool(bot),
        "rooms": [room for room in ROOMS if (bot and rooms[room]) or (hook and room not in APPROVER_ROOMS)],
        "hints": hints,
    }


def _teams(env: Mapping[str, str]) -> dict[str, Any]:
    default, dm = _value(env, "TEAMS_WEBHOOK_URL"), _value(env, "TEAMS_DM_WEBHOOK_URL")
    rooms = {room: _value(env, f"TEAMS_WEBHOOK_URL_{room.upper()}") for room in ROOMS}
    hints = [f"Channel workflow {mask(default)}"] * bool(default)
    hints += [f"#{room} workflow {mask(url)}" for room, url in rooms.items() if url]
    hints += [f"Direct-message workflow {mask(dm)}"] * bool(dm)
    return {
        "configured": bool(default or dm or any(rooms.values())),
        "dm": bool(dm),
        "rooms": [room for room in ROOMS if rooms[room] or (default and room not in APPROVER_ROOMS)],
        "hints": hints,
    }


def _email(env: Mapping[str, str]) -> dict[str, Any]:
    host, sender, user = _value(env, "SMTP_HOST"), _value(env, "SMTP_FROM"), _value(env, "SMTP_USERNAME")
    port = _value(env, "SMTP_PORT") or DEFAULT_SMTP_PORT
    hints = [f"{host}:{port} with STARTTLS"] * bool(host) + [f"From {sender}"] * bool(sender)
    hints += [f"Signs in as {mask_address(user)}"] * bool(user)
    return {"configured": bool(host and sender), "dm": False, "rooms": [], "hints": hints}


def _webhook(env: Mapping[str, str]) -> dict[str, Any]:
    url, secret = _value(env, "WEBHOOK_URL"), _value(env, "WEBHOOK_SECRET")
    hints = [f"Posts to {mask(url)}"] * bool(url)
    if url:
        hints.append("Signed with HMAC-SHA256" if secret else "WEBHOOK_SECRET is missing, so nothing is sent")
    return {"configured": bool(url and secret), "dm": False, "rooms": [], "hints": hints}


def _sms(env: Mapping[str, str]) -> dict[str, Any]:
    sid, token, sender = _value(env, "SMS_ACCOUNT_SID"), _value(env, "SMS_AUTH_TOKEN"), _value(env, "SMS_FROM_NUMBER")
    host = (_value(env, "SMS_API_URL") or DEFAULT_SMS_API).split("://", 1)[-1].split("/", 1)[0]
    hints = [f"Twilio-compatible API at {host}"] * bool(sid or sender)
    hints += [f"From {sender[:2]}…{sender[-4:]}"] * bool(sender) + [f"Account {mask(sid)}"] * bool(sid)
    return {"configured": bool(sid and token and sender), "dm": False, "rooms": [], "hints": hints}


def describe(env: Mapping[str, str]) -> dict[str, dict[str, Any]]:
    return {SLACK: _slack(env), TEAMS: _teams(env), EMAIL: _email(env), SMS: _sms(env), WEBHOOK: _webhook(env)}
