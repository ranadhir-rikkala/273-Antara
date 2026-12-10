from datetime import UTC, datetime, timedelta

import pytest

from api import services
from common.models import DirectoryEntry, UserContext
from tests.fakes import (
    DEMO_DIRECTORY,
    FakeBacklogReader,
    FakeCatalog,
    FakeDirectory,
    FakeHoldings,
    FakeInbox,
    FakeLoadGauges,
    FakeNotificationFeed,
    FakeNotifier,
    FakeObjectStore,
    FakeProcessingDocuments,
)

ALICE = UserContext("alice", ["employees"])
CAROL = UserContext("carol", ["managers", "employees"])
DAVE = UserContext("dave", ["security-leads"])


def test_groups_are_trimmed_and_blanks_dropped() -> None:
    assert services.parse_groups(" employees, ,contractors ") == ["employees", "contractors"]


async def test_upload_stores_the_file_and_registers_the_document() -> None:
    objects, catalog = FakeObjectStore(), FakeCatalog()
    request = await services.register_upload(CAROL, "vpn.md", "text/plain", b"VPN", ["employees"], objects, catalog)
    assert objects.objects[request.object_key] == b"VPN"
    assert request.object_key.endswith("/vpn.md")
    assert catalog.uploads[0]["groups"] == ["employees"] and catalog.uploads[0]["owner_id"] == "carol"
    unnamed = await services.register_upload(CAROL, None, None, b"x", ["employees"], objects, catalog)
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


def test_contractors_do_not_see_the_infrastructure_but_employees_and_teams_do() -> None:
    assert not services.can_view_architecture(BOB)
    assert not services.can_view_architecture(UserContext("bo", ["contractors", "employees"]))
    assert all(services.can_view_architecture(user) for user in (ALICE, CAROL, DAVE, ERIN))
    assert not services.can_view_architecture(UserContext("nobody", []))


async def test_only_the_desk_managers_sres_and_security_leads_add_documents() -> None:
    objects, catalog = FakeObjectStore(), FakeCatalog()
    for user in (ALICE, BOB):
        with pytest.raises(services.ForbiddenError, match="Only the service desk"):
            await services.register_upload(user, "x.md", "text/plain", b"x", user.groups, objects, catalog)
    assert objects.objects == {} and catalog.uploads == []
    assert not services.can_upload(ALICE) and not services.can_upload(BOB)
    assert services.can_upload(CAROL) and services.can_upload(DAVE) and services.can_upload(ERIN)
    assert services.can_upload(UserContext("sam", ["service-desk"]))


async def test_users_share_documents_only_with_their_own_groups_unless_they_publish_policy() -> None:
    objects, catalog = FakeObjectStore(), FakeCatalog()
    with pytest.raises(services.ForbiddenError, match="only share with your own groups"):
        await services.register_upload(CAROL, "x.md", "text/plain", b"x", ["security-leads"], objects, catalog)
    with pytest.raises(services.ForbiddenError):
        await services.register_upload(
            CAROL, "x.md", "text/plain", b"x", ["employees", "contractors"], objects, catalog
        )
    with pytest.raises(services.ForbiddenError, match="at least one group"):
        await services.register_upload(CAROL, "x.md", "text/plain", b"x", [], objects, catalog)
    await services.register_upload(DAVE, "p.md", "text/plain", b"p", ["employees", "contractors"], objects, catalog)
    await services.register_upload(ERIN, "p.md", "text/plain", b"p", ["employees"], objects, catalog)
    assert [upload["owner_id"] for upload in catalog.uploads] == ["dave", "erin"]


