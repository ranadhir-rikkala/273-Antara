import hashlib
import hmac
import html
import json
from datetime import UTC, datetime
from typing import Any

from notify.models import EMAIL, SLACK, SMS, TEAMS, WEBHOOK, Category, Message, Notice, Route

ORG = "Northwind Ledger IT"
FOOTER = f"Antara, {ORG}. Choose which messages reach you under Notification settings."
OPEN = "Open in Antara"
SIGNATURE_HEADER = "X-Antara-Signature"
DELIVERY_HEADER = "X-Antara-Delivery"
REPLAY_TOLERANCE = 300
ADAPTIVE = "application/vnd.microsoft.card.adaptive"
CARD_SCHEMA = "http://adaptivecards.io/schemas/adaptive-card.json"
HEADER_LIMIT = 150
TEXT_LIMIT = 3000
FIELD_LIMIT = 2000
SMS_LIMIT = 320
FIXED_TONES = {"security_escalation": "urgent", "incident": "urgent", "approval_waiting": "action", "test": "info"}
SLACK_EMOJI = {
    "urgent": ":rotating_light:",
    "action": ":hourglass_flowing_sand:",
    "good": ":white_check_mark:",
    "bad": ":no_entry:",
    "info": ":information_source:",
}
TEAMS_COLOR = {"urgent": "Attention", "action": "Warning", "good": "Good", "bad": "Attention", "info": "Accent"}
EMAIL_ACCENT = {"urgent": "#C8473F", "action": "#A86F1D", "good": "#2E8C78", "bad": "#C8473F", "info": "#257DE0"}


def tone(category: str, title: str) -> str:
    if category in FIXED_TONES:
        return FIXED_TONES[category]
    lowered = title.lower()
    if "approved" in lowered:
        return "good"
    if any(word in lowered for word in ("denied", "rejected", "expired")):
        return "bad"
    return "action" if category == "role_change" else "info"


def link_url(base_url: str, link: str) -> str:
    if link.startswith(("https://", "http://")):
        return link
    base = base_url.rstrip("/")
    return f"{base}/{link}" if link else base


def when(moment: datetime) -> str:
    return moment.astimezone(UTC).strftime("%d %b %Y, %H:%M UTC")


def compose(notice: Notice, category: Category, audience: str, base_url: str, event_id: str) -> Message:
    return Message(
        category=category.key,
        label=category.label,
        title=notice.title,
        body=notice.body,
        url=link_url(base_url, notice.link),
        audience=audience,
        tone=tone(category.key, notice.title),
        facts=(("Type", category.label), ("For", audience), ("When", when(notice.created_at))),
        event_id=event_id,
        created_at=notice.created_at.astimezone(UTC).isoformat(),
    )


