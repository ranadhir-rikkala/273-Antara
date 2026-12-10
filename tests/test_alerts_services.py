import base64
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest

from api.alerts import services
from api.alerts.models import Alert, Contact, Signal
from common.models import UserContext
from notify.models import ChannelStatus
from tests.fakes import FakeAlertDesk, FakeDispatchers, FakeOnCallBook

NOW = datetime(2026, 12, 9, 10, 0, tzinfo=UTC)
ERIN = UserContext("erin", ["employees", "operators"])
DAVE = UserContext("dave", ["employees", "security-leads"])
ALICE = UserContext("alice", ["employees"])
BASE = "https://antara.example"
CONNECTED = ChannelStatus(email=True, sms=True)
OFFLINE = ChannelStatus()
CONTACTS = [
    Contact(1, "email", "oncall@northwind.example", "On-call inbox", "warning"),
    Contact(2, "sms", "+14155550100", "Erin's phone", "critical"),
    Contact(3, "email", "cto@northwind.example", "CTO", "critical", enabled=False),
    Contact(4, "sms", "+14155550101", "Backup phone", "info"),
]


def signoz_alert(status: str = "firing", severity: str = "critical", **changes) -> dict:
    alert = {
        "status": status,
        "labels": {
            "alertname": "Queue backlog high",
            "severity": severity,
            "ruleId": "019a",
            "system": "queues",
            "queue": "agent",
        },
        "annotations": {"summary": "agent queue has 140 waiting tasks", "description": "Workers are not keeping up"},
        "startsAt": "2026-12-09T09:55:00.123456789Z",
        "endsAt": "0001-01-01T00:00:00Z",
        "generatorURL": "http://signoz:8080/alerts/edit?ruleId=019a",
        "fingerprint": "fp-agent",
    }
    alert.update(changes)
    return alert


def signal(status: str = "firing", severity: str = "critical", fingerprint: str = "fp-agent") -> Signal:
    return Signal(
        fingerprint=fingerprint,
        name="Queue backlog high",
        status=status,
        severity=severity,
        starts_at=NOW - timedelta(minutes=5),
        ends_at=NOW if status == "resolved" else None,
        rule_id="019a",
        summary="agent queue has 140 waiting tasks",
        system="queues",
    )


def stored(alert_id: int = 1, **changes) -> Alert:
    alert = Alert(
        alert_id=alert_id,
        fingerprint=f"fp-{alert_id}",
        name="Queue backlog high",
        status="firing",
        severity="critical",
        starts_at=NOW - timedelta(minutes=30),
        fired_at=NOW - timedelta(minutes=30),
        last_seen_at=NOW - timedelta(minutes=1),
        system="queues",
        summary="agent queue has 140 waiting tasks",
    )
    return replace(alert, **changes)


def test_operators_and_security_leads_respond_and_only_operators_edit_on_call() -> None:
    assert services.can_respond(ERIN) and services.can_respond(DAVE) and not services.can_respond(ALICE)
    assert services.can_edit_oncall(ERIN) and not services.can_edit_oncall(DAVE)


@pytest.mark.parametrize(
    ("authorization", "token", "allowed"),
    [
        ("Bearer s3cret", "", True),
        ("bearer s3cret", "", True),
        ("Basic " + base64.b64encode(b"signoz:s3cret").decode(), "", True),
        ("Basic " + base64.b64encode(b"signoz:wrong").decode(), "", False),
        ("Basic not-base64!", "", False),
        ("Bearer wrong", "", False),
        ("", "s3cret", True),
        ("", "", False),
        ("Token s3cret", "", False),
    ],
)
def test_the_webhook_accepts_the_shared_secret_as_bearer_basic_or_header(
    authorization: str, token: str, allowed: bool
) -> None:
    assert services.webhook_authorized("s3cret", authorization, token) is allowed


def test_the_webhook_refuses_everything_until_a_secret_is_configured() -> None:
    with pytest.raises(services.AlertsNotConfiguredError):
        services.check_webhook("", "Bearer ", "")
    with pytest.raises(services.AlertsUnauthorizedError):
        services.check_webhook("s3cret", "Bearer nope", "")
    services.check_webhook("s3cret", "Bearer s3cret", "")