async def test_oversized_uploads_are_refused_before_anything_is_stored() -> None:
    objects, catalog = FakeObjectStore(), FakeCatalog()
    with pytest.raises(services.TooLargeError, match="5 MB"):
        await services.register_upload(
            CAROL, "big.txt", "text/plain", b"a" * (services.MAX_UPLOAD_BYTES + 1), ["employees"], objects, catalog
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


def versioned(document: dict, text_key: str | None, status: str = "READY") -> dict:
    version = {
        "version_id": "v1",
        "version_number": 1,
        "status": status,
        "error": None,
        "object_key": "raw/d",
        "text_key": text_key,
        "content_type": "text/markdown",
    }
    return {**document, "active_version_id": "v1", "versions": [version]}


async def test_a_reader_previews_a_documents_extracted_text() -> None:
    catalog = FakeCatalog({"d2": versioned(HANDBOOK, "text/d2")})
    store = FakeObjectStore({"text/d2": b"# Handbook\n\nBe kind.", "raw/d": b"%PDF"})
    preview = await services.document_preview("d2", ALICE, catalog, store)
    assert preview == {"title": "handbook.md", "status": "READY", "text": "# Handbook\n\nBe kind.", "truncated": False}
    with pytest.raises(services.NotFoundError):
        await services.document_preview("d2", BOB, catalog, store)


async def test_a_preview_of_a_document_still_indexing_has_no_text_yet() -> None:
    catalog = FakeCatalog(
        {"d2": versioned(HANDBOOK, None, "PROCESSING"), "d3": {**HANDBOOK, "active_version_id": None, "versions": []}}
    )
    store = FakeObjectStore()
    assert (await services.document_preview("d2", ALICE, catalog, store))["text"] is None
    assert (await services.document_preview("d3", ALICE, catalog, store))["status"] == "UPLOADED"


async def test_a_long_preview_is_cut_and_says_so() -> None:
    catalog = FakeCatalog({"d2": versioned(HANDBOOK, "text/d2")})
    store = FakeObjectStore({"text/d2": b"a" * (services.PREVIEW_CHARS + 5)})
    preview = await services.document_preview("d2", ALICE, catalog, store)
    assert len(preview["text"]) == services.PREVIEW_CHARS and preview["truncated"] is True


async def test_a_reader_opens_the_original_file() -> None:
    catalog = FakeCatalog(
        {"d2": versioned(HANDBOOK, "text/d2"), "d3": {**HANDBOOK, "active_version_id": None, "versions": []}}
    )
    store = FakeObjectStore({"raw/d": b"# Handbook"})
    assert await services.document_file("d2", ALICE, catalog, store) == (b"# Handbook", "text/markdown", "handbook.md")
    for user, key in ((BOB, "d2"), (ALICE, "d3")):
        with pytest.raises(services.NotFoundError):
            await services.document_file(key, user, catalog, store)


def two_versions(active: str = "v2", second_status: str = "READY") -> dict:
    first = {
        "version_id": "v1",
        "version_number": 1,
        "status": "READY",
        "object_key": "raw/1",
        "text_key": "text/1",
        "content_type": "text/markdown",
    }
    second = {
        "version_id": "v2",
        "version_number": 2,
        "status": second_status,
        "object_key": "raw/2",
        "text_key": "text/2",
    }
    return {**HANDBOOK, "active_version_id": active, "versions": [first, second]}


async def test_an_editor_uploads_a_new_version_that_is_ingested_like_the_first() -> None:
    catalog, store = FakeCatalog({"d2": two_versions()}), FakeObjectStore()
    request = await services.register_version(
        "d2", ALICE, "handbook.md", "text/markdown", b"# Handbook v3", "  Adds the parking rules  ", store, catalog
    )
    assert request.document_id == "d2" and request.object_key == f"originals/d2/{request.version_id}/handbook.md"
    assert store.objects[request.object_key] == b"# Handbook v3"
    assert catalog.added == [
        ("d2", request.version_id, "alice", request.object_key, "text/markdown", "Adds the parking rules")
    ]
    assert catalog.documents["d2"]["versions"][-1]["version_number"] == 3


async def test_only_the_owner_or_a_publisher_adds_a_version() -> None:
    catalog, store = FakeCatalog({"d2": two_versions()}), FakeObjectStore()
    with pytest.raises(services.ForbiddenError):
        await services.register_version("d2", CAROL, "h.md", "text/markdown", b"x", "", store, catalog)
    with pytest.raises(services.NotFoundError):
        await services.register_version("d2", BOB, "h.md", "text/markdown", b"x", "", store, catalog)
    await services.register_version(
        "d2", UserContext("erin", ["operators", "employees"]), "h.md", None, b"x", "", store, catalog
    )
    assert store.objects == {catalog.added[0][3]: b"x"} and catalog.added[0][4] == services.DEFAULT_CONTENT_TYPE


async def test_a_new_version_waits_until_the_last_one_is_indexed_and_fits_the_size_limit() -> None:
    catalog, store = FakeCatalog({"d2": two_versions(active="v1", second_status="PROCESSING")}), FakeObjectStore()
    with pytest.raises(services.ConflictError, match="still being indexed"):
        await services.register_version("d2", ALICE, "h.md", "text/markdown", b"x", "", store, catalog)
    catalog = FakeCatalog({"d2": two_versions()})
    with pytest.raises(services.TooLargeError):
        big = b"a" * (services.MAX_UPLOAD_BYTES + 1)
        await services.register_version("d2", ALICE, "h.md", "text/markdown", big, "", store, catalog)
    with pytest.raises(services.InvalidQuestionError):
        await services.register_version("d2", ALICE, "h.md", "text/markdown", b"x", "n" * 501, store, catalog)


async def test_an_editor_makes_an_earlier_ready_version_current_again() -> None:
    catalog = FakeCatalog({"d2": two_versions()})
    assert await services.restore_version("d2", "v1", ALICE, catalog) is True
    assert catalog.documents["d2"]["active_version_id"] == "v1"
    assert await services.restore_version("d2", "v1", ALICE, catalog) is False
    with pytest.raises(services.NotFoundError):
        await services.restore_version("d2", "v9", ALICE, catalog)
    with pytest.raises(services.ForbiddenError):
        await services.restore_version("d2", "v2", CAROL, catalog)
    catalog = FakeCatalog({"d2": two_versions(active="v1", second_status="FAILED")})
    with pytest.raises(services.ConflictError, match="FAILED"):
        await services.restore_version("d2", "v2", ALICE, catalog)


async def test_any_version_can_be_previewed_and_opened() -> None:
    catalog = FakeCatalog({"d2": two_versions()})
    store = FakeObjectStore({"text/1": b"old", "text/2": b"new", "raw/1": b"r1"})
    assert (await services.document_preview("d2", ALICE, catalog, store))["text"] == "new"
    assert (await services.document_preview("d2", ALICE, catalog, store, "v1"))["text"] == "old"
    assert (await services.document_file("d2", ALICE, catalog, store, "v1"))[0] == b"r1"
    with pytest.raises(services.NotFoundError):
        await services.document_preview("d2", ALICE, catalog, store, "v9")


async def test_document_details_list_versions_without_storage_keys_and_say_who_may_edit() -> None:
    catalog = FakeCatalog({"d2": two_versions()})
    detail = await services.document_detail("d2", ALICE, catalog)
    assert detail["can_edit"] is True and detail["active_version_id"] == "v2"
    assert [set(v) & {"object_key", "text_key"} for v in detail["versions"]] == [set(), set()]
    assert (await services.document_detail("d2", CAROL, catalog))["can_edit"] is False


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


def test_only_the_asker_can_answer_a_runs_question() -> None:
    from common.models import AgentRunState, Clarification

    question = Clarification("request_access", "role", "Read or write?", {"system": "Jira"})
    asked = AgentRunState(status="COMPLETED", requester_id="alice", clarify=question)
    assert services.pending_clarification(ALICE, asked) == question
    assert services.pending_clarification(BOB, asked) is None
    assert services.pending_clarification(ALICE, AgentRunState(status="COMPLETED", requester_id="alice")) is None
    assert services.pending_clarification(ALICE, None) is None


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
            access("PENDING", approval_id="a-esc", escalated=True, requested_seconds=7 * 86400),
            access("APPROVED", approval_id="a-ok", decided_by="carol"),
            access("GRANTED", approval_id="a-live", decided_by="carol", decided_at=earlier, expires_at=later),
            access("GRANTED", approval_id="a-over", decided_at=earlier, expires_at=earlier),
            access("GRANTED", approval_id="a-revoked", decided_at=earlier, expires_at=later, revoked_at=earlier),
            access("GRANTED", approval_id="a-done", decided_at=earlier, expires_at=earlier, revoked_at=NOW),
            access("DENIED", approval_id="a-no", decided_by="carol", decided_at=earlier),
            access("EXPIRED", approval_id="a-late", decided_at=earlier),
        ],
    )
    items = {item["id"]: item for item in await services.requests_for(ALICE, log, IncidentFeed(), NOW)}
    assert items["a-PENDING"]["status"] == "Waiting on a manager" and items["a-PENDING"]["open"]
    assert items["a-esc"]["status"] == "Waiting on a security lead"
    assert (items["a-esc"]["requested_seconds"], items["a-PENDING"]["requested_seconds"]) == (7 * 86400, None)
    assert items["a-ok"]["status"] == "Approved by carol" and items["a-ok"]["open"]
    live = items["a-live"]
    assert (live["status"], live["open"], live["expires_at"]) == ("Active", True, later.isoformat())
    assert live["title"] == "Read access to production database" and live["detail"] == "Q4 reconciliation"
    assert (items["a-over"]["status"], items["a-over"]["open"]) == ("Ended", False)
    assert (items["a-revoked"]["status"], items["a-revoked"]["open"]) == ("Revoked", False)
    assert (items["a-done"]["status"], items["a-done"]["open"]) == ("Ended", False)
    assert (items["a-no"]["status"], items["a-no"]["open"]) == ("Denied by carol", False)
    assert (items["a-late"]["status"], items["a-late"]["open"]) == ("Expired: nobody decided in time", False)
    assert items["a-no"]["updated_at"] == earlier.isoformat()
    assert items["a-no"]["note"] is None and items["a-PENDING"]["note"] is None
    assert items["a-PENDING"]["updated_at"] == (NOW - timedelta(hours=2)).isoformat()


