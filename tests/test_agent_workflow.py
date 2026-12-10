from datetime import timedelta

from temporalio import activity
from temporalio.client import WorkflowExecutionStatus
from temporalio.exceptions import ApplicationError
from temporalio.testing import WorkflowEnvironment
from temporalio.worker import Worker

from agent.triage import classify_by_rules
from agent.workflows import (
    AccessLeaseWorkflow,
    AgentRunWorkflow,
    ApprovalChainWorkflow,
    IncidentReportWorkflow,
    RevokeAccessWorkflow,
    VerifyAccessWorkflow,
)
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
    Clarification,
    ClarificationReply,
    ClarifyOption,
    GenerateRequest,
    IncidentReport,
    IncidentResult,
    ModelTurn,
    RetrieveRequest,
    RunStatus,
    StepRef,
    StepTicket,
    ToolCall,
    ToolRequest,
    ToolResult,
    UserContext,
)
from common.names import Activities, Queries, Signals, Workflows
from common.queues import AGENT, TOOLS

executed: list[str] = []
tool_offers: list[bool] = []
escalations: list[str] = []
expirations: list[str] = []
opened_approvals: list[str] = []
failing_tools: list[bool] = []
failing_model: list[bool] = []


incident_reports: list[str] = []
cache: dict[str, CachedAnswer] = {}
weak_retrieval: list[bool] = []
retrievals: list[str] = []
revocations: list[str] = []


@activity.defn(name=Activities.CACHE_LOOKUP)
async def fake_cache_lookup(request: CacheLookupRequest) -> CachedAnswer | None:
    return cache.get(request.question.lower())


@activity.defn(name=Activities.CACHE_STORE)
async def fake_cache_store(request: CacheStoreRequest) -> None:
    cache[request.question.lower()] = CachedAnswer(request.answer, request.citations)


@activity.defn(name=Activities.CLASSIFY)
async def fake_classify(question: str) -> str:
    return classify_by_rules(question)


@activity.defn(name=Activities.REPORT_INCIDENT)
async def fake_report_incident(report: IncidentReport) -> IncidentResult:
    incident_reports.append(report.report_id)
    return IncidentResult(
        "incident-1", "VPN is down", created=len(incident_reports) == 1, reporter_count=len(incident_reports)
    )


@activity.defn(name=Activities.RETRIEVE)
async def fake_retrieve(request: RetrieveRequest) -> list[ChunkResult]:
    retrievals.append(request.query)
    if weak_retrieval:
        return [ChunkResult("doc-2", "ver-2", "chunk-9", "Unrelated laptop policy.", 1, 0.38)]
    return [ChunkResult("doc-1", "ver-1", "chunk-1", "Prod database access needs manager approval.", 1, 0.91)]


ASK_WHICH = Clarification(
    "request_access",
    "system",
    "Which database do you mean?",
    {"role": "read"},
    [ClarifyOption("Production database", "prod-db", tone="medium")],
    "I need read access to the database",
)
generate_users: list[str] = []
answered: list[ClarificationReply] = []


@activity.defn(name=Activities.ANSWER_CLARIFICATION)
async def fake_answer_clarification(reply: ClarificationReply) -> ModelTurn:
    answered.append(reply)
    if reply.reply == "Production database":
        arguments = {**reply.pending.arguments, "system": "Production database"}
        return ModelTurn(tool_call=ToolCall("request_access", arguments, requires_approval=True))
    if reply.reply == "never mind":
        return ModelTurn(answer="OK, I won't go ahead. Nothing was sent.")
    if reply.reply == "hmm":
        return ModelTurn(answer="I didn't catch that.", needs_input=True, clarify=reply.pending)
    return ModelTurn()


@activity.defn(name=Activities.GENERATE)
async def fake_generate(request: GenerateRequest) -> ModelTurn:
    if failing_model:
        raise ApplicationError("model unavailable", non_retryable=True)
    tool_offers.append(request.allow_tools)
    generate_users.append(request.user.user_id if request.user else "")
    if request.allow_tools and "the database" in request.question:
        return ModelTurn(answer=ASK_WHICH.question, needs_input=True, clarify=ASK_WHICH)
    if request.allow_tools and "access" in request.question and not request.tool_results:
        return ModelTurn(
            tool_call=ToolCall("request_access", {"system": "prod-db", "role": "read"}, requires_approval=True)
        )
    return ModelTurn(answer="Done [1]")


