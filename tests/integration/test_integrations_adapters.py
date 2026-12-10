import pytest

from api.integrations.postgres import PostgresContacts, PostgresDeliveryLog, PostgresDispatchers, PostgresPreferences
from notify.models import Delivery
from notify.postgres import PostgresDeliveryQueue, PostgresReplicas

pytestmark = pytest.mark.integration


def delivery(key: str, channel: str = "slack", target: str = "#ops") -> Delivery:
    payload = {"intent": "room", "renders": {}} if channel == "preview" else {"text": key}
    return Delivery(channel, target, key, "incident", f"Title {key}", payload)


async def test_the_log_lists_filters_counts_and_redrives_deliveries(db) -> None:
    log, queue = PostgresDeliveryLog(db), PostgresDeliveryQueue(db)
    first = await log.enqueue(delivery("k1"))
    second = await log.enqueue(delivery("k2", "email", "dave@northwind.example"))
    third = await log.enqueue(delivery("k3", "preview", "#ops"))
    claimed = {item.delivery_id for item in await queue.claim("notifier-a", 10, 60, 8)}
    assert claimed == {first, second, third}
    await queue.sent(first, "notifier-a", {"ts": "1"})
    await queue.fail(second, "notifier-a", "The mail server answered 554")
    await queue.retry(third, "notifier-a", 3600, "HTTP 503")
    rows = await log.recent(None, None, 10)
    assert [row["delivery_id"] for row in rows] == [third, second, first]
    newest = rows[0]
    assert (newest["status"], newest["attempts"], newest["last_error"], newest["claimed_by"]) == (
        "PENDING",
        1,
        "HTTP 503",
        "notifier-a",
    )
    assert newest["in_flight"] is False and newest["created_at"].endswith("+00:00")
    assert [row["delivery_id"] for row in await log.recent("FAILED", None, 10)] == [second]
    assert [row["delivery_id"] for row in await log.recent(None, "slack", 10)] == [first]
    stats = await log.stats(24)
    assert stats["slack"]["SENT"] == 1 and stats["slack"]["last_sent_at"]
    assert stats["email"] == {"FAILED": 1, "last_error": "The mail server answered 554"}
    assert stats["preview"] == {"PENDING": 1, "last_error": "HTTP 503"}
    [preview] = await log.previews(10)
    assert (preview["delivery_id"], preview["payload"]["intent"], preview["title"]) == (third, "room", "Title k3")
    assert await log.redrive(first) is False
    assert await log.redrive(second) is True
    again = await log.recent("PENDING", "email", 10)
    assert [(row["delivery_id"], row["attempts"]) for row in again] == [(second, 0)]


async def test_only_replicas_seen_recently_count_as_live(db) -> None:
    await PostgresReplicas(db).beat("notifier-a", "node-1", {"slack": {"configured": True}})
    await PostgresReplicas(db).beat("notifier-old", "node-2", {})
    async with db.connection() as conn:
        await conn.execute(
            "UPDATE notifier_replicas SET last_seen = now() - interval '5 minutes' WHERE replica_id = 'notifier-old'"
        )
    [live] = await PostgresDispatchers(db).live(30)
    assert (live["replica_id"], live["host"], live["channels"]) == (
        "notifier-a",
        "node-1",
        {"slack": {"configured": True}},
    )
    assert live["last_seen"].endswith("+00:00")


async def test_preferences_are_saved_per_person_and_overwritten(db) -> None:
    store = PostgresPreferences(db)
    await store.put("t-pref", [("incident", "chat", False), ("access_update", "email", True)])
    await store.put("t-pref", [("incident", "chat", True)])
    assert await store.get("t-pref") == {("incident", "chat"): True, ("access_update", "email"): True}
    assert await store.get("t-nobody") == {}
    async with db.connection() as conn:
        await conn.execute("DELETE FROM notification_preferences WHERE user_id = 't-pref'")


async def test_people_have_a_northwind_address_from_the_directory(db) -> None:
    contacts = PostgresContacts(db)
    dave = await contacts.contact("dave")
    assert (dave.display_name, dave.email, dave.active) == ("Dave Okafor", "dave@northwind.example", True)
    assert await contacts.contact("t-nobody") is None
