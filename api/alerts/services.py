import base64
import hashlib
import hmac
import json
import re
from collections import Counter
from collections.abc import Sequence
from dataclasses import asdict, replace
from datetime import UTC, datetime, timedelta
from typing import Any

from api.alerts.models import (
    CLEARED,
    CRITICAL,
    ERROR,
    FIRED,
    FIRING,
    INFO,
    LATE,
    RANK,
    REFIRED,
    REPEATED,
    RESOLVED,
    SEVERITIES,
    WARNING,
    Alert,
    Contact,
    Row,
    Signal,
)
from api.alerts.ports import AlertReader, AlertUnitOfWork, AlertWorkspace, OnCallBook, Pager
from api.integrations.ports import Dispatchers
from common.models import UserContext
from notify import render, routing
from notify.models import EMAIL, PREVIEW, SMS, ChannelStatus, Delivery, Message, Route

RESPONDERS = frozenset({"operators", "security-leads"})
ONCALL_EDITORS = frozenset({"operators"})
SOURCE = "signoz"
SYSTEM_ACTOR = "antara"
ALERT_CATEGORY = "alert"
ALERTS_LINK = "#alerts"
STATUS_WINDOW_SECONDS = 86400
MAX_ALERTS = 200
NAME_LIMIT = 200
TEXT_LIMIT = 2000
VALUE_LIMIT = 200
LABEL_LIMIT = 40
LABEL_LENGTH = 80
ASSIGNEE_LIMIT = 64
LIST_LIMIT = 200
WINDOW_DAYS = 7
TOP_FIRING = 3
SILENCES = (60, 240, 1440)
SHOWN = ("firing", "resolved", "all")
CONTACT_CHANNELS = (EMAIL, SMS)
INCIDENT_TITLE = 120
DEFAULT_SYSTEM = "monitoring"
NO_END = "0001-01-01"
PHONE = re.compile(r"^\+[1-9]\d{6,14}$")
ADDRESS = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
PHONE_NOISE = re.compile(r"[\s().-]")
FRACTION = re.compile(r"(\.\d{6})\d+")
LABELS = {CRITICAL: "Critical", ERROR: "Error", WARNING: "Warning", INFO: "Info"}
TONES = {CRITICAL: "urgent", ERROR: "urgent", WARNING: "action", INFO: "info"}
CHANNEL_NAMES = {EMAIL: "Email", SMS: "SMS"}
SUBJECT_LABELS = ("k8s.pod.name", "k8s_pod_name", "queue", "activity_type", "kind", "service.name", "service_name")


class AlertsError(Exception):
    pass


class AlertsForbiddenError(AlertsError):
    pass


class AlertsNotFoundError(AlertsError):
    pass


class AlertsUnauthorizedError(AlertsError):
    pass


class AlertsNotConfiguredError(AlertsError):
    pass


def can_respond(user: UserContext) -> bool:
    return bool(RESPONDERS.intersection(user.groups))


def can_edit_oncall(user: UserContext) -> bool:
    return bool(ONCALL_EDITORS.intersection(user.groups))


def _respond(user: UserContext) -> None:
    if not can_respond(user):
        raise AlertsForbiddenError("Alerts are for operators and security leads")


def _edit(user: UserContext) -> None:
    if not can_edit_oncall(user):
        raise AlertsForbiddenError("Only operators change who is on call")


def _same(secret: str, offered: str) -> bool:
    return hmac.compare_digest(secret.encode(), offered.encode())


def webhook_authorized(secret: str, authorization: str, token: str) -> bool:
    if token:
        return _same(secret, token)
    scheme, _, value = authorization.strip().partition(" ")
    if scheme.lower() == "bearer":
        return _same(secret, value.strip())
    if scheme.lower() != "basic":
        return False
    try:
        decoded = base64.b64decode(value.strip(), validate=True).decode()
    except ValueError:
        return False
    return _same(secret, decoded.partition(":")[2])