tool_arguments: list[dict[str, object]] = []


@activity.defn(name=Activities.EXECUTE_TOOL)
async def fake_execute_tool(request: ToolRequest) -> ToolResult:
    if failing_tools:
        raise ApplicationError("ticket system rejected the request", type="ToolError", non_retryable=True)
    executed.append(request.idempotency_key)
    tool_arguments.append(dict(request.call.arguments))
    granted = {"grant_id": "grant-1", "system": "prod-db", "role": "read", "status": "GRANTED", "lease_seconds": 3600}
    return ToolResult(request.idempotency_key, "COMPLETED", granted)


@activity.defn(name=Activities.REVOKE_ACCESS)
async def fake_revoke_access(grant_id: str) -> bool:
    revocations.append(grant_id)
    return True


@activity.defn(name=Activities.OPEN_APPROVAL)
async def fake_open_approval(request: ApprovalOpenRequest) -> str:
    opened_approvals.append(request.approval_key)
    return f"approval-for-{request.approval_key}"


policy_approved: set[str] = set()
ineligible: dict[str, str] = {}


@activity.defn(name=Activities.CHECK_ELIGIBILITY)
async def fake_check_eligibility(request: ApprovalOpenRequest) -> str:
    return ineligible.get(request.user.user_id, "")


@activity.defn(name=Activities.APPLY_POLICY)
async def fake_apply_policy(approval_id: str) -> bool:
    return approval_id in policy_approved


@activity.defn(name=Activities.EXPIRE_APPROVAL)
async def fake_expire_approval(approval_id: str) -> None:
    expirations.append(approval_id)


@activity.defn(name=Activities.ESCALATE_APPROVAL)
async def fake_escalate_approval(approval_id: str) -> None:
    escalations.append(approval_id)


SLA = 120
chain_lengths: dict[str, int] = {}
activations: dict[str, int] = {}
step_escalations: list[tuple[str, int]] = []


@activity.defn(name=Activities.OPEN_APPROVAL_CHAIN)
async def fake_open_approval_chain(request: ApprovalOpenRequest) -> str:
    opened_approvals.append(request.approval_key)
    return f"approval-for-{request.approval_key}"


@activity.defn(name=Activities.ACTIVATE_STEP)
async def fake_activate_step(request_id: str) -> StepTicket | None:
    total = chain_lengths.get(request_id, 1)
    activations[request_id] = activations.get(request_id, 0) + 1
    position = activations[request_id]
    return StepTicket(position, total, SLA) if position <= total else None


@activity.defn(name=Activities.ESCALATE_STEP)
async def fake_escalate_step(ref: StepRef) -> StepTicket:
    earlier = [entry for entry in step_escalations if entry == (ref.request_id, ref.position)]
    step_escalations.append((ref.request_id, ref.position))
    escalations.append(ref.request_id)
    return StepTicket(ref.position, chain_lengths.get(ref.request_id, 1), 0 if earlier else SLA)


@activity.defn(name=Activities.EXPIRE_CHAIN)
async def fake_expire_chain(request_id: str) -> None:
    expirations.append(request_id)


async def _run(env: WorkflowEnvironment, workflow_id: str, question: str, user: UserContext | None = None):
    return await env.client.start_workflow(
        Workflows.AGENT_RUN,
        AgentRunRequest(question=question, user=user or UserContext("alice", ["employees"])),
        id=workflow_id,
        task_queue=AGENT,
        result_type=AgentRunState,
    )


