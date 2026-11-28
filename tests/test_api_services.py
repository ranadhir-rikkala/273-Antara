from datetime import UTC, datetime, timedelta

import pytest

from api import services
from common.models import UserContext
from tests.fakes import FakeCatalog, FakeInbox, FakeObjectStore

ALICE = UserContext("alice", ["employees"])
CAROL = UserContext("carol", ["managers", "employees"])
DAVE = UserContext("dave", ["security-leads"])


def test_groups_are_trimmed_and_blanks_dropped() -> None:
    assert services.parse_groups(" employees, ,contractors ") == ["employees", "contractors"]


async def test_upload_stores_the_file_and_registers_the_document() -> None:
    objects, catalog = FakeObjectStore(), FakeCatalog()
    request = await services.register_upload(ALICE, "vpn.md", "text/plain", b"VPN", ["employees"], objects, catalog)
    assert objects.objects[request.object_key] == b"VPN"
    assert request.object_key.endswith("/vpn.md")
    assert catalog.uploads[0]["groups"] == ["employees"] and catalog.uploads[0]["owner_id"] == "alice"
    unnamed = await services.register_upload(ALICE, None, None, b"x", ["employees"], objects, catalog)
    assert unnamed.content_type == services.DEFAULT_CONTENT_TYPE
    assert unnamed.object_key.endswith("/document")


async def test_a_decision_keeps_the_approver_s_note() -> None:
    inbox = FakeInbox({"a1": ("run-1", "PENDING", False, "alice")})
    await services.decide("a1", CAROL, False, inbox, "  Use the reporting replica instead.  ")
    assert inbox.notes["a1"] == "Use the reporting replica instead."


async def test_inbox_visibility_depends_on_role() -> None:
    inbox = FakeInbox({"a1": ("run-1", "PENDING", False, "alice"), "a2": ("run-2", "PENDING", True, "alice")})
    assert len(await services.approvals_for(CAROL, inbox)) == 2
    assert [row["approval_id"] for row in await services.approvals_for(DAVE, inbox)] == ["a2"]
    with pytest.raises(services.ForbiddenError):
        await services.approvals_for(ALICE, inbox)


async def test_managers_decide_and_security_leads_only_after_escalation() -> None:
    inbox = FakeInbox({"a1": ("run-1", "PENDING", False, "alice"), "a2": ("run-2", "PENDING", True, "alice")})
    with pytest.raises(services.ForbiddenError):
        await services.decide("a1", DAVE, True, inbox)
    outcome = await services.decide("a2", DAVE, True, inbox)
    assert outcome.run_id == "run-2" and inbox.rows["a2"][1] == "APPROVED"
    denied = await services.decide("a1", CAROL, False, inbox)
    assert denied.approved is False and inbox.decided_by["a1"] == "carol"


async def test_missing_or_already_decided_approvals_are_rejected() -> None:
    inbox = FakeInbox({"a1": ("run-1", "APPROVED", False, "alice")})
    with pytest.raises(services.NotFoundError):
        await services.decide("nope", CAROL, True, inbox)
    with pytest.raises(services.ConflictError):
        await services.decide("a1", CAROL, True, inbox)


async def test_nobody_can_approve_their_own_request() -> None:
    inbox = FakeInbox({"a1": ("run-1", "PENDING", False, "carol")})
    with pytest.raises(services.ForbiddenError, match="own"):
        await services.decide("a1", CAROL, True, inbox)
    assert inbox.rows["a1"][1] == "PENDING"


def test_questions_are_trimmed_and_must_be_reasonable_length() -> None:
    assert services.clean_question("  How do I reset MFA?  ") == "How do I reset MFA?"
    for bad in ("", "   ", "x" * (services.MAX_QUESTION_LENGTH + 1)):
        with pytest.raises(services.InvalidQuestionError):
            services.clean_question(bad)


BOB = UserContext("bob", ["contractors"])
ERIN = UserContext("erin", ["operators"])
SECRET_DOC = {
    "document_id": "d1",
    "title": "runbook.md",
    "owner_id": "dave",
    "groups": ["security-leads"],
    "deleted": False,
}
HANDBOOK = {"document_id": "d2", "title": "handbook.md", "owner_id": "alice", "groups": ["employees"], "deleted": False}


