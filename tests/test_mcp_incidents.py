import copy
from typing import Any

from api import services as desk
from api.mcp import services
from api.ops import services as operations
from common.models import IncidentResult, UserContext

ALICE = UserContext("alice", ["employees"])
ERIN = UserContext("erin", ["employees", "operators"])
VPN = "7f3e2a10-0000-4000-8000-000000000001"
WIFI = "7f3e9999-0000-4000-8000-000000000002"


def incident(incident_id: str, title: str, system: str) -> dict[str, Any]:
    return {
        "incident_id": incident_id,
        "title": title,
        "system": system,
        "status": "OPEN",
        "reporters": 2,
        "opened": "2026-12-09T11:00:00+00:00",
        "updated": "2026-12-09T11:05:00+00:00",
        "reports": [{"reporter_id": "alice", "text": "VPN is down", "at": "", "report_id": "r1"}],
        "updates": [],
    }


class Board:
    def __init__(self) -> None:
        self.rows = {VPN: incident(VPN, "VPN is down", "vpn"), WIFI: incident(WIFI, "Wi-Fi drops", "wifi")}
        self.recorded: list[tuple[str, str, dict]] = []

    async def incident(self, incident_id: str) -> dict[str, Any] | None:
        return copy.deepcopy(self.rows.get(incident_id))

    async def add_update(self, incident_id: str, author_id: str, kind: str, text: str, status: str) -> None:
        self.rows[incident_id]["updates"].append({"author_id": author_id, "kind": kind, "text": text, "at": ""})
        self.rows[incident_id]["status"] = status

    async def record(self, kind: str, actor_id: str, detail: dict) -> None:
        self.recorded.append((kind, actor_id, detail))

    async def reported_by(self, reporter_id: str, limit: int) -> list[dict[str, Any]]:
        latest = {"kind": "update", "text": "Failover in progress", "at": "2026-12-09T11:05:00"}
        mine = [{**self.rows[VPN], "latest": latest}, {**self.rows[WIFI], "latest": None}]
        return mine if reporter_id == "alice" else []


class Incidents:
    def __init__(self) -> None:
        self.board = Board()
        self.result: IncidentResult | None = IncidentResult(VPN, "VPN is down", False, 3, "vpn", "Failover underway")
        self.reported: list[tuple[str, str]] = []

    async def my_incidents(self, actor: UserContext) -> list[dict[str, Any]]:
        return await desk.incidents_for(actor, self.board)

    async def open_incidents(self) -> list[dict[str, Any]]:
        return [row for row in self.board.rows.values() if row["status"] == "OPEN"]

    async def incident(self, incident_id: str) -> dict[str, Any]:
        return await operations.incident_detail(incident_id, self.board)

    async def report_incident(self, actor: UserContext, text: str) -> IncidentResult | None:
        self.reported.append((actor.user_id, text))
        return self.result

    async def update_incident(self, actor: UserContext, incident_id: str, text: str, resolve: bool) -> dict:
        return await operations.update_incident(incident_id, text, resolve, self.board, self.board, actor.user_id)


async def call(name: str, arguments: dict, actor: UserContext, ops: Any = None) -> dict:
    message = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": name, "arguments": arguments}}
    return (await services.handle(message, actor, ops or Incidents()))["result"]


def text(result: dict) -> str:
    return result["content"][0]["text"]


async def test_reporters_see_their_incidents_with_the_latest_update() -> None:
    assert text(await call("list_incidents", {}, ALICE)) == (
        "Incidents you reported:\n"
        "- INC-00000001: VPN is down (open). Latest: Failover in progress\n"
        "- INC-00000002: Wi-Fi drops (open)"
    )
    assert text(await call("list_incidents", {"scope": "mine"}, ERIN)) == "You have not reported any incidents."
    assert text(await call("list_incidents", {"scope": "later"}, ERIN)) == "Which incidents: mine or open?"


async def test_only_operators_see_every_open_incident() -> None:
    refused = await call("list_incidents", {"scope": "open"}, ALICE)
    assert (refused["isError"], text(refused)) == (True, "Only operators see every incident and post updates")
    ops = Incidents()
    assert text(await call("list_incidents", {"scope": "OPEN"}, ERIN, ops)) == (
        "2 incidents are open:\n"
        "- INC-00000001: VPN is down (vpn), 2 reporters\n"
        "- INC-00000002: Wi-Fi drops (wifi), 2 reporters"
    )
    ops.board.rows.clear()
    assert text(await call("list_incidents", {"scope": "open"}, ERIN, ops)) == "0 incidents are open."


