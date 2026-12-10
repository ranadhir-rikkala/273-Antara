import contextlib
from collections.abc import Callable
from datetime import timedelta
from typing import Any

from temporalio import workflow
from temporalio.common import RetryPolicy
from temporalio.exceptions import ActivityError, ChildWorkflowError
from temporalio.workflow import ParentClosePolicy

with workflow.unsafe.imports_passed_through():
    from common.config import settings
    from common.models import (
        AccessLease,
        AgentRunRequest,
        AgentRunState,
        ApprovalDecision,
        ApprovalOpenRequest,
        CachedAnswer,
        CacheLookupRequest,
        CacheStoreRequest,
        ChunkResult,
        ClarificationReply,
        GenerateRequest,
        IncidentReport,
        IncidentResult,
        Intent,
        ModelTurn,
        RetrieveRequest,
        RunStatus,
        StepRef,
        StepTicket,
        ToolCall,
        ToolRequest,
        ToolResult,
    )
    from common.names import POLICY_APPROVER, Activities, Queries, Signals, Workflows
    from common.queues import AGENT, TOOLS
    from common.retry import DEFAULT_RETRY, PATIENT_RETRY

with workflow.unsafe.imports_passed_through():
    from agent.memory import contextual_query, recent
    from agent.services import NOT_FOUND_ANSWER
    from agent.summary import incident_message, summarize_tool_result
    from agent.tools import may_use
    from agent.triage import asks_for_help, guidance_question, tools_for

MAX_STEPS = 6
GUIDANCE_RETRY = RetryPolicy(maximum_attempts=2)
VERIFY_RETRY = RetryPolicy(maximum_attempts=2)
ESCALATE_AFTER = timedelta(minutes=2)
EXPIRE_AFTER = timedelta(hours=24)
APPROVED, DENIED, EXPIRED = "approved", "denied", "expired"
UNAVAILABLE_ANSWER = "The assistant is temporarily unavailable. Please try again in a minute."


class ApprovalChainRunner:
    def __init__(self) -> None:
        self.decisions: list[ApprovalDecision] = []
        self.approvers: list[str] = []
        self.lease_seconds: int | None = None

    async def run(self, request_id: str, on_escalated: Callable[[], None]) -> str:
        deadline = workflow.now() + EXPIRE_AFTER
        ticket = await self._activate(request_id)
        while ticket is not None:
            decision = await self._decision_for(request_id, ticket, deadline, on_escalated)
            if decision is None:
                await workflow.execute_activity(
                    Activities.EXPIRE_CHAIN,
                    request_id,
                    task_queue=TOOLS,
                    start_to_close_timeout=timedelta(seconds=30),
                    retry_policy=DEFAULT_RETRY,
                )
                return EXPIRED
            if not decision.approved:
                return DENIED
            self.approvers.append(decision.approver_id)
            if decision.lease_seconds:
                self.lease_seconds = min(self.lease_seconds or decision.lease_seconds, decision.lease_seconds)
            ticket = await self._activate(request_id)
        return APPROVED

    async def _activate(self, request_id: str) -> StepTicket | None:
        return await workflow.execute_activity(
            Activities.ACTIVATE_STEP,
            request_id,
            result_type=StepTicket | None,
            task_queue=TOOLS,
            start_to_close_timeout=timedelta(seconds=30),
            retry_policy=DEFAULT_RETRY,
        )

    async def _decision_for(
        self, request_id: str, ticket: StepTicket, deadline: Any, on_escalated: Callable[[], None]
    ) -> ApprovalDecision | None:
        wait = ticket.wait_seconds
        while True:
            remaining = deadline - workflow.now()
            if remaining <= timedelta(0):
                return None
            timeout = min(timedelta(seconds=wait), remaining) if wait else remaining
            try:
                await workflow.wait_condition(lambda: bool(self.decisions), timeout=timeout)
            except TimeoutError:
                if not wait or workflow.now() >= deadline:
                    return None
                on_escalated()
                ticket = await workflow.execute_activity(
                    Activities.ESCALATE_STEP,
                    StepRef(request_id, ticket.position),
                    result_type=StepTicket,
                    task_queue=TOOLS,
                    start_to_close_timeout=timedelta(seconds=30),
                    retry_policy=DEFAULT_RETRY,
                )
                wait = ticket.wait_seconds
                continue
            return self.decisions.pop(0)