async def test_users_share_documents_only_with_their_own_groups_unless_they_publish_policy() -> None:
    objects, catalog = FakeObjectStore(), FakeCatalog()
    with pytest.raises(services.ForbiddenError, match="only share with your own groups"):
        await services.register_upload(BOB, "x.md", "text/plain", b"x", ["security-leads"], objects, catalog)
    with pytest.raises(services.ForbiddenError):
        await services.register_upload(
            ALICE, "x.md", "text/plain", b"x", ["employees", "contractors"], objects, catalog
        )
    with pytest.raises(services.ForbiddenError, match="at least one group"):
        await services.register_upload(ALICE, "x.md", "text/plain", b"x", [], objects, catalog)
    await services.register_upload(DAVE, "p.md", "text/plain", b"p", ["employees", "contractors"], objects, catalog)
    await services.register_upload(ERIN, "p.md", "text/plain", b"p", ["employees"], objects, catalog)
    assert [upload["owner_id"] for upload in catalog.uploads] == ["dave", "erin"]


async def test_oversized_uploads_are_refused_before_anything_is_stored() -> None:
    objects, catalog = FakeObjectStore(), FakeCatalog()
    with pytest.raises(services.TooLargeError, match="5 MB"):
        await services.register_upload(
            ALICE, "big.txt", "text/plain", b"a" * (services.MAX_UPLOAD_BYTES + 1), ["employees"], objects, catalog
        )
    assert objects.objects == {} and catalog.uploads == []


async def test_document_details_are_hidden_from_anyone_whose_groups_cannot_read_it() -> None:
    catalog = FakeCatalog({"d1": SECRET_DOC})
    assert (await services.readable_document("d1", DAVE, catalog))["title"] == "runbook.md"
    for user in (ALICE, BOB):
        with pytest.raises(services.NotFoundError):
            await services.readable_document("d1", user, catalog)
    with pytest.raises(services.NotFoundError):
        await services.readable_document("missing", DAVE, catalog)


async def test_only_the_owner_operators_or_security_leads_may_delete_a_document() -> None:
    catalog = FakeCatalog({"d1": SECRET_DOC, "d2": HANDBOOK})
    await services.authorize_delete("d2", ALICE, catalog)
    await services.authorize_delete("d2", DAVE, catalog)
    await services.authorize_delete("d1", ERIN, catalog)
    with pytest.raises(services.ForbiddenError):
        await services.authorize_delete("d2", CAROL, catalog)
    with pytest.raises(services.NotFoundError):
        await services.authorize_delete("d1", BOB, catalog)
    with pytest.raises(services.NotFoundError):
        await services.authorize_delete("missing", ERIN, catalog)


def test_a_run_is_readable_only_by_the_person_who_asked() -> None:
    from common.models import AgentRunState

    mine = AgentRunState(status="COMPLETED", requester_id="alice")
    assert services.may_read_run(ALICE, mine) is True
    assert services.may_read_run(BOB, mine) is False
    assert services.may_read_run(ALICE, AgentRunState(status="COMPLETED")) is False


def test_a_trace_summary_lists_services_and_called_hosts_and_flags_any_outside_the_cluster() -> None:
    spans = [
        {"service": "agent", "start": 20, "kind": "client", "url": "http://gateway:8080/v1/chat"},
        {"service": "api", "start": 10, "kind": "server", "url": "http://localhost:8000/agent/runs"},
        {"service": "gateway", "start": 30, "kind": "client", "url": "http://ollama:11434/v1/chat"},
        {"service": "gateway", "start": 40, "kind": "client", "url": "https://api.openai.com/v1/chat"},
        {"service": "gateway", "start": 50, "kind": "client", "url": "http://10.42.0.9:9000/x"},
        {"service": "agent", "start": 60, "kind": "client", "url": ""},
    ]
    assert services.summarize_trace(spans) == {
        "services": ["api", "agent", "gateway"],
        "hosts": ["gateway", "ollama", "api.openai.com", "10.42.0.9"],
        "outside": ["api.openai.com"],
        "spans": 6,
    }


class Traces:
    def __init__(self, traces: dict[str, list[dict]]) -> None:
        self.traces = traces
        self.asked: list[str] = []

    async def get(self, trace_id: str) -> list[dict] | None:
        self.asked.append(trace_id)
        return self.traces.get(trace_id)


