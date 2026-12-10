import asyncio
import uuid
from datetime import UTC, datetime
from typing import Any

from psycopg_pool import AsyncConnectionPool
from temporalio.client import Client, WorkflowFailureError

from api import services as desk
from api.access.operations import AccessOperations
from api.lifecycle.operations import LifecycleOperations
from api.postgres import PostgresIncidentDesk, PostgresRequestLog, PostgresTicketDesk
from common.config import settings
from common.models import AgentRunRequest, AgentRunState, LifecycleAsk, RunStatus, ToolCall, UserContext
from common.names import Workflows
from common.queues import AGENT

WAIT_SECONDS = 25
Row = dict[str, Any]


def _now() -> datetime:
    return datetime.now(UTC)


class McpOperations:
    def __init__(self, db: AsyncConnectionPool, client: Client) -> None:
        self._client = client
        self._access = AccessOperations(db, client)
        self._lifecycle = LifecycleOperations(db, client)
        self._desk = PostgresTicketDesk(db)
        self._requests = PostgresRequestLog(db)
        self._incidents = PostgresIncidentDesk(db)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._access, name)

    async def lifecycle_preview(self, actor: UserContext, ask: LifecycleAsk) -> Row:
        return await self._lifecycle.preview(actor, ask)

    async def lifecycle_start(self, actor: UserContext, ask: LifecycleAsk) -> Row:
        return await self._lifecycle.start(actor, ask)

    async def my_requests(self, actor: UserContext) -> list[Row]:
        return await desk.requests_for(actor, self._requests, self._incidents, _now())

    async def ticket(self, actor: UserContext, ticket_id: str) -> Row:
        return await desk.my_ticket(actor, self._desk, ticket_id, _now())

    async def create_ticket(self, actor: UserContext, title: str, description: str, priority: str) -> Row:
        run_id = f"agent-{uuid.uuid4()}"
        call = ToolCall("create_ticket", {"title": title, "description": description, "priority": priority})
        handle = await self._client.start_workflow(
            Workflows.AGENT_RUN,
            AgentRunRequest(question=f"Create a ticket: {title}", user=actor, preset=call),
            id=run_id,
            task_queue=AGENT,
            result_type=AgentRunState,
        )
        try:
            state = await asyncio.wait_for(handle.result(), timeout=WAIT_SECONDS)
        except TimeoutError:
            return {"run_id": run_id, "status": RunStatus.RUNNING, "ticket_id": None}
        except WorkflowFailureError:
            return {"run_id": run_id, "status": RunStatus.FAILED, "ticket_id": None}
        output = state.tool_results[0].output if state.tool_results else {}
        return {"run_id": run_id, "status": state.status, "answer": state.answer, "ticket_id": output.get("ticket_id")}

    async def reply_as_requester(self, actor: UserContext, ticket_id: str, text: str) -> Row:
        await desk.reply_as_requester(actor, self._desk, ticket_id, text)
        return await desk.my_ticket(actor, self._desk, ticket_id, _now())

    async def desk_queue(self, actor: UserContext, show: str) -> list[Row]:
        return await desk.desk_queue(actor, self._desk, show, _now())

    async def desk_reply(self, actor: UserContext, ticket_id: str, text: str, resolve: bool) -> Row:
        await desk.reply_to_ticket(actor, self._desk, ticket_id, text, resolve)
        return await desk.desk_ticket(actor, self._desk, ticket_id, _now())

    async def assign_ticket(self, actor: UserContext, ticket_id: str, assignee_id: str | None) -> Row:
        agents = desk.desk_agents(actor, settings.desk_agents, settings.login_users)
        await desk.assign_ticket(actor, self._desk, ticket_id, assignee_id, agents)
        return await desk.desk_ticket(actor, self._desk, ticket_id, _now())
