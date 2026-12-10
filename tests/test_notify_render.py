import json
from datetime import UTC, datetime

import pytest

from notify import render, routing
from notify.models import Notice, Route

NOW = datetime(2026, 12, 7, 14, 5, tzinfo=UTC)
BASE = "https://antara.example/"


def notice(title: str = "Alice asks for write access to Payroll <db>", body: str = "A & B\nsecond line") -> Notice:
    return Notice(7, "dave", "approval", title, body, "#approvals", NOW)


def message(category=routing.APPROVAL_WAITING, **changes):
    return render.compose(notice(**changes), category, "Dave Okafor", BASE, "n:7")


def test_a_message_links_into_antara_and_lists_type_audience_and_time() -> None:
    composed = message()
    assert composed.url == "https://antara.example/#approvals"
    assert composed.facts == (
        ("Type", "Approval waiting for you"),
        ("For", "Dave Okafor"),
        ("When", "07 Dec 2026, 14:05 UTC"),
    )
    assert (composed.tone, composed.event_id, composed.created_at) == ("action", "n:7", "2026-12-07T14:05:00+00:00")


@pytest.mark.parametrize(
    ("category", "title", "tone"),
    [
        ("security_escalation", "Escalated", "urgent"),
        ("incident", "VPN is down", "urgent"),
        ("access_update", "Your read access to Jira was approved", "good"),
        ("access_update", "Your write access to Payroll was denied", "bad"),
        ("access_update", "Your read access request for VPN expired", "bad"),
        ("access_update", "Your read access request for VPN was escalated", "info"),
        ("role_change", "Alice: add operators was rejected", "bad"),
        ("role_change", "carol asks to add operators to Alice", "action"),
    ],
)
def test_the_tone_follows_what_happened(category: str, title: str, tone: str) -> None:
    assert render.tone(category, title) == tone


def test_links_are_absolute_whatever_the_notice_holds() -> None:
    assert render.link_url(BASE, "https://elsewhere/x") == "https://elsewhere/x"
    assert render.link_url(BASE, "") == "https://antara.example"


def test_slack_gets_a_header_a_section_with_fields_a_button_and_a_context_line() -> None:
    body = render.slack(message())
    kinds = [block["type"] for block in body["blocks"]]
    assert kinds == ["header", "section", "actions", "context"]
    header, section, actions, context = body["blocks"]
    assert header["text"]["text"] == ":hourglass_flowing_sand: Alice asks for write access to Payroll <db>"
    assert section["text"]["text"] == "A &amp; B\nsecond line"
    assert section["fields"][1] == {"type": "mrkdwn", "text": "*For*\nDave Okafor"}
    assert actions["elements"][0]["url"] == "https://antara.example/#approvals"
    assert "Antara" in context["elements"][0]["text"]
    assert body["text"].startswith("Alice asks for write access")


def test_slack_limits_are_respected_and_an_empty_body_leaves_out_the_text() -> None:
    body = render.slack(message(title="x" * 400, body=""))
    header, section = body["blocks"][:2]
    assert len(header["text"]["text"]) == render.HEADER_LIMIT and header["text"]["text"].endswith("…")
    assert "text" not in section and body["text"] == "x" * 400


def test_teams_gets_an_adaptive_card_1_5_in_the_workflows_envelope() -> None:
    payload = render.teams(message())
    assert payload["type"] == "message" and "recipient" not in payload
    [attachment] = payload["attachments"]
    assert attachment["contentType"] == "application/vnd.microsoft.card.adaptive"
    card = attachment["content"]
    assert (card["type"], card["version"]) == ("AdaptiveCard", "1.5")
    assert [block["type"] for block in card["body"]] == ["TextBlock", "TextBlock", "TextBlock", "FactSet", "TextBlock"]
    assert card["body"][0]["color"] == "Warning"
    assert card["actions"] == [{"type": "Action.OpenUrl", "title": "Open in Antara", "url": message().url}]
    assert render.teams(message(), "dave@northwind.example")["recipient"] == "dave@northwind.example"
    assert len(render.teams(message(body=""))["attachments"][0]["content"]["body"]) == 4


