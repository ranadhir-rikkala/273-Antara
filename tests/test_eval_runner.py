import json

import httpx

from evals.run import (
    close_eval_incidents,
    deny_leftover_approvals,
    eval_headers,
    remove_fixtures,
    resolve_eval_tickets,
    upload_fixtures,
)


def client_for(handler) -> httpx.Client:
    return httpx.Client(base_url="http://api", transport=httpx.MockTransport(handler))


def test_cases_run_as_eval_users_so_demo_users_keep_clean_history() -> None:
    headers = eval_headers({"user": "alice", "groups": "employees"})
    assert headers == {"X-User-Id": "eval-alice", "X-User-Groups": "employees,evaluators"}


def test_fixture_documents_are_shared_only_with_eval_accounts_and_removed_by_their_uploader() -> None:
    shared, removed = [], []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "POST":
            shared.append((request.headers["X-User-Id"], request.content.split(b'name="groups"')[1].split(b"--")[0]))
            return httpx.Response(202, json={"document_id": f"d{len(shared)}"})
        if request.method == "DELETE":
            removed.append((request.url.path, request.headers["X-User-Groups"]))
            return httpx.Response(202, json={})
        return httpx.Response(200, json={"versions": [{"status": "READY"}]})

    with client_for(handler) as client:
        ids = upload_fixtures(client, timeout=5)
        remove_fixtures(client, ids)
    assert ids == ["d1", "d2"]
    assert {who for who, _ in shared} == {"eval-fixtures"}
    assert {groups.strip() for _, groups in shared} == {b"evaluators"}
    assert removed == [("/documents/d1", "managers,evaluators"), ("/documents/d2", "managers,evaluators")]


def test_only_approvals_opened_by_the_eval_suite_are_denied() -> None:
    denied = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            return httpx.Response(
                200,
                json=[
                    {"approval_id": "a1", "requester_id": "eval-alice"},
                    {"approval_id": "a2", "requester_id": "marcus"},
                ],
            )
        denied.append((request.url.path, json.loads(request.content)))
        return httpx.Response(202, json={})

    with client_for(handler) as client:
        deny_leftover_approvals(client)
    assert denied == [("/approvals/a1/decision", {"approved": False})]


def test_incidents_reported_only_by_eval_users_are_resolved() -> None:
    incidents = {
        "i1": {"status": "OPEN", "reports": [{"reporter_id": "eval-alice"}, {"reporter_id": "eval-bob"}]},
        "i2": {"status": "OPEN", "reports": [{"reporter_id": "eval-alice"}, {"reporter_id": "priya"}]},
    }
    resolved = []

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/ops/state":
            return httpx.Response(200, json={"incidents": [{"incident_id": key} for key in incidents]})
        if request.method == "GET":
            return httpx.Response(200, json=incidents[path.rsplit("/", 1)[1]])
        resolved.append((path, json.loads(request.content)["resolve"]))
        return httpx.Response(200, json={})

    with client_for(handler) as client:
        close_eval_incidents(client)
    assert resolved == [("/ops/incidents/i1/updates", True)]


def test_multi_fact_answers_must_contain_every_fact() -> None:
    from evals.run import check

    case = {"expect": {"status": "COMPLETED", "answer_contains_all": ["15 minutes", "4 hours"]}}
    both = {
        "status": "COMPLETED",
        "answer": "RPO is 15 minutes and RTO is 4 hours [1]",
        "citations": [{"document_id": "d"}],
    }
    one = {**both, "answer": "RPO is 15 minutes [1]"}
    assert check(case, both, {"d": "backup.md"}) == []
    assert check(case, one, {"d": "backup.md"}) == ["answer is missing 4 hours"]


def test_an_access_request_must_reach_the_approver_with_its_reason() -> None:
    from evals.run import check

    case = {"expect": {"status": "WAITING_APPROVAL", "approval_reason_contains": "Q4 revenue reconciliation"}}
    waiting = {"status": "WAITING_APPROVAL", "approval_id": "a1"}
    assert check(case, {**waiting, "approval_reason": "for the Q4 revenue reconciliation"}, {}) == []
    assert check(case, {**waiting, "approval_reason": ""}, {}) == [
        "approver sees reason '' without 'Q4 revenue reconciliation'"
    ]