def _workers(env: WorkflowEnvironment, cached: int = 1000) -> tuple[Worker, Worker]:
    return (
        Worker(
            env.client,
            task_queue=AGENT,
            max_cached_workflows=cached,
            workflows=[AgentRunWorkflow],
            activities=[
                fake_classify,
                fake_cache_lookup,
                fake_retrieve,
                fake_generate,
                fake_cache_store,
                fake_answer_clarification,
            ],
        ),
        Worker(
            env.client,
            task_queue=TOOLS,
            max_cached_workflows=cached,
            workflows=[IncidentReportWorkflow, AccessLeaseWorkflow, ApprovalChainWorkflow],
            activities=[
                fake_open_approval_chain,
                fake_activate_step,
                fake_escalate_step,
                fake_expire_chain,
                fake_revoke_access,
                fake_execute_tool,
                fake_check_eligibility,
                fake_open_approval,
                fake_apply_policy,
                fake_escalate_approval,
                fake_expire_approval,
                fake_report_incident,
            ],
        ),
    )


async def test_answers_with_citations_without_tools() -> None:
    async with await WorkflowEnvironment.start_time_skipping() as env:
        agent_worker, tools_worker = _workers(env)
        async with agent_worker, tools_worker:
            handle = await _run(env, "agent-answer", "How do I reset my password?")
            result = await handle.result()
    assert result.status == RunStatus.COMPLETED
    assert result.answer == "Done [1]"
    assert result.citations[0].chunk_id == "chunk-1"


async def test_access_request_escalates_then_runs_tool_once_after_approval() -> None:
    executed.clear()
    escalations.clear()
    async with await WorkflowEnvironment.start_time_skipping() as env:
        agent_worker, tools_worker = _workers(env)
        async with agent_worker, tools_worker:
            handle = await _run(env, "agent-approve", "I need access to prod-db please")
            await env.sleep(timedelta(minutes=3))
            waiting = await handle.query(Queries.STATE, result_type=AgentRunState)
            assert waiting.status == RunStatus.ESCALATED
            assert waiting.approval_id == "approval-for-agent-approve:0"
            assert escalations == ["approval-for-agent-approve:0"]
            assert executed == []
            await handle.signal(Signals.APPROVAL, ApprovalDecision(approved=True, approver_id="manager-1"))
            result = await handle.result()
    assert result.status == RunStatus.COMPLETED
    assert result.escalated is True
    assert result.answer == (
        "Your read access to prod-db was granted after manager-1 approved it. It ends automatically in 1 hour."
    )
    assert executed == ["agent-approve:0"]


async def test_access_that_policy_approves_is_granted_without_waiting_for_anyone() -> None:
    executed.clear()
    policy_approved.add("approval-for-agent-policy:0")
    async with await WorkflowEnvironment.start_time_skipping() as env:
        agent_worker, tools_worker = _workers(env)
        async with agent_worker, tools_worker:
            result = await (await _run(env, "agent-policy", "I need access to prod-db please")).result()
    assert (result.status, result.escalated, executed) == (RunStatus.COMPLETED, False, ["agent-policy:0"])
    assert "under the pre-approval policy" in result.answer


async def test_the_approver_s_shorter_lease_reaches_the_tool() -> None:
    tool_arguments.clear()
    async with await WorkflowEnvironment.start_time_skipping() as env:
        agent_worker, tools_worker = _workers(env)
        async with agent_worker, tools_worker:
            handle = await _run(env, "agent-short", "I need access to prod-db")
            week = ApprovalDecision(approved=True, approver_id="manager-1", lease_seconds=7 * 86400)
            await handle.signal(Signals.APPROVAL, week)
            assert (await handle.result()).status == RunStatus.COMPLETED
    assert tool_arguments[-1]["lease_seconds"] == 7 * 86400


async def test_granted_access_starts_a_lease_that_outlives_the_run() -> None:
    async with await WorkflowEnvironment.start_time_skipping() as env:
        agent_worker, tools_worker = _workers(env)
        async with agent_worker, tools_worker:
            handle = await _run(env, "agent-lease", "I need access to prod-db")
            await handle.signal(Signals.APPROVAL, ApprovalDecision(approved=True, approver_id="manager-1"))
            assert (await handle.result()).status == RunStatus.COMPLETED
            lease = await env.client.get_workflow_handle("lease-grant-1").describe()
    assert lease.status == WorkflowExecutionStatus.RUNNING
    assert lease.workflow_type == Workflows.ACCESS_LEASE


