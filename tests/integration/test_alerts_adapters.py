from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest

from api.alerts.models import Signal
from api.alerts.postgres import PostgresAlertDesk, PostgresOnCallBook
from notify.models import Delivery
from notify.postgres import PostgresDeliveryQueue

pytestmark = pytest.mark.integration

NOW = datetime(2026, 12, 9, 10, 0, tzinfo=UTC)


def signal(fingerprint: str = "fp-agent", status: str = "firing") -> Signal:
    return Signal(
        fingerprint=fingerprint,
        name="Queue backlog high",
        status=status,
        severity="critical",
        starts_at=NOW - timedelta(minutes=5),
        rule_id="019a",
        summary="agent queue has 140 waiting tasks",
        description="Workers are not keeping up",
        system="queues",
        source_url="http://signoz:8080/alerts/edit?ruleId=019a",
        labels={"alertname": "Queue backlog high", "queue": "agent"},
    )


async def test_alerts_are_stored_found_by_fingerprint_saved_and_read_back_with_a_timeline(db) -> None:
    desk = PostgresAlertDesk(db)
    async with desk.begin() as workspace:
        alert = await workspace.insert(signal(), NOW)
        assert await workspace.find("fp-agent") == alert
        assert await workspace.find("fp-other") is None
        await workspace.event(alert.alert_id, "fired", "signoz", "agent queue has 140 waiting tasks")
    assert (alert.status, alert.fire_count, alert.fired_at, alert.labels["queue"]) == ("firing", 1, NOW, "agent")
    changed = replace(
        alert,
        status="resolved",
        ends_at=NOW + timedelta(minutes=3),
        acked_by="erin",
        acked_at=NOW + timedelta(minutes=1),
        assignee="dave",
        silenced_until=NOW + timedelta(hours=1),
        silenced_by="erin",
        fire_count=2,
        last_seen_at=NOW + timedelta(minutes=3),
    )
    async with desk.begin() as workspace:
        await workspace.save(changed)
        assert await workspace.get(alert.alert_id) == changed
        assert await workspace.get(alert.alert_id + 100) is None
        await workspace.event(alert.alert_id, "acknowledged", "erin", "Acknowledged")
    assert await desk.alert(alert.alert_id) == changed
    assert await desk.alert(alert.alert_id + 100) is None
    events = await desk.events(alert.alert_id)
    assert [(event.kind, event.actor) for event in events] == [("fired", "signoz"), ("acknowledged", "erin")]
    assert events[0].at.tzinfo is not None


async def test_recent_keeps_firing_alerts_and_what_changed_inside_the_window(db) -> None:
    desk = PostgresAlertDesk(db)
    async with desk.begin() as workspace:
        firing = await workspace.insert(signal("fp-old"), NOW - timedelta(days=30))
        old = await workspace.insert(signal("fp-gone", "resolved"), NOW - timedelta(days=30))
        fresh = await workspace.insert(signal("fp-new", "resolved"), NOW)
    found = {alert.alert_id for alert in await desk.recent(NOW - timedelta(days=7), 10)}
    assert found == {firing.alert_id, fresh.alert_id}
    assert old.alert_id not in found
    assert len(await desk.recent(NOW - timedelta(days=7), 1)) == 1


async def test_a_rolled_back_batch_leaves_nothing_behind(db) -> None:
    desk = PostgresAlertDesk(db)
    with pytest.raises(RuntimeError):
        async with desk.begin() as workspace:
            await workspace.insert(signal(), NOW)
            raise RuntimeError("crash mid-batch")
    async with desk.begin() as workspace:
        assert await workspace.find("fp-agent") is None


async def test_pages_land_in_the_delivery_queue_once_per_contact_and_key(db) -> None:
    desk = PostgresAlertDesk(db)
    page = Delivery("sms", "+14155550100", "alert:1:1:fired", "alert", "Critical: Queue", {"to": "+1", "body": "x"})
    async with desk.begin() as workspace:
        assert await workspace.enqueue([page, page]) == 1
    [claimed] = await PostgresDeliveryQueue(db).claim("notifier-a", 10, 60, 8)
    assert (claimed.channel, claimed.target, claimed.payload["body"]) == ("sms", "+14155550100", "x")


async def test_incidents_are_opened_without_an_embedding_found_by_system_and_audited(db) -> None:
    desk = PostgresAlertDesk(db)
    async with desk.begin() as workspace:
        assert await workspace.open_incident_for("queues") is None
        incident_id = await workspace.open_incident("Queue backlog high: agent queue", "queues")
        assert await workspace.open_incident_for("queues") == incident_id
        assert await workspace.incident_is_open(incident_id) is True
        assert await workspace.incident_is_open("00000000-0000-0000-0000-000000000000") is False
        await workspace.audit("erin", "incident.opened", {"incident_id": incident_id, "alert_id": 1})
    async with db.connection() as conn:
        row = await (
            await conn.execute(
                "SELECT title, system, status, embedding FROM incidents WHERE incident_id = %s", (incident_id,)
            )
        ).fetchone()
        audit = await (await conn.execute("SELECT actor_id, action, detail FROM audit_log")).fetchall()
        await conn.execute("UPDATE incidents SET status = 'RESOLVED' WHERE incident_id = %s", (incident_id,))
    assert row == ("Queue backlog high: agent queue", "queues", "OPEN", None)
    assert audit == [("erin", "incident.opened", {"incident_id": incident_id, "alert_id": 1})]
    async with desk.begin() as workspace:
        assert await workspace.incident_is_open(incident_id) is False
        assert await workspace.open_incident_for("queues") is None


async def test_an_alert_links_to_an_incident(db) -> None:
    desk = PostgresAlertDesk(db)
    async with desk.begin() as workspace:
        alert = await workspace.insert(signal(), NOW)
        incident_id = await workspace.open_incident("Queue backlog high", "queues")
        await workspace.save(replace(alert, incident_id=incident_id))
    assert (await desk.alert(alert.alert_id)).incident_id == incident_id


async def test_on_call_contacts_are_added_once_changed_removed_and_paged(db) -> None:
    book = PostgresOnCallBook(db)
    phone = await book.add("sms", "+14155550100", "Erin", "critical", "erin")
    email = await book.add("email", "oncall@northwind.example", "", "warning", "erin")
    assert await book.add("sms", "+14155550100", "again", "info", "erin") is None
    assert (phone.channel, phone.target, phone.label, phone.min_severity, phone.enabled) == (
        "sms",
        "+14155550100",
        "Erin",
        "critical",
        True,
    )
    assert [contact.contact_id for contact in await book.contacts()] == [phone.contact_id, email.contact_id]
    changed = await book.change(phone.contact_id, "error", False)
    assert (changed.min_severity, changed.enabled) == ("error", False)
    kept = await book.change(phone.contact_id, None, None)
    assert (kept.min_severity, kept.enabled) == ("error", False)
    assert await book.change(9999, "info", True) is None
    assert await book.remove(email.contact_id) is True
    assert await book.remove(email.contact_id) is False
    test = Delivery("preview", "sms:+14155550100", "test:1", "alert", "Test page", {"intent": "sms", "renders": {}})
    assert await book.enqueue([test]) == 1
