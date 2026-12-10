from typing import Any

from api import services as desk
from api.admission import Overloaded
from api.mcp import services
from common.models import AgentRunState, ChunkResult, RunStatus, UserContext

ALICE = UserContext("alice", ["employees"])
BOB = UserContext("bob", ["contractors"])
VPN_GUIDE = {"document_id": "d-1", "title": "VPN guide", "status": "READY", "version_number": 2, "owner_id": "dave"}
WIFI_FAQ = {"document_id": "d-2", "title": "Wi-Fi FAQ", "status": "PROCESSING", "version_number": 1, "owner_id": "erin"}


def chunk(document_id: str, page: int) -> ChunkResult:
    return ChunkResult(document_id, "v-1", f"c-{page}", "Reset the token from the portal.", page, 0.82)


class Knowledge:
    def __init__(self) -> None:
        self.asked: list[tuple[str, str]] = []
        self.state: AgentRunState | None = AgentRunState(
            status=RunStatus.COMPLETED,
            answer="Reset your VPN token from the self-service portal.",
            citations=[chunk("d-1", 3), chunk("d-1", 3), chunk("d-9", 1)],
            requester_id="alice",
        )
        self.busy: Overloaded | None = None

    async def ask(self, actor: UserContext, question: str) -> str:
        if self.busy:
            raise self.busy
        self.asked.append((actor.user_id, question))
        return "agent-42"

    async def run_state(self, run_id: str) -> AgentRunState | None:
        return self.state if run_id == "agent-42" else None

    async def documents(self, actor: UserContext) -> list[dict[str, Any]]:
        return desk.mark_deletable(actor, [VPN_GUIDE, WIFI_FAQ]) if actor.user_id == "alice" else []


async def call(name: str, arguments: dict, actor: UserContext = ALICE, ops: Any = None) -> dict:
    message = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": name, "arguments": arguments}}
    return (await services.handle(message, actor, ops or Knowledge()))["result"]


def text(result: dict) -> str:
    return result["content"][0]["text"]


async def test_a_question_is_answered_with_its_sources_by_title() -> None:
    ops = Knowledge()
    answered = await call("search_knowledge", {"question": "  How do I reset my VPN token? "}, ops=ops)
    assert ops.asked == [("alice", "How do I reset my VPN token?")]
    assert text(answered) == (
        "Reset your VPN token from the self-service portal.\nSources:\n- VPN guide, page 3\n- d-9, page 1"
    )
    assert answered["structuredContent"]["run_id"] == "agent-42"
    ops.state.citations = []
    ops.state.answer = None
    assert text(await call("get_answer", {"run_id": "agent-42"}, ops=ops)) == "The assistant has no answer."


async def test_slow_answers_and_requests_waiting_for_approval_say_what_happens_next() -> None:
    ops = Knowledge()
    ops.state = AgentRunState(status=RunStatus.RUNNING, requester_id="alice")
    assert text(await call("search_knowledge", {"question": "VPN?"}, ops=ops)) == (
        "Still working on it. Call get_answer with run_id agent-42 in a few seconds."
    )
    ops.state = AgentRunState(status=RunStatus.WAITING_APPROVAL, requester_id="alice", approval_id="a-1")
    assert text(await call("get_answer", {"run_id": "agent-42"}, ops=ops)) == (
        "That became a request waiting for approval; approval_history shows where it stands."
    )


async def test_only_the_asker_can_read_an_answer() -> None:
    hidden = await call("get_answer", {"run_id": "agent-42"}, BOB)
    assert (hidden["isError"], text(hidden)) == (True, "Run not found")
    missing = await call("get_answer", {"run_id": "agent-7"})
    assert (missing["isError"], text(missing)) == (True, "Run not found")


async def test_questions_are_checked_and_a_busy_assistant_says_when_to_retry() -> None:
    ops = Knowledge()
    long = await call("search_knowledge", {"question": "x" * 2001}, ops=ops)
    assert (long["isError"], ops.asked) == (True, [])
    ops.busy = Overloaded("Queue agent has 140 waiting tasks; try again shortly", 5)
    busy = await call("search_knowledge", {"question": "VPN?"}, ops=ops)
    assert (busy["isError"], text(busy)) == (True, "Antara is busy right now; try again in 5 seconds.")


async def test_documents_are_listed_as_the_reader_may_see_them() -> None:
    listed = await call("list_documents", {})
    assert text(listed) == "2 documents:\n- VPN guide (version 2, ready)\n- Wi-Fi FAQ (version 1, processing)"
    assert listed["structuredContent"]["items"][0]["can_delete"] is False
    assert text(await call("list_documents", {"query": "vpn"})) == "1 document:\n- VPN guide (version 2, ready)"
    assert text(await call("list_documents", {"query": "payroll"})) == "No documents match."
    assert text(await call("list_documents", {}, BOB)) == "You cannot read any documents yet."