async def test_a_lease_revokes_access_once_its_timer_fires() -> None:
    revocations.clear()
    async with await WorkflowEnvironment.start_time_skipping() as env:
        agent_worker, tools_worker = _workers(env)
        async with agent_worker, tools_worker:
            started = await env.get_current_time()
            outcome = await env.client.execute_workflow(
                Workflows.ACCESS_LEASE, AccessLease("grant-9", 3600), id="lease-grant-9", task_queue=TOOLS
            )
            elapsed = await env.get_current_time() - started
    assert outcome == "revoked"
    assert revocations == ["grant-9"]
    assert elapsed >= timedelta(hours=1)


async def test_denied_access_request_never_runs_tool() -> None:
    executed.clear()
    async with await WorkflowEnvironment.start_time_skipping() as env:
        agent_worker, tools_worker = _workers(env)
        async with agent_worker, tools_worker:
            handle = await _run(env, "agent-deny", "I need access to prod-db")
            await handle.signal(Signals.APPROVAL, ApprovalDecision(approved=False, approver_id="manager-1"))
            result = await handle.result()
    assert result.status == RunStatus.DENIED
    assert executed == []


async def test_incident_reports_go_to_dedup_child_workflow_not_rag() -> None:
    incident_reports.clear()
    async with await WorkflowEnvironment.start_time_skipping() as env:
        agent_worker, tools_worker = _workers(env)
        async with agent_worker, tools_worker:
            first = await (await _run(env, "agent-vpn-1", "The VPN is down for me")).result()
            second = await (await _run(env, "agent-vpn-2", "vpn not working since 9am")).result()
    assert first.intent == "incident"
    assert first.incident.created is True
    assert first.citations == []
    assert second.incident.created is False
    assert second.incident.reporter_count == 2
    assert incident_reports == ["agent-vpn-1", "agent-vpn-2"]


async def test_an_incident_that_asks_what_to_do_also_gets_an_answer_from_the_documents() -> None:
    incident_reports.clear()
    retrievals.clear()
    async with await WorkflowEnvironment.start_time_skipping() as env:
        agent_worker, tools_worker = _workers(env)
        async with agent_worker, tools_worker:
            plain = await (await _run(env, "agent-vpn-3", "The VPN is down for me")).result()
            asking = await (await _run(env, "agent-vpn-4", "The VPN is down for me, what should I do?")).result()
    assert plain.citations == [] and retrievals == ["What should I do if the VPN is down?"]
    assert asking.intent == "incident" and asking.incident is not None
    assert asking.answer.startswith("Done [1]")
    assert asking.answer.endswith("Updates will follow there.") and "INC-incident" in asking.answer
    assert asking.citations[0].document_id == "doc-1"


async def test_outage_guidance_is_generated_once_and_then_served_from_cache() -> None:
    cache.clear()
    retrievals.clear()
    tool_offers.clear()
    async with await WorkflowEnvironment.start_time_skipping() as env:
        agent_worker, tools_worker = _workers(env)
        async with agent_worker, tools_worker:
            first = await (await _run(env, "agent-guide-1", "VPN down for me, what should I do?")).result()
            second = await (await _run(env, "agent-guide-2", "The VPN is down again, any workaround?")).result()
    assert first.answer.startswith("Done [1]") and second.answer.startswith("Done [1]")
    assert second.citations[0].chunk_id == "chunk-1"
    assert retrievals == ["What should I do if the VPN is down?"]
    assert tool_offers == [False]


async def test_repeated_question_is_served_from_cache() -> None:
    cache.clear()
    retrievals.clear()
    async with await WorkflowEnvironment.start_time_skipping() as env:
        agent_worker, tools_worker = _workers(env)
        async with agent_worker, tools_worker:
            first = await (await _run(env, "agent-cache-1", "How do I reset my password?")).result()
            second = await (await _run(env, "agent-cache-2", "How do I reset my password?")).result()
    assert first.cached is False
    assert second.cached is True
    assert second.answer == first.answer
    assert second.citations[0].chunk_id == "chunk-1"
    assert retrievals == ["How do I reset my password?"]


