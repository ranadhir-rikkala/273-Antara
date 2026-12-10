from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from api.integrations.ports import Contacts, DeliveryLog, Dispatchers, PreferenceStore
from common.models import UserContext
from notify import render, routing
from notify.models import (
    CHAT,
    EMAIL,
    PERSONAL_CHANNELS,
    PREVIEW,
    SLACK,
    SMS,
    STATUSES,
    TEAMS,
    TRANSPORTS,
    WEBHOOK,
    Delivery,
    Notice,
)

MANAGERS = frozenset({"operators", "security-leads"})
LIVE_SECONDS = 30
STATS_HOURS = 24
LOG_LIMIT = 200
PREVIEW_LIMIT = 50
SECRET = "antara-channels"
RESTART = "kubectl -n antara rollout restart deployment/notifier"
NAMES = {
    SLACK: "Slack",
    TEAMS: "Microsoft Teams",
    EMAIL: "Email",
    SMS: "SMS",
    WEBHOOK: "Signed webhook",
    PREVIEW: "Preview sink",
}
ROOM_NAMES = {"security": "Security leads", "ops": "Operations"}
CHANNEL_LABELS = {CHAT: "Slack or Teams", EMAIL: "Email"}
EXAMPLES = {
    "SLACK_WEBHOOK_URL": "'https://hooks.slack.com/services/T0000/B0000/XXXXXXXX'",
    "SLACK_BOT_TOKEN": "'xoxb-0000-0000-XXXXXXXX'",
    "SLACK_CHANNEL_SECURITY": "'C0SECURITY1'",
    "SLACK_CHANNEL_OPS": "'C0ITOPS0001'",
    "TEAMS_WEBHOOK_URL": "'https://.../workflows/<channel-id>/triggers/manual/paths/invoke?...'",
    "TEAMS_WEBHOOK_URL_SECURITY": "'https://.../workflows/<security-id>/triggers/manual/paths/invoke?...'",
    "TEAMS_DM_WEBHOOK_URL": "'https://.../workflows/<direct-id>/triggers/manual/paths/invoke?...'",
    "SMTP_HOST": "'smtp.gmail.com'",
    "SMTP_PORT": "'587'",
    "SMTP_USERNAME": "'it-alerts@northwind.example'",
    "SMTP_PASSWORD": "'<app password>'",
    "SMTP_FROM": "'it-alerts@northwind.example'",
    "SMS_ACCOUNT_SID": "'AC0000000000000000000000000000000'",
    "SMS_AUTH_TOKEN": "'<auth token>'",
    "SMS_FROM_NUMBER": "'+14155550199'",
    "SMS_API_URL": "'https://api.twilio.com'",
    "WEBHOOK_URL": "'https://siem.northwind.example/hooks/antara'",
    "WEBHOOK_SECRET": '"$(openssl rand -hex 32)"',
}
KEYS = {
    SLACK: (
        "SLACK_WEBHOOK_URL",
        "SLACK_BOT_TOKEN",
        "SLACK_CHANNEL_SECURITY",
        "SLACK_CHANNEL_OPS",
    ),
    TEAMS: ("TEAMS_WEBHOOK_URL", "TEAMS_WEBHOOK_URL_SECURITY", "TEAMS_WEBHOOK_URL_OPS", "TEAMS_DM_WEBHOOK_URL"),
    EMAIL: ("SMTP_HOST", "SMTP_PORT", "SMTP_USERNAME", "SMTP_PASSWORD", "SMTP_FROM"),
    SMS: ("SMS_ACCOUNT_SID", "SMS_AUTH_TOKEN", "SMS_FROM_NUMBER", "SMS_API_URL"),
    WEBHOOK: ("WEBHOOK_URL", "WEBHOOK_SECRET"),
    PREVIEW: (),
}
COMMAND_KEYS = {
    SLACK: ("SLACK_BOT_TOKEN", "SLACK_WEBHOOK_URL", "SLACK_CHANNEL_SECURITY", "SLACK_CHANNEL_OPS"),
    TEAMS: ("TEAMS_WEBHOOK_URL", "TEAMS_WEBHOOK_URL_SECURITY", "TEAMS_DM_WEBHOOK_URL"),
    EMAIL: KEYS[EMAIL],
    SMS: ("SMS_ACCOUNT_SID", "SMS_AUTH_TOKEN", "SMS_FROM_NUMBER"),
    WEBHOOK: KEYS[WEBHOOK],
    PREVIEW: (),
}
STORE_STEP = (
    "Store it and restart the notifier",
    "Run the command below. The secret is read only by the notifier pods, which are the only ones allowed out to "
    "the internet on 443 and 587. Already have the secret? Add keys with kubectl -n antara patch secret "
    'antara-channels --type merge -p \'{"stringData":{"KEY":"value"}}\' and restart the notifier.',
)
STEPS: dict[str, tuple[tuple[str, str], ...]] = {
    SLACK: (
        (
            "Create a Slack app",
            "Open api.slack.com/apps, choose Create New App, then From scratch. Name it Antara and pick your "
            "workspace.",
        ),
        (
            "Incidents only: add an incoming webhook",
            "Under Features, open Incoming Webhooks, switch it on and choose Add New Webhook to Workspace. Pick "
            "#it-ops and copy the URL into SLACK_WEBHOOK_URL. Incidents post there; escalations never do, because "
            "they name other people's access.",
        ),
        (
            "Direct messages: add a bot token",
            "Under OAuth & Permissions, add the bot token scopes chat:write, users:read.email and im:write. Choose "
            "Install to Workspace and copy the Bot User OAuth Token (xoxb-...) into SLACK_BOT_TOKEN. People are "
            "found by their directory email address.",
        ),
        (
            "Give each room its own channel",
            "Make #security a private channel only security leads belong to. With the bot token, invite the app "
            "(/invite @Antara) to #security and #it-ops, then copy each channel ID from its details into "
            "SLACK_CHANNEL_SECURITY and SLACK_CHANNEL_OPS. Escalations reach a room only through "
            "SLACK_CHANNEL_SECURITY.",
        ),
        STORE_STEP,
    ),
    TEAMS: (
        (
            "Open the channel's workflows",
            "In Teams, open the channel that should hear about incidents, for example IT Ops, choose More options "
            "(...) next to it, then Workflows.",
        ),
        (
            "Use the webhook template",
            'Pick "Post to a channel when a webhook request is received", name it Antara, check the team and channel, '
            "and choose Add workflow. Office 365 connectors are retired, so Antara posts Adaptive Cards to Workflows.",
        ),
        (
            "Copy the workflow URL",
            "Copy the URL into TEAMS_WEBHOOK_URL; incidents post there. Escalations name other people's access, so "
            "they reach a room only through TEAMS_WEBHOOK_URL_SECURITY: repeat these steps in a private channel only "
            "security leads belong to. TEAMS_WEBHOOK_URL_OPS overrides the incident channel.",
        ),
        (
            "Optional: direct messages",
            'In Power Automate, start a flow from "When a Teams webhook request is received", add "Post card in a '
            'chat or channel" posting as Flow bot to Chat with Flow bot, set Recipient to the recipient field of the '
            "request body and the card to the first attachment's content, then copy its URL into TEAMS_DM_WEBHOOK_URL.",
        ),
        STORE_STEP,
    ),
    EMAIL: (
        (
            "Pick an SMTP server with STARTTLS on port 587",
            "Antara signs in, upgrades the connection with STARTTLS and sends an HTML message with a plain-text part.",
        ),
        (
            "Gmail or Google Workspace",
            "Turn on 2-Step Verification, create an app password at myaccount.google.com/apppasswords, and use "
            "smtp.gmail.com with your address as SMTP_USERNAME and SMTP_FROM and the app password as SMTP_PASSWORD.",
        ),
        (
            "Amazon SES or SendGrid",
            "SES: verify the sender, create SMTP credentials in the SES console and use "
            "email-smtp.<region>.amazonaws.com. SendGrid: use smtp.sendgrid.net, the username apikey and an API key "
            "as the password.",
        ),
        (
            "Microsoft 365",
            "Turn on Authenticated SMTP for the sending mailbox and use smtp.office365.com with that mailbox as "
            "SMTP_USERNAME and SMTP_FROM.",
        ),
        STORE_STEP,
    ),
    SMS: (
        (
            "Get a number that can send SMS",
            "In the Twilio console, buy or port a phone number with the SMS capability under Phone Numbers, then "
            "Messaging. Any Twilio-compatible provider works; put its base URL in SMS_API_URL.",
        ),
        (
            "Copy the account credentials",
            "From the console home, copy the Account SID into SMS_ACCOUNT_SID and the Auth Token into SMS_AUTH_TOKEN. "
            "Put the number in SMS_FROM_NUMBER in E.164 form, for example +14155550199.",
        ),
        (
            "Add on-call numbers",
            "On the Alerts page, open On-call and add each phone number in E.164 form with the lowest severity that "
            "should page it. Trial accounts can only text numbers verified in the Twilio console.",
        ),
        STORE_STEP,
    ),
    WEBHOOK: (
        (
            "Point it at your receiver",
            "Any HTTPS endpoint that accepts a JSON POST: a SIEM, an ITSM tool or your own service. Put it in "
            "WEBHOOK_URL. It hears about incidents only; approvals and access changes go to the people they name.",
        ),
        (
            "Share a signing secret",
            "Generate one with openssl rand -hex 32 and give it to both sides as WEBHOOK_SECRET.",
        ),
        (
            "Verify every request",
            "X-Antara-Signature is t=<unix seconds>,v1=<hex>. Compute HMAC-SHA256 of '<t>.<raw body>' with the "
            "secret, compare in constant time and reject anything older than five minutes. X-Antara-Delivery stays "
            "the same on every retry, so drop repeats.",
        ),
        STORE_STEP,
    ),
    PREVIEW: (
        (
            "Nothing to set up",
            "Whenever a message is meant for a channel that is not connected, Antara renders it exactly as it would "
            "be sent and keeps it here, so you can see the Slack message, the Teams card or the email.",
        ),
    ),
}