async def test_an_access_request_names_its_resource_and_role_so_the_catalog_can_mark_it() -> None:
    rows = [access("PENDING", resource_id="prod-db"), access("GRANTED", approval_id="a-live")]
    items = {item["id"]: item for item in await services.requests_for(ALICE, RequestLog([], rows), IncidentFeed(), NOW)}
    waiting = items["a-PENDING"]
    assert (waiting["system"], waiting["role"], waiting["resource_id"], waiting["pending"]) == (
        "production database",
        "read",
        "prod-db",
        True,
    )
    assert (items["a-live"]["resource_id"], items["a-live"]["pending"]) == (None, False)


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
    named = {**ticket_row("1a2b3c4d-0000", "Dock", "IN_PROGRESS", NOW, "sam"), "assignee_name": "Sam Diaz"}
    shown = (await services.requests_for(ALICE, RequestLog([named], []), NoIncidents(), NOW))[0]
    assert shown["status"] == "With Sam Diaz"


async def test_the_latest_reply_on_my_requests_says_who_wrote_it() -> None:
    row = {**ticket_row("1a2b3c4d-0000", "Dock", "OPEN", NOW, None, "resolved"), "latest_reply_by": "sam"}

    class NoIncidents:
        async def reported_by(self, reporter_id: str, limit: int) -> list[dict[str, object]]:
            return []

    ticket = (await services.requests_for(ALICE, RequestLog([row], []), NoIncidents(), NOW))[0]
    assert (ticket["status"], ticket["detail"], ticket["detail_by"]) == (
        "Waiting on the service desk",
        "resolved",
        "sam",
    )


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
        async def pending(self) -> list[dict[str, object]]:
            return [
                {"approval_id": "a1", "role": "read", "escalated": False},
                {"approval_id": "a2", "role": "admin", "escalated": False},
            ]

    leases = {"read": 2_592_000, "write": 604_800}
    items = await services.approvals_for(CAROL, Inbox(), leases)
    assert [item["lasts_seconds"] for item in items] == [2_592_000, 604_800]
    assert "lasts_seconds" not in (await services.approvals_for(CAROL, Inbox()))[0]