def test_a_signoz_payload_becomes_one_signal_per_alert() -> None:
    payload = {"status": "firing", "alerts": [signoz_alert(), signoz_alert("resolved", "warning", fingerprint="fp2")]}
    first, second = services.parse(payload, NOW)
    assert first == Signal(
        fingerprint="fp-agent",
        name="Queue backlog high",
        status="firing",
        severity="critical",
        starts_at=datetime(2026, 12, 9, 9, 55, 0, 123456, tzinfo=UTC),
        ends_at=None,
        rule_id="019a",
        summary="agent queue has 140 waiting tasks",
        description="Workers are not keeping up",
        system="queues",
        source_url="http://signoz:8080/alerts/edit?ruleId=019a",
        labels={
            "alertname": "Queue backlog high",
            "severity": "critical",
            "ruleId": "019a",
            "system": "queues",
            "queue": "agent",
        },
    )
    assert (second.status, second.severity, second.fingerprint) == ("resolved", "warning", "fp2")


def test_missing_fields_get_safe_defaults() -> None:
    bare = {
        "labels": {"ruleName": "Pod restarts", "severity": "PAGE"},
        "startsAt": "not a time",
        "endsAt": "2026-12-09T09:59:00Z",
    }
    [parsed] = services.parse({"alerts": [bare, "junk"]}, NOW)
    assert (parsed.name, parsed.severity, parsed.status, parsed.starts_at) == ("Pod restarts", "warning", "firing", NOW)
    assert parsed.ends_at == datetime(2026, 12, 9, 9, 59, tzinfo=UTC)
    assert len(parsed.fingerprint) == 32 and parsed.summary == "Pod restarts"
    again = services.parse({"alerts": [bare]}, NOW)[0]
    assert again.fingerprint == parsed.fingerprint
    nameless = services.parse({"alerts": [{"labels": {}, "status": "weird"}]}, NOW)[0]
    assert (nameless.name, nameless.status) == ("SigNoz alert", "firing")
    error = services.parse({"alerts": [signoz_alert(severity="ERROR")]}, NOW)[0]
    assert error.severity == "error"


def test_a_summary_that_lost_its_subject_names_the_pod_it_is_about() -> None:
    pod = signoz_alert(
        labels={"alertname": "Containers not ready", "severity": "error", "k8s.pod.name": "api-7d9f"},
        annotations={"summary": "has not been ready for five minutes"},
    )
    [parsed] = services.parse({"alerts": [pod]}, NOW)
    assert parsed.summary == "api-7d9f · has not been ready for five minutes"
    named = signoz_alert(
        labels={"alertname": "Containers not ready", "k8s.pod.name": "api-7d9f"},
        annotations={"summary": "api-7d9f has not been ready for five minutes"},
    )
    assert services.parse({"alerts": [named]}, NOW)[0].summary == "api-7d9f has not been ready for five minutes"
    bare = signoz_alert(labels={"alertname": "Service errors", "service_name": "api"}, annotations={})
    assert services.parse({"alerts": [bare]}, NOW)[0].summary == "api · Service errors"


@pytest.mark.parametrize(
    ("labels", "subject"),
    [
        ({"k8s.pod.name": "api-1", "queue": "agent"}, "api-1"),
        ({"k8s_pod_name": "tools-2"}, "tools-2"),
        ({"queue": "agent"}, "agent"),
        ({"activity_type": "open_approval"}, "open_approval"),
        ({"kind": "chat"}, "chat"),
        ({"service.name": "gateway"}, "gateway"),
        ({"severity": "error"}, ""),
    ],
)
def test_the_subject_is_the_pod_queue_step_or_service_an_alert_is_about(labels: dict, subject: str) -> None:
    assert services.subject(labels) == subject


def test_long_fields_and_many_labels_are_cut() -> None:
    labels = {f"k{index}": "v" * 900 for index in range(80)}
    [parsed] = services.parse({"alerts": [{"labels": {**labels, "alertname": "x" * 900}}]}, NOW)
    assert len(parsed.labels) == services.LABEL_LIMIT and len(parsed.name) == services.NAME_LIMIT
    assert all(len(value) <= services.VALUE_LIMIT for value in parsed.labels.values())


