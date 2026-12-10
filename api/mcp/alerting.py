from collections.abc import Mapping
from typing import Any

from api.mcp.ports import Alerting, Row
from api.mcp.tooling import Clarify, McpTool, described, plural, text_of
from common.models import UserContext
from common.names import incident_reference
from notify.models import FAILED, PREVIEW, SENT

SHOWN = ("firing", "resolved", "all")
SILENCES = (0, 60, 240, 1440)
CHANNELS = ("slack", "teams", "email", "sms", "webhook", "preview")
RECENT_NOTIFICATIONS = 20
NEEDS = {
    "alert": "an alert number from list_alerts",
    "minutes": "60, 240 or 1440, or 0 to lift a silence",
    "channel": "slack, teams, email, sms, webhook or preview",
}
ALERT = described("The alert number from list_alerts, for example 12", "integer")

TOOLS = (
    McpTool(
        "list_alerts",
        "List alerts",
        "Operators and security leads: SigNoz alerts with severity, who acknowledged them and whether they are "
        "silenced. Alerts resolve on their own when SigNoz sees the problem clear.",
        {"show": described("firing (default), resolved or all", enum=list(SHOWN))},
    ),
    McpTool(
        "acknowledge_alert",
        "Acknowledge an alert",
        "Operators and security leads: say you are on a firing alert, which stops it escalating to the next person.",
        {"alert": ALERT},
        ("alert",),
        read_only=False,
    ),
    McpTool(
        "silence_alert",
        "Silence an alert",
        "Operators and security leads: stop paging for an alert for 1, 4 or 24 hours, or lift a silence with 0.",
        {"alert": ALERT, "minutes": described("60, 240 or 1440; 0 lifts the silence", "integer", enum=list(SILENCES))},
        ("alert", "minutes"),
        read_only=False,
    ),
    McpTool(
        "alert_to_incident",
        "Open an incident from an alert",
        "Operators and security leads: open an incident for an alert, or link it to the open incident on the same "
        "system.",
        {"alert": ALERT},
        ("alert",),
        read_only=False,
    ),
    McpTool(
        "list_channels_status",
        "Notification channels",
        "Operators and security leads: which channels (Slack, Teams, email, SMS, webhook) are connected, whether a "
        "notifier is running, and what was sent or failed in the last day.",
    ),
    McpTool(
        "send_test_notification",
        "Send a test notification",
        "Operators and security leads: send yourself a test on one channel to prove it reaches you.",
        {"channel": described("The channel to test", enum=list(CHANNELS))},
        ("channel",),
        read_only=False,
    ),
    McpTool("list_notifications", "My notifications", "Your latest notifications and how many are unread."),
)


def _alert_id(arguments: Mapping[str, Any]) -> int:
    value = text_of(arguments, "alert").lstrip("#")
    if not value.isdigit():
        raise Clarify("Which alert? Give its number from list_alerts, for example 12.")
    return int(value)


def _alert_line(alert: Row) -> str:
    line = f"- #{alert['alert_id']} [{alert['severity']}] {alert['name']}"
    if alert.get("subject"):
        line += f" on {alert['subject']}"
    notes = [str(alert["status"])]
    if alert.get("acked_by"):
        notes.append(f"acknowledged by {alert['acked_by']}")
    if alert.get("silenced"):
        notes.append("silenced")
    if alert.get("incident_id"):
        notes.append(f"incident {incident_reference(alert['incident_id'])}")
    return line + f" ({', '.join(notes)})" + (f": {alert['summary']}" if alert.get("summary") else "")


async def list_alerts(arguments: Mapping[str, Any], actor: UserContext, ops: Alerting) -> tuple[str, Row]:
    show = text_of(arguments, "show").lower() or "firing"
    listing = await ops.alerts(actor, show)
    summary, alerts = listing["summary"], listing["alerts"]
    header = f"{summary['firing']} firing, {summary['unacknowledged']} not acknowledged."
    if not alerts:
        return f"{header} No {show} alerts in the last {summary['window_days']} days.", listing
    return "\n".join([header, *(_alert_line(alert) for alert in alerts)]), listing