async def test_an_approval_lasts_what_the_requester_asked_for_within_the_cap() -> None:
    class Inbox(FakeInbox):
        async def pending(self) -> list[dict[str, object]]:
            return [
                {"approval_id": "a1", "role": "read", "escalated": False, "requested_seconds": 7 * 86400},
                {"approval_id": "a2", "role": "write", "escalated": False, "requested_seconds": 30 * 86400},
                {"approval_id": "a3", "role": "read", "escalated": False, "requested_seconds": None},
            ]

    items = await services.approvals_for(CAROL, Inbox(), {"read": 2_592_000, "write": 604_800})
    assert [(item["lasts_seconds"], item["cap_seconds"]) for item in items] == [
        (604_800, 2_592_000),
        (604_800, 604_800),
        (2_592_000, 2_592_000),
    ]


async def test_an_approver_picks_from_the_same_durations_a_requester_does() -> None:
    class Inbox(FakeInbox):
        async def pending(self) -> list[dict[str, object]]:
            return [
                {"approval_id": "a1", "role": "read", "escalated": False, "requested_seconds": 30 * 86400},
                {"approval_id": "a2", "role": "read", "escalated": False, "requested_seconds": 3 * 86400},
                {"approval_id": "a3", "role": "read", "escalated": False, "requested_seconds": None},
            ]

    items = await services.approvals_for(CAROL, Inbox(), {"read": 2_592_000})
    assert [item["lease_choices"] for item in items] == [
        [3600, 86400, 604_800, 2_592_000],
        [3600, 86400, 259_200],
        [3600, 86400, 604_800, 2_592_000],
    ]