def check_webhook(secret: str, authorization: str, token: str) -> None:
    if not secret:
        raise AlertsNotConfiguredError("The alert webhook has no ALERT_WEBHOOK_SECRET, so it accepts nothing")
    if not webhook_authorized(secret, authorization, token):
        raise AlertsUnauthorizedError("The alert webhook secret is missing or wrong")


def _text(value: Any, limit: int) -> str:
    return str(value or "").strip()[:limit]


def _moment(value: Any, fallback: datetime | None) -> datetime | None:
    text = str(value or "")
    if not text or text.startswith(NO_END):
        return fallback
    try:
        moment = datetime.fromisoformat(FRACTION.sub(r"\1", text.replace("Z", "+00:00")))
    except ValueError:
        return fallback
    return moment if moment.tzinfo else moment.replace(tzinfo=UTC)


def _fingerprint(labels: dict[str, str]) -> str:
    return hashlib.sha256(json.dumps(labels, sort_keys=True).encode()).hexdigest()[:32]


def subject(labels: dict[str, str]) -> str:
    return next((labels[key] for key in SUBJECT_LABELS if labels.get(key)), "")


def _summarized(text: str, about: str) -> str:
    return f"{about} · {text}"[:TEXT_LIMIT] if about and about not in text else text


def _signal(item: dict[str, Any], now: datetime) -> Signal:
    raw = item.get("labels") if isinstance(item.get("labels"), dict) else {}
    labels = {_text(key, LABEL_LENGTH): _text(value, VALUE_LIMIT) for key, value in list(raw.items())[:LABEL_LIMIT]}
    notes = item.get("annotations") if isinstance(item.get("annotations"), dict) else {}
    name = _text(raw.get("alertname") or raw.get("ruleName"), NAME_LIMIT) or "SigNoz alert"
    severity = str(raw.get("severity") or "").lower()
    return Signal(
        fingerprint=_text(item.get("fingerprint"), 64) or _fingerprint(labels),
        name=name,
        status=RESOLVED if item.get("status") == RESOLVED else FIRING,
        severity=severity if severity in SEVERITIES else WARNING,
        starts_at=_moment(item.get("startsAt"), now) or now,
        ends_at=_moment(item.get("endsAt"), None),
        rule_id=_text(raw.get("ruleId"), 64),
        summary=_summarized(_text(notes.get("summary"), TEXT_LIMIT) or name, subject(labels)),
        description=_text(notes.get("description"), TEXT_LIMIT),
        system=_text(raw.get("system"), 64),
        source_url=_text(item.get("generatorURL") or raw.get("ruleSource"), TEXT_LIMIT),
        labels=labels,
    )


def parse(payload: Any, now: datetime) -> list[Signal]:
    alerts = payload.get("alerts") if isinstance(payload, dict) else None
    if not isinstance(alerts, list):
        raise AlertsError("Expected an Alertmanager webhook message with an alerts list")
    if len(alerts) > MAX_ALERTS:
        raise AlertsError(f"At most {MAX_ALERTS} alerts per message")
    return [_signal(item, now) for item in alerts if isinstance(item, dict)]


async def channel_status(dispatchers: Dispatchers) -> ChannelStatus:
    known = await dispatchers.live(STATUS_WINDOW_SECONDS)
    return routing.status_from(known[0]["channels"] if known else {})


def ordinal(number: int) -> str:
    suffix = "th" if 10 <= number % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(number % 10, "th")
    return f"{number}{suffix}"