def test_email_has_an_escaped_html_part_and_a_plain_text_part() -> None:
    mail = render.email(message(title="Line\none <b>"), "dave@northwind.example")
    assert mail["subject"] == "[Antara] Line one <b>"
    assert mail["to"] == "dave@northwind.example"
    assert "Line\none &lt;b&gt;" in mail["html"] and "<b>" not in mail["html"].split("<body")[1]
    assert "A &amp; B<br>second line" in mail["html"]
    assert 'href="https://antara.example/#approvals"' in mail["html"]
    assert "Open in Antara: https://antara.example/#approvals" in mail["text"]
    assert "For: Dave Okafor" in mail["text"]
    assert "A & B" not in render.email(message(body=""), "x@y")["text"]


def test_the_webhook_event_is_flat_json_with_a_stable_id() -> None:
    event = render.event(message())
    assert event["id"] == "n:7" and event["type"] == "antara.approval_waiting"
    assert event["facts"]["For"] == "Dave Okafor"
    assert json.loads(render.canonical(event)) == event


@pytest.mark.parametrize(
    ("route", "keys"),
    [
        (Route("preview", "dm:dave@x", "k", "Dave", "dm"), ["slack", "teams"]),
        (Route("preview", "#ops", "k", "#ops", "room"), ["slack", "teams"]),
        (Route("preview", "email:dave@x", "k", "Dave", "email"), ["email"]),
        (Route("preview", "webhook", "k", "webhook", "event"), ["webhook"]),
        (Route("preview", "sms:+14155550100", "k", "Dave", "sms"), ["sms"]),
    ],
)
def test_a_preview_keeps_every_rendering_the_intent_could_use(route: Route, keys: list[str]) -> None:
    stored = render.payload(route, message())
    assert (stored["intent"], stored["audience"], list(stored["renders"])) == (route.intent, route.audience, keys)


def test_a_previewed_email_is_addressed_to_the_person() -> None:
    stored = render.payload(Route("preview", "email:dave@x", "k", "Dave", "email"), message())
    assert stored["renders"]["email"]["to"] == "dave@x"


@pytest.mark.parametrize(
    ("route", "marker"),
    [
        (Route("slack", "#ops", "k", "#ops", "room"), "blocks"),
        (Route("teams", "#ops", "k", "#ops", "room"), "attachments"),
        (Route("email", "dave@x", "k", "Dave", "email"), "html"),
        (Route("webhook", "events", "k", "webhook", "event"), "category"),
        (Route("sms", "+14155550100", "k", "Dave", "sms"), "body"),
    ],
)
def test_each_channel_gets_its_own_payload(route: Route, marker: str) -> None:
    assert marker in render.payload(route, message())


def test_a_text_message_is_one_short_plain_line_with_the_link() -> None:
    text = render.sms(message(), "+14155550100")
    assert text["to"] == "+14155550100"
    assert text["body"] == (
        "[Antara] Alice asks for write access to Payroll <db>. A & B second line https://antara.example/#approvals"
    )
    long = render.sms(message(body="x" * 1000), "+1")["body"]
    assert len(long) == render.SMS_LIMIT and long.endswith("https://antara.example/#approvals")
    previewed = render.payload(Route("preview", "sms:+14155550100", "k", "Dave", "sms"), message())
    assert previewed["renders"]["sms"]["to"] == "+14155550100"


def test_a_teams_direct_message_names_its_recipient_for_the_workflow() -> None:
    stored = render.payload(Route("teams", "dave@x", "k", "Dave", "dm"), message())
    assert stored["recipient"] == "dave@x"


def test_a_signature_verifies_only_for_the_same_secret_body_and_a_recent_time() -> None:
    body = render.canonical({"id": "n:7"})
    header = render.signature("s3cret", 1_800_000_000, body)
    assert header.startswith("t=1800000000,v1=")
    assert render.verify("s3cret", header, body, 1_800_000_100) is True
    assert render.verify("other", header, body, 1_800_000_100) is False
    assert render.verify("s3cret", header, body + b" ", 1_800_000_100) is False
    assert render.verify("s3cret", header, body, 1_800_000_000 + render.REPLAY_TOLERANCE + 1) is False
    assert render.verify("s3cret", "garbage", body, 1_800_000_000) is False