class IntegrationsError(Exception):
    pass


class IntegrationsForbiddenError(IntegrationsError):
    pass


class IntegrationsNotFoundError(IntegrationsError):
    pass


@dataclass(frozen=True)
class Probe:
    channel: str
    base_url: str
    now: datetime
    key: str
    phone: str = ""


def can_manage(user: UserContext) -> bool:
    return bool(MANAGERS.intersection(user.groups))


def _require(user: UserContext) -> None:
    if not can_manage(user):
        raise IntegrationsForbiddenError("Integrations are for operators and security leads")


def secret_command(keys: Sequence[str]) -> str:
    lines = [f"kubectl -n antara create secret generic {SECRET}"]
    lines += [f"  --from-literal={key}={EXAMPLES[key]}" for key in keys]
    return " \\\n".join(lines) + f"\n{RESTART}"


def _reach(channel: str, described: dict[str, Any]) -> list[str]:
    if channel == PREVIEW:
        return ["Everything that is not connected"]
    reach = ["Direct messages"] if described.get("dm") else []
    if channel == EMAIL and described.get("configured"):
        reach += ["Each person's directory address", "On-call alert addresses"]
    if channel == SMS and described.get("configured"):
        reach.append("On-call phone numbers")
    if channel == WEBHOOK and described.get("configured"):
        reach.append("Incidents, signed")
    return reach + [f"#{room}" for room in described.get("rooms", [])]