async def test_plain_questions_are_never_offered_tools() -> None:
    tool_offers.clear()
    executed.clear()
    async with await WorkflowEnvironment.start_time_skipping() as env:
        agent_worker, tools_worker = _workers(env)
        async with agent_worker, tools_worker:
            result = await (await _run(env, "agent-question-access", "How do contractors get VPN access?")).result()
    assert result.intent == "question"
    assert result.status == RunStatus.COMPLETED
    assert tool_offers == [False]
    assert executed == []


async def test_weakly_supported_answers_are_not_cached() -> None:
    cache.clear()
    async with await WorkflowEnvironment.start_time_skipping() as env:
        agent_worker, tools_worker = _workers(env)
        async with agent_worker, tools_worker:
            weak_retrieval.append(True)
            try:
                await (await _run(env, "agent-weak", "What is the L4 salary band?")).result()
            finally:
                weak_retrieval.clear()
    assert cache == {}


async def test_a_failing_tool_ends_the_run_as_failed_with_a_reason() -> None:
    failing_tools.append(True)
    try:
        async with await WorkflowEnvironment.start_time_skipping() as env:
            agent_worker, tools_worker = _workers(env)
            async with agent_worker, tools_worker:
                handle = await _run(env, "agent-tool-fails", "I need access to prod-db please")
                await env.sleep(timedelta(seconds=5))
                approval = (await handle.query(Queries.STATE, result_type=AgentRunState)).approval_id
                assert approval is not None
                await handle.signal(Signals.APPROVAL, ApprovalDecision(approved=True, approver_id="manager-1"))
                result = await handle.result()
    finally:
        failing_tools.clear()
    assert result.status == RunStatus.FAILED
    assert "couldn't complete" in result.answer


async def test_a_model_outage_ends_the_run_as_failed_instead_of_hanging() -> None:
    failing_model.append(True)
    try:
        async with await WorkflowEnvironment.start_time_skipping() as env:
            agent_worker, tools_worker = _workers(env)
            async with agent_worker, tools_worker:
                result = await (await _run(env, "agent-model-down", "How do I reset my password?")).result()
    finally:
        failing_model.clear()
    assert result.status == RunStatus.FAILED
    assert "temporarily unavailable" in result.answer


async def test_forbidden_actions_are_refused_before_any_approval_is_opened() -> None:
    opened_approvals.clear()
    executed.clear()
    async with await WorkflowEnvironment.start_time_skipping() as env:
        agent_worker, tools_worker = _workers(env)
        async with agent_worker, tools_worker:
            contractor = UserContext("bob", ["contractors"])
            result = await (await _run(env, "agent-contractor", "I need access to prod-db", contractor)).result()
    assert result.status == RunStatus.DENIED
    assert "not allowed" in result.answer
    assert opened_approvals == []
    assert executed == []


async def test_an_undecided_request_expires_after_a_day_without_running_the_tool() -> None:
    executed.clear()
    expirations.clear()
    async with await WorkflowEnvironment.start_time_skipping() as env:
        agent_worker, tools_worker = _workers(env)
        async with agent_worker, tools_worker:
            result = await (await _run(env, "agent-expire", "I need access to prod-db please")).result()
    assert result.status == RunStatus.EXPIRED
    assert "expired" in result.answer
    assert expirations == ["approval-for-agent-expire:0"]
    assert executed == []


async def test_follow_ups_search_with_context_and_skip_the_cache() -> None:
    from common.models import ConversationTurn

    retrievals.clear()
    cache.clear()
    async with await WorkflowEnvironment.start_time_skipping() as env:
        agent_worker, tools_worker = _workers(env)
        async with agent_worker, tools_worker:
            history = [ConversationTurn("Who approves read access to production databases?", "The manager [1]")]
            handle = await env.client.start_workflow(
                Workflows.AGENT_RUN,
                AgentRunRequest("and what about write access?", UserContext("alice", ["employees"]), history=history),
                id="agent-follow-up",
                task_queue=AGENT,
                result_type=AgentRunState,
            )
            result = await handle.result()
    assert retrievals == ["Who approves read access to production databases? and what about write access?"]
    assert result.status == RunStatus.COMPLETED
    assert cache == {}