@pytest.mark.parametrize("payload", [{}, {"alerts": "nope"}, [], {"alerts": [{}] * 201}])
def test_a_payload_that_is_not_an_alertmanager_message_is_refused(payload) -> None:
    with pytest.raises(services.AlertsError):
        services.parse(payload, NOW)


async def test_channel_status_uses_the_last_known_notifier_configuration() -> None:
    replicas = FakeDispatchers([{"channels": {"email": {"configured": True}, "sms": {"configured": True}}}])
    assert await services.channel_status(replicas) == CONNECTED
    assert await services.channel_status(FakeDispatchers()) == OFFLINE


async def test_a_new_critical_alert_is_stored_and_pages_everyone_who_asked_for_critical() -> None:
    desk, book = FakeAlertDesk(), FakeOnCallBook(CONTACTS)
    outcome = await services.receive([signal()], desk, book, CONNECTED, BASE, NOW)
    assert outcome == {"fired": 1}
    [alert] = desk.alerts.values()
    assert (alert.status, alert.fire_count, alert.fired_at) == ("firing", 1, NOW)
    assert [(item.channel, item.target) for item in desk.enqueued] == [
        ("email", "oncall@northwind.example"),
        ("sms", "+14155550100"),
        ("sms", "+14155550101"),
    ]
    email, text = desk.enqueued[0], desk.enqueued[1]
    assert email.dedupe_key == "alert:1:1:fired" and email.category == "alert"
    assert email.title == "Critical: Queue backlog high"
    assert email.payload["subject"] == "[Antara] Critical: Queue backlog high"
    assert "https://antara.example/#alerts" in email.payload["html"] and "#C8473F" in email.payload["html"]
    assert text.payload["body"].startswith("[Antara] Critical: Queue backlog high. agent queue has 140 waiting tasks")
    assert desk.timeline == [
        (1, "fired", "signoz", "agent queue has 140 waiting tasks"),
        (1, "paged", "antara", "Email to oncall@northwind.example, SMS to +14155550100, SMS to +14155550101"),
    ]
    assert desk.commits == 1


async def test_a_warning_reaches_only_contacts_who_take_warnings_and_previews_when_channels_are_off() -> None:
    desk = FakeAlertDesk()
    await services.receive([signal(severity="warning")], desk, FakeOnCallBook(CONTACTS), OFFLINE, BASE, NOW)
    assert [(item.channel, item.target) for item in desk.enqueued] == [
        ("preview", "email:oncall@northwind.example"),
        ("preview", "sms:+14155550101"),
    ]
    assert desk.enqueued[0].payload["renders"]["email"]["subject"] == "[Antara] Warning: Queue backlog high"
    assert desk.enqueued[1].payload["renders"]["sms"]["to"] == "+14155550101"
    assert "#A86F1D" in desk.enqueued[0].payload["renders"]["email"]["html"]


async def test_with_nobody_on_call_the_alert_is_kept_and_the_timeline_says_so() -> None:
    desk = FakeAlertDesk()
    await services.receive([signal(severity="info")], desk, FakeOnCallBook(CONTACTS[:3]), CONNECTED, BASE, NOW)
    assert desk.enqueued == []
    assert desk.timeline[-1] == (1, "paged", "antara", "Nobody on call takes info alerts")


async def test_a_repeat_of_a_firing_alert_only_refreshes_it() -> None:
    desk = FakeAlertDesk([stored(fingerprint="fp-agent", summary="old")])
    outcome = await services.receive([signal()], desk, FakeOnCallBook(CONTACTS), CONNECTED, BASE, NOW)
    assert outcome == {"repeated": 1}
    assert (desk.alerts[1].last_seen_at, desk.alerts[1].summary) == (NOW, "agent queue has 140 waiting tasks")
    assert desk.enqueued == [] and desk.timeline == []