@pytest.mark.parametrize(
    ("approved", "chosen", "requested", "granted"),
    [
        (True, 3600, 7 * 86400, 3600),
        (True, 30 * 86400, 7 * 86400, 7 * 86400),
        (True, None, 7 * 86400, None),
        (True, 86400, None, 86400),
        (False, 86400, 7 * 86400, None),
    ],
)
def test_an_approver_may_shorten_the_lease_but_never_lengthen_it(approved, chosen, requested, granted) -> None:
    outcome = services.DecisionOutcome("a1", "run-1", approved, "alice", "VPN", "read", requested_seconds=requested)
    assert services.approved_lease(outcome, chosen) == granted


async def test_the_approver_sees_who_is_asking_what_they_hold_and_what_their_peers_hold() -> None:
    class Inbox(FakeInbox):
        async def pending(self) -> list[dict[str, object]]:
            return [
                {"approval_id": "a1", "requester_id": "alice", "role": "write", "system": "vpn", "target": "VPN"},
                {"approval_id": "a2", "requester_id": "ghost", "role": "read", "system": "Jira", "target": "Jira"},
            ]

    directory = FakeDirectory([*DEMO_DIRECTORY, DirectoryEntry("fay", "Fay", "Accountant", "Finance", "carol")])
    holdings = FakeHoldings(
        [
            {"user_id": "alice", "system": "VPN", "role": "read", "expires_at": "2026-12-01T00:00:00+00:00"},
            {"user_id": "bob", "system": "vpn", "role": "write", "expires_at": None},
            {"user_id": "fay", "system": "VPN", "role": "read", "expires_at": None},
            {"user_id": "erin", "system": "VPN", "role": "write", "expires_at": None},
        ]
    )
    first, second = await services.approvals_for(CAROL, Inbox(), people=directory, holdings=holdings)
    assert first["requester"] == {"name": "Alice", "title": "Analyst", "department": "Finance"}
    assert first["holds"] == [{"role": "read", "expires_at": "2026-12-01T00:00:00+00:00"}]
    assert first["peers"] == {"department": "Finance", "size": 2, "read": 1, "write": 1}
    assert second["requester"] is None and second["holds"] == [] and second["peers"] is None
    assert holdings.asked == [["vpn", "jira"]]
    assert await services.approvals_for(CAROL, FakeInbox({}), people=directory, holdings=holdings) == []
    assert len(holdings.asked) == 1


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

    async def matching(self, key: str, requester_id: str | None, limit: int) -> list[str]:
        self.listed.append((key, requester_id, limit))
        return [
            ticket_id
            for ticket_id, row in self.rows.items()
            if (ticket_id.startswith(key) or ticket_id.endswith(key)) and requester_id in (None, row["requester_id"])
        ]

    async def assign(self, ticket_id: str, assignee_id: str | None) -> None:
        self.assigned.append((ticket_id, assignee_id))

    async def comment(self, ticket_id: str, author_id: str, text: str, status: str | None) -> None:
        self.comments.append((ticket_id, author_id, text, status))

    async def handoff(self, run_id: str, requester_id: str, title: str, description: str, priority: str) -> str:
        self.handoffs.append((run_id, requester_id, title, description, priority))
        return "1a2b3c4d-0000-0000-0000-000000000000"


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


AGENTS = ["nina", "sam"]


async def test_an_agent_assigns_a_ticket_to_a_colleague_or_back_to_the_queue() -> None:
    desk = Desk([desk_row("t1", "medium", timedelta(hours=1))])
    await services.assign_ticket(SAM, desk, "t1", "nina", AGENTS)
    await services.assign_ticket(SAM, desk, "t1", None, AGENTS)
    assert desk.assigned == [("t1", "nina"), ("t1", None)]
    with pytest.raises(services.InvalidQuestionError, match="not on the service desk"):
        await services.assign_ticket(SAM, desk, "t1", "mallory", AGENTS)


