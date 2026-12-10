import asyncio
import uuid
from datetime import UTC, datetime
from typing import Any

from psycopg_pool import AsyncConnectionPool
from temporalio.client import Client, WorkflowFailureError

from api import services as desk
from api.access.operations import AccessOperations
from api.admission import BacklogGate
from api.alerts import services as alert_services
from api.alerts.postgres import PostgresAlertDesk, PostgresOnCallBook
from api.approvals import services as approvals
from api.approvals.postgres import PostgresDelegationBook
from api.directory.postgres import PostgresDirectory
from api.governance.operations import GovernanceOperations
from api.integrations import services as integrations
from api.integrations.postgres import PostgresContacts, PostgresDeliveryLog, PostgresDispatchers
from api.lifecycle.operations import LifecycleOperations
from api.metrics import PrometheusAdmissionMetrics
from api.ops import services as ops_services
from api.ops.adapters import PostgresOpsStore
from api.postgres import PostgresDocumentCatalog, PostgresIncidentDesk, PostgresRequestLog, PostgresTicketDesk
from api.runs import RunNotFoundError, RunUnavailableError, read_run_state
from common.config import settings
from common.models import (
    AgentRunRequest,
    AgentRunState,
    IncidentReport,
    IncidentResult,
    LifecycleAsk,
    RunStatus,
    ToolCall,
    UserContext,
)
from common.names import Workflows
from common.notifications import PostgresNotificationFeed, PostgresNotifier
from common.queue_stats import TemporalBacklogReader
from common.queues import AGENT, TOOLS
from notify.config import NotifierSettings
from notify.models import SMS