async def test_a_resolve_closes_the_alert_and_emails_but_never_texts() -> None:
    desk = FakeAlertDesk([stored(fingerprint="fp-agent", acked_by="erin", acked_at=NOW)])
    outcome = await services.receive([signal("resolved")], desk, FakeOnCallBook(CONTACTS), CONNECTED, BASE, NOW)
    assert outcome == {"resolved": 1}
    assert (desk.alerts[1].status, desk.alerts[1].ends_at) == ("resolved", NOW)
    assert [(item.channel, item.dedupe_key) for item in desk.enqueued] == [("email", "alert:1:1:resolved")]
    assert desk.enqueued[0].payload["subject"] == "[Antara] Resolved: Queue backlog high"
    assert "#2E8C78" in desk.enqueued[0].payload["html"]
    assert desk.timeline[0] == (1, "resolved", "signoz", "Back to normal after 30 min")


async def test_a_resolve_with_only_phones_on_call_sends_nothing_and_says_nothing() -> None:
    desk = FakeAlertDesk([stored(fingerprint="fp-agent")])
    await services.receive([signal("resolved")], desk, FakeOnCallBook(CONTACTS[1:2]), CONNECTED, BASE, NOW)
    assert desk.enqueued == [] and [event[1] for event in desk.timeline] == ["resolved"]


async def test_a_resolved_alert_that_fires_again_reopens_counts_and_pages_again() -> None:
    old = stored(fingerprint="fp-agent", status="resolved", ends_at=NOW, acked_by="erin", acked_at=NOW, fire_count=2)
    desk = FakeAlertDesk([old])
    outcome = await services.receive([signal()], desk, FakeOnCallBook(CONTACTS), CONNECTED, BASE, NOW)
    assert outcome == {"refired": 1}
    alert = desk.alerts[1]
    assert (alert.status, alert.fire_count, alert.ends_at, alert.acked_by, alert.fired_at) == (
        "firing",
        3,
        None,
        None,
        NOW,
    )
    assert desk.enqueued[0].dedupe_key == "alert:1:3:refired"
    assert desk.timeline[0] == (1, "refired", "signoz", "Firing again (3rd time)")


async def test_duplicate_resolves_and_resolves_for_unknown_alerts_page_nobody() -> None:
    old = stored(fingerprint="fp-agent", status="resolved", ends_at=NOW)
    desk = FakeAlertDesk([old])
    late = signal("resolved", fingerprint="fp-new")
    outcome = await services.receive([signal("resolved"), late], desk, FakeOnCallBook(CONTACTS), CONNECTED, BASE, NOW)
    assert outcome == {"repeated": 1, "late": 1}
    assert desk.alerts[2].status == "resolved" and desk.enqueued == []
    assert desk.timeline == [(2, "resolved", "signoz", "Resolved before Antara saw it fire")]


async def test_a_silenced_alert_is_recorded_but_pages_nobody() -> None:
    quiet = stored(fingerprint="fp-agent", status="resolved", silenced_until=NOW + timedelta(hours=1))
    desk = FakeAlertDesk([quiet])
    await services.receive([signal()], desk, FakeOnCallBook(CONTACTS), CONNECTED, BASE, NOW)
    assert desk.enqueued == []
    assert desk.timeline[-1] == (1, "suppressed", "antara", "Silenced until 11:00 UTC, so nobody was paged")


def test_ordinals_read_naturally() -> None:
    assert [services.ordinal(n) for n in (1, 2, 3, 4, 11, 12, 13, 21, 22, 23, 101)] == [
        "1st",
        "2nd",
        "3rd",
        "4th",
        "11th",
        "12th",
        "13th",
        "21st",
        "22nd",
        "23rd",
        "101st",
    ]


@pytest.mark.parametrize(
    ("seconds", "text"), [(30, "30 s"), (90, "2 min"), (3600 * 5 + 60, "5 h 1 min"), (86400 * 2 + 3600, "2 d 1 h")]
)
def test_durations_read_naturally(seconds: int, text: str) -> None:
    assert services.spoken(timedelta(seconds=seconds)) == text