def with_lease(call: ToolCall, lease_seconds: int | None) -> ToolCall:
    if not lease_seconds:
        return call
    return ToolCall(call.name, {**call.arguments, "lease_seconds": lease_seconds}, call.requires_approval)


def failure_reason(error: Exception) -> str:
    cause = error.cause if isinstance(error, (ActivityError, ChildWorkflowError)) and error.cause else error
    return getattr(cause, "message", None) or str(cause)


@workflow.defn(name=Workflows.AGENT_RUN)
class AgentRunWorkflow:
    def __init__(self) -> None:
        self._state = AgentRunState(status=RunStatus.RUNNING)
        self._decision: ApprovalDecision | None = None
        self._approved_lease: int | None = None
        self._approved_by: str | None = None
        self._running_tool: str | None = None
        self._chain = ApprovalChainRunner()

    @workflow.run
    async def run(self, request: AgentRunRequest) -> AgentRunState:
        self._state.requester_id = request.user.user_id
        try:
            return await self._handle(request)
        except (ActivityError, ChildWorkflowError) as error:
            self._state.status = RunStatus.FAILED
            if self._running_tool:
                self._state.answer = f"I couldn't complete {self._running_tool}: {failure_reason(error)}"
            else:
                self._state.answer = UNAVAILABLE_ANSWER
            return self._state

    async def _handle(self, request: AgentRunRequest) -> AgentRunState:
        if request.preset is not None:
            self._state.intent = Intent.ACTION
            return await self._run_tool(request, request.preset, 0)
        if request.pending is not None:
            turn = await workflow.execute_activity(
                Activities.ANSWER_CLARIFICATION,
                ClarificationReply(request.pending, request.question, request.user),
                result_type=ModelTurn,
                task_queue=AGENT,
                start_to_close_timeout=timedelta(seconds=30),
                retry_policy=DEFAULT_RETRY,
            )
            if turn.tool_call is not None:
                self._state.intent = Intent.ACTION
                return await self._run_tool(request, turn.tool_call, 0)
            if turn.answer:
                self._state.intent = Intent.ACTION
                return self._reply(turn)
        history = recent(request.history)
        query = contextual_query(request.question, history)
        contextual = query != request.question
        self._state.intent = await workflow.execute_activity(
            Activities.CLASSIFY,
            request.question,
            result_type=str,
            task_queue=AGENT,
            start_to_close_timeout=timedelta(minutes=1),
            retry_policy=DEFAULT_RETRY,
        )
        if self._state.intent == Intent.INCIDENT:
            return await self._report_incident(request)
        if self._state.intent == Intent.QUESTION and not contextual:
            cached = await workflow.execute_activity(
                Activities.CACHE_LOOKUP,
                CacheLookupRequest(question=request.question, user=request.user),
                result_type=CachedAnswer | None,
                task_queue=AGENT,
                start_to_close_timeout=timedelta(seconds=30),
                retry_policy=DEFAULT_RETRY,
            )
            if cached is not None:
                self._state.answer = cached.answer
                self._state.citations = cached.citations
                self._state.cached = True
                self._state.status = RunStatus.COMPLETED
                return self._state
        chunks = await workflow.execute_activity(
            Activities.RETRIEVE,
            RetrieveRequest(query=query, user=request.user),
            result_type=list[ChunkResult],
            task_queue=AGENT,
            start_to_close_timeout=timedelta(minutes=1),
            retry_policy=DEFAULT_RETRY,
        )
        self._state.citations = chunks
        tool_results: list[dict[str, Any]] = []
        for step in range(MAX_STEPS):
            turn = await workflow.execute_activity(
                Activities.GENERATE,
                GenerateRequest(
                    question=request.question,
                    chunks=chunks,
                    tool_results=tool_results,
                    allow_tools=self._state.intent == Intent.ACTION,
                    tool_names=tools_for(request.question),
                    history=history,
                    user=request.user,
                ),
                result_type=ModelTurn,
                task_queue=AGENT,
                start_to_close_timeout=timedelta(minutes=3),
                retry_policy=DEFAULT_RETRY,
            )
            if turn.tool_call is None:
                self._reply(turn)
                if not contextual and self._should_cache(chunks, tool_results, turn.answer):
                    await workflow.execute_activity(
                        Activities.CACHE_STORE,
                        CacheStoreRequest(
                            question=request.question, user=request.user, answer=turn.answer, citations=chunks
                        ),
                        task_queue=AGENT,
                        start_to_close_timeout=timedelta(seconds=30),
                        retry_policy=DEFAULT_RETRY,
                    )
                return self._state
            return await self._run_tool(request, turn.tool_call, step)
        self._state.status = RunStatus.FAILED
        return self._state

    def _reply(self, turn: ModelTurn) -> AgentRunState:
        self._state.answer = turn.answer
        self._state.needs_input = turn.needs_input
        self._state.flags = turn.flags
        self._state.clarify = turn.clarify
        self._state.status = RunStatus.COMPLETED
        return self._state

    def _should_cache(self, chunks: list[ChunkResult], tool_results: list[dict[str, Any]], answer: str | None) -> bool:
        confident = bool(chunks) and chunks[0].score >= settings.cache_min_citation_score
        return self._state.intent == Intent.QUESTION and confident and not tool_results and bool(answer)

    async def _report_incident(self, request: AgentRunRequest) -> AgentRunState:
        run_id = workflow.info().workflow_id
        incident = await workflow.execute_child_workflow(
            Workflows.INCIDENT_REPORT,
            IncidentReport(report_id=run_id, reporter=request.user, text=request.question),
            id=f"{run_id}-incident",
            task_queue=TOOLS,
            result_type=IncidentResult,
        )
        self._state.incident = incident
        self._state.answer = incident_message(incident)
        if asks_for_help(request.question):
            await self._add_guidance(request)
        self._state.status = RunStatus.COMPLETED
        return self._state

    async def _add_guidance(self, request: AgentRunRequest) -> None:
        question = guidance_question(request.question)
        try:
            cached = await workflow.execute_activity(
                Activities.CACHE_LOOKUP,
                CacheLookupRequest(question=question, user=request.user),
                result_type=CachedAnswer | None,
                task_queue=AGENT,
                start_to_close_timeout=timedelta(seconds=30),
                retry_policy=GUIDANCE_RETRY,
            )
            if cached is not None:
                self._state.answer = f"{cached.answer}\n\n{self._state.answer}"
                self._state.citations = cached.citations
                self._state.cached = True
                return
            chunks = await workflow.execute_activity(
                Activities.RETRIEVE,
                RetrieveRequest(query=question, user=request.user),
                result_type=list[ChunkResult],
                task_queue=AGENT,
                start_to_close_timeout=timedelta(minutes=1),
                retry_policy=GUIDANCE_RETRY,
            )
            turn = await workflow.execute_activity(
                Activities.GENERATE,
                GenerateRequest(question=question, chunks=chunks, allow_tools=False),
                result_type=ModelTurn,
                task_queue=AGENT,
                start_to_close_timeout=timedelta(minutes=3),
                retry_policy=GUIDANCE_RETRY,
            )
        except ActivityError:
            return
        if turn.answer and turn.answer != NOT_FOUND_ANSWER:
            self._state.answer = f"{turn.answer}\n\n{self._state.answer}"
            self._state.citations = chunks
            self._state.flags = turn.flags
            if chunks and chunks[0].score >= settings.cache_min_citation_score and not turn.flags:
                with contextlib.suppress(ActivityError):
                    await workflow.execute_activity(
                        Activities.CACHE_STORE,
                        CacheStoreRequest(question=question, user=request.user, answer=turn.answer, citations=chunks),
                        task_queue=AGENT,
                        start_to_close_timeout=timedelta(seconds=30),
                        retry_policy=GUIDANCE_RETRY,
                    )

    async def _run_tool(self, request: AgentRunRequest, call: ToolCall, step: int) -> AgentRunState:
        if not may_use(call.name, request.user.groups):
            self._state.status = RunStatus.DENIED
            self._state.answer = f"You are not allowed to use {call.name}. Ask your manager or the IT helpdesk."
            return self._state
        if call.requires_approval and workflow.patched("request-policy"):
            refusal = await workflow.execute_activity(
                Activities.CHECK_ELIGIBILITY,
                ApprovalOpenRequest(
                    approval_key=f"{workflow.info().workflow_id}:{step}",
                    run_id=workflow.info().workflow_id,
                    user=request.user,
                    call=call,
                ),
                result_type=str,
                task_queue=TOOLS,
                start_to_close_timeout=timedelta(seconds=30),
                retry_policy=DEFAULT_RETRY,
            )
            if refusal:
                self._state.status = RunStatus.DENIED
                self._state.answer = refusal
                return self._state
        if call.requires_approval:
            if workflow.patched("approval-chain"):
                outcome = await self._await_chain(request, call, step)
            else:
                outcome = await self._await_approval(request, call, step)
            if outcome == DENIED:
                self._state.status = RunStatus.DENIED
                self._state.answer = "Your request was denied by an approver."
                return self._state
            if outcome == EXPIRED:
                self._state.status = RunStatus.EXPIRED
                self._state.answer = (
                    "Your request expired after 24 hours without a decision. Ask again if you still need it."
                )
                return self._state
        self._state.status = RunStatus.RUNNING
        self._running_tool = call.name
        result = await workflow.execute_activity(
            Activities.EXECUTE_TOOL,
            ToolRequest(
                idempotency_key=f"{workflow.info().workflow_id}:{step}",
                call=with_lease(call, self._approved_lease),
                user=request.user,
                run_id=workflow.info().workflow_id,
            ),
            result_type=ToolResult,
            task_queue=TOOLS,
            start_to_close_timeout=timedelta(minutes=1),
            retry_policy=DEFAULT_RETRY,
        )
        self._state.tool_results.append(result)
        if "lease_seconds" in result.output:
            await workflow.start_child_workflow(
                Workflows.ACCESS_LEASE,
                AccessLease(grant_id=result.output["grant_id"], seconds=result.output["lease_seconds"]),
                id=f"lease-{result.output['grant_id']}",
                task_queue=TOOLS,
                parent_close_policy=ParentClosePolicy.ABANDON,
            )
        self._state.answer = summarize_tool_result(call.name, result.output, self._approved_by)
        self._state.status = RunStatus.COMPLETED
        return self._state

    def _escalated(self) -> None:
        self._state.escalated = True
        self._state.status = RunStatus.ESCALATED

    async def _await_chain(self, request: AgentRunRequest, call: ToolCall, step: int) -> str:
        run_id = workflow.info().workflow_id
        self._state.approval_id = await workflow.execute_activity(
            Activities.OPEN_APPROVAL_CHAIN,
            ApprovalOpenRequest(approval_key=f"{run_id}:{step}", run_id=run_id, user=request.user, call=call),
            result_type=str,
            task_queue=TOOLS,
            start_to_close_timeout=timedelta(seconds=30),
            retry_policy=DEFAULT_RETRY,
        )
        if await workflow.execute_activity(
            Activities.APPLY_POLICY,
            self._state.approval_id,
            result_type=bool,
            task_queue=TOOLS,
            start_to_close_timeout=timedelta(seconds=30),
            retry_policy=DEFAULT_RETRY,
        ):
            self._approved_by = POLICY_APPROVER
            return APPROVED
        self._state.status = RunStatus.WAITING_APPROVAL
        outcome = await self._chain.run(self._state.approval_id, self._escalated)
        if outcome == APPROVED:
            self._approved_by = " and ".join(self._chain.approvers)
            self._approved_lease = self._chain.lease_seconds
        return outcome

    async def _await_approval(self, request: AgentRunRequest, call: ToolCall, step: int) -> str:
        run_id = workflow.info().workflow_id
        self._state.approval_id = await workflow.execute_activity(
            Activities.OPEN_APPROVAL,
            ApprovalOpenRequest(approval_key=f"{run_id}:{step}", run_id=run_id, user=request.user, call=call),
            result_type=str,
            task_queue=TOOLS,
            start_to_close_timeout=timedelta(seconds=30),
            retry_policy=DEFAULT_RETRY,
        )
        if workflow.patched("approval-policy") and await workflow.execute_activity(
            Activities.APPLY_POLICY,
            self._state.approval_id,
            result_type=bool,
            task_queue=TOOLS,
            start_to_close_timeout=timedelta(seconds=30),
            retry_policy=DEFAULT_RETRY,
        ):
            self._approved_by = POLICY_APPROVER
            return APPROVED
        self._state.status = RunStatus.WAITING_APPROVAL
        try:
            await workflow.wait_condition(lambda: self._decision is not None, timeout=ESCALATE_AFTER)
        except TimeoutError:
            self._state.escalated = True
            self._state.status = RunStatus.ESCALATED
            await workflow.execute_activity(
                Activities.ESCALATE_APPROVAL,
                self._state.approval_id,
                task_queue=TOOLS,
                start_to_close_timeout=timedelta(seconds=30),
                retry_policy=DEFAULT_RETRY,
            )
            try:
                await workflow.wait_condition(lambda: self._decision is not None, timeout=EXPIRE_AFTER - ESCALATE_AFTER)
            except TimeoutError:
                await workflow.execute_activity(
                    Activities.EXPIRE_APPROVAL,
                    self._state.approval_id,
                    task_queue=TOOLS,
                    start_to_close_timeout=timedelta(seconds=30),
                    retry_policy=DEFAULT_RETRY,
                )
                return EXPIRED
        approved = self._decision.approved
        self._approved_by = self._decision.approver_id
        self._approved_lease = self._decision.lease_seconds
        self._decision = None
        return APPROVED if approved else DENIED

    @workflow.signal(name=Signals.APPROVAL)
    def approval(self, decision: ApprovalDecision) -> None:
        self._decision = decision
        self._chain.decisions.append(decision)

    @workflow.query(name=Queries.STATE)
    def state(self) -> AgentRunState:
        return self._state