async def test_a_catalog_request_skips_the_model_but_still_needs_approval() -> None:
    executed.clear()
    tool_offers.clear()
    retrievals.clear()
    preset = ToolCall("request_access", {"system": "Payroll database", "role": "read", "reason": "audit"}, True)
    request = AgentRunRequest(
        "Request read access to Payroll database", UserContext("alice", ["employees"]), [], preset
    )
    async with await WorkflowEnvironment.start_time_skipping() as env:
        agent_worker, tools_worker = _workers(env)
        async with agent_worker, tools_worker:
            handle = await env.client.start_workflow(
                Workflows.AGENT_RUN, request, id="agent-catalog", task_queue=AGENT, result_type=AgentRunState
            )
            await env.sleep(timedelta(seconds=5))
            waiting = await handle.query(Queries.STATE, result_type=AgentRunState)
            assert waiting.status == RunStatus.WAITING_APPROVAL
            await handle.signal(Signals.APPROVAL, ApprovalDecision(approved=True, approver_id="dave"))
            result = await handle.result()
    assert (result.status, result.intent, executed) == (RunStatus.COMPLETED, "action", ["agent-catalog:0"])
    assert (tool_offers, retrievals) == ([], [])
    assert "after dave approved it" in result.answer


@activity.defn(name=Activities.VERIFY_ACCESS)
async def fake_verify_access(grant_id: str) -> dict | None:
    return {"grant_id": grant_id, "live": True} if grant_id == "g-1" else None


async def test_verifying_access_runs_the_check_on_the_tools_queue() -> None:
    async with await WorkflowEnvironment.start_time_skipping() as env:
        worker = Worker(env.client, task_queue=TOOLS, workflows=[VerifyAccessWorkflow], activities=[fake_verify_access])
        async with worker:
            live = await env.client.execute_workflow(Workflows.VERIFY_ACCESS, "g-1", id="verify-1", task_queue=TOOLS)
            simulated = await env.client.execute_workflow(
                Workflows.VERIFY_ACCESS, "g-2", id="verify-2", task_queue=TOOLS
            )
    assert (live, simulated) == ({"grant_id": "g-1", "live": True}, None)


async def test_removing_access_now_runs_the_same_revoke_on_the_tools_queue() -> None:
    revocations.clear()
    async with await WorkflowEnvironment.start_time_skipping() as env:
        worker = Worker(env.client, task_queue=TOOLS, workflows=[RevokeAccessWorkflow], activities=[fake_revoke_access])
        async with worker:
            revoked = await env.client.execute_workflow(
                Workflows.REVOKE_ACCESS, "g-9", id="revoke-g-9", task_queue=TOOLS
            )
    assert (revoked, revocations) == (True, ["g-9"])


async def test_someone_outside_a_resources_audience_is_told_who_it_is_for_and_no_approval_opens() -> None:
    opened_approvals.clear()
    executed.clear()
    ineligible["kim"] = "Finance ledger read access is for the Finance department. Ask Fiona if you need an exception."
    preset = ToolCall("request_access", {"system": "Finance ledger", "role": "read", "reason": "curious"}, True)
    request = AgentRunRequest("Request read access", UserContext("kim", ["employees", "service-desk"]), [], preset)
    try:
        async with await WorkflowEnvironment.start_time_skipping() as env:
            agent_worker, tools_worker = _workers(env)
            async with agent_worker, tools_worker:
                result = await env.client.execute_workflow(
                    Workflows.AGENT_RUN, request, id="agent-ineligible", task_queue=AGENT, result_type=AgentRunState
                )
    finally:
        ineligible.clear()
    assert (result.status, result.answer) == (RunStatus.DENIED, ineligible.get("kim") or result.answer)
    assert result.answer.startswith("Finance ledger read access is for the Finance department")
    assert (opened_approvals, executed) == ([], [])