async def test_the_list_shows_firing_first_and_a_summary_strip() -> None:
    alerts = [
        stored(1, severity="warning", acked_by="erin", acked_at=NOW - timedelta(minutes=25)),
        stored(2, severity="critical", fired_at=NOW - timedelta(minutes=10)),
        stored(3, severity="error", silenced_until=NOW + timedelta(hours=1)),
        stored(
            4,
            status="resolved",
            starts_at=NOW - timedelta(hours=3),
            ends_at=NOW - timedelta(hours=2),
            last_seen_at=NOW - timedelta(hours=2),
        ),
        stored(
            5, status="resolved", severity="info", starts_at=NOW - timedelta(days=9), ends_at=NOW - timedelta(days=8)
        ),
    ]
    view = await services.listing(ERIN, FakeAlertDesk(alerts), NOW, "all")
    assert [row["alert_id"] for row in view["alerts"]] == [2, 3, 1, 4, 5]
    assert view["summary"] == {
        "firing": 3,
        "critical": 2,
        "unacknowledged": 1,
        "silenced": 1,
        "resolved_24h": 1,
        "mtta_seconds": 300,
        "mttr_seconds": 3600,
        "window_days": 7,
    }
    row = view["alerts"][1]
    assert row["silenced"] is True and row["silenced_until"] == "2026-12-09T11:00:00+00:00"
    assert row["subject"] == ""
    assert view["alerts"][2]["acked_at"] == "2026-12-09T09:35:00+00:00"
    firing = await services.listing(DAVE, FakeAlertDesk(alerts), NOW, "firing")
    assert [row["alert_id"] for row in firing["alerts"]] == [2, 3, 1]
    resolved = await services.listing(DAVE, FakeAlertDesk(alerts), NOW, "resolved")
    assert [row["alert_id"] for row in resolved["alerts"]] == [4, 5]


async def test_an_empty_desk_has_no_averages() -> None:
    view = await services.listing(ERIN, FakeAlertDesk(), NOW, "all")
    assert view["summary"]["mtta_seconds"] is None and view["summary"]["mttr_seconds"] is None


async def test_the_operations_summary_lists_the_worst_firing_alerts() -> None:
    alerts = [stored(n, severity=severity) for n, severity in enumerate(("info", "critical", "warning", "error"), 1)]
    alerts.append(stored(5, status="resolved", ends_at=NOW))
    view = await services.summary(ERIN, FakeAlertDesk(alerts), NOW)
    assert view["firing"] == 4 and view["critical"] == 2
    assert [row["alert_id"] for row in view["top"]] == [2, 4, 3]


async def test_the_detail_carries_the_timeline() -> None:
    desk = FakeAlertDesk([stored()])
    await desk.event(1, "fired", "signoz", "agent queue has 140 waiting tasks")
    view = await services.detail(ERIN, desk, 1, NOW)
    assert view["alert"]["name"] == "Queue backlog high"
    pod = FakeAlertDesk([stored(labels={"k8s.pod.name": "api-7d9f"})])
    assert (await services.detail(ERIN, pod, 1, NOW))["alert"]["subject"] == "api-7d9f"
    assert view["events"] == [
        {
            "kind": "fired",
            "actor": "signoz",
            "detail": "agent queue has 140 waiting tasks",
            "at": "2026-12-09T10:00:00+00:00",
        }
    ]
    with pytest.raises(services.AlertsNotFoundError):
        await services.detail(ERIN, desk, 9, NOW)


@pytest.mark.parametrize(
    "call",
    [
        lambda desk: services.listing(ALICE, desk, NOW, "all"),
        lambda desk: services.summary(ALICE, desk, NOW),
        lambda desk: services.detail(ALICE, desk, 1, NOW),
        lambda desk: services.acknowledge(ALICE, desk, 1, NOW),
        lambda desk: services.assign(ALICE, desk, 1, "alice", NOW),
        lambda desk: services.silence(ALICE, desk, 1, 60, NOW),
        lambda desk: services.open_incident(ALICE, desk, 1, NOW),
    ],
)
async def test_people_outside_operations_and_security_cannot_see_or_touch_alerts(call) -> None:
    desk = FakeAlertDesk([stored()])
    with pytest.raises(services.AlertsForbiddenError):
        await call(desk)
    assert desk.timeline == []


async def test_list_filters_must_be_known() -> None:
    with pytest.raises(services.AlertsError):
        await services.listing(ERIN, FakeAlertDesk(), NOW, "open")


async def test_acknowledging_records_who_and_when_once() -> None:
    desk = FakeAlertDesk([stored()])
    row = await services.acknowledge(DAVE, desk, 1, NOW)
    assert (row["acked_by"], row["acked_at"]) == ("dave", NOW.isoformat())
    again = await services.acknowledge(ERIN, desk, 1, NOW + timedelta(minutes=1))
    assert again["acked_by"] == "dave"
    assert desk.timeline == [(1, "acknowledged", "dave", "Acknowledged")]


