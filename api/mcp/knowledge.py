from collections.abc import Mapping
from dataclasses import asdict
from typing import Any

from api import services as desk
from api.mcp.ports import Knowledge, Row
from api.mcp.tooling import McpTool, described, plural, text_of
from common.models import AgentRunState, RunStatus, UserContext

WAITING = frozenset({RunStatus.WAITING_APPROVAL, RunStatus.ESCALATED})
NEEDS = {
    "question": "what you want to know",
    "run_id": "the run id search_knowledge returned",
}

TOOLS = (
    McpTool(
        "search_knowledge",
        "Ask the helpdesk",
        "Ask the helpdesk assistant a question. It answers from the company documents you may read and names its "
        "sources. Like the chat, a question that asks for something can open a ticket or an access request.",
        {"question": described("The question, for example How do I reset my VPN token?")},
        ("question",),
        read_only=False,
    ),
    McpTool(
        "get_answer",
        "Get an answer",
        "The answer to an earlier search_knowledge question that was still being worked on.",
        {"run_id": described("The run id search_knowledge returned")},
        ("run_id",),
    ),
    McpTool(
        "list_documents",
        "List documents",
        "Documents in the knowledge base that you may read, and whether each is ready to answer from.",
        {"query": described("Optional part of a title")},
    ),
)


async def _sources(state: AgentRunState, actor: UserContext, ops: Knowledge) -> list[str]:
    if not state.citations:
        return []
    titles = {document["document_id"]: document["title"] for document in await ops.documents(actor)}
    cited = dict.fromkeys(
        f"{titles.get(chunk.document_id, chunk.document_id)}, page {chunk.page_number}" for chunk in state.citations
    )
    return list(cited)


async def _answer(run_id: str, actor: UserContext, ops: Knowledge) -> tuple[str, Row]:
    state = await ops.run_state(run_id)
    if state is None or not desk.may_read_run(actor, state):
        raise desk.NotFoundError("Run not found")
    data = {"run_id": run_id, **asdict(state)}
    if state.status == RunStatus.RUNNING:
        return f"Still working on it. Call get_answer with run_id {run_id} in a few seconds.", data
    if state.status in WAITING:
        return "That became a request waiting for approval; approval_history shows where it stands.", data
    sources = await _sources(state, actor, ops)
    text = state.answer or "The assistant has no answer."
    return text + ("\nSources:\n" + "\n".join(f"- {source}" for source in sources) if sources else ""), data


async def search_knowledge(arguments: Mapping[str, Any], actor: UserContext, ops: Knowledge) -> tuple[str, Row]:
    run_id = await ops.ask(actor, desk.clean_question(str(arguments["question"])))
    return await _answer(run_id, actor, ops)


async def get_answer(arguments: Mapping[str, Any], actor: UserContext, ops: Knowledge) -> tuple[str, Row]:
    return await _answer(text_of(arguments, "run_id"), actor, ops)


async def list_documents(arguments: Mapping[str, Any], actor: UserContext, ops: Knowledge) -> tuple[str, Row]:
    query = text_of(arguments, "query").lower()
    documents = [document for document in await ops.documents(actor) if query in document["title"].lower()]
    if not documents:
        return "No documents match." if query else "You cannot read any documents yet.", {"items": []}
    lines = [
        f"- {document['title']} (version {document['version_number']}, {str(document['status']).lower()})"
        for document in documents
    ]
    return f"{plural(len(documents), 'document', 'documents')}:\n" + "\n".join(lines), {"items": documents}


HANDLERS = {
    "search_knowledge": search_knowledge,
    "get_answer": get_answer,
    "list_documents": list_documents,
}
