import json

import httpx

from evals.run import close_eval_incidents, deny_leftover_approvals, eval_headers


def client_for(handler) -> httpx.Client:
    return httpx.Client(base_url="http://api", transport=httpx.MockTransport(handler))


def test_cases_run_as_eval_users_so_demo_users_keep_clean_history() -> None:
    headers = eval_headers({"user": "alice", "groups": "employees"})
    assert headers == {"X-User-Id": "eval-alice", "X-User-Groups": "employees"}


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
    from evals.run import approval_reason

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["X-User-Groups"] == "managers,security-leads"
        return httpx.Response(200, json=[{"approval_id": "a1", "reason": "audit"}, {"approval_id": "a2"}])

    with client_for(handler) as client:
        assert approval_reason(client, "a1") == "audit"
        assert approval_reason(client, "a2") == ""
        assert approval_reason(client, "missing") == ""