async def test_a_resolved_alert_cannot_be_acknowledged_and_missing_alerts_are_404() -> None:
    desk = FakeAlertDesk([stored(status="resolved", ends_at=NOW)])
    with pytest.raises(services.AlertsError, match="already resolved"):
        await services.acknowledge(ERIN, desk, 1, NOW)
    with pytest.raises(services.AlertsNotFoundError):
        await services.acknowledge(ERIN, desk, 7, NOW)


async def test_assigning_and_unassigning_are_on_the_timeline() -> None:
    desk = FakeAlertDesk([stored()])
    assert (await services.assign(ERIN, desk, 1, " dave ", NOW))["assignee"] == "dave"
    assert (await services.assign(ERIN, desk, 1, "", NOW))["assignee"] is None
    assert desk.timeline == [(1, "assigned", "erin", "Assigned to dave"), (1, "assigned", "erin", "Unassigned")]
    with pytest.raises(services.AlertsError):
        await services.assign(ERIN, desk, 1, "x" * 65, NOW)


async def test_silencing_takes_fixed_lengths_and_can_be_lifted() -> None:
    desk = FakeAlertDesk([stored()])
    row = await services.silence(ERIN, desk, 1, 240, NOW)
    assert (row["silenced_until"], row["silenced"]) == ("2026-12-09T14:00:00+00:00", True)
    lifted = await services.silence(ERIN, desk, 1, 0, NOW)
    assert (lifted["silenced_until"], lifted["silenced"]) == (None, False)
    assert desk.timeline == [(1, "silenced", "erin", "Silenced for 4 h"), (1, "silenced", "erin", "Silence lifted")]
    with pytest.raises(services.AlertsError, match="60, 240 or 1440"):
        await services.silence(ERIN, desk, 1, 5, NOW)


async def test_opening_an_incident_creates_one_for_the_system_and_links_the_alert() -> None:
    desk = FakeAlertDesk([stored()])
    result = await services.open_incident(ERIN, desk, 1, NOW)
    assert result == {"incident_id": "inc-1", "created": True, "alert": result["alert"]}
    assert result["alert"]["incident_id"] == "inc-1"
    assert desk.opened == [("Queue backlog high: agent queue has 140 waiting tasks", "queues")]
    assert desk.timeline == [(1, "incident", "erin", "Opened incident inc-1")]
    assert desk.audited == [("erin", "incident.opened", {"incident_id": "inc-1", "alert_id": 1, "source": "alert"})]


async def test_opening_an_incident_links_to_an_open_one_for_the_same_system() -> None:
    desk = FakeAlertDesk([stored(system="")], {"inc-9": ("monitoring", "OPEN")})
    result = await services.open_incident(DAVE, desk, 1, NOW)
    assert (result["incident_id"], result["created"]) == ("inc-9", False)
    assert desk.opened == [] and desk.timeline == [(1, "incident", "dave", "Linked to open incident inc-9")]
    assert desk.audited[0][1] == "incident.linked"


async def test_an_alert_already_on_an_open_incident_keeps_it_and_a_closed_one_gets_a_new_one() -> None:
    desk = FakeAlertDesk([stored(incident_id="inc-1")], {"inc-1": ("queues", "OPEN")})
    result = await services.open_incident(ERIN, desk, 1, NOW)
    assert (result["incident_id"], result["created"]) == ("inc-1", False) and desk.timeline == []
    closed = FakeAlertDesk([stored(incident_id="inc-1")], {"inc-1": ("queues", "RESOLVED")})
    reopened = await services.open_incident(ERIN, closed, 1, NOW)
    assert (reopened["incident_id"], reopened["created"]) == ("inc-2", True)