WAIT_SECONDS = 25
ANSWER_SECONDS = 20
POLL_PAUSE = 1.0
OPEN_INCIDENTS = 50
Row = dict[str, Any]
agent_gate = BacklogGate(AGENT, settings.max_agent_backlog, PrometheusAdmissionMetrics())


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
        self._ops = PostgresOpsStore(db)
        self._catalog = PostgresDocumentCatalog(db)
        self._delegations = PostgresDelegationBook(db)
        self._directory = PostgresDirectory(db)
        self._notifier = PostgresNotifier(db)
        self._governance = GovernanceOperations(db, client)
        self._alerts = PostgresAlertDesk(db)
        self._oncall = PostgresOnCallBook(db)
        self._dispatchers = PostgresDispatchers(db)
        self._deliveries = PostgresDeliveryLog(db)
        self._contacts = PostgresContacts(db)
        self._feed = PostgresNotificationFeed(db)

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

    async def find_tickets(self, actor: UserContext, key: str) -> list[str]:
        return await desk.tickets_matching(actor, self._desk, key)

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

    async def my_incidents(self, actor: UserContext) -> list[Row]:
        return await desk.incidents_for(actor, self._incidents)

    async def open_incidents(self) -> list[Row]:
        return await self._ops.open_incidents(OPEN_INCIDENTS)

    async def incident(self, incident_id: str) -> Row:
        return await ops_services.incident_detail(incident_id, self._incidents)

    async def report_incident(self, actor: UserContext, text: str) -> IncidentResult | None:
        report_id = f"mcp-{uuid.uuid4()}"
        work = self._client.execute_workflow(
            Workflows.INCIDENT_REPORT,
            IncidentReport(report_id=report_id, reporter=actor, text=text),
            id=f"{report_id}-incident",
            task_queue=TOOLS,
            result_type=IncidentResult,
        )
        try:
            return await asyncio.wait_for(work, timeout=WAIT_SECONDS)
        except TimeoutError:
            return None

    async def update_incident(self, actor: UserContext, incident_id: str, text: str, resolve: bool) -> Row:
        return await ops_services.update_incident(incident_id, text, resolve, self._incidents, self._ops, actor.user_id)

    async def ask(self, actor: UserContext, question: str) -> str:
        await agent_gate.admit(TemporalBacklogReader(self._client))
        run_id = f"agent-{uuid.uuid4()}"
        await self._client.start_workflow(
            Workflows.AGENT_RUN, AgentRunRequest(question=question, user=actor), id=run_id, task_queue=AGENT
        )
        return run_id

    async def run_state(self, run_id: str) -> AgentRunState | None:
        handle = self._client.get_workflow_handle(run_id, result_type=AgentRunState)
        loop = asyncio.get_running_loop()
        deadline, state = loop.time() + ANSWER_SECONDS, None
        while True:
            try:
                state = await read_run_state(handle)
            except RunNotFoundError:
                return None
            except RunUnavailableError:
                state = None
            if (state is not None and state.status != RunStatus.RUNNING) or loop.time() >= deadline:
                break
            await asyncio.sleep(POLL_PAUSE)
        if state is None:
            raise desk.ConflictError("That answer is not available right now; try get_answer again shortly")
        return state

    async def documents(self, actor: UserContext) -> list[Row]:
        return desk.mark_deletable(actor, await self._catalog.list_for_groups(actor.groups))

    async def delegation(self, actor: UserContext) -> Row:
        return await approvals.delegation_view(actor, self._delegations, self._directory)

    async def hand_over(self, actor: UserContext, delegate_id: str, days: int, reason: str) -> Row:
        return await approvals.hand_over(
            actor, self._delegations, self._directory, self._notifier, delegate_id, days, reason
        )

    async def end_hand_over(self, actor: UserContext) -> bool:
        return await approvals.end_hand_over(actor, self._delegations)

    async def recommendations(self, actor: UserContext, status: str, category: str | None) -> list[Row]:
        return await self._governance.recommendations(actor, status, category)

    async def accept_recommendation(self, actor: UserContext, recommendation_id: str, note: str) -> Row:
        return await self._governance.accept(actor, recommendation_id, note)

    async def dismiss_recommendation(self, actor: UserContext, recommendation_id: str, reason: str) -> Row:
        return await self._governance.dismiss(actor, recommendation_id, reason)

    async def governance_scan(self, actor: UserContext) -> Row:
        return await self._governance.scan(actor)

    async def reviews(self, actor: UserContext) -> list[Row]:
        return await self._governance.reviews(actor)

    async def review(self, actor: UserContext, review_id: str) -> Row:
        return await self._governance.review(actor, review_id)

    async def decide_review(
        self, actor: UserContext, review_id: str, item_ids: list[str], decision: str, note: str
    ) -> Row:
        return await self._governance.decide(actor, review_id, item_ids, decision, note)

    async def start_review(self, actor: UserContext, name: str, department: str | None, days: int | None) -> Row:
        return await self._governance.start_review(actor, name, department, days, True)

    async def audit_trail(self, actor: UserContext, days: int, person_id: str | None, kind: str | None) -> list[Row]:
        return await self._governance.trail(actor, days, person_id, kind)

    async def alerts(self, actor: UserContext, show: str) -> Row:
        return await alert_services.listing(actor, self._alerts, _now(), show)

    async def acknowledge_alert(self, actor: UserContext, alert_id: int) -> Row:
        return await alert_services.acknowledge(actor, self._alerts, alert_id, _now())

    async def silence_alert(self, actor: UserContext, alert_id: int, minutes: int) -> Row:
        return await alert_services.silence(actor, self._alerts, alert_id, minutes, _now())

    async def alert_incident(self, actor: UserContext, alert_id: int) -> Row:
        return await alert_services.open_incident(actor, self._alerts, alert_id, _now())

    async def channels(self, actor: UserContext) -> Row:
        return await integrations.overview(actor, self._dispatchers, self._deliveries)

    async def send_test(self, actor: UserContext, channel: str) -> Row:
        phone = await alert_services.first_phone(self._oncall) if channel == SMS else ""
        key = f"test:{uuid.uuid4().hex}"
        probe = integrations.Probe(channel, NotifierSettings().antara_public_url, _now(), key, phone)
        return await integrations.send_test(actor, probe, self._dispatchers, self._contacts, self._deliveries)

    async def notifications(self, actor: UserContext) -> Row:
        return await desk.notifications_for(actor, self._feed)