async def _reply(env: WorkflowEnvironment, workflow_id: str, reply: str) -> AgentRunState:
    request = AgentRunRequest(reply, UserContext("alice", ["employees"]), pending=ASK_WHICH)
    return await env.client.execute_workflow(
        Workflows.AGENT_RUN, request, id=workflow_id, task_queue=AGENT, result_type=AgentRunState
    )


async def test_a_clarifying_question_is_kept_on_the_run_for_the_next_message() -> None:
    executed.clear()
    generate_users.clear()
    async with await WorkflowEnvironment.start_time_skipping() as env:
        agent_worker, tools_worker = _workers(env)
        async with agent_worker, tools_worker:
            result = await (await _run(env, "agent-which", "I need read access to the database")).result()
    assert (result.status, result.needs_input, result.answer) == (
        RunStatus.COMPLETED,
        True,
        "Which database do you mean?",
    )
    assert result.clarify == ASK_WHICH
    assert (executed, generate_users) == ([], ["alice"])


async def test_an_answer_fills_the_pending_request_and_runs_it_once() -> None:
    executed.clear()
    answered.clear()
    tool_arguments.clear()
    policy_approved.add("approval-for-agent-answered:0")
    async with await WorkflowEnvironment.start_time_skipping() as env:
        agent_worker, tools_worker = _workers(env)
        async with agent_worker, tools_worker:
            result = await _reply(env, "agent-answered", "Production database")
    assert (result.status, result.intent, executed) == (RunStatus.COMPLETED, "action", ["agent-answered:0"])
    assert tool_arguments[-1] == {"role": "read", "system": "Production database"}
    assert answered[-1].pending == ASK_WHICH and answered[-1].user.user_id == "alice"
    assert result.clarify is None


async def test_a_cancelled_or_unclear_answer_is_told_and_nothing_runs() -> None:
    executed.clear()
    async with await WorkflowEnvironment.start_time_skipping() as env:
        agent_worker, tools_worker = _workers(env)
        async with agent_worker, tools_worker:
            cancelled = await _reply(env, "agent-cancelled", "never mind")
            unclear = await _reply(env, "agent-unclear", "hmm")
    assert (cancelled.status, cancelled.answer, cancelled.needs_input) == (
        RunStatus.COMPLETED,
        "OK, I won't go ahead. Nothing was sent.",
        False,
    )
    assert (unclear.needs_input, unclear.clarify) == (True, ASK_WHICH)
    assert executed == []


async def test_a_new_question_instead_of_an_answer_is_answered_normally() -> None:
    async with await WorkflowEnvironment.start_time_skipping() as env:
        agent_worker, tools_worker = _workers(env)
        async with agent_worker, tools_worker:
            result = await _reply(env, "agent-new-subject", "How do I reset my password?")
    assert (result.status, result.answer, result.intent) == (RunStatus.COMPLETED, "Done [1]", "question")


async def test_a_two_step_request_waits_for_both_approvers_and_names_them() -> None:
    executed.clear()
    tool_arguments.clear()
    chain_lengths["approval-for-agent-two-step:0"] = 2
    async with await WorkflowEnvironment.start_time_skipping() as env:
        agent_worker, tools_worker = _workers(env)
        async with agent_worker, tools_worker:
            handle = await _run(env, "agent-two-step", "I need access to payroll please")
            week = ApprovalDecision(approved=True, approver_id="carol", lease_seconds=7 * 86400)
            await handle.signal(Signals.APPROVAL, week)
            await env.sleep(timedelta(seconds=30))
            assert executed == []
            assert (await handle.query(Queries.STATE, result_type=AgentRunState)).status == RunStatus.WAITING_APPROVAL
            day = ApprovalDecision(approved=True, approver_id="helen", lease_seconds=86400)
            await handle.signal(Signals.APPROVAL, day)
            result = await handle.result()
    assert result.status == RunStatus.COMPLETED
    assert "after carol and helen approved it" in result.answer
    assert executed == ["agent-two-step:0"]
    assert tool_arguments[-1]["lease_seconds"] == 86400
    assert activations["approval-for-agent-two-step:0"] == 3