async def test_trace_summaries_accept_only_real_trace_ids_and_report_missing_traces() -> None:
    trace_id = "0" * 31 + "a"
    traces = Traces({trace_id: []})
    assert (await services.trace_summary(trace_id, traces))["services"] == []
    for bad in ("../../api/services", "A" * 32, "abc"):
        with pytest.raises(services.NotFoundError):
            await services.trace_summary(bad, traces)
    with pytest.raises(services.NotFoundError):
        await services.trace_summary("f" * 32, traces)
    assert traces.asked == [trace_id, "f" * 32]


def test_listed_documents_say_whether_the_user_may_delete_them() -> None:
    documents = [{"document_id": "d1", "owner_id": "dave"}, {"document_id": "d2", "owner_id": "alice"}]
    assert [d["can_delete"] for d in services.mark_deletable(ALICE, documents)] == [False, True]
    assert [d["can_delete"] for d in services.mark_deletable(CAROL, documents)] == [False, False]
    assert [d["can_delete"] for d in services.mark_deletable(DAVE, documents)] == [True, True]
    assert [d["can_delete"] for d in services.mark_deletable(ERIN, documents)] == [True, True]


class IncidentFeed:
    def __init__(self) -> None:
        self.asked: list[tuple[str, int]] = []

    async def reported_by(self, reporter_id: str, limit: int) -> list[dict[str, object]]:
        self.asked.append((reporter_id, limit))
        return [
            {
                "incident_id": "i-1",
                "title": "VPN is down",
                "status": "OPEN",
                "latest": None,
                "reported_at": "2026-11-27T11:59:00+00:00",
            }
        ]


async def test_a_user_sees_only_the_incidents_they_reported() -> None:
    feed = IncidentFeed()
    incidents = await services.incidents_for(ALICE, feed)
    assert feed.asked == [("alice", services.MY_INCIDENTS)] and incidents[0]["title"] == "VPN is down"


class RequestLog:
    def __init__(self, tickets: list[dict[str, object]], access: list[dict[str, object]]) -> None:
        self.tickets = tickets
        self.access = access
        self.asked: list[tuple[str, str, int]] = []

    async def tickets_of(self, requester_id: str, limit: int) -> list[dict[str, object]]:
        self.asked.append(("tickets", requester_id, limit))
        return self.tickets

    async def access_of(self, requester_id: str, limit: int) -> list[dict[str, object]]:
        self.asked.append(("access", requester_id, limit))
        return self.access


NOW = datetime(2026, 11, 27, 12, 0, tzinfo=UTC)


def access(status: str, **extra: object) -> dict[str, object]:
    return {
        "approval_id": f"a-{status}",
        "system": "production database",
        "role": "read",
        "reason": "Q4 reconciliation",
        "status": status,
        "escalated": False,
        "decided_by": None,
        "created_at": NOW - timedelta(hours=2),
        "decided_at": None,
        "expires_at": None,
        "revoked_at": None,
        **extra,
    }


async def test_my_requests_describe_each_access_request_by_where_it_stands() -> None:
    later, earlier = NOW + timedelta(days=6), NOW - timedelta(minutes=5)
    log = RequestLog(
        [],
        [
            access("PENDING"),
            access("PENDING", approval_id="a-esc", escalated=True),
            access("APPROVED", approval_id="a-ok", decided_by="carol"),
            access("GRANTED", approval_id="a-live", decided_by="carol", decided_at=earlier, expires_at=later),
            access("GRANTED", approval_id="a-over", decided_at=earlier, expires_at=earlier),
            access("GRANTED", approval_id="a-revoked", decided_at=earlier, expires_at=later, revoked_at=earlier),
            access("DENIED", approval_id="a-no", decided_by="carol", decided_at=earlier),
            access("EXPIRED", approval_id="a-late", decided_at=earlier),
        ],
    )
    items = {item["id"]: item for item in await services.requests_for(ALICE, log, IncidentFeed(), NOW)}
    assert items["a-PENDING"]["status"] == "Waiting on a manager" and items["a-PENDING"]["open"]
    assert items["a-esc"]["status"] == "Waiting on a security lead"
    assert items["a-ok"]["status"] == "Approved by carol" and items["a-ok"]["open"]
    live = items["a-live"]
    assert (live["status"], live["open"], live["expires_at"]) == ("Active", True, later.isoformat())
    assert live["title"] == "Read access to production database" and live["detail"] == "Q4 reconciliation"
    assert (items["a-over"]["status"], items["a-over"]["open"]) == ("Ended", False)
    assert (items["a-revoked"]["status"], items["a-revoked"]["open"]) == ("Revoked", False)
    assert (items["a-no"]["status"], items["a-no"]["open"]) == ("Denied by carol", False)
    assert (items["a-late"]["status"], items["a-late"]["open"]) == ("Expired: nobody decided in time", False)
    assert items["a-no"]["updated_at"] == earlier.isoformat()
    assert items["a-no"]["note"] is None and items["a-PENDING"]["note"] is None
    assert items["a-PENDING"]["updated_at"] == (NOW - timedelta(hours=2)).isoformat()


