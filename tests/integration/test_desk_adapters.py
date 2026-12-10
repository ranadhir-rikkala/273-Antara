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


async def test_the_full_queue_puts_open_tickets_first_then_the_newest_resolved_ones(db) -> None:
    desk = PostgresTicketDesk(db)
    for title, status in (
        ("Old fixed", "RESOLVED"),
        ("Waiting", "OPEN"),
        ("New fixed", "RESOLVED"),
        ("Newest", "OPEN"),
        ("Just fixed", "RESOLVED"),
    ):
        await ticket(db, title, status=status)
    everything = await desk.tickets(open_only=False, assignee_id=None, limit=4)
    assert [row["title"] for row in everything] == ["Waiting", "Newest", "Just fixed", "New fixed"]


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


async def test_the_queue_leaves_out_tickets_from_eval_and_warm_accounts(db) -> None:
    await ticket(db, "Dock")
    await ticket(db, "Laptop Screen Lock Issue", requester="eval-alice")
    await ticket(db, "Printer", requester="warm-bob")
    rows = await PostgresTicketDesk(db).tickets(open_only=False, assignee_id=None, limit=10)
    assert [row["title"] for row in rows] == ["Dock"]


async def test_a_short_reference_finds_tickets_by_the_start_or_end_of_their_id(db) -> None:
    desk = PostgresTicketDesk(db)
    mine = await ticket(db, "Dock")
    theirs = await ticket(db, "Mouse", requester="bob")
    async with db.connection() as conn:
        await conn.execute(
            "INSERT INTO tickets (ticket_id, title, description, priority, requester_id) "
            "VALUES ('5eed5eed-0000-4000-8000-00000000beef', 'Printer', 'details', 'low', 'alice')"
        )
    assert await desk.matching(mine[:8], None, 10) == [mine]
    assert await desk.matching(mine[:8].upper(), "alice", 10) == [mine]
    assert await desk.matching(theirs[:8], "alice", 10) == []
    assert await desk.matching(theirs[:8], "bob", 10) == [theirs]
    assert await desk.matching("0000beef", "alice", 10) == ["5eed5eed-0000-4000-8000-00000000beef"]
    assert await desk.matching("%", None, 10) == []