async def test_on_call_shows_contacts_and_what_each_channel_can_reach() -> None:
    view = await services.oncall(DAVE, FakeOnCallBook(CONTACTS), CONNECTED)
    assert [contact["target"] for contact in view["contacts"]] == [c.target for c in CONTACTS]
    assert view["contacts"][0] == {
        "contact_id": 1,
        "channel": "email",
        "target": "oncall@northwind.example",
        "label": "On-call inbox",
        "min_severity": "warning",
        "enabled": True,
    }
    assert view["channels"] == {"email": True, "sms": True}
    assert view["can_edit"] is False and view["severities"] == ["critical", "error", "warning", "info"]
    with pytest.raises(services.AlertsForbiddenError):
        await services.oncall(ALICE, FakeOnCallBook(), CONNECTED)


async def test_operators_add_email_addresses_and_e164_phone_numbers() -> None:
    book = FakeOnCallBook()
    added = await services.add_contact(ERIN, book, "sms", " +1 (415) 555-0100 ", "Erin", "error")
    assert (added["target"], added["min_severity"], book.added_by) == ("+14155550100", "error", ["erin"])
    email = await services.add_contact(ERIN, book, "email", " OnCall@Northwind.Example ", "", "critical")
    assert email["target"] == "oncall@northwind.example"
    with pytest.raises(services.AlertsError, match="already"):
        await services.add_contact(ERIN, book, "sms", "+14155550100", "", "critical")


@pytest.mark.parametrize(
    ("channel", "target", "severity", "problem"),
    [
        ("sms", "4155550100", "critical", "E.164"),
        ("sms", "+0123", "critical", "E.164"),
        ("email", "not-an-address", "critical", "email address"),
        ("pager", "x", "critical", "email or sms"),
        ("email", "a@b.example", "urgent", "critical, error, warning or info"),
        ("email", "a@b.example", "critical", "label"),
    ],
)
async def test_contacts_are_validated(channel: str, target: str, severity: str, problem: str) -> None:
    label = "x" * 81 if problem == "label" else ""
    with pytest.raises(services.AlertsError, match=problem):
        await services.add_contact(ERIN, FakeOnCallBook(), channel, target, label, severity)


async def test_only_operators_change_on_call() -> None:
    book = FakeOnCallBook(CONTACTS)
    for call in (
        services.add_contact(DAVE, book, "email", "a@b.example", "", "critical"),
        services.change_contact(DAVE, book, 1, "info", None),
        services.remove_contact(DAVE, book, 1),
        services.test_page(DAVE, book, book, CONNECTED, BASE, NOW, "test:1"),
    ):
        with pytest.raises(services.AlertsForbiddenError):
            await call


async def test_contacts_can_be_changed_switched_off_and_removed() -> None:
    book = FakeOnCallBook(CONTACTS)
    changed = await services.change_contact(ERIN, book, 1, "error", False)
    assert (changed["min_severity"], changed["enabled"]) == ("error", False)
    with pytest.raises(services.AlertsError):
        await services.change_contact(ERIN, book, 1, "loud", None)
    with pytest.raises(services.AlertsNotFoundError):
        await services.change_contact(ERIN, book, 99, None, True)
    await services.remove_contact(ERIN, book, 1)
    with pytest.raises(services.AlertsNotFoundError):
        await services.remove_contact(ERIN, book, 1)


async def test_a_test_page_reaches_every_enabled_contact() -> None:
    book = FakeOnCallBook(CONTACTS)
    result = await services.test_page(ERIN, book, book, OFFLINE, BASE, NOW, "test:9")
    assert result == {"queued": 3, "previewed": 3}
    assert [(item.channel, item.target, item.dedupe_key) for item in book.enqueued] == [
        ("preview", "email:oncall@northwind.example", "test:9"),
        ("preview", "sms:+14155550100", "test:9"),
        ("preview", "sms:+14155550101", "test:9"),
    ]
    assert book.enqueued[1].payload["renders"]["sms"]["body"].startswith("[Antara] Test page from erin")
    with pytest.raises(services.AlertsError, match="Add an on-call contact"):
        await services.test_page(ERIN, FakeOnCallBook(), FakeOnCallBook(), CONNECTED, BASE, NOW, "test:9")


async def test_the_first_enabled_phone_is_used_for_sms_connection_tests() -> None:
    assert await services.first_phone(FakeOnCallBook(CONTACTS)) == "+14155550100"
    assert await services.first_phone(FakeOnCallBook(CONTACTS[:1])) == ""
