import pytest

from api.postgres import PostgresAccessHoldings, PostgresRequestLog

pytestmark = pytest.mark.integration


async def test_a_requester_reads_their_own_tickets_newest_first(db) -> None:
    async with db.connection() as conn:
        await conn.execute(
            "INSERT INTO tickets (title, description, requester_id, created_at) VALUES "
            "('Dock', 'no monitors', 'alice', now() - interval '1 day'), "
            "('Mouse', 'broken', 'alice', now()), ('Printer', 'jam', 'bob', now())"
        )
        await conn.execute(
            "INSERT INTO ticket_comments (ticket_id, author_id, text) SELECT ticket_id, 'sam', text FROM tickets, "
            "(VALUES ('first reply'), ('latest reply')) AS replies(text) WHERE title = 'Dock'"
        )
        await conn.execute(
            "UPDATE ticket_comments SET created_at = now() + interval '1 minute' WHERE text = 'latest reply'"
        )
        await conn.execute("UPDATE tickets SET assignee_id = 'sam', status = 'IN_PROGRESS' WHERE title = 'Dock'")
    tickets = await PostgresRequestLog(db).tickets_of("alice", 5)
    assert [ticket["title"] for ticket in tickets] == ["Mouse", "Dock"]
    assert tickets[0]["status"] == "OPEN" and len(tickets[0]["ticket_id"]) == 36
    assert tickets[0]["created_at"].tzinfo is not None and tickets[0]["latest_reply"] is None
    dock = tickets[1]
    assert (dock["status"], dock["assignee_id"], dock["latest_reply"]) == ("IN_PROGRESS", "sam", "latest reply")
    assert (tickets[0]["latest_reply_by"], dock["latest_reply_by"]) == (None, "sam")
    assert (tickets[0]["assignee_name"], dock["assignee_name"]) == (None, "Sam Diaz")
    assert dock["updated_at"].tzinfo is not None


async def test_access_requests_come_with_the_grant_they_produced(db) -> None:
    async with db.connection() as conn:
        await conn.execute(
            "INSERT INTO approvals (approval_key, run_id, requester_id, system, role, reason, status, decided_by, "
            "decided_at) VALUES "
            "('k1', 'run-1', 'alice', 'prod db', 'read', 'Q4', 'GRANTED', 'carol', now()), "
            "('k2', 'run-2', 'alice', 'Jira', 'write', '', 'PENDING', NULL, NULL), "
            "('k3', 'run-3', 'bob', 'jira', 'read', '', 'PENDING', NULL, NULL)"
        )
        await conn.execute(
            "INSERT INTO access_grants (run_id, requester_id, system, role, expires_at) "
            "VALUES ('run-1', 'alice', 'prod db', 'read', now() + interval '14 days')"
        )
        await conn.execute("UPDATE approvals SET resource_id = 'jira' WHERE approval_key = 'k2'")
    rows = await PostgresRequestLog(db).access_of("alice", 5)
    assert {row["system"] for row in rows} == {"prod db", "Jira"}
    granted = next(row for row in rows if row["system"] == "prod db")
    assert (granted["status"], granted["decided_by"], granted["reason"]) == ("GRANTED", "carol", "Q4")
    assert granted["expires_at"] > granted["decided_at"] and granted["revoked_at"] is None
    assert granted["decision_note"] is None
    pending = next(row for row in rows if row["system"] == "Jira")
    assert (pending["resource_id"], granted["resource_id"]) == ("jira", None)
    assert pending["expires_at"] is None and pending["escalated"] is False and pending["decided_at"] is None


async def test_live_holdings_on_a_system_ignore_case_and_skip_ended_or_revoked_grants(db) -> None:
    async with db.connection() as conn:
        await conn.execute(
            "INSERT INTO access_grants (run_id, requester_id, system, role, expires_at, revoked_at) VALUES "
            "('r1', 'alice', 'Corporate VPN', 'read', now() + interval '1 day', NULL), "
            "('r2', 'fay', 'corporate vpn', 'write', NULL, NULL), "
            "('r3', 'bob', 'Corporate VPN', 'read', now() - interval '1 day', NULL), "
            "('r4', 'gus', 'Corporate VPN', 'read', now() + interval '1 day', now()), "
            "('r5', 'hal', 'Jira', 'read', NULL, NULL)"
        )
    held = await PostgresAccessHoldings(db).live_on(["corporate vpn"])
    assert sorted((row["user_id"], row["role"], row["expires_at"] is None) for row in held) == [
        ("alice", "read", False),
        ("fay", "write", True),
    ]