def spoken(span: timedelta) -> str:
    seconds = int(span.total_seconds())
    if seconds < 60:
        return f"{seconds} s"
    if seconds < 3600:
        return f"{round(seconds / 60)} min"
    if seconds < 86400:
        hours, minutes = divmod(seconds // 60, 60)
        return f"{hours} h" + (f" {minutes} min" if minutes else "")
    days, hours = divmod(seconds // 3600, 24)
    return f"{days} d" + (f" {hours} h" if hours else "")


def silenced(alert: Alert, now: datetime) -> bool:
    return alert.silenced_until is not None and alert.silenced_until > now


def _message(alert: Alert, kind: str, base_url: str, key: str) -> Message:
    label = "Resolved" if kind == CLEARED else LABELS[alert.severity]
    facts = [("Severity", LABELS[alert.severity]), ("System", alert.system or DEFAULT_SYSTEM)]
    facts.append(("Started", render.when(alert.starts_at)))
    if kind == CLEARED and alert.ends_at:
        facts.append(("Lasted", spoken(alert.ends_at - alert.starts_at)))
    return Message(
        category=ALERT_CATEGORY,
        label="Alert resolved" if kind == CLEARED else "Alert",
        title=f"{label}: {alert.name}",
        body=alert.summary,
        url=render.link_url(base_url, ALERTS_LINK),
        audience="On call",
        tone="good" if kind == CLEARED else TONES[alert.severity],
        facts=tuple(facts),
        event_id=key,
        created_at=alert.fired_at.isoformat(),
    )


def _route(contact: Contact, status: ChannelStatus, key: str) -> Route:
    connected = status.email if contact.channel == EMAIL else status.sms
    channel, target = (
        (contact.channel, contact.target) if connected else (PREVIEW, f"{contact.channel}:{contact.target}")
    )
    return Route(channel, target, key, contact.label or contact.target, contact.channel)


def _deliveries(contacts: Sequence[Contact], message: Message, status: ChannelStatus, key: str) -> list[Delivery]:
    deliveries = []
    for contact in contacts:
        route = _route(contact, status, key)
        deliveries.append(
            Delivery(route.channel, route.target, key, ALERT_CATEGORY, message.title, render.payload(route, message))
        )
    return deliveries


def page_plan(
    alert: Alert, kind: str, contacts: Sequence[Contact], status: ChannelStatus, base_url: str
) -> tuple[list[Contact], list[Delivery]]:
    reached = [
        contact
        for contact in contacts
        if contact.enabled
        and RANK[alert.severity] >= RANK[contact.min_severity]
        and (kind != CLEARED or contact.channel == EMAIL)
    ]
    key = f"alert:{alert.alert_id}:{alert.fire_count}:{kind}"
    return reached, _deliveries(reached, _message(alert, kind, base_url, key), status, key)


async def _page(
    workspace: AlertWorkspace,
    alert: Alert,
    kind: str,
    contacts: Sequence[Contact],
    status: ChannelStatus,
    base_url: str,
    now: datetime,
) -> None:
    if silenced(alert, now):
        until = alert.silenced_until.astimezone(UTC).strftime("%H:%M UTC")
        await workspace.event(
            alert.alert_id, "suppressed", SYSTEM_ACTOR, f"Silenced until {until}, so nobody was paged"
        )
        return
    reached, deliveries = page_plan(alert, kind, contacts, status, base_url)
    if kind == CLEARED and not reached:
        return
    await workspace.enqueue(deliveries)
    detail = ", ".join(f"{CHANNEL_NAMES[contact.channel]} to {contact.target}" for contact in reached)
    await workspace.event(
        alert.alert_id, "paged", SYSTEM_ACTOR, detail or f"Nobody on call takes {alert.severity} alerts"
    )


def _refreshed(alert: Alert, signal: Signal, now: datetime) -> Alert:
    return replace(
        alert,
        name=signal.name,
        severity=signal.severity,
        summary=signal.summary,
        description=signal.description,
        system=signal.system,
        source_url=signal.source_url,
        labels=dict(signal.labels),
        rule_id=signal.rule_id,
        last_seen_at=now,
    )


async def _apply(workspace: AlertWorkspace, signal: Signal, now: datetime) -> tuple[Alert, str]:
    existing = await workspace.find(signal.fingerprint)
    if existing is None:
        alert = await workspace.insert(signal, now)
        if signal.status == RESOLVED:
            await workspace.event(alert.alert_id, CLEARED, SOURCE, "Resolved before Antara saw it fire")
            return alert, LATE
        await workspace.event(alert.alert_id, FIRED, SOURCE, alert.summary)
        return alert, FIRED
    alert = _refreshed(existing, signal, now)
    if existing.status == signal.status:
        await workspace.save(alert)
        return alert, REPEATED
    if signal.status == RESOLVED:
        alert = replace(alert, status=RESOLVED, ends_at=signal.ends_at or now)
        await workspace.save(alert)
        await workspace.event(
            alert.alert_id, CLEARED, SOURCE, f"Back to normal after {spoken(alert.ends_at - alert.starts_at)}"
        )
        return alert, CLEARED
    count = existing.fire_count + 1
    alert = replace(
        alert,
        status=FIRING,
        starts_at=signal.starts_at,
        ends_at=None,
        fired_at=now,
        fire_count=count,
        acked_by=None,
        acked_at=None,
    )
    await workspace.save(alert)
    await workspace.event(alert.alert_id, REFIRED, SOURCE, f"Firing again ({ordinal(count)} time)")
    return alert, REFIRED


async def receive(
    signals: Sequence[Signal],
    desk: AlertUnitOfWork,
    book: OnCallBook,
    status: ChannelStatus,
    base_url: str,
    now: datetime,
) -> dict[str, int]:
    contacts = await book.contacts()
    outcomes: Counter[str] = Counter()
    async with desk.begin() as workspace:
        for signal in signals:
            alert, kind = await _apply(workspace, signal, now)
            outcomes[kind] += 1
            if kind in (FIRED, REFIRED, CLEARED):
                await _page(workspace, alert, kind, contacts, status, base_url, now)
    return dict(outcomes)


def as_row(alert: Alert, now: datetime) -> Row:
    row = asdict(alert)
    for key, value in row.items():
        if isinstance(value, datetime):
            row[key] = value.isoformat()
    row["silenced"] = silenced(alert, now)
    row["subject"] = subject(alert.labels)
    return row


def _order(alert: Alert) -> tuple[int, int, float]:
    if alert.status == FIRING:
        return (0, -RANK[alert.severity], -alert.fired_at.timestamp())
    return (1, 0, -(alert.ends_at or alert.last_seen_at).timestamp())


def _average(spans: list[timedelta]) -> int | None:
    return round(sum(span.total_seconds() for span in spans) / len(spans)) if spans else None


def _summary(alerts: Sequence[Alert], now: datetime) -> Row:
    firing = [alert for alert in alerts if alert.status == FIRING]
    since = now - timedelta(days=WINDOW_DAYS)
    acked = [alert.acked_at - alert.fired_at for alert in alerts if alert.acked_at and alert.acked_at >= since]
    resolved = [alert for alert in alerts if alert.status == RESOLVED and alert.ends_at]
    return {
        "firing": len(firing),
        "critical": sum(RANK[alert.severity] >= RANK[ERROR] for alert in firing),
        "unacknowledged": sum(not alert.acked_by and not silenced(alert, now) for alert in firing),
        "silenced": sum(silenced(alert, now) for alert in firing),
        "resolved_24h": sum(alert.ends_at >= now - timedelta(days=1) for alert in resolved),
        "mtta_seconds": _average(acked),
        "mttr_seconds": _average([alert.ends_at - alert.starts_at for alert in resolved if alert.ends_at >= since]),
        "window_days": WINDOW_DAYS,
    }


async def _recent(reader: AlertReader, now: datetime) -> list[Alert]:
    return sorted(await reader.recent(now - timedelta(days=WINDOW_DAYS), LIST_LIMIT), key=_order)


async def listing(user: UserContext, reader: AlertReader, now: datetime, show: str) -> Row:
    _respond(user)
    if show not in SHOWN:
        raise AlertsError(f"Show must be one of {', '.join(SHOWN)}")
    alerts = await _recent(reader, now)
    shown = [alert for alert in alerts if show == "all" or alert.status == show]
    return {"alerts": [as_row(alert, now) for alert in shown], "summary": _summary(alerts, now)}


async def summary(user: UserContext, reader: AlertReader, now: datetime) -> Row:
    _respond(user)
    alerts = await _recent(reader, now)
    top = [as_row(alert, now) for alert in alerts if alert.status == FIRING][:TOP_FIRING]
    return {**_summary(alerts, now), "top": top}


async def detail(user: UserContext, reader: AlertReader, alert_id: int, now: datetime) -> Row:
    _respond(user)
    alert = await reader.alert(alert_id)
    if alert is None:
        raise AlertsNotFoundError("No such alert")
    events = [
        {"kind": event.kind, "actor": event.actor, "detail": event.detail, "at": event.at.isoformat()}
        for event in await reader.events(alert_id)
    ]
    return {"alert": as_row(alert, now), "events": events}


async def _held(workspace: AlertWorkspace, alert_id: int) -> Alert:
    alert = await workspace.get(alert_id)
    if alert is None:
        raise AlertsNotFoundError("No such alert")
    return alert


async def acknowledge(user: UserContext, desk: AlertUnitOfWork, alert_id: int, now: datetime) -> Row:
    _respond(user)
    async with desk.begin() as workspace:
        alert = await _held(workspace, alert_id)
        if alert.status != FIRING:
            raise AlertsError("This alert is already resolved")
        if alert.acked_by is None:
            alert = replace(alert, acked_by=user.user_id, acked_at=now)
            await workspace.save(alert)
            await workspace.event(alert_id, "acknowledged", user.user_id, "Acknowledged")
    return as_row(alert, now)


async def assign(user: UserContext, desk: AlertUnitOfWork, alert_id: int, assignee: str, now: datetime) -> Row:
    _respond(user)
    who = assignee.strip()
    if len(who) > ASSIGNEE_LIMIT:
        raise AlertsError("That name is too long")
    async with desk.begin() as workspace:
        alert = replace(await _held(workspace, alert_id), assignee=who or None)
        await workspace.save(alert)
        await workspace.event(alert_id, "assigned", user.user_id, f"Assigned to {who}" if who else "Unassigned")
    return as_row(alert, now)


async def silence(user: UserContext, desk: AlertUnitOfWork, alert_id: int, minutes: int, now: datetime) -> Row:
    _respond(user)
    if minutes and minutes not in SILENCES:
        raise AlertsError("Silence for 60, 240 or 1440 minutes, or 0 to lift it")
    async with desk.begin() as workspace:
        alert = await _held(workspace, alert_id)
        until = now + timedelta(minutes=minutes) if minutes else None
        alert = replace(alert, silenced_until=until, silenced_by=user.user_id if minutes else None)
        await workspace.save(alert)
        text = f"Silenced for {spoken(timedelta(minutes=minutes))}" if minutes else "Silence lifted"
        await workspace.event(alert_id, "silenced", user.user_id, text)
    return as_row(alert, now)


async def open_incident(user: UserContext, desk: AlertUnitOfWork, alert_id: int, now: datetime) -> Row:
    _respond(user)
    async with desk.begin() as workspace:
        alert = await _held(workspace, alert_id)
        if alert.incident_id and await workspace.incident_is_open(alert.incident_id):
            return {"incident_id": alert.incident_id, "created": False, "alert": as_row(alert, now)}
        system = alert.system or DEFAULT_SYSTEM
        incident_id = await workspace.open_incident_for(system)
        created = incident_id is None
        if incident_id is None:
            incident_id = await workspace.open_incident(f"{alert.name}: {alert.summary}"[:INCIDENT_TITLE], system)
        alert = replace(alert, incident_id=incident_id)
        await workspace.save(alert)
        text = f"Opened incident {incident_id}" if created else f"Linked to open incident {incident_id}"
        await workspace.event(alert_id, "incident", user.user_id, text)
        action = "incident.opened" if created else "incident.linked"
        await workspace.audit(
            user.user_id, action, {"incident_id": incident_id, "alert_id": alert_id, "source": "alert"}
        )
    return {"incident_id": incident_id, "created": created, "alert": as_row(alert, now)}


def _contact_row(contact: Contact) -> Row:
    return asdict(contact)


async def oncall(user: UserContext, book: OnCallBook, status: ChannelStatus) -> Row:
    _respond(user)
    return {
        "contacts": [_contact_row(contact) for contact in await book.contacts()],
        "channels": {EMAIL: status.email, SMS: status.sms},
        "can_edit": can_edit_oncall(user),
        "severities": list(SEVERITIES),
    }


def _severity(value: str) -> str:
    if value not in SEVERITIES:
        raise AlertsError("Severity must be critical, error, warning or info")
    return value


def normalized_target(channel: str, target: str) -> str:
    if channel == SMS:
        phone = PHONE_NOISE.sub("", target)
        if not PHONE.match(phone):
            raise AlertsError("Phone numbers need E.164 form, for example +14155550100")
        return phone
    if channel == EMAIL:
        address = target.strip().lower()
        if not ADDRESS.match(address) or len(address) > 254:
            raise AlertsError("That is not an email address")
        return address
    raise AlertsError("Contacts are reached by email or sms")


async def add_contact(
    user: UserContext, book: OnCallBook, channel: str, target: str, label: str, min_severity: str
) -> Row:
    _edit(user)
    clean = normalized_target(channel, target)
    if len(label.strip()) > LABEL_LENGTH:
        raise AlertsError(f"Keep the label under {LABEL_LENGTH} characters")
    contact = await book.add(channel, clean, label.strip(), _severity(min_severity), user.user_id)
    if contact is None:
        raise AlertsError(f"{clean} is already on call")
    return _contact_row(contact)


async def change_contact(
    user: UserContext, book: OnCallBook, contact_id: int, min_severity: str | None, enabled: bool | None
) -> Row:
    _edit(user)
    contact = await book.change(contact_id, None if min_severity is None else _severity(min_severity), enabled)
    if contact is None:
        raise AlertsNotFoundError("No such on-call contact")
    return _contact_row(contact)


async def remove_contact(user: UserContext, book: OnCallBook, contact_id: int) -> None:
    _edit(user)
    if not await book.remove(contact_id):
        raise AlertsNotFoundError("No such on-call contact")


async def test_page(
    user: UserContext, book: OnCallBook, pager: Pager, status: ChannelStatus, base_url: str, now: datetime, key: str
) -> Row:
    _edit(user)
    contacts = [contact for contact in await book.contacts() if contact.enabled]
    if not contacts:
        raise AlertsError("Add an on-call contact first")
    message = Message(
        category=ALERT_CATEGORY,
        label="Test page",
        title=f"Test page from {user.user_id}",
        body="This is how Antara pages you when a SigNoz alert fires. Nothing is wrong.",
        url=render.link_url(base_url, ALERTS_LINK),
        audience="On call",
        tone="info",
        facts=(("Sent by", user.user_id), ("When", render.when(now))),
        event_id=key,
        created_at=now.isoformat(),
    )
    deliveries = _deliveries(contacts, message, status, key)
    await pager.enqueue(deliveries)
    return {"queued": len(deliveries), "previewed": sum(item.channel == PREVIEW for item in deliveries)}


async def first_phone(book: OnCallBook) -> str:
    return next((c.target for c in await book.contacts() if c.enabled and c.channel == SMS), "")
