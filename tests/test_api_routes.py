import httpx
import pytest
from temporalio.exceptions import WorkflowAlreadyStartedError
from temporalio.service import RPCError, RPCStatusCode

from api import app as api_app
from api import auth
from api.catalog import router as catalog_router
from api.directory import router as directory_router
from common.models import AgentRunState, Clarification, PendingAccess
from tests.fakes import (
    FakeCatalog,
    FakeDirectory,
    FakeNotificationFeed,
    FakeNotifier,
    FakeObjectStore,
    FakePendingRequests,
    FakeResources,
    FakeRoleChains,
    FakeRoleChanges,
)

ALICE = {"X-User-Id": "alice", "X-User-Groups": "employees"}
BOB = {"X-User-Id": "bob", "X-User-Groups": "contractors"}
SAM = {"X-User-Id": "sam", "X-User-Groups": "service-desk,employees"}
DAVE = {"X-User-Id": "dave", "X-User-Groups": "security-leads,employees"}
DOCUMENTS = {
    "secret": {
        "document_id": "secret",
        "title": "runbook.md",
        "owner_id": "dave",
        "groups": ["security-leads"],
        "deleted": False,
    },
    "handbook": {
        "document_id": "handbook",
        "title": "handbook.md",
        "owner_id": "alice",
        "groups": ["employees"],
        "deleted": False,
    },
}


class Handle:
    def __init__(self, state: AgentRunState | None) -> None:
        self._state = state

    async def query(self, name: str, result_type: object = None, rpc_timeout: object = None) -> AgentRunState:
        if self._state is None:
            raise RPCError("missing", RPCStatusCode.NOT_FOUND, b"")
        return self._state

    async def signal(self, name: str, arg: object) -> None:
        if self._state is None:
            raise RPCError("missing", RPCStatusCode.NOT_FOUND, b"")
        self._state.flags.append(f"{name}:{arg.approved}")


class Temporal:
    def __init__(self) -> None:
        self.started: list[str] = []
        self.args: list[object] = []
        self.runs = {"agent-dave": AgentRunState(status="COMPLETED", answer="key [redacted]", requester_id="dave")}

    async def start_workflow(self, workflow: str, arg: object, id: str, task_queue: str) -> None:
        if id in self.started:
            raise WorkflowAlreadyStartedError(id, workflow)
        self.started.append(id)
        self.args.append(arg)

    def get_workflow_handle(self, run_id: str, result_type: type | None = None) -> Handle:
        return Handle(self.runs.get(run_id))


@pytest.fixture
def temporal() -> Temporal:
    return Temporal()