def _card(channel: str, described: dict[str, Any], stats: dict[str, Any], live: bool) -> dict[str, Any]:
    configured = channel == PREVIEW or bool(described.get("configured"))
    counts = {status: int(stats.get(status, 0)) for status in STATUSES}
    return {
        "key": channel,
        "name": NAMES[channel],
        "configured": configured,
        "live": live,
        "hints": list(described.get("hints", [])),
        "reach": _reach(channel, described),
        "env": list(KEYS[channel]),
        "steps": [{"title": title, "detail": detail} for title, detail in STEPS[channel]],
        "command": secret_command(COMMAND_KEYS[channel]) if COMMAND_KEYS[channel] else "",
        "stats": {**counts, "last_sent_at": stats.get("last_sent_at"), "last_error": stats.get("last_error")},
    }


def _routing() -> list[dict[str, Any]]:
    return [
        {
            "key": category.key,
            "label": category.label,
            "description": category.description,
            "mandatory": category.mandatory,
            "chat": category.chat,
            "email": category.email,
            "room": category.room,
            "webhook": category.shareable,
        }
        for category in routing.CATEGORIES
    ]


async def overview(user: UserContext, dispatchers: Dispatchers, log: DeliveryLog) -> dict[str, Any]:
    _require(user)
    live = await dispatchers.live(LIVE_SECONDS)
    described = live[0]["channels"] if live else {}
    stats = await log.stats(STATS_HOURS)
    every = [key for channel in (SLACK, TEAMS, EMAIL, SMS, WEBHOOK) for key in COMMAND_KEYS[channel]]
    return {
        "dispatchers": live,
        "channels": [
            _card(channel, described.get(channel) or {}, stats.get(channel, {}), bool(live)) for channel in TRANSPORTS
        ],
        "rooms": ROOM_NAMES,
        "routing": _routing(),
        "command": secret_command(every),
        "window_hours": STATS_HOURS,
    }