async def test_a_report_joins_the_matching_incident_and_says_so() -> None:
    ops = Incidents()
    joined = await call("report_incident", {"text": "  VPN will not connect  "}, ALICE, ops)
    assert ops.reported == [("alice", "VPN will not connect")]
    assert text(joined) == (
        "This matches incident INC-00000001 (VPN is down), which 2 other people have reported. "
        "Latest from the service desk: Failover underway"
    )
    assert joined["structuredContent"]["incident_id"] == VPN
    ops.result = None
    pending = await call("report_incident", {"text": "VPN will not connect"}, ALICE, ops)
    assert text(pending) == "Your report is being filed; list_incidents shows it in a moment."
    blank = await call("report_incident", {"text": " "}, ALICE, ops)
    assert text(blank) == "Before I do that I need: text (what happened)."


async def test_operators_read_and_update_incidents_by_reference() -> None:
    ops = Incidents()
    shown = await call("get_incident", {"incident": "INC-00000001"}, ERIN, ops)
    assert text(shown) == (
        "INC-00000001: VPN is down\nStatus: open. System: vpn. 2 people reported it.\nReports:\n- alice: VPN is down"
    )
    posted = await call("update_incident", {"incident": "7f3e2a10", "text": "Failover started"}, ERIN, ops)
    assert text(posted) == "Posted an update on INC-00000001. Its reporters see it in their requests."
    assert ops.board.recorded[-1][:2] == ("incident.updated", "erin")
    assert "Updates:\n- erin: Failover started" in text(await call("get_incident", {"incident": VPN}, ERIN, ops))
    closed = await call("update_incident", {"incident": VPN, "text": "Back up", "resolve": True}, ERIN, ops)
    assert text(closed) == "Resolved INC-00000001. Its reporters see it in their requests."
    again = await call("update_incident", {"incident": VPN, "text": "Still fine", "resolve": True}, ERIN, ops)
    assert (again["isError"], text(again)) == (True, "This incident is already resolved")


async def test_unclear_or_unknown_incidents_get_a_question() -> None:
    vague = await call("get_incident", {"incident": "INC-7f3e"}, ERIN)
    assert text(vague) == "Which incident? INC-00000001, INC-00000002"
    unknown = await call("get_incident", {"incident": "INC-00000000"}, ERIN)
    assert text(unknown) == "I could not find an open incident INC-00000000. list_incidents with scope open shows them."
    gone = await call("get_incident", {"incident": "00000000-0000-4000-8000-000000000000"}, ERIN)
    assert (gone["isError"], text(gone)) == (True, "No such incident")


async def test_seeded_incidents_sharing_a_prefix_each_get_their_own_reference() -> None:
    ops = Incidents()
    first, second = "5eed5eed-0000-4000-8000-0000000000a1", "5eed5eed-0000-4000-8000-0000000000b2"
    ops.board.rows = {first: incident(first, "Mail is slow", "mail"), second: incident(second, "SSO fails", "sso")}
    assert text(await call("list_incidents", {"scope": "open"}, ERIN, ops)) == (
        "2 incidents are open:\n"
        "- INC-000000a1: Mail is slow (mail), 2 reporters\n"
        "- INC-000000b2: SSO fails (sso), 2 reporters"
    )
    shown = await call("get_incident", {"incident": "INC-000000B2"}, ERIN, ops)
    assert text(shown).startswith("INC-000000b2: SSO fails")
    posted = await call("update_incident", {"incident": "000000a1", "text": "Looking"}, ERIN, ops)
    assert text(posted) == "Posted an update on INC-000000a1. Its reporters see it in their requests."


async def test_an_incident_with_no_known_system_does_not_say_none() -> None:
    ops = Incidents()
    ops.board.rows[WIFI]["system"] = None
    listed = text(await call("list_incidents", {"scope": "open"}, ERIN, ops))
    assert "- INC-00000002: Wi-Fi drops, 2 reporters" in listed
    shown = text(await call("get_incident", {"incident": WIFI}, ERIN, ops))
    assert shown.startswith("INC-00000002: Wi-Fi drops\nStatus: open. 2 people reported it.")
    assert "None" not in listed + shown


async def test_only_operators_read_or_update_any_incident() -> None:
    for name in ("get_incident", "update_incident"):
        refused = await call(name, {"incident": VPN, "text": "All good"}, ALICE)
        assert (refused["isError"], text(refused)) == (True, "Only operators see every incident and post updates")