def _cut(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _mrkdwn(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def slack(message: Message) -> dict[str, Any]:
    section: dict[str, Any] = {
        "type": "section",
        "fields": [
            {"type": "mrkdwn", "text": _cut(f"*{label}*\n{_mrkdwn(value)}", FIELD_LIMIT)}
            for label, value in message.facts
        ],
    }
    if message.body:
        section["text"] = {"type": "mrkdwn", "text": _cut(_mrkdwn(message.body), TEXT_LIMIT)}
    header = _cut(f"{SLACK_EMOJI[message.tone]} {message.title}", HEADER_LIMIT)
    button = {
        "type": "button",
        "text": {"type": "plain_text", "text": OPEN, "emoji": True},
        "url": message.url,
        "style": "primary",
        "action_id": "open-antara",
    }
    return {
        "text": _cut(f"{message.title}. {message.body}" if message.body else message.title, TEXT_LIMIT),
        "blocks": [
            {"type": "header", "text": {"type": "plain_text", "text": header, "emoji": True}},
            section,
            {"type": "actions", "elements": [button]},
            {"type": "context", "elements": [{"type": "mrkdwn", "text": f"{message.label} · Antara, {ORG}"}]},
        ],
    }


def teams(message: Message, recipient: str | None = None) -> dict[str, Any]:
    body: list[dict[str, Any]] = [
        {
            "type": "TextBlock",
            "text": message.label.upper(),
            "size": "Small",
            "weight": "Bolder",
            "color": TEAMS_COLOR[message.tone],
            "spacing": "None",
        },
        {"type": "TextBlock", "text": message.title, "size": "Large", "weight": "Bolder", "wrap": True},
    ]
    if message.body:
        body.append({"type": "TextBlock", "text": message.body, "wrap": True})
    body.append({"type": "FactSet", "facts": [{"title": label, "value": value} for label, value in message.facts]})
    body.append({"type": "TextBlock", "text": f"Antara, {ORG}", "isSubtle": True, "size": "Small", "wrap": True})
    card = {
        "$schema": CARD_SCHEMA,
        "type": "AdaptiveCard",
        "version": "1.5",
        "msteams": {"width": "Full"},
        "body": body,
        "actions": [{"type": "Action.OpenUrl", "title": OPEN, "url": message.url}],
    }
    payload: dict[str, Any] = {
        "type": "message",
        "attachments": [{"contentType": ADAPTIVE, "contentUrl": None, "content": card}],
    }
    if recipient:
        payload["recipient"] = recipient
    return payload


def _one_line(text: str) -> str:
    return " ".join(text.split())


def _paragraphs(text: str) -> str:
    return "<br>".join(html.escape(line) for line in text.splitlines())


def email(message: Message, to: str) -> dict[str, Any]:
    accent = EMAIL_ACCENT[message.tone]
    facts = "".join(
        f'<tr><td style="padding:3px 14px 3px 0;color:#6B6D73;font-size:13px;white-space:nowrap">{html.escape(label)}'
        f'</td><td style="padding:3px 0;color:#17181A;font-size:13px">{html.escape(value)}</td></tr>'
        for label, value in message.facts
    )
    body = (
        f'<p style="margin:0 0 16px;font-size:15px;line-height:1.5">{_paragraphs(message.body)}</p>'
        if message.body
        else ""
    )
    page = (
        '<!doctype html><html><head><meta charset="utf-8">'
        f"<title>{html.escape(message.title)}</title></head>"
        '<body style="margin:0;padding:24px 12px;background:#F4F5F6;'
        'font-family:-apple-system,Segoe UI,Helvetica,Arial,sans-serif;color:#17181A">'
        '<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="max-width:560px;'
        f"margin:0 auto;background:#FFFFFF;border:1px solid #DCDDE0;border-top:4px solid {accent};"
        'border-radius:14px"><tr><td style="padding:24px 28px">'
        f'<p style="margin:0 0 6px;color:{accent};font-size:12px;font-weight:600;letter-spacing:.06em;'
        f'text-transform:uppercase">{html.escape(message.label)}</p>'
        f'<h1 style="margin:0 0 12px;font-size:20px;line-height:1.3">{html.escape(message.title)}</h1>'
        f"{body}"
        f'<table role="presentation" cellpadding="0" cellspacing="0" style="margin:0 0 20px">{facts}</table>'
        f'<a href="{html.escape(message.url, quote=True)}" style="display:inline-block;background:#17181A;'
        f'color:#FFFFFF;text-decoration:none;padding:10px 18px;border-radius:999px;font-size:14px">{OPEN}</a>'
        "</td></tr></table>"
        '<p style="max-width:560px;margin:14px auto 0;color:#9A9CA2;font-size:12px;text-align:center">'
        f"{FOOTER}</p>"
        "</body></html>"
    )
    lines = [message.title, "", *([message.body, ""] if message.body else [])]
    lines += [f"{label}: {value}" for label, value in message.facts]
    lines += [
        "",
        f"{OPEN}: {message.url}",
        "",
        f"Antara, {ORG}. Choose which messages reach you under Notification settings.",
    ]
    return {"to": to, "subject": _one_line(f"[Antara] {message.title}"), "text": "\n".join(lines), "html": page}


def event(message: Message) -> dict[str, Any]:
    return {
        "id": message.event_id,
        "type": f"antara.{message.category}",
        "category": message.category,
        "label": message.label,
        "title": message.title,
        "body": message.body,
        "url": message.url,
        "audience": message.audience,
        "tone": message.tone,
        "facts": dict(message.facts),
        "created_at": message.created_at,
    }


def sms(message: Message, to: str) -> dict[str, Any]:
    text = _one_line(f"[Antara] {message.title}. {message.body}" if message.body else f"[Antara] {message.title}")
    room = SMS_LIMIT - len(message.url) - 1
    return {"to": to, "body": f"{_cut(text, room)} {message.url}"}


def preview(route: Route, message: Message) -> dict[str, Any]:
    if route.intent == "email":
        renders = {EMAIL: email(message, route.target.removeprefix("email:"))}
    elif route.intent == "sms":
        renders = {SMS: sms(message, route.target.removeprefix("sms:"))}
    elif route.intent == "event":
        renders = {WEBHOOK: event(message)}
    else:
        renders = {SLACK: slack(message), TEAMS: teams(message)}
    return {"intent": route.intent, "audience": route.audience, "renders": renders}


def payload(route: Route, message: Message) -> dict[str, Any]:
    if route.channel == SLACK:
        return slack(message)
    if route.channel == TEAMS:
        return teams(message, route.target if route.intent == "dm" else None)
    if route.channel == EMAIL:
        return email(message, route.target)
    if route.channel == WEBHOOK:
        return event(message)
    if route.channel == SMS:
        return sms(message, route.target)
    return preview(route, message)


def canonical(document: dict[str, Any]) -> bytes:
    return json.dumps(document, separators=(",", ":"), sort_keys=True).encode()


def signature(secret: str, timestamp: int, body: bytes) -> str:
    digest = hmac.new(secret.encode(), str(timestamp).encode() + b"." + body, hashlib.sha256).hexdigest()
    return f"t={timestamp},v1={digest}"


def verify(secret: str, header: str, body: bytes, now: int, tolerance: int = REPLAY_TOLERANCE) -> bool:
    fields = dict(part.split("=", 1) for part in header.split(",") if "=" in part)
    stamp = fields.get("t", "")
    if not stamp.isdigit() or abs(now - int(stamp)) > tolerance:
        return False
    return hmac.compare_digest(signature(secret, int(stamp), body), f"t={stamp},v1={fields.get('v1', '')}")