def test_the_desk_roster_is_the_configured_agents_and_anyone_on_the_desk_who_signs_in() -> None:
    users = {"kim": {"groups": ["service-desk"]}, "alice": {"groups": ["employees"]}}
    assert services.desk_agents(SAM, ["nina", "sam"], users) == ["kim", "nina", "sam"]
    assert services.desk_agents(UserContext("lee", ["service-desk"]), [], {}) == ["lee"]
    with pytest.raises(services.ForbiddenError):
        services.desk_agents(ALICE, AGENTS, users)


async def test_a_reply_is_recorded_and_can_resolve_the_ticket() -> None:
    desk = Desk([desk_row("t1", "medium", timedelta(hours=1))])
    await services.reply_to_ticket(SAM, desk, "t1", "  Try the left port.  ", resolve=False)
    await services.reply_to_ticket(SAM, desk, "t1", "Replaced the dock.", resolve=True)
    assert desk.comments == [("t1", "sam", "Try the left port.", None), ("t1", "sam", "Replaced the dock.", "RESOLVED")]
    with pytest.raises(services.InvalidQuestionError):
        await services.reply_to_ticket(SAM, desk, "t1", "   ", resolve=False)
    with pytest.raises(services.InvalidQuestionError):
        await services.reply_to_ticket(SAM, desk, "t1", "x" * (services.MAX_QUESTION_LENGTH + 1), resolve=False)


async def test_a_desk_reply_to_an_unassigned_ticket_assigns_it_to_whoever_replied() -> None:
    desk = Desk([desk_row("t1", "medium", timedelta(hours=1)), {**desk_row("t2", "medium", timedelta(hours=1))}])
    desk.rows["t2"]["assignee_id"] = "nina"
    await services.reply_to_ticket(SAM, desk, "t1", "Looking now.", resolve=False)
    await services.reply_to_ticket(SAM, desk, "t2", "Covering for nina.", resolve=False)
    assert desk.assigned == [("t1", "sam")]


@pytest.mark.parametrize("text", ["resolved", "Fixed.", " done! ", "Closed", "solved"])
async def test_a_reply_cannot_close_a_ticket_by_saying_so_only_resolve_does(text: str) -> None:
    desk = Desk([desk_row("t1", "medium", timedelta(hours=1))])
    with pytest.raises(services.InvalidQuestionError, match="Reply and resolve"):
        await services.reply_to_ticket(SAM, desk, "t1", text, resolve=False)
    await services.reply_to_ticket(SAM, desk, "t1", text, resolve=True)
    assert desk.comments == [("t1", "sam", text.strip(), "RESOLVED")]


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


async def test_a_requester_reads_their_own_ticket_with_the_whole_conversation() -> None:
    desk = Desk([desk_row("t1", "medium", timedelta(hours=1))])
    desk.rows["t1"]["description"] = "The dock on desk 7C does not detect my monitors"
    desk.rows["t1"]["comments"] = [{"author_id": "sam", "text": "On it", "created_at": NOW}]
    found = await services.my_ticket(ALICE, desk, "t1", NOW)
    assert found["reference"] == "TKT-t1" and found["description"].startswith("The dock")
    assert found["comments"] == [{"author_id": "sam", "text": "On it", "created_at": NOW.isoformat()}]
    assert (await services.my_ticket(SAM, desk, "t1", NOW))["reference"] == "TKT-t1"


async def test_nobody_else_can_read_or_answer_someone_elses_ticket() -> None:
    desk = Desk([desk_row("t1", "medium", timedelta(hours=1))])
    for call in (services.my_ticket(CAROL, desk, "t1", NOW), services.reply_as_requester(CAROL, desk, "t1", "hi")):
        with pytest.raises(services.NotFoundError):
            await call
    with pytest.raises(services.NotFoundError):
        await services.my_ticket(ALICE, desk, "t9", NOW)


async def test_a_short_reference_matches_only_tickets_the_caller_may_open() -> None:
    desk = Desk([desk_row("ab12-mine", "medium", timedelta(hours=1)), {**desk_row("ab12-bob", "low", timedelta(0))}])
    desk.rows["ab12-bob"]["requester_id"] = "bob"
    assert await services.tickets_matching(ALICE, desk, " AB12 ") == ["ab12-mine"]
    assert await services.tickets_matching(SAM, desk, "ab12") == ["ab12-mine", "ab12-bob"]
    assert desk.listed == [
        ("ab12", "alice", services.TICKET_MATCHES),
        ("ab12", None, services.TICKET_MATCHES),
    ]