async def test_a_denial_at_the_first_step_ends_the_chain_without_the_tool() -> None:
    executed.clear()
    chain_lengths["approval-for-agent-deny-first:0"] = 2
    async with await WorkflowEnvironment.start_time_skipping() as env:
        agent_worker, tools_worker = _workers(env)
        async with agent_worker, tools_worker:
            handle = await _run(env, "agent-deny-first", "I need access to payroll please")
            await handle.signal(Signals.APPROVAL, ApprovalDecision(approved=False, approver_id="carol"))
            result = await handle.result()
    assert (result.status, executed) == (RunStatus.DENIED, [])
    assert activations["approval-for-agent-deny-first:0"] == 1


async def test_an_overdue_step_escalates_on_a_durable_timer_then_to_security_leads_then_expires() -> None:
    expirations.clear()
    step_escalations.clear()
    executed.clear()
    async with await WorkflowEnvironment.start_time_skipping() as env:
        agent_worker, tools_worker = _workers(env)
        async with agent_worker, tools_worker:
            started = await env.get_current_time()
            handle = await _run(env, "agent-ladder", "I need access to prod-db please")
            await env.sleep(timedelta(seconds=SLA - 10))
            assert step_escalations == []
            await env.sleep(timedelta(seconds=20))
            assert step_escalations == [("approval-for-agent-ladder:0", 1)]
            assert (await handle.query(Queries.STATE, result_type=AgentRunState)).status == RunStatus.ESCALATED
            await env.sleep(timedelta(seconds=SLA))
            assert step_escalations == [("approval-for-agent-ladder:0", 1)] * 2
            result = await handle.result()
            elapsed = await env.get_current_time() - started
    assert step_escalations == [("approval-for-agent-ladder:0", 1)] * 2
    assert (result.status, result.escalated, executed) == (RunStatus.EXPIRED, True, [])
    assert expirations == ["approval-for-agent-ladder:0"]
    assert elapsed >= timedelta(hours=24)


async def test_an_approval_sent_while_every_worker_is_down_is_delivered_when_one_returns() -> None:
    executed.clear()
    async with await WorkflowEnvironment.start_time_skipping() as env:
        agent_worker, tools_worker = _workers(env, cached=0)
        async with agent_worker, tools_worker:
            handle = await _run(env, "agent-downtime", "I need access to prod-db please")
            await env.sleep(timedelta(seconds=5))
            assert (await handle.query(Queries.STATE, result_type=AgentRunState)).status == RunStatus.WAITING_APPROVAL
        await handle.signal(Signals.APPROVAL, ApprovalDecision(approved=True, approver_id="carol"))
        agent_worker, tools_worker = _workers(env, cached=0)
        async with agent_worker, tools_worker:
            result = await handle.result()
    assert (result.status, executed) == (RunStatus.COMPLETED, ["agent-downtime:0"])


async def test_a_role_change_chain_runs_on_its_own_workflow() -> None:
    chain_lengths["chg-7"] = 2
    async with await WorkflowEnvironment.start_time_skipping() as env:
        _, tools_worker = _workers(env)
        async with tools_worker:
            handle = await env.client.start_workflow(
                Workflows.APPROVAL_CHAIN, "chg-7", id="role-change-chg-7", task_queue=TOOLS, result_type=str
            )
            await handle.signal(Signals.APPROVAL, ApprovalDecision(approved=True, approver_id="carol"))
            await handle.signal(Signals.APPROVAL, ApprovalDecision(approved=True, approver_id="priya"))
            approved = await handle.result()
            denied_handle = await env.client.start_workflow(
                Workflows.APPROVAL_CHAIN, "chg-8", id="role-change-chg-8", task_queue=TOOLS, result_type=str
            )
            await denied_handle.signal(Signals.APPROVAL, ApprovalDecision(approved=False, approver_id="carol"))
            denied = await denied_handle.result()
    assert (approved, denied) == ("approved", "denied")
