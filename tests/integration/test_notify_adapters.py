import asyncio
import os
from collections import Counter
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import pytest
from psycopg_pool import AsyncConnectionPool

from common.notifications import PostgresNotifier
from notify import services
from notify.models import ChannelReceipt, ChannelStatus, Notice, Outgoing
from notify.postgres import PostgresDeliveryQueue, PostgresOutbox, PostgresOutboxBatch, PostgresReplicas

pytestmark = pytest.mark.integration

BASE = "https://antara.example"
SLACK_ROOMS = ChannelStatus(slack_rooms=frozenset({"security", "ops", "people"}))
PEOPLE = (("t-lead1", ["t-leads"]), ("t-lead2", ["t-leads"]), ("t-ann", ["t-staff"]))


@pytest.fixture
async def people(db):
    async with db.connection() as conn:
        for user_id, groups in PEOPLE:
            await conn.execute(
                "INSERT INTO directory_users (user_id, display_name, groups, email) VALUES (%s, %s, %s, %s) "
                "ON CONFLICT (user_id) DO NOTHING",
                (user_id, user_id.title(), groups, f"{user_id}@northwind.example"),
            )
    yield db
    async with db.connection() as conn:
        await conn.execute("DELETE FROM directory_users WHERE user_id LIKE 't-%'")


class Watching(PostgresOutbox):
    def __init__(self, pool: AsyncConnectionPool, seen: list[int]) -> None:
        super().__init__(pool)
        self.seen = seen

    @asynccontextmanager
    async def begin(self) -> AsyncIterator[PostgresOutboxBatch]:
        async with PostgresOutbox.begin(self) as batch:
            claim = batch.claim

            async def watched(limit: int) -> list[Notice]:
                notices = await claim(limit)
                self.seen.extend(notice.notification_id for notice in notices)
                await asyncio.sleep(0.01)
                return notices

            batch.claim = watched
            yield batch


async def second_pool() -> AsyncConnectionPool:
    pool = AsyncConnectionPool(os.environ["DATABASE_URL"], open=False, min_size=1, max_size=4)
    await pool.open()
    return pool


async def rows(db, sql: str, *args) -> list[tuple]:
    async with db.connection() as conn:
        return await (await conn.execute(sql, args)).fetchall()


async def test_a_group_escalation_fans_out_to_each_person_and_once_to_the_room(people) -> None:
    await PostgresNotifier(people).notify_group("t-leads", "approval", "Escalated: x", "Decide it", "#approvals")
    await PostgresNotifier(people).notify(("t-ann",), "digest", "Weekly", "", "")
    assert await services.fan_out(PostgresOutbox(people), SLACK_ROOMS, BASE, 50) == 3
    found = await rows(people, "SELECT channel, target, category, status FROM deliveries ORDER BY channel, target")
    assert found == [
        ("preview", "dm:t-lead1@northwind.example", "security_escalation", "PENDING"),
        ("preview", "dm:t-lead2@northwind.example", "security_escalation", "PENDING"),
        ("preview", "email:t-lead1@northwind.example", "security_escalation", "PENDING"),
        ("preview", "email:t-lead2@northwind.example", "security_escalation", "PENDING"),
        ("slack", "#security", "security_escalation", "PENDING"),
    ]
    [(payload,)] = await rows(people, "SELECT payload FROM deliveries WHERE channel = 'slack'")
    assert payload["blocks"][2]["elements"][0]["url"] == f"{BASE}/#approvals"
    assert await rows(people, "SELECT count(*) FROM notifications WHERE fanned_out_at IS NULL") == [(0,)]
    assert await services.fan_out(PostgresOutbox(people), SLACK_ROOMS, BASE, 50) == 0


async def test_preferences_switch_channels_off_for_a_person(people) -> None:
    async with people.connection() as conn:
        await conn.execute(
            "INSERT INTO notification_preferences (user_id, category, channel, enabled) VALUES "
            "('t-ann', 'approval_waiting', 'email', false)"
        )
    await PostgresNotifier(people).notify(("t-ann",), "approval", "Bob asks for VPN", "", "#approvals")
    await services.fan_out(PostgresOutbox(people), ChannelStatus(), BASE, 50)
    assert await rows(people, "SELECT channel, target FROM deliveries") == [("preview", "dm:t-ann@northwind.example")]


async def test_two_dispatchers_fanning_out_at_once_never_claim_the_same_notification(people) -> None:
    for number in range(60):
        await PostgresNotifier(people).notify(("t-ann",), "approval", f"Request {number}", "", "#approvals")
    other = await second_pool()
    claimed: dict[str, list[int]] = {"a": [], "b": []}

    async def drain(outbox: PostgresOutbox) -> None:
        while await services.fan_out(outbox, ChannelStatus(), BASE, 5):
            pass

    try:
        await asyncio.gather(drain(Watching(people, claimed["a"])), drain(Watching(other, claimed["b"])))
    finally:
        await other.close()
    assert claimed["a"] and claimed["b"]
    assert not set(claimed["a"]) & set(claimed["b"])
    assert len(claimed["a"]) + len(claimed["b"]) == 60
    assert await rows(people, "SELECT count(*), count(DISTINCT notification_id) FROM deliveries") == [(120, 60)]