async def acknowledge_alert(arguments: Mapping[str, Any], actor: UserContext, ops: Alerting) -> tuple[str, Row]:
    alert = await ops.acknowledge_alert(actor, _alert_id(arguments))
    return f"Alert #{alert['alert_id']} ({alert['name']}) is acknowledged by {alert['acked_by']}.", alert


async def silence_alert(arguments: Mapping[str, Any], actor: UserContext, ops: Alerting) -> tuple[str, Row]:
    alert_id, minutes = _alert_id(arguments), text_of(arguments, "minutes")
    if not minutes.isdigit():
        raise Clarify("For how long? 60, 240 or 1440 minutes, or 0 to lift the silence.")
    alert = await ops.silence_alert(actor, alert_id, int(minutes))
    if not alert["silenced_until"]:
        return f"Alert #{alert_id} pages again: the silence is lifted.", alert
    until = str(alert["silenced_until"])
    return f"Alert #{alert_id} is silenced until {until[:10]} {until[11:16]} UTC.", alert


async def alert_to_incident(arguments: Mapping[str, Any], actor: UserContext, ops: Alerting) -> tuple[str, Row]:
    alert_id = _alert_id(arguments)
    opened = await ops.alert_incident(actor, alert_id)
    reference = incident_reference(opened["incident_id"])
    if opened["created"]:
        return f"Opened incident {reference} for alert #{alert_id}.", opened
    return f"Alert #{alert_id} is linked to the open incident {reference}.", opened


def _channel_line(card: Row) -> str:
    stats = card["stats"]
    state = "connected" if card["configured"] else "not set up"
    line = f"- {card['name']}: {state}, {stats[SENT]} sent, {stats[FAILED]} failed"
    return line + (f" (last error: {stats['last_error']})" if stats.get("last_error") else "")


async def list_channels_status(arguments: Mapping[str, Any], actor: UserContext, ops: Alerting) -> tuple[str, Row]:
    overview = await ops.channels(actor)
    running = len(overview["dispatchers"])
    header = (
        f"{plural(running, 'notifier is', 'notifiers are')} running."
        if running
        else "No notifier is running, so messages wait in the queue."
    )
    lines = [_channel_line(card) for card in overview["channels"]]
    return "\n".join([f"{header} Last {overview['window_hours']} hours:", *lines]), overview


async def send_test_notification(arguments: Mapping[str, Any], actor: UserContext, ops: Alerting) -> tuple[str, Row]:
    channel = text_of(arguments, "channel").lower()
    sent = await ops.send_test(actor, channel)
    if channel == PREVIEW:
        return f"Queued a test on the preview sink (delivery {sent['delivery_id']}).", sent
    if sent["previewed"]:
        return (
            f"That channel is not connected, so the test went to the preview sink (delivery {sent['delivery_id']}).",
            sent,
        )
    return f"Queued a test on {sent['channel']} to {sent['target']} (delivery {sent['delivery_id']}).", sent


async def list_notifications(arguments: Mapping[str, Any], actor: UserContext, ops: Alerting) -> tuple[str, Row]:
    feed = await ops.notifications(actor)
    items = feed["items"][:RECENT_NOTIFICATIONS]
    if not items:
        return "You have no notifications.", feed
    lines = [f"- {'' if item['read'] else '(unread) '}{item['title']}" for item in items]
    return "\n".join([f"{feed['unread']} unread:", *lines]), feed


HANDLERS = {
    "list_alerts": list_alerts,
    "acknowledge_alert": acknowledge_alert,
    "silence_alert": silence_alert,
    "alert_to_incident": alert_to_incident,
    "list_channels_status": list_channels_status,
    "send_test_notification": send_test_notification,
    "list_notifications": list_notifications,
}