async def test_a_denied_request_shows_the_approver_s_note() -> None:
    row = access("DENIED", decided_by="carol", decided_at=NOW, decision_note="Use the reporting replica")
    item = (await services.requests_for(ALICE, RequestLog([], [row]), IncidentFeed(), NOW))[-1]
    assert item["note"] == "Use the reporting replica"


def ticket_row(
    ticket_id: str, title: str, status: str, at: datetime, assignee: str | None = None, reply: str | None = None
) -> dict[str, object]:
    return {
        "ticket_id": ticket_id,
        "title": title,
        "status": status,
        "created_at": at,
        "updated_at": at,
        "assignee_id": assignee,
        "latest_reply": reply,
    }


async def test_a_ticket_someone_took_says_who_has_it_and_their_latest_reply() -> None:
    log = RequestLog([ticket_row("1a2b3c4d-0000", "Dock", "IN_PROGRESS", NOW, "sam", "Try the left port")], [])

    class NoIncidents:
        async def reported_by(self, reporter_id: str, limit: int) -> list[dict[str, object]]:
            return []

    ticket = (await services.requests_for(ALICE, log, NoIncidents(), NOW))[0]
    assert (ticket["status"], ticket["detail"], ticket["open"]) == ("With sam", "Try the left port", True)


async def test_my_requests_include_tickets_and_incidents_open_ones_first_newest_first() -> None:
    log = RequestLog(
        [
            ticket_row("1a2b3c4d-0000", "Dock", "OPEN", NOW - timedelta(days=1)),
            ticket_row("9f8e7d6c-0000", "Mouse", "RESOLVED", NOW, reply="Replaced the mouse"),
        ],
        [access("DENIED", decided_at=NOW - timedelta(minutes=1))],
    )
    items = await services.requests_for(ALICE, log, IncidentFeed(), NOW)
    assert [(item["kind"], item["open"]) for item in items] == [
        ("incident", True),
        ("ticket", True),
        ("ticket", False),
        ("access", False),
    ]
    ticket = items[1]
    assert (ticket["id"], ticket["title"], ticket["status"]) == ("TKT-1a2b3c4d", "Dock", "Waiting on the service desk")
    assert ticket["ticket_id"] == "1a2b3c4d-0000"
    assert (items[2]["status"], items[2]["detail"]) == ("Resolved", "Replaced the mouse")
    assert items[0]["status"] == "Open" and items[0]["title"] == "VPN is down"
    assert log.asked == [("tickets", "alice", services.MY_REQUESTS), ("access", "alice", services.MY_REQUESTS)]


async def test_an_incident_shows_the_latest_update_to_its_reporters() -> None:
    class Updated:
        async def reported_by(self, reporter_id: str, limit: int) -> list[dict[str, object]]:
            update = {"kind": "resolved", "text": "VPN gateway restarted", "at": "2026-11-27T11:30:00+00:00"}
            return [
                {"incident_id": "i-2", "title": "VPN down", "status": "RESOLVED", "latest": update},
                {
                    "incident_id": "i-3",
                    "title": "Mail down",
                    "status": "OPEN",
                    "latest": None,
                    "reported_at": "2026-11-27T11:00:00+00:00",
                },
            ]

    items = await services.requests_for(ALICE, RequestLog([], []), Updated(), NOW)
    resolved = next(item for item in items if item["id"] == "i-2")
    assert (resolved["status"], resolved["open"], resolved["detail"]) == ("Resolved", False, "VPN gateway restarted")
    assert resolved["updated_at"] == "2026-11-27T11:30:00+00:00"
    waiting = next(item for item in items if item["id"] == "i-3")
    assert (waiting["detail"], waiting["updated_at"]) == (None, "2026-11-27T11:00:00+00:00")


