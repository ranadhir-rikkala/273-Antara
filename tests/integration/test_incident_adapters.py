import pytest

from api.postgres import PostgresIncidentDesk
from tests.integration.conftest import vector

pytestmark = pytest.mark.integration


async def open_incident(db, title: str, reports: list[tuple[str, str, str]]) -> str:
    async with db.connection() as conn:
        row = await (
            await conn.execute(
                "INSERT INTO incidents (title, embedding, system, reporter_count) VALUES (%s, %s::vector, 'vpn', %s) "
                "RETURNING incident_id::text",
                (title, str(vector(1)), len(reports)),
            )
        ).fetchone()
        for report_id, reporter_id, text in reports:
            await conn.execute(
                "INSERT INTO incident_reports (report_id, incident_id, reporter_id, text) VALUES (%s, %s, %s, %s)",
                (report_id, row[0], reporter_id, text),
            )
    return row[0]


async def test_an_incident_is_read_with_its_reports_and_updates_in_order(db) -> None:
    desk = PostgresIncidentDesk(db)
    incident_id = await open_incident(db, "VPN is down", [("r1", "alice", "VPN is down"), ("r2", "bob", "No VPN")])
    await desk.add_update(incident_id, "erin", "update", "Restarting the gateway", "OPEN")
    await desk.add_update(incident_id, "erin", "resolved", "VPN is back", "RESOLVED")
    detail = await desk.incident(incident_id)
    assert detail["title"] == "VPN is down" and detail["system"] == "vpn" and detail["status"] == "RESOLVED"
    assert detail["reporters"] == 2 and [report["reporter_id"] for report in detail["reports"]] == ["alice", "bob"]
    assert [(update["kind"], update["text"]) for update in detail["updates"]] == [
        ("update", "Restarting the gateway"),
        ("resolved", "VPN is back"),
    ]
    assert detail["opened"] and detail["updated"]
    assert await desk.incident("00000000-0000-0000-0000-000000000000") is None


async def test_a_reporter_sees_their_incidents_with_the_latest_update(db) -> None:
    desk = PostgresIncidentDesk(db)
    vpn = await open_incident(db, "VPN is down", [("r1", "alice", "VPN is down"), ("r2", "alice", "still down")])
    await open_incident(db, "Email is down", [("r3", "bob", "Email is down")])
    await desk.add_update(vpn, "erin", "update", "Restarting the gateway", "OPEN")
    await desk.add_update(vpn, "erin", "resolved", "VPN is back", "RESOLVED")
    mine = await desk.reported_by("alice", 5)
    assert [incident["title"] for incident in mine] == ["VPN is down"]
    assert mine[0]["status"] == "RESOLVED" and mine[0]["latest"]["kind"] == "resolved"
    assert mine[0]["latest"]["text"] == "VPN is back" and mine[0]["reported_at"]
    assert (await desk.reported_by("bob", 5))[0]["latest"] is None


async def test_an_operator_opened_incident_can_be_renamed_and_keeps_its_embedding_unless_given_one(db) -> None:
    desk = PostgresIncidentDesk(db)
    key = await desk.open("VPN down in Austin", "vpn", vector(1))
    await desk.edit(key, "VPN down in Austin and Denver", None, None)
    found = await desk.incident(key)
    assert (found["title"], found["system"], found["status"]) == ("VPN down in Austin and Denver", None, "OPEN")
    await desk.edit(key, "VPN down everywhere", "vpn", vector(2))
    async with db.connection() as conn:
        row = await (
            await conn.execute("SELECT system, embedding::text FROM incidents WHERE incident_id::text = %s", (key,))
        ).fetchone()
    assert row[0] == "vpn" and row[1].startswith("[0,0,1")
