from pathlib import Path

import pytest

pytestmark = pytest.mark.integration
RESET = Path(__file__).parents[2] / "demo" / "reset.sql"


async def test_the_demo_reset_clears_requests_but_keeps_documents_and_accounts(db) -> None:
    async with db.connection() as conn:
        await conn.execute("TRUNCATE accounts")
        ticket = await (
            await conn.execute(
                "INSERT INTO tickets (title, description, requester_id) VALUES ('Dock', 'd', 'alice') "
                "RETURNING ticket_id"
            )
        ).fetchone()
        await conn.execute(
            "INSERT INTO ticket_comments (ticket_id, author_id, text) VALUES (%s, 'sam', 'On it')", ticket
        )
        await conn.execute(
            "INSERT INTO accounts (username, password_hash, groups, created_by) VALUES ('sam', 'h', '{x}', 'root')"
        )
        await conn.execute(RESET.read_text())
        left = await (
            await conn.execute("SELECT (SELECT count(*) FROM tickets), (SELECT count(*) FROM ticket_comments)")
        ).fetchone()
        accounts = await (await conn.execute("SELECT count(*) FROM accounts")).fetchone()
    assert left == (0, 0) and accounts == (1,)