async def test_each_approval_says_how_long_the_access_would_last() -> None:
    class Inbox(FakeInbox):
        async def pending(self, escalated_only: bool) -> list[dict[str, object]]:
            return [{"approval_id": "a1", "role": "read"}, {"approval_id": "a2", "role": "admin"}]

    leases = {"read": 2_592_000, "write": 604_800}
    items = await services.approvals_for(CAROL, Inbox(), leases)
    assert [item["lasts_seconds"] for item in items] == [2_592_000, 604_800]
    assert "lasts_seconds" not in (await services.approvals_for(CAROL, Inbox()))[0]


SAM = UserContext("sam", ["service-desk", "employees"])


class Desk:
    def __init__(self, rows: list[dict[str, object]] | None = None) -> None:
        self.rows = {str(row["ticket_id"]): {"comments": [], "description": "d", **row} for row in rows or []}
        self.listed: list[tuple[bool, str | None, int]] = []
        self.assigned: list[tuple[str, str]] = []
        self.comments: list[tuple[str, str, str, str | None]] = []
        self.handoffs: list[tuple[str, str, str, str, str]] = []

    async def tickets(self, open_only: bool, assignee_id: str | None, limit: int) -> list[dict[str, object]]:
        self.listed.append((open_only, assignee_id, limit))
        return list(self.rows.values())

    async def ticket(self, ticket_id: str) -> dict[str, object] | None:
        return self.rows.get(ticket_id)

    async def assign(self, ticket_id: str, assignee_id: str) -> None:
        self.assigned.append((ticket_id, assignee_id))

    async def comment(self, ticket_id: str, author_id: str, text: str, status: str | None) -> None:
        self.comments.append((ticket_id, author_id, text, status))

    async def handoff(self, run_id: str, requester_id: str, title: str, description: str, priority: str) -> str:
        self.handoffs.append((run_id, requester_id, title, description, priority))
        return "1a2b3c4d-0000-0000-0000-000000000000"

    async def open(self, requester_id: str, title: str, description: str, priority: str) -> str:
        self.opened = (requester_id, title, description, priority)
        return "5e6f7a8b-0000-0000-0000-000000000000"

    async def set_fields(self, ticket_id: str, priority: str | None, status: str | None) -> None:
        self.fields = (ticket_id, priority, status)


def desk_row(ticket_id: str, priority: str, age: timedelta, status: str = "OPEN") -> dict[str, object]:
    return {
        "ticket_id": ticket_id,
        "title": "Dock",
        "priority": priority,
        "status": status,
        "requester_id": "alice",
        "assignee_id": None,
        "created_at": NOW - age,
        "updated_at": NOW - age,
    }


async def test_only_the_service_desk_can_open_the_queue() -> None:
    with pytest.raises(services.ForbiddenError):
        await services.desk_queue(ALICE, Desk(), "open", NOW)
    with pytest.raises(services.ForbiddenError):
        await services.desk_ticket(CAROL, Desk(), "t1", NOW)


async def test_the_queue_shows_each_tickets_sla_and_flags_overdue_ones() -> None:
    desk = Desk([desk_row("t1", "high", timedelta(hours=5)), desk_row("t2", "low", timedelta(hours=5))])
    items = await services.desk_queue(SAM, desk, "open", NOW)
    assert [(item["reference"], item["overdue"]) for item in items] == [("TKT-t1", True), ("TKT-t2", False)]
    assert items[0]["due_at"] == (NOW + timedelta(hours=-1)).isoformat()
    assert items[0]["created_at"] == (NOW - timedelta(hours=5)).isoformat()
    await services.desk_queue(SAM, desk, "mine", NOW)
    await services.desk_queue(SAM, desk, "all", NOW)
    assert desk.listed == [
        (True, None, services.DESK_QUEUE),
        (True, "sam", services.DESK_QUEUE),
        (False, None, services.DESK_QUEUE),
    ]
    with pytest.raises(services.InvalidQuestionError):
        await services.desk_queue(SAM, desk, "everything", NOW)