async def add_deliveries(db, count: int) -> None:
    async with db.connection() as conn:
        for number in range(count):
            await conn.execute(
                "INSERT INTO deliveries (dedupe_key, channel, target, category, title, payload) "
                "VALUES (%s, 'slack', '#ops', 'incident', 'Down', '{}')",
                (f"t:{number}",),
            )


class Recording:
    def __init__(self, sent: list[tuple[str, int]], name: str) -> None:
        self.sent, self.name = sent, name

    async def send(self, message: Outgoing) -> ChannelReceipt:
        await asyncio.sleep(0.005)
        self.sent.append((self.name, message.delivery_id))
        return ChannelReceipt({"by": self.name})


async def test_two_dispatchers_sending_at_once_never_send_a_delivery_twice(db) -> None:
    await add_deliveries(db, 80)
    other = await second_pool()
    sent: list[tuple[str, int]] = []
    policy = services.RetryPolicy()

    async def drain(pool: AsyncConnectionPool, name: str) -> None:
        queue, slack = PostgresDeliveryQueue(pool), Recording(sent, name)
        while await services.send_due(queue, {"slack": slack}, policy, name, 60, 5, lambda: 0.5):
            pass

    try:
        await asyncio.gather(drain(db, "notifier-a"), drain(other, "notifier-b"))
    finally:
        await other.close()
    ids = [delivery_id for _, delivery_id in sent]
    assert len(ids) == len(set(ids)) == 80
    assert set(Counter(name for name, _ in sent)) == {"notifier-a", "notifier-b"}
    summary = "SELECT status, count(*), max(attempts), bool_and(sent_at IS NOT NULL) FROM deliveries GROUP BY 1"
    assert await rows(db, summary) == [("SENT", 80, 1, True)]
    by_replica = await rows(db, "SELECT claimed_by, receipt->>'by' FROM deliveries")
    assert all(claimed == by for claimed, by in by_replica)


async def test_a_lease_that_runs_out_lets_another_replica_take_over_and_fences_the_first(db) -> None:
    await add_deliveries(db, 1)
    queue = PostgresDeliveryQueue(db)
    [first] = await queue.claim("notifier-a", 10, 0.2, 8)
    assert await queue.claim("notifier-b", 10, 60, 8) == []
    await asyncio.sleep(0.3)
    [second] = await queue.claim("notifier-b", 10, 60, 8)
    assert (first.delivery_id, first.attempts, second.attempts) == (second.delivery_id, 1, 2)
    assert await queue.sent(first.delivery_id, "notifier-a", {}) is False
    assert await queue.sent(second.delivery_id, "notifier-b", {"ok": True}) is True
    assert await rows(db, "SELECT status, claimed_by, receipt FROM deliveries") == [
        ("SENT", "notifier-b", {"ok": True})
    ]


async def test_retries_wait_their_turn_and_the_last_one_lands_in_the_dead_letter_state(db) -> None:
    await add_deliveries(db, 3)
    queue = PostgresDeliveryQueue(db)
    first, second, third = await queue.claim("a", 10, 60, 2)
    assert await queue.retry(first.delivery_id, "a", 3600, "HTTP 503") is True
    assert await queue.fail(second.delivery_id, "a", "invalid_payload") is True
    assert await queue.skip(third.delivery_id, "a", "users_not_found") is True
    assert await queue.claim("a", 10, 60, 2) == []
    async with db.connection() as conn:
        await conn.execute("UPDATE deliveries SET next_attempt_at = now() WHERE delivery_id = %s", (first.delivery_id,))
    [again] = await queue.claim("a", 10, 0.1, 2)
    assert again.attempts == 2
    await asyncio.sleep(0.2)
    assert await queue.claim("a", 10, 60, 2) == []
    assert await rows(db, "SELECT status, last_error FROM deliveries ORDER BY delivery_id") == [
        ("FAILED", "Gave up: the last attempt never reported back before its lease ran out"),
        ("FAILED", "invalid_payload"),
        ("SKIPPED", "users_not_found"),
    ]


async def test_each_replica_keeps_one_heartbeat_row(db) -> None:
    replicas = PostgresReplicas(db)
    await replicas.beat("notifier-a", "node-1", {"slack": {"configured": False}})
    await replicas.beat("notifier-a", "node-2", {"slack": {"configured": True}})
    assert await rows(db, "SELECT replica_id, host, channels FROM notifier_replicas") == [
        ("notifier-a", "node-2", {"slack": {"configured": True}})
    ]