async def send_test(
    user: UserContext, probe: Probe, dispatchers: Dispatchers, contacts: Contacts, log: DeliveryLog
) -> dict[str, Any]:
    _require(user)
    if probe.channel not in TRANSPORTS:
        raise IntegrationsNotFoundError(f"There is no channel called {probe.channel}")
    live = await dispatchers.live(LIVE_SECONDS)
    status = routing.status_from(live[0]["channels"] if live else {})
    person = await contacts.contact(user.user_id)
    email, name = (person.email, person.display_name) if person else ("", user.user_id)
    route = routing.probe_route(probe.channel, status, email, name, probe.key, probe.phone)
    notice = Notice(
        0,
        user.user_id,
        routing.PROBE.key,
        f"Antara can reach you on {NAMES[probe.channel]}",
        f"{user.user_id} sent this test from the Integrations page. Approvals, escalations, incidents and access "
        "changes arrive the same way.",
        "#integrations",
        probe.now,
    )
    message = render.compose(notice, routing.PROBE, route.audience, probe.base_url, probe.key)
    delivery = Delivery(
        route.channel, route.target, probe.key, routing.PROBE.key, notice.title, render.payload(route, message)
    )
    delivery_id = await log.enqueue(delivery)
    return {
        "delivery_id": delivery_id,
        "channel": route.channel,
        "target": route.target,
        "previewed": route.channel == PREVIEW,
        "dispatchers": len(live),
    }


async def deliveries(
    user: UserContext, log: DeliveryLog, status: str | None, channel: str | None, limit: int
) -> list[dict[str, Any]]:
    _require(user)
    if status and status not in STATUSES:
        raise IntegrationsError(f"Status must be one of {', '.join(STATUSES)}")
    if channel and channel not in TRANSPORTS:
        raise IntegrationsError(f"Channel must be one of {', '.join(TRANSPORTS)}")
    return await log.recent(status or None, channel or None, min(limit, LOG_LIMIT))


async def previews(user: UserContext, log: DeliveryLog, limit: int) -> list[dict[str, Any]]:
    _require(user)
    return await log.previews(min(limit, PREVIEW_LIMIT))


async def redrive(user: UserContext, log: DeliveryLog, delivery_id: int) -> None:
    _require(user)
    if not await log.redrive(delivery_id):
        raise IntegrationsNotFoundError("Only a failed or skipped delivery can be sent again")


async def preferences_view(user: UserContext, store: PreferenceStore, contacts: Contacts) -> dict[str, Any]:
    saved = await store.get(user.user_id)
    person = await contacts.contact(user.user_id)
    return {
        "email": person.email if person else "",
        "channels": [{"key": channel, "label": CHANNEL_LABELS[channel]} for channel in PERSONAL_CHANNELS],
        "categories": [
            {
                "key": category.key,
                "label": category.label,
                "description": category.description,
                "mandatory": category.mandatory,
                "room": category.room,
                "channels": {
                    channel: {
                        "enabled": routing.wants(category, channel, saved),
                        "default": routing.default_for(category, channel),
                        "locked": routing.locked(category, channel),
                    }
                    for channel in PERSONAL_CHANNELS
                },
            }
            for category in routing.CATEGORIES
            if routing.relevant(category, user.groups)
        ],
    }


async def update_preferences(
    user: UserContext, store: PreferenceStore, contacts: Contacts, changes: Sequence[tuple[str, str, bool]]
) -> dict[str, Any]:
    for key, channel, enabled in changes:
        category = routing.BY_KEY.get(key)
        if category is None or channel not in PERSONAL_CHANNELS or not routing.relevant(category, user.groups):
            raise IntegrationsError(f"There is no setting for {key} by {channel}")
        if routing.locked(category, channel) and not enabled:
            raise IntegrationsError(f"{category.label} always reaches you by {CHANNEL_LABELS[channel]}")
    await store.put(user.user_id, changes)
    return await preferences_view(user, store, contacts)