@workflow.defn(name=Workflows.APPROVAL_CHAIN)
class ApprovalChainWorkflow:
    def __init__(self) -> None:
        self._chain = ApprovalChainRunner()

    @workflow.run
    async def run(self, request_id: str) -> str:
        return await self._chain.run(request_id, lambda: None)

    @workflow.signal(name=Signals.APPROVAL)
    def approval(self, decision: ApprovalDecision) -> None:
        self._chain.decisions.append(decision)


@workflow.defn(name=Workflows.INCIDENT_REPORT)
class IncidentReportWorkflow:
    @workflow.run
    async def run(self, report: IncidentReport) -> IncidentResult:
        return await workflow.execute_activity(
            Activities.REPORT_INCIDENT,
            report,
            result_type=IncidentResult,
            task_queue=TOOLS,
            start_to_close_timeout=timedelta(minutes=1),
            retry_policy=DEFAULT_RETRY,
        )


@workflow.defn(name=Workflows.ACCESS_LEASE)
class AccessLeaseWorkflow:
    @workflow.run
    async def run(self, lease: AccessLease) -> str:
        await workflow.sleep(timedelta(seconds=lease.seconds))
        await workflow.execute_activity(
            Activities.REVOKE_ACCESS,
            lease.grant_id,
            result_type=bool,
            task_queue=TOOLS,
            start_to_close_timeout=timedelta(seconds=30),
            retry_policy=PATIENT_RETRY,
        )
        return "revoked"


@workflow.defn(name=Workflows.VERIFY_ACCESS)
class VerifyAccessWorkflow:
    @workflow.run
    async def run(self, grant_id: str) -> dict[str, Any] | None:
        return await workflow.execute_activity(
            Activities.VERIFY_ACCESS,
            grant_id,
            task_queue=TOOLS,
            start_to_close_timeout=timedelta(seconds=30),
            retry_policy=VERIFY_RETRY,
        )


@workflow.defn(name=Workflows.REVOKE_ACCESS)
class RevokeAccessWorkflow:
    @workflow.run
    async def run(self, grant_id: str) -> bool:
        return await workflow.execute_activity(
            Activities.REVOKE_ACCESS,
            grant_id,
            result_type=bool,
            task_queue=TOOLS,
            start_to_close_timeout=timedelta(seconds=30),
            retry_policy=PATIENT_RETRY,
        )