async def test_a_resolved_ticket_is_never_overdue() -> None:
    desk = Desk([desk_row("t1", "high", timedelta(days=3), status="RESOLVED")])
    assert (await services.desk_queue(SAM, desk, "all", NOW))[0]["overdue"] is False


async def test_an_agent_can_take_a_ticket_but_not_a_resolved_or_missing_one() -> None:
    hour = timedelta(hours=1)
    desk = Desk([desk_row("t1", "medium", hour), desk_row("t2", "medium", hour, "RESOLVED")])
    await services.assign_ticket(SAM, desk, "t1")
    assert desk.assigned == [("t1", "sam")]
    with pytest.raises(services.ConflictError):
        await services.assign_ticket(SAM, desk, "t2")
    with pytest.raises(services.NotFoundError):
        await services.assign_ticket(SAM, desk, "t9")
    with pytest.raises(services.ForbiddenError):
        await services.assign_ticket(ALICE, desk, "t1")


async def test_a_reply_is_recorded_and_can_resolve_the_ticket() -> None:
    desk = Desk([desk_row("t1", "medium", timedelta(hours=1))])
    await services.reply_to_ticket(SAM, desk, "t1", "  Try the left port.  ", resolve=False)
    await services.reply_to_ticket(SAM, desk, "t1", "Replaced the dock.", resolve=True)
    assert desk.comments == [("t1", "sam", "Try the left port.", None), ("t1", "sam", "Replaced the dock.", "RESOLVED")]
    with pytest.raises(services.InvalidQuestionError):
        await services.reply_to_ticket(SAM, desk, "t1", "   ", resolve=False)
    with pytest.raises(services.InvalidQuestionError):
        await services.reply_to_ticket(SAM, desk, "t1", "x" * (services.MAX_QUESTION_LENGTH + 1), resolve=False)


async def test_a_reply_to_a_resolved_ticket_is_refused() -> None:
    desk = Desk([desk_row("t1", "medium", timedelta(hours=1), "RESOLVED")])
    with pytest.raises(services.ConflictError):
        await services.reply_to_ticket(SAM, desk, "t1", "One more thing", resolve=False)


async def test_an_agent_reads_a_ticket_with_its_comments() -> None:
    desk = Desk([desk_row("t1", "medium", timedelta(hours=1))])
    desk.rows["t1"]["comments"] = [{"author_id": "sam", "text": "On it", "created_at": NOW}]
    found = await services.desk_ticket(SAM, desk, "t1", NOW)
    assert found["reference"] == "TKT-t1" and found["comments"][0]["created_at"] == NOW.isoformat()
    with pytest.raises(services.NotFoundError):
        await services.desk_ticket(SAM, desk, "t9", NOW)


async def test_handing_off_an_answer_opens_a_ticket_with_the_question_and_answer() -> None:
    from common.models import AgentRunState

    desk = Desk()
    state = AgentRunState(status="COMPLETED", answer="Restart the dock.", requester_id="alice")
    made = await services.hand_off(ALICE, "run-1", state, "  My dock does not see the monitors  ", desk)
    assert made == {"ticket_id": "1a2b3c4d-0000-0000-0000-000000000000", "reference": "TKT-1a2b3c4d"}
    run_id, requester, title, description, priority = desk.handoffs[0]
    assert (run_id, requester, priority) == ("run-1", "alice", "medium")
    assert title == "Help with: My dock does not see the monitors"
    assert "My dock does not see the monitors" in description and "Restart the dock." in description
    long = await services.hand_off(ALICE, "run-2", state, "word " * 40, desk)
    assert long["reference"] == "TKT-1a2b3c4d" and len(desk.handoffs[1][2]) <= len("Help with: ") + 80
    unanswered = AgentRunState(status="FAILED", requester_id="alice")
    await services.hand_off(ALICE, "run-3", unanswered, "Why?", desk)
    assert "no answer" in desk.handoffs[2][3]


async def test_only_the_person_who_asked_can_hand_off_an_answer() -> None:
    from common.models import AgentRunState

    state = AgentRunState(status="COMPLETED", answer="x", requester_id="dave")
    with pytest.raises(services.NotFoundError):
        await services.hand_off(ALICE, "run-1", state, "help", Desk())