def test_the_reason_the_approver_sees_is_read_from_the_inbox() -> None:
    from evals.run import approval_view

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["X-User-Groups"] == "managers,security-leads"
        return httpx.Response(200, json=[{"approval_id": "a1", "reason": "audit"}, {"approval_id": "a2"}])

    with client_for(handler) as client:
        assert approval_view(client, "a1") == {"approval_id": "a1", "reason": "audit"}
        assert approval_view(client, "missing") == {}


def test_an_access_request_must_reach_the_approver_with_the_lease_asked_for() -> None:
    from evals.run import check

    case = {"expect": {"status": "WAITING_APPROVAL", "approval_requested_seconds": 604800}}
    waiting = {"status": "WAITING_APPROVAL", "approval_id": "a1"}
    assert check(case, {**waiting, "approval_requested_seconds": 604800}, {}) == []
    assert check(case, {**waiting, "approval_requested_seconds": None}, {}) == [
        "approver sees a lease of None instead of 604800"
    ]


def test_a_clarifying_turn_must_ask_about_the_right_detail_and_offer_the_right_options() -> None:
    from evals.run import check

    case = {
        "expect": {
            "status": "COMPLETED",
            "no_approval": True,
            "clarify_field": "system",
            "clarify_options_include": ["prod-db", "analytics-sandbox"],
        }
    }
    asked = {
        "status": "COMPLETED",
        "clarify": {"field": "system", "options": [{"value": "prod-db"}, {"value": "analytics-sandbox"}]},
    }
    assert check(case, asked, {}) == []
    assert check(case, {"status": "COMPLETED", "approval_id": "a1"}, {}) == [
        "an approval was opened before the details were clear",
        "asked about None instead of system",
        "option prod-db was not offered",
        "option analytics-sandbox was not offered",
    ]


def test_a_conversation_answers_each_clarifying_question_in_the_run_that_asked_it() -> None:
    from evals.run import run_turns

    posted = []
    states = {
        "run-1": {"run_id": "run-1", "status": "COMPLETED", "answer": "Read or write access?"},
        "run-2": {"run_id": "run-2", "status": "WAITING_APPROVAL", "answer": None, "approval_id": "a1"},
    }

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "POST":
            posted.append(json.loads(request.content))
            return httpx.Response(202, json={"run_id": f"run-{len(posted)}"})
        return httpx.Response(200, json=states[request.url.path.rsplit("/", 1)[1]])

    case = {
        "user": "alice",
        "groups": "employees",
        "question": "I need access to Confluence for the onboarding docs",
        "expect": {"status": "COMPLETED"},
        "then": [{"reply": "Write", "expect": {"status": "WAITING_APPROVAL"}}],
    }
    with client_for(handler) as client:
        turns = run_turns(client, case, timeout=5)
    assert [expect for expect, _, _ in turns] == [{"status": "COMPLETED"}, {"status": "WAITING_APPROVAL"}]
    assert [state["run_id"] for _, state, _ in turns] == ["run-1", "run-2"]
    assert posted == [
        {"question": "I need access to Confluence for the onboarding docs", "history": []},
        {
            "question": "Write",
            "history": [
                {"question": "I need access to Confluence for the onboarding docs", "answer": "Read or write access?"}
            ],
            "reply_to": "run-1",
        },
    ]


def test_a_conversation_stops_when_a_turn_is_rejected() -> None:
    from evals.run import run_turns

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(422, json={"detail": "too long"})

    case = {"user": "alice", "groups": "employees", "question": "x", "expect": {"http": 422}}
    case["then"] = [{"reply": "y", "expect": {"status": "COMPLETED"}}]
    with client_for(handler) as client:
        turns = run_turns(client, case, timeout=5)
    assert [state for _, state, _ in turns] == [{"http": 422, "status": None}]


def test_open_tickets_the_eval_users_raised_are_resolved_from_the_desk() -> None:
    cases = [{"user": "alice", "groups": "employees"}, {"user": "alice", "groups": "employees"}]
    mine = [
        {"kind": "ticket", "ticket_id": "t1", "open": True},
        {"kind": "ticket", "ticket_id": "t2", "open": False},
        {"kind": "access", "id": "a1", "open": True},
    ]
    asked, resolved = [], []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            asked.append(request.headers["X-User-Id"])
            return httpx.Response(200, json=mine)
        resolved.append((request.url.path, request.headers["X-User-Groups"], json.loads(request.content)["resolve"]))
        return httpx.Response(200, json={})

    with client_for(handler) as client:
        resolve_eval_tickets(client, cases)
    assert asked == ["eval-alice"]
    assert resolved == [("/desk/tickets/t1/replies", "service-desk", True)]