async def test_a_requester_answers_in_the_ticket_without_changing_its_status() -> None:
    desk = Desk(
        [desk_row("t1", "medium", timedelta(hours=1)), desk_row("t2", "medium", timedelta(hours=1), "RESOLVED")]
    )
    await services.reply_as_requester(ALICE, desk, "t1", "  It is the left monitor.  ")
    assert desk.comments == [("t1", "alice", "It is the left monitor.", None)]
    with pytest.raises(services.ConflictError, match="new request"):
        await services.reply_as_requester(ALICE, desk, "t2", "Still broken")
    with pytest.raises(services.InvalidQuestionError):
        await services.reply_as_requester(ALICE, desk, "t1", "   ")


async def test_my_requests_link_a_ticket_to_its_conversation() -> None:
    item = services._ticket_item({**desk_row("abcdef0123", "medium", timedelta(hours=1)), "latest_reply": None})
    assert item["ticket_id"] == "abcdef0123" and item["id"] == "TKT-abcdef01"


async def test_seeded_tickets_on_my_requests_and_the_desk_each_get_their_own_reference() -> None:
    first, second = "5eed5eed-0a1b-0c2d-8e3f-0000000000a1", "5eed5eed-0a1b-0c2d-8e3f-0000000000b2"
    rows = [{**desk_row(key, "medium", timedelta(hours=1)), "latest_reply": None} for key in (first, second)]
    assert [services._ticket_item(row)["id"] for row in rows] == ["TKT-000000a1", "TKT-000000b2"]
    assert [services._desk_item(row, NOW)["reference"] for row in rows] == ["TKT-000000a1", "TKT-000000b2"]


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


async def test_load_sampling_records_every_queue_backlog_and_the_documents_still_processing() -> None:
    reader, gauges = FakeBacklogReader({"ingest-cpu": 3, "ingest-gpu": 40, "agent": 0}), FakeLoadGauges()
    await services.sample_load(["ingest-cpu", "ingest-gpu", "agent"], reader, FakeProcessingDocuments(12), gauges)
    assert reader.read == ["ingest-cpu", "ingest-gpu", "agent"]
    assert gauges.backlogs == {"ingest-cpu": 3, "ingest-gpu": 40, "agent": 0}
    assert gauges.processing == [12]


async def test_load_sampling_skips_a_queue_it_cannot_read_and_still_records_the_rest() -> None:
    reader = FakeBacklogReader({"ingest-gpu": ConnectionError("temporal unreachable"), "tools": None, "agent": 7})
    gauges = FakeLoadGauges()
    await services.sample_load(["ingest-gpu", "tools", "agent"], reader, FakeProcessingDocuments(2), gauges)
    assert gauges.backlogs == {"agent": 7}
    assert gauges.processing == [2]


async def test_load_sampling_keeps_the_queue_backlogs_when_the_database_cannot_be_read() -> None:
    gauges = FakeLoadGauges()
    documents = FakeProcessingDocuments(OSError("database unreachable"))
    await services.sample_load(["reconciler"], FakeBacklogReader({"reconciler": 1}), documents, gauges)
    assert gauges.backlogs == {"reconciler": 1}
    assert gauges.processing == []


ROUTED = {
    "to-carol": ("run-1", "PENDING", False, "alice", "carol", "managers"),
    "to-frank": ("run-2", "PENDING", False, "bob", "frank", "managers"),
    "high-risk": ("run-3", "PENDING", False, "alice", None, "security-leads"),
    "anyone": ("run-4", "PENDING", False, "alice", None, "managers"),
    "escalated": ("run-5", "PENDING", True, "bob", "frank", "managers"),
}


async def test_each_approver_sees_only_what_was_routed_to_them() -> None:
    inbox = FakeInbox(dict(ROUTED))
    carol = [item["approval_id"] for item in await services.approvals_for(CAROL, inbox)]
    dave = [item["approval_id"] for item in await services.approvals_for(DAVE, inbox)]
    assert carol == ["to-carol", "anyone"]
    assert dave == ["high-risk", "escalated"]