async def test_anyone_can_open_a_ticket_with_a_title_description_and_valid_priority() -> None:
    desk = Desk()
    made = await services.open_ticket(ALICE, desk, "  Dock  ", "  No monitors since Monday  ", "high")
    assert made == {"ticket_id": "5e6f7a8b-0000-0000-0000-000000000000", "reference": "TKT-5e6f7a8b"}
    assert desk.opened == ("alice", "Dock", "No monitors since Monday", "high")
    for title, description, priority in (
        ("", "x", "low"),
        ("x" * 121, "x", "low"),
        ("Dock", "", "low"),
        ("Dock", "x", "urgent"),
    ):
        with pytest.raises(services.InvalidQuestionError):
            await services.open_ticket(ALICE, desk, title, description, priority)


async def test_a_requester_reads_and_replies_to_only_their_own_ticket_and_a_reply_reopens_it() -> None:
    hour = timedelta(hours=1)
    desk = Desk([desk_row("t1", "medium", hour, "RESOLVED"), {**desk_row("t2", "low", hour), "requester_id": "bob"}])
    desk.rows["t1"]["assignee_id"] = "sam"
    assert (await services.my_ticket(ALICE, desk, "t1", NOW))["reference"] == "TKT-t1"
    with pytest.raises(services.NotFoundError):
        await services.my_ticket(ALICE, desk, "t2", NOW)
    with pytest.raises(services.NotFoundError):
        await services.requester_reply(ALICE, desk, "t2", "hello")
    await services.requester_reply(ALICE, desk, "t1", " It broke again ")
    assert desk.comments[-1] == ("t1", "alice", "It broke again", "IN_PROGRESS")
    desk.rows["t1"].update(status="OPEN")
    await services.requester_reply(ALICE, desk, "t1", "Any news?")
    assert desk.comments[-1] == ("t1", "alice", "Any news?", None)


async def test_the_desk_changes_priority_and_reopens_only_resolved_tickets() -> None:
    hour = timedelta(hours=1)
    desk = Desk([desk_row("t1", "medium", hour, "RESOLVED"), desk_row("t2", "low", hour)])
    await services.change_ticket(SAM, desk, "t1", None, reopen=True)
    assert desk.fields == ("t1", None, "OPEN")
    await services.change_ticket(SAM, desk, "t2", "high", reopen=False)
    assert desk.fields == ("t2", "high", None)
    with pytest.raises(services.ConflictError):
        await services.change_ticket(SAM, desk, "t2", None, reopen=True)
    with pytest.raises(services.InvalidQuestionError):
        await services.change_ticket(SAM, desk, "t2", "urgent", reopen=False)
    with pytest.raises(services.ForbiddenError):
        await services.change_ticket(ALICE, desk, "t2", "high", reopen=False)


async def test_owners_and_publishers_upload_a_new_version_and_change_who_can_read() -> None:
    documents = {
        "d1": {"document_id": "d1", "title": "vpn.md", "owner_id": "alice", "groups": ["employees"], "deleted": False}
    }
    catalog, objects = FakeCatalog(dict(documents)), FakeObjectStore()
    request = await services.register_version(ALICE, "d1", "vpn.md", None, b"v2", objects, catalog)
    assert (
        request.document_id == "d1"
        and request.object_key.endswith("/vpn.md")
        and objects.objects[request.object_key] == b"v2"
    )
    assert (
        request.content_type == services.DEFAULT_CONTENT_TYPE
        and catalog.uploads[-1]["version_id"] == request.version_id
    )
    await services.change_audience(DAVE, "d1", ["employees", "contractors"], catalog)
    assert catalog.documents["d1"]["groups"] == ["employees", "contractors"]
    with pytest.raises(services.ForbiddenError):
        await services.change_audience(CAROL, "d1", ["employees"], catalog)
    with pytest.raises(services.ForbiddenError):
        await services.change_audience(ALICE, "d1", ["security-leads"], catalog)
    with pytest.raises(services.NotFoundError):
        await services.register_version(ALICE, "missing", "x.md", None, b"x", objects, catalog)
    with pytest.raises(services.TooLargeError):
        await services.register_version(
            ALICE, "d1", "x.md", None, b"x" * (services.MAX_UPLOAD_BYTES + 1), objects, catalog
        )