@pytest.fixture
async def client(temporal: Temporal):
    api_app.app.dependency_overrides = {
        api_app.catalog: lambda: FakeCatalog(dict(DOCUMENTS)),
        api_app.temporal: lambda: temporal,
        api_app.objects: lambda: FakeObjectStore(),
        api_app.admission: lambda: None,
        api_app.admit_ingest: lambda: None,
        auth.directory_lookup: lambda: FakeDirectory(()),
    }
    transport = httpx.ASGITransport(app=api_app.app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as http:
        yield http
    api_app.app.dependency_overrides = {}


async def test_document_details_need_a_login_and_a_group_that_may_read_it(client: httpx.AsyncClient) -> None:
    assert (await client.get("/documents/secret")).status_code == 401
    assert (await client.get("/documents/secret", headers=BOB)).status_code == 404
    assert (await client.get("/documents/secret", headers=ALICE)).status_code == 404
    assert (await client.get("/documents/secret", headers=DAVE)).json()["title"] == "runbook.md"


async def test_only_owners_and_publishers_can_delete_documents(client: httpx.AsyncClient, temporal: Temporal) -> None:
    assert (await client.delete("/documents/secret")).status_code == 401
    assert (await client.delete("/documents/secret", headers=BOB)).status_code == 404
    assert (
        await client.delete("/documents/handbook", headers={"X-User-Id": "carol", "X-User-Groups": "employees"})
    ).status_code == 403
    assert temporal.started == []
    assert (await client.delete("/documents/handbook", headers=ALICE)).status_code == 202
    assert (await client.delete("/documents/secret", headers=DAVE)).status_code == 202
    assert temporal.started == ["delete-handbook", "delete-secret"]


async def test_a_run_can_be_read_only_by_the_person_who_asked(client: httpx.AsyncClient) -> None:
    assert (await client.get("/agent/runs/agent-dave")).status_code == 401
    assert (await client.get("/agent/runs/agent-dave", headers=BOB)).status_code == 404
    assert (await client.get("/agent/runs/agent-dave", headers=DAVE)).json()["answer"] == "key [redacted]"
    assert (await client.get("/agent/runs/agent-missing", headers=DAVE)).status_code == 404


async def test_a_reply_answers_the_question_its_run_asked_only_for_the_asker(
    client: httpx.AsyncClient, temporal: Temporal
) -> None:
    api_app.app.dependency_overrides[api_app.admit_agent] = lambda: None
    question = Clarification("request_access", "role", "Read or write?", {"system": "Jira"})
    temporal.runs["agent-asked"] = AgentRunState(status="COMPLETED", requester_id="alice", clarify=question)
    body = {"question": "Write", "reply_to": "agent-asked"}
    assert (await client.post("/agent/runs", json=body, headers=ALICE)).status_code == 202
    assert (await client.post("/agent/runs", json=body, headers=DAVE)).status_code == 202
    gone = {"question": "Write", "reply_to": "agent-gone"}
    assert (await client.post("/agent/runs", json=gone, headers=ALICE)).status_code == 202
    assert (await client.post("/agent/runs", json={"question": "Write"}, headers=ALICE)).status_code == 202
    assert [arg.pending for arg in temporal.args] == [question, None, None, None]


async def test_uploads_refuse_other_groups_and_oversized_files(client: httpx.AsyncClient, temporal: Temporal) -> None:
    poison = await client.post(
        "/documents", headers=BOB, files={"file": ("x.md", b"x", "text/markdown")}, data={"groups": "security-leads"}
    )
    assert poison.status_code == 403
    reader = await client.post(
        "/documents", headers=ALICE, files={"file": ("x.md", b"x", "text/markdown")}, data={"groups": "employees"}
    )
    assert reader.status_code == 403
    big = await client.post(
        "/documents",
        headers=SAM,
        files={"file": ("big.txt", b"a" * (5 * 1024 * 1024 + 1), "text/plain")},
        data={"groups": "employees"},
    )
    assert big.status_code == 413
    assert temporal.started == []
    ok = await client.post(
        "/documents", headers=SAM, files={"file": ("ok.md", b"ok", "text/markdown")}, data={"groups": "employees"}
    )
    assert ok.status_code == 202 and temporal.started == [ok.json()["workflow_id"]]


async def test_trace_summaries_need_a_login_and_a_valid_trace_id(client: httpx.AsyncClient) -> None:
    assert (await client.get("/traces/" + "a" * 32)).status_code == 401
    assert (await client.get("/traces/not-a-trace", headers=ALICE)).status_code == 404


async def test_documents_can_be_looked_up_by_exact_title(client: httpx.AsyncClient) -> None:
    catalog = FakeCatalog()
    api_app.app.dependency_overrides[api_app.catalog] = lambda: catalog
    response = await client.get("/documents", params={"title": "vpn-faq.md"}, headers=ALICE)
    assert response.status_code == 200
    assert catalog.listed == (["employees"], "vpn-faq.md")


@pytest.fixture
def password_mode(monkeypatch):
    from common.config import settings
    from common.passwords import hash_password

    monkeypatch.setattr(settings, "auth_mode", "password")
    monkeypatch.setattr(settings, "session_secret", "s" * 32)
    monkeypatch.setattr(
        settings,
        "login_users",
        {
            "alice": {"groups": ["employees"], "password": hash_password("alice-pw", iterations=1000)},
            "erin": {"groups": ["operators"], "password": hash_password("erin-pw", iterations=1000)},
        },
    )


async def test_signing_in_sets_a_cookie_that_later_requests_use(client: httpx.AsyncClient, password_mode) -> None:
    assert (await client.post("/auth/login", json={"username": "alice", "password": "nope"})).status_code == 401
    assert (await client.get("/documents", headers=ALICE)).status_code == 401
    response = await client.post("/auth/login", json={"username": "alice", "password": "alice-pw"})
    assert response.status_code == 200
    assert response.json() == {"user_id": "alice", "groups": ["employees"]}
    assert "httponly" in response.headers["set-cookie"].lower()
    assert "secure" not in response.headers["set-cookie"].lower()
    assert (await client.get("/auth/me")).json() == {"user_id": "alice", "groups": ["employees"]}
    assert (await client.get("/documents")).status_code == 200
    assert (await client.post("/auth/logout")).status_code == 204
    assert (await client.get("/auth/me")).status_code == 401


async def test_sessions_are_secure_cookies_behind_https(client: httpx.AsyncClient, password_mode) -> None:
    response = await client.post(
        "/auth/login", json={"username": "erin", "password": "erin-pw"}, headers={"X-Forwarded-Proto": "https"}
    )
    assert "secure" in response.headers["set-cookie"].lower()


async def test_tool_pages_are_for_operators_only(client: httpx.AsyncClient, password_mode) -> None:
    response = await client.get("/auth/check/operators")
    assert response.status_code == 302 and response.headers["location"] == "/#operations"
    await client.post("/auth/login", json={"username": "alice", "password": "alice-pw"})
    assert (await client.get("/auth/check/operators")).status_code == 403
    await client.post("/auth/login", json={"username": "erin", "password": "erin-pw"})
    assert (await client.get("/auth/check/operators")).status_code == 204


async def test_auth_config_names_the_environment_and_lists_users_only_in_password_mode(
    client: httpx.AsyncClient, monkeypatch
) -> None:
    from common.config import settings

    config = (await client.get("/auth/config")).json()
    assert config["environment"] == "local · k3s" and config["users"] == []
    monkeypatch.setattr(settings, "environment_label", "aws · k3s")
    monkeypatch.setattr(settings, "auth_mode", "password")
    monkeypatch.setattr(settings, "login_users", {"erin": {}, "alice": {}})
    config = (await client.get("/auth/config")).json()
    assert config["environment"] == "aws · k3s" and config["users"] == ["alice", "erin"]


async def test_the_document_list_marks_what_each_user_may_delete(client: httpx.AsyncClient) -> None:
    listed = (await client.get("/documents", headers=ALICE)).json()
    assert [(d["document_id"], d["can_delete"]) for d in listed] == [("handbook", True)]
    listed = (await client.get("/documents", headers=DAVE)).json()
    assert sorted((d["document_id"], d["can_delete"]) for d in listed) == [("handbook", True), ("secret", True)]


async def test_deleting_a_document_twice_is_accepted_both_times(client: httpx.AsyncClient, temporal: Temporal) -> None:
    first = await client.delete("/documents/handbook", headers=ALICE)
    second = await client.delete("/documents/handbook", headers=ALICE)
    assert (first.status_code, second.status_code) == (202, 202)
    assert temporal.started == ["delete-handbook"]


async def test_the_web_app_and_its_assets_are_served(client: httpx.AsyncClient, tmp_path, monkeypatch) -> None:
    (tmp_path / "assets").mkdir()
    (tmp_path / "index.html").write_text("<div id=root></div>")
    (tmp_path / "assets" / "app.js").write_text("console.log(1)")
    monkeypatch.setattr(api_app, "APP_DIR", tmp_path)
    page = await client.get("/")
    assert (
        page.status_code == 200 and page.text == "<div id=root></div>" and page.headers["cache-control"] == "no-cache"
    )
    script = await client.get("/assets/app.js")
    assert script.status_code == 200 and script.headers["content-type"].startswith("text/javascript")
    assert "immutable" in script.headers["cache-control"]
    assert (await client.get("/assets/../app.py")).status_code == 404


async def test_a_missing_web_build_says_how_to_build_it(client: httpx.AsyncClient, tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(api_app, "APP_DIR", tmp_path / "missing")
    page = await client.get("/")
    assert page.status_code == 503 and "npm run build" in page.text


class Dashboards:
    def __init__(self, found: str | None, title: str = "Antara operations") -> None:
        self.found = found
        self.title = title

    async def find(self, title: str) -> str | None:
        assert title == self.title
        return self.found


@pytest.mark.parametrize(("found", "location"), [("abc", "/signoz/dashboard/abc"), (None, "/signoz/dashboard")])
async def test_the_ops_console_opens_the_signoz_operations_dashboard(
    client: httpx.AsyncClient, found: str | None, location: str
) -> None:
    api_app.app.dependency_overrides[api_app.dashboards] = lambda: Dashboards(found)
    response = await client.get("/ops")
    assert response.status_code == 302 and response.headers["location"] == location


async def test_auth_config_tells_the_app_where_signoz_and_temporal_are(client: httpx.AsyncClient, monkeypatch) -> None:
    from common.config import settings

    monkeypatch.setattr(settings, "signoz_public_url", "http://localhost:8301/signoz/")
    monkeypatch.setattr(settings, "temporal_ui_url", "http://localhost:8243")
    monkeypatch.setattr(settings, "llm_model", "qwen2.5-lite")
    config = (await client.get("/auth/config")).json()
    assert config["model"] == "qwen2.5-lite"
    assert config["signoz_url"] == "http://localhost:8301/signoz" and config["temporal_url"] == "http://localhost:8243"


async def test_auth_config_names_this_deployment_and_its_standby_peer(client: httpx.AsyncClient, monkeypatch) -> None:
    from common.config import settings

    config = (await client.get("/auth/config")).json()
    assert config["deployment"] == "" and config["peer"] is None
    monkeypatch.setattr(settings, "cloud_project", "antara-273-gke")
    monkeypatch.setattr(settings, "deployment_name", "GKE")
    monkeypatch.setattr(settings, "peer_name", "VM")
    monkeypatch.setattr(settings, "peer_url", "https://vm.example/")
    config = (await client.get("/auth/config")).json()
    assert config["deployment"] == "GKE" and config["peer"] == {"name": "VM", "url": "https://vm.example"}
    assert "cloud_project" not in config


async def test_the_architecture_details_are_for_signed_in_staff_not_contractors(
    client: httpx.AsyncClient, monkeypatch
) -> None:
    from common.config import settings

    monkeypatch.setattr(settings, "cloud_project", "antara-273-gke")
    monkeypatch.setattr(settings, "deployment_name", "GKE")
    assert (await client.get("/architecture", headers=BOB)).status_code == 403
    assert (await client.get("/architecture", headers=ALICE)).json() == {
        "deployment": "GKE",
        "cloud_project": "antara-273-gke",
    }


async def test_health_is_readable_from_the_peer_deployment(client: httpx.AsyncClient) -> None:
    response = await client.get("/healthz", headers={"Origin": "https://vm.example"})
    assert response.json() == {"ok": True} and response.headers["access-control-allow-origin"] == "*"


class Boundary:
    async def latest_boundary_check(self) -> dict[str, object] | None:
        from datetime import UTC, datetime

        return {"blocked": 4, "total": 4, "at": datetime.now(UTC), "reachable": ["leak.example"]}


async def test_anyone_signed_in_can_see_whether_the_boundary_is_sealed(client: httpx.AsyncClient) -> None:
    api_app.app.dependency_overrides[api_app.boundary_log] = lambda: Boundary()
    assert (await client.get("/boundary")).status_code == 401
    body = (await client.get("/boundary", headers=BOB)).json()
    assert body["state"] == "sealed" and body["total"] == 4 and "reachable" not in body


class Requests:
    async def tickets_of(self, requester_id: str, limit: int) -> list[dict[str, object]]:
        from datetime import UTC, datetime

        now = datetime.now(UTC)
        return [
            {
                "ticket_id": f"{requester_id}-ticket",
                "title": "Dock",
                "status": "OPEN",
                "created_at": now,
                "updated_at": now,
            }
        ]

    async def access_of(self, requester_id: str, limit: int) -> list[dict[str, object]]:
        return []

    async def reported_by(self, reporter_id: str, limit: int) -> list[dict[str, object]]:
        return []


async def test_people_see_only_their_own_requests(client: httpx.AsyncClient) -> None:
    api_app.app.dependency_overrides[api_app.request_log] = lambda: Requests()
    api_app.app.dependency_overrides[api_app.incident_feed] = lambda: Requests()
    assert (await client.get("/me/requests")).status_code == 401
    mine = (await client.get("/me/requests", headers=BOB)).json()
    assert [item["id"] for item in mine] == ["TKT-bob-tick"] and mine[0]["kind"] == "ticket"


class DeskFake:
    def __init__(self) -> None:
        from datetime import UTC, datetime

        now = datetime.now(UTC)
        self.row = {
            "ticket_id": "t1",
            "title": "Dock",
            "priority": "medium",
            "status": "OPEN",
            "requester_id": "alice",
            "assignee_id": None,
            "created_at": now,
            "updated_at": now,
            "description": "d",
            "comments": [],
        }
        self.events: list[str] = []

    async def tickets(self, open_only: bool, assignee_id: str | None, limit: int) -> list[dict[str, object]]:
        return [self.row]

    async def ticket(self, ticket_id: str) -> dict[str, object] | None:
        return self.row if ticket_id == "t1" else None

    async def assign(self, ticket_id: str, assignee_id: str) -> None:
        self.row["assignee_id"] = assignee_id
        self.events.append(f"assign {assignee_id}")

    async def comment(self, ticket_id: str, author_id: str, text: str, status: str | None) -> None:
        self.events.append(f"comment {text} {status}")

    async def handoff(self, run_id: str, requester_id: str, title: str, description: str, priority: str) -> str:
        self.events.append(f"handoff {run_id} {requester_id}")
        return "abcdef12-0000"


async def test_the_desk_routes_are_for_the_service_desk_only(client: httpx.AsyncClient) -> None:
    desk = DeskFake()
    api_app.app.dependency_overrides[api_app.ticket_desk] = lambda: desk
    assert (await client.get("/desk/tickets")).status_code == 401
    assert (await client.get("/desk/tickets", headers=ALICE)).status_code == 403
    assert (await client.get("/desk/tickets?show=everything", headers=SAM)).status_code == 422
    assert (await client.get("/desk/tickets", headers=SAM)).json()[0]["reference"] == "TKT-t1"
    assert (await client.get("/desk/tickets/t9", headers=SAM)).status_code == 404
    assert (await client.post("/desk/tickets/t1/assign", headers=SAM)).json()["reference"] == "TKT-t1"
    reply = await client.post("/desk/tickets/t1/replies", headers=SAM, json={"text": "Done", "resolve": True})
    assert reply.status_code == 200 and desk.events == ["assign sam", "comment Done RESOLVED"]
    desk.row["status"] = "RESOLVED"
    assert (await client.post("/desk/tickets/t1/assign", headers=SAM)).status_code == 409


async def test_only_the_asker_can_hand_an_answer_to_a_person(client: httpx.AsyncClient) -> None:
    desk = DeskFake()
    api_app.app.dependency_overrides[api_app.ticket_desk] = lambda: desk
    body = {"question": "How do I fix my dock?"}
    assert (await client.post("/agent/runs/agent-dave/handoff", json=body)).status_code == 401
    assert (await client.post("/agent/runs/agent-dave/handoff", json=body, headers=ALICE)).status_code == 404
    assert (await client.post("/agent/runs/agent-missing/handoff", json=body, headers=DAVE)).status_code == 404
    blank = await client.post("/agent/runs/agent-dave/handoff", json={"question": " "}, headers=DAVE)
    assert blank.status_code == 422
    made = await client.post("/agent/runs/agent-dave/handoff", json=body, headers=DAVE)
    assert made.status_code == 201 and made.json()["reference"] == "TKT-abcdef12"
    assert desk.events == ["handoff agent-dave dave"]


async def test_a_request_card_is_served_only_to_the_asker_and_only_for_requests(
    client: httpx.AsyncClient, temporal: Temporal
) -> None:
    from datetime import UTC, datetime

    class Approvals(Requests):
        async def access_of(self, requester_id: str, limit: int) -> list[dict[str, object]]:
            now = datetime.now(UTC)
            row = {"approval_id": "a1", "system": "prod db", "role": "read", "reason": "Q4", "status": "PENDING"}
            return [{**row, "escalated": False, "created_at": now, "decided_at": None, "expires_at": None}]

    api_app.app.dependency_overrides[api_app.request_log] = lambda: Approvals()
    api_app.app.dependency_overrides[api_app.incident_feed] = lambda: Approvals()
    temporal.runs["agent-ask"] = AgentRunState(status="WAITING_APPROVAL", approval_id="a1", requester_id="dave")
    assert (await client.get("/agent/runs/agent-ask/surface", headers=ALICE)).status_code == 404
    assert (await client.get("/agent/runs/agent-dave/surface", headers=DAVE)).status_code == 404
    [message] = (await client.get("/agent/runs/agent-ask/surface", headers=DAVE)).json()
    texts = [c.get("text") for c in message["createSurface"]["components"]]
    assert "Read access to prod db" in texts and "Waiting on a manager" in texts


async def test_a_document_preview_and_its_file_are_only_for_readers(client: httpx.AsyncClient) -> None:
    version = {
        "version_id": "v1",
        "status": "READY",
        "object_key": "raw/s",
        "text_key": "text/s",
        "content_type": "text/markdown",
    }
    document = {**DOCUMENTS["secret"], "active_version_id": "v1", "versions": [version]}
    api_app.app.dependency_overrides[api_app.catalog] = lambda: FakeCatalog({"secret": document})
    api_app.app.dependency_overrides[api_app.objects] = lambda: FakeObjectStore(
        {"text/s": b"# Runbook", "raw/s": b"raw"}
    )
    assert (await client.get("/documents/secret/content", headers=ALICE)).status_code == 404
    assert (await client.get("/documents/secret/file", headers=ALICE)).status_code == 404
    assert (await client.get("/documents/secret/content", headers=DAVE)).json()["text"] == "# Runbook"
    file = await client.get("/documents/secret/file", headers=DAVE)
    assert file.content == b"raw" and file.headers["content-disposition"].startswith("inline")
    assert file.headers["cache-control"] == "private, no-store"


async def test_the_kubernetes_dashboard_has_its_own_short_link(client: httpx.AsyncClient) -> None:
    api_app.app.dependency_overrides[api_app.dashboards] = lambda: Dashboards("k8s", "Antara Kubernetes")
    response = await client.get("/ops/kubernetes")
    assert response.status_code == 302 and response.headers["location"] == "/signoz/dashboard/k8s"


@pytest.fixture
def directory(client: httpx.AsyncClient, temporal: Temporal) -> FakeRoleChanges:
    people = FakeDirectory()
    changes = FakeRoleChanges(people)
    api_app.app.dependency_overrides[directory_router.role_chains] = lambda: None
    api_app.app.dependency_overrides[directory_router.acting_for] = lambda: []
    api_app.app.dependency_overrides[directory_router.temporal] = lambda: temporal
    api_app.app.dependency_overrides[auth.directory_lookup] = lambda: people
    api_app.app.dependency_overrides[directory_router.people] = lambda: people
    api_app.app.dependency_overrides[directory_router.role_changes] = lambda: changes
    api_app.app.dependency_overrides[directory_router.notifier] = FakeNotifier
    return changes


def as_user(user: str, groups: str = "employees") -> dict[str, str]:
    return {"X-User-Id": user, "X-User-Groups": groups}


async def test_roles_come_from_the_directory_not_from_what_the_browser_claims(
    client: httpx.AsyncClient, directory: FakeRoleChanges
) -> None:
    directory.directory.entries["alice"].groups = ["employees", "managers"]
    me = (await client.get("/auth/me", headers=as_user("alice", "operators"))).json()
    assert (me["groups"], me["display_name"], me["title"], me["manager_id"]) == (
        ["employees", "managers"],
        "Alice",
        "Analyst",
        "carol",
    )


async def test_a_disabled_account_is_refused(client: httpx.AsyncClient, directory: FakeRoleChanges) -> None:
    directory.directory.entries["bob"].active = False
    assert (await client.get("/auth/me", headers=as_user("bob", "contractors"))).status_code == 403


async def test_promoting_alice_takes_a_manager_request_and_a_security_lead_approval(
    client: httpx.AsyncClient, directory: FakeRoleChanges
) -> None:
    body = {"add": ["managers"], "remove": [], "reason": "Takes over the finance approvals"}
    asked = await client.post("/directory/users/alice/role-changes", json=body, headers=as_user("carol"))
    change_id = asked.json()["change_id"]
    decided = await client.post(
        f"/directory/role-changes/{change_id}/decision", json={"approve": True}, headers=as_user("dave")
    )
    me = (await client.get("/auth/me", headers=as_user("alice"))).json()
    people = (await client.get("/directory", headers=as_user("dave"))).json()
    assert (asked.status_code, decided.json()["status"], me["groups"]) == (201, "APPROVED", ["employees", "managers"])
    assert people["changes"][0]["status"] == "APPROVED"


async def test_a_chained_role_change_starts_its_approval_workflow_and_signals_each_step(
    client: httpx.AsyncClient, directory: FakeRoleChanges, temporal: Temporal
) -> None:
    chains = FakeRoleChains()
    api_app.app.dependency_overrides[directory_router.role_chains] = lambda: chains
    body = {"add": ["operators"], "remove": [], "reason": "Joins the on-call rota"}
    asked = await client.post("/directory/users/alice/role-changes", json=body, headers=as_user("dave"))
    change_id = asked.json()["change_id"]
    assert temporal.started == [f"role-change-{change_id}"]
    temporal.runs[f"role-change-{change_id}"] = AgentRunState(status="RUNNING")
    await chains.activate(change_id, 1)
    decided = await client.post(
        f"/directory/role-changes/{change_id}/decision", json={"approve": True}, headers=as_user("carol")
    )
    assert decided.json()["status"] == "STEP_APPROVED"
    assert temporal.runs[f"role-change-{change_id}"].flags == ["approval:True"]
    view = (await client.get("/directory", headers=as_user("dave"))).json()
    assert view["changes"][0]["chain"]["steps"][0]["decided_by"] == "carol"


async def test_role_change_errors_map_to_http_codes(client: httpx.AsyncClient, directory: FakeRoleChanges) -> None:
    body = {"add": ["managers"], "remove": [], "reason": "Takes over the finance approvals"}
    forbidden = await client.post("/directory/users/erin/role-changes", json=body, headers=as_user("alice"))
    missing = await client.post("/directory/users/nobody/role-changes", json=body, headers=as_user("dave"))
    invalid = await client.post(
        "/directory/users/alice/role-changes", json={**body, "add": ["employees"]}, headers=as_user("carol")
    )
    unknown = await client.post(
        "/directory/role-changes/chg-9/decision", json={"approve": True}, headers=as_user("dave")
    )
    assert [r.status_code for r in (forbidden, missing, invalid, unknown)] == [403, 404, 422, 404]


async def test_the_notification_bell_lists_and_clears_your_notifications(client: httpx.AsyncClient) -> None:
    feed = FakeNotificationFeed(
        [{"notification_id": 1, "title": "Your read access to Jira was approved", "read": False}]
    )
    api_app.app.dependency_overrides[api_app.notification_feed] = lambda: feed
    listed = await client.get("/notifications", headers=ALICE)
    assert (listed.status_code, listed.json()["unread"]) == (200, 1)
    cleared = await client.post("/notifications/read", json={}, headers=ALICE)
    assert cleared.json() == {"marked": 1}
    assert feed.marked == [("alice", None)]
    one = await client.post("/notifications/read", json={"ids": [1]}, headers=ALICE)
    assert one.json() == {"marked": 0}


async def test_every_screen_reads_the_approval_step_sla_the_workflow_uses(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(api_app.settings, "approval_step_sla_seconds", 14400)
    answered = await client.get("/approvals/policy", headers=ALICE)
    assert (answered.status_code, answered.json()) == (200, {"step_sla_seconds": 14400})


@pytest.fixture
def catalog(client: httpx.AsyncClient, temporal: Temporal) -> Temporal:
    api_app.app.dependency_overrides[catalog_router.resources] = lambda: FakeResources()
    api_app.app.dependency_overrides[catalog_router.people] = lambda: FakeDirectory()
    api_app.app.dependency_overrides[catalog_router.temporal] = lambda: temporal
    api_app.app.dependency_overrides[catalog_router.pending] = lambda: FakePendingRequests(
        {("alice", "prod-db", "read"): PendingAccess("abcdef12-0000", "carol", "managers")}
    )
    return temporal


async def test_the_catalog_lists_resources_with_their_approval_paths(
    client: httpx.AsyncClient, catalog: Temporal
) -> None:
    listed = await client.get("/catalog", headers=ALICE)
    assert listed.status_code == 200
    assert {item["resource_id"] for item in listed.json()["resources"]} == {"prod-db", "payroll-db", "jira"}
    jira = next(item for item in listed.json()["resources"] if item["resource_id"] == "jira")
    assert jira["durations"]["read"][0] == {"label": "1 hour", "seconds": 3600}


async def test_requesting_access_from_the_catalog_starts_a_run(client: httpx.AsyncClient, catalog: Temporal) -> None:
    body = {"role": "read", "reason": "Sprint planning for the finance team"}
    started = await client.post("/catalog/resources/jira/requests", json=body, headers=ALICE)
    assert started.status_code == 202
    assert catalog.started == [started.json()["run_id"]]
    assert (await client.post("/catalog/resources/jira/requests", json=body, headers=BOB)).status_code == 403
    assert (await client.post("/catalog/resources/nope/requests", json=body, headers=ALICE)).status_code == 404
    week = {**body, "lease_seconds": 7 * 86400}
    assert (await client.post("/catalog/resources/jira/requests", json=week, headers=ALICE)).status_code == 202
    tiny = {**body, "lease_seconds": 5}
    assert (await client.post("/catalog/resources/jira/requests", json=tiny, headers=ALICE)).status_code == 422
    short = {"role": "read", "reason": "x"}
    assert (await client.post("/catalog/resources/jira/requests", json=short, headers=ALICE)).status_code == 422


async def test_requesting_access_already_waiting_answers_with_the_open_request(
    client: httpx.AsyncClient, catalog: Temporal
) -> None:
    body = {"role": "read", "reason": "Sprint planning for the finance team"}
    again = await client.post("/catalog/resources/prod-db/requests", json=body, headers=ALICE)
    assert again.status_code == 409
    assert again.json()["detail"].startswith("You already asked for read access to Production database")
    assert again.headers["X-Approval-Id"] == "abcdef12-0000"
    assert catalog.started == []


class VerifyHandle:
    def __init__(self, result: object) -> None:
        self._result = result

    async def result(self) -> object:
        return self._result


class VerifyTemporal:
    def __init__(self, result: object) -> None:
        self.started: list[tuple[str, object, str]] = []
        self._result = result

    async def start_workflow(self, workflow: str, arg: object, id: str, task_queue: str) -> VerifyHandle:
        self.started.append((workflow, arg, task_queue))
        return VerifyHandle(self._result)


class LiveGrants:
    async def live_for(self, user_id: str) -> list[dict]:
        return [{"grant_id": "g-1", "system": "Finance ledger (BigQuery)"}] if user_id == "alice" else []

    async def owner_of(self, grant_id: str) -> str | None:
        return "alice" if grant_id in ("g-1", "g-sim") else None


async def test_verifying_a_grant_asks_the_tools_workers_through_temporal(client: httpx.AsyncClient) -> None:
    live = VerifyTemporal({"grant_id": "g-1", "connector": "bigquery", "live": True})
    api_app.app.dependency_overrides[catalog_router.grants] = lambda: LiveGrants()
    api_app.app.dependency_overrides[catalog_router.temporal] = lambda: live
    assert (await client.get("/catalog/grants", headers=ALICE)).json()[0]["grant_id"] == "g-1"
    checked = await client.post("/catalog/grants/g-1/verify", headers=ALICE)
    assert (checked.status_code, checked.json()["live"]) == (200, True)
    assert live.started == [("VerifyAccessWorkflow", "g-1", "tools")]
    assert (await client.post("/catalog/grants/g-1/verify", headers=BOB)).status_code == 403
    assert (await client.post("/catalog/grants/g-404/verify", headers=ALICE)).status_code == 404
    api_app.app.dependency_overrides[catalog_router.temporal] = lambda: VerifyTemporal(None)
    assert (await client.post("/catalog/grants/g-sim/verify", headers=ALICE)).status_code == 404


def test_a_chain_decision_response_carries_its_step_and_whether_it_was_final() -> None:
    route = next(r for r in api_app.app.routes if getattr(r, "path", "") == "/approvals/{approval_id}/decision")
    body = {"approval_id": "a1", "run_id": "run-1", "decision": "approved", "final": False, "step": 1, "total": 2}
    value, errors = route.response_field.validate(body, {}, loc=("response",))
    assert not errors and value == body
