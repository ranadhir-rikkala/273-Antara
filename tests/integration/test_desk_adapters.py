import pytest

from api.postgres import PostgresTicketDesk

pytestmark = pytest.mark.integration


async def ticket(db, title: str, requester: str = "alice", status: str = "OPEN", priority: str = "medium") -> str:
    async with db.connection() as conn:
        row = await (
            await conn.execute(
                "INSERT INTO tickets (title, description, priority, status, requester_id) "
                "VALUES (%s, 'details', %s, %s, %s) RETURNING ticket_id::text",
                (title, priority, status, requester),
            )
        ).fetchone()
    return row[0]


async def test_the_queue_lists_open_tickets_oldest_first_and_filters_by_assignee(db) -> None:
    desk = PostgresTicketDesk(db)
    first, second = await ticket(db, "Dock"), await ticket(db, "Mouse")
    await ticket(db, "Printer", status="RESOLVED")
    assert [row["title"] for row in await desk.tickets(open_only=True, assignee_id=None, limit=10)] == ["Dock", "Mouse"]
    assert len(await desk.tickets(open_only=False, assignee_id=None, limit=10)) == 3
    await desk.assign(second, "sam")
    mine = await desk.tickets(open_only=True, assignee_id="sam", limit=10)
    assert [(row["ticket_id"], row["assignee_id"], row["status"]) for row in mine] == [(second, "sam", "IN_PROGRESS")]
    assert mine[0]["created_at"].tzinfo is not None and mine[0]["requester_id"] == "alice"
    assert first != second


async def test_a_ticket_reads_back_with_its_comments_in_order(db) -> None:
    desk = PostgresTicketDesk(db)
    ticket_id = await ticket(db, "Dock")
    assert await desk.ticket("00000000-0000-0000-0000-000000000000") is None
    await desk.comment(ticket_id, "sam", "Try the left port.", None)
    await desk.comment(ticket_id, "sam", "Replaced the dock.", "RESOLVED")
    found = await desk.ticket(ticket_id)
    assert (found["title"], found["description"], found["status"]) == ("Dock", "details", "RESOLVED")
    assert [(c["author_id"], c["text"]) for c in found["comments"]] == [
        ("sam", "Try the left port."),
        ("sam", "Replaced the dock."),
    ]
    assert found["updated_at"] >= found["created_at"]


async def test_a_handoff_opens_one_ticket_per_answer_however_often_it_is_asked(db) -> None:
    desk = PostgresTicketDesk(db)
    first = await desk.handoff("run-1", "alice", "Help with: VPN", "question and answer", "medium")
    again = await desk.handoff("run-1", "alice", "Help with: VPN", "question and answer", "medium")
    other = await desk.handoff("run-2", "alice", "Help with: Wi-Fi", "question and answer", "medium")
    assert first == again != other
    assert [row["title"] for row in await desk.tickets(open_only=True, assignee_id=None, limit=10)] == [
        "Help with: VPN",
        "Help with: Wi-Fi",
    ]


async def test_a_requester_opens_a_ticket_and_the_desk_changes_its_priority_and_status(db) -> None:
    desk = PostgresTicketDesk(db)
    ticket_id = await desk.open("alice", "Dock", "No monitors", "low")
    await desk.set_fields(ticket_id, "high", None)
    found = await desk.ticket(ticket_id)
    assert (found["title"], found["priority"], found["status"], found["requester_id"]) == (
        "Dock",
        "high",
        "OPEN",
        "alice",
    )
    await desk.set_fields(ticket_id, None, "RESOLVED")
    assert (await desk.ticket(ticket_id))["priority"] == "high"