async def test_an_approval_routed_to_someone_else_cannot_be_decided() -> None:
    inbox = FakeInbox(dict(ROUTED))
    with pytest.raises(services.ForbiddenError):
        await services.decide("to-frank", CAROL, True, inbox)
    with pytest.raises(services.ForbiddenError):
        await services.decide("high-risk", CAROL, True, inbox)
    outcome = await services.decide("high-risk", DAVE, True, inbox)
    assert (outcome.requester_id, outcome.target, outcome.role) == ("alice", "prod-db", "read")


async def test_the_requester_hears_the_decision() -> None:
    notifier = FakeNotifier()
    outcome = services.DecisionOutcome("a1", "run-1", False, "alice", "Payroll database", "write")
    people = FakeDirectory((DirectoryEntry("carol", "Carol Smith"),))
    await services.announce_decision(outcome, CAROL, "Use the reporting replica.", notifier, people)
    approved = services.DecisionOutcome("a2", "run-2", True, "alice", "Jira", "read")
    await services.announce_decision(approved, CAROL, "", notifier, people)
    await services.announce_decision(approved, DAVE, "", notifier, people)
    assert notifier.sent == [
        (
            ("alice",),
            "approval",
            "Your write access to Payroll database was denied",
            "Carol Smith denied it: Use the reporting replica.",
            "#requests",
        ),
        (("alice",), "approval", "Your read access to Jira was approved", "Carol Smith approved it.", "#requests"),
        (("alice",), "approval", "Your read access to Jira was approved", "dave approved it.", "#requests"),
    ]


BELL = (
    {"notification_id": 3, "title": "Your read access to Jira was approved", "read": False},
    {"notification_id": 2, "title": "Alice asks for write access", "read": False},
    {"notification_id": 1, "title": "Older", "read": True},
)


async def test_the_bell_shows_your_own_notifications_and_counts_the_unread_ones() -> None:
    feed = FakeNotificationFeed(BELL)
    bell = await services.notifications_for(ALICE, feed)
    assert (bell["unread"], [item["notification_id"] for item in bell["items"]]) == (2, [3, 2, 1])
    assert feed.asked == ["alice"]


async def test_the_bell_says_how_a_request_it_asked_you_about_turned_out() -> None:
    feed = FakeNotificationFeed(
        [
            {"notification_id": 4, "read": True, "subject_status": "APPROVED"},
            {"notification_id": 3, "read": True, "subject_status": "REJECTED"},
            {"notification_id": 2, "read": False, "subject_status": "EXPIRED"},
            {"notification_id": 1, "read": False, "subject_status": "PENDING"},
            {"notification_id": 0, "read": False},
        ]
    )
    bell = await services.notifications_for(ALICE, feed)
    assert [item["outcome"] for item in bell["items"]] == ["approved", "denied", "expired", None, None]
    assert "subject_status" not in bell["items"][0]
    assert bell["unread"] == 2


async def test_the_approver_bell_says_who_decided_and_where_an_ask_escalated_away() -> None:
    feed = FakeNotificationFeed(
        [
            {
                "notification_id": 5,
                "read": False,
                "subject_status": "PENDING",
                "escalation_level": 1,
                "escalated_to": "Dave Okafor",
            },
            {
                "notification_id": 4,
                "read": False,
                "subject_status": "PENDING",
                "escalation_level": 2,
                "escalated_to": None,
            },
            {
                "notification_id": 3,
                "read": False,
                "subject_status": "APPROVED",
                "escalation_level": 2,
                "decided_by": "Dave Okafor",
            },
            {"notification_id": 2, "read": False, "subject_status": "CANCELLED", "escalation_level": 0},
            {"notification_id": 1, "read": False, "subject_status": "PENDING", "escalation_level": 0},
        ]
    )
    bell = await services.notifications_for(CAROL, feed)
    assert [(item["outcome"], item["outcome_detail"]) for item in bell["items"]] == [
        ("escalated", "Dave Okafor"),
        ("escalated", "the security leads"),
        ("approved", "Dave Okafor"),
        ("withdrawn", None),
        (None, None),
    ]
    assert not {"escalation_level", "escalated_to", "decided_by"} & set(bell["items"][0])
    assert bell["unread"] == 1


async def test_notifications_are_marked_read_for_their_owner_only() -> None:
    feed = FakeNotificationFeed(BELL)
    assert await services.mark_notifications_read(ALICE, feed, [3]) == 1
    assert await services.mark_notifications_read(ALICE, feed, None) == 1
    assert feed.marked == [("alice", [3]), ("alice", None)]
