from dataclasses import replace
from datetime import timedelta
from typing import Any

from temporalio import activity, workflow
from temporalio.client import WorkflowExecutionStatus
from temporalio.exceptions import ApplicationError
from temporalio.testing import WorkflowEnvironment
from temporalio.worker import Worker

from api.lifecycle.services import birthright_runs
from api.lifecycle.workflows import JoinerWorkflow, LeaverWorkflow, MoverWorkflow
from common.models import (
    AgentRunRequest,
    AgentRunState,
    ApprovalDecision,
    DirectoryEntry,
    LifecyclePlan,
    LifecycleProgress,
    LifecycleRequest,
    LifecycleResult,
    PlannedGrant,
    PlannedRevoke,
    UserContext,
)
from common.names import Activities, Signals, Workflows
from common.queues import AGENT, TOOLS

NINA = DirectoryEntry("nina", "Nina", "Analyst", "Finance", "fiona", ["employees"])
calls: list[tuple[str, Any]] = []
plans: dict[str, LifecyclePlan] = {}
results: list[LifecycleResult] = []
cancelled_runs: list[str] = []
confirmed: list[list[PlannedRevoke]] = []


def grant(resource: str, name: str) -> PlannedGrant:
    return PlannedGrant(resource, name, "read", "Birthright", policy_id=f"p-{resource}")


def revoke(grant_id: str, system: str) -> PlannedRevoke:
    return PlannedRevoke(grant_id, system, "read", "Leaving")


@workflow.defn(name=Workflows.AGENT_RUN)
class FakeAgentRun:
    def __init__(self) -> None:
        self.decision: ApprovalDecision | None = None

    @workflow.run
    async def run(self, request: AgentRunRequest) -> AgentRunState:
        system = request.preset.arguments["system"] if request.preset else ""
        if system == "Broken":
            raise ApplicationError("tool failed", non_retryable=True)
        if system == "Slow":
            await workflow.wait_condition(lambda: self.decision is not None)
            return AgentRunState("COMPLETED" if self.decision.approved else "DENIED")
        return AgentRunState("COMPLETED")

    @workflow.signal(name=Signals.APPROVAL)
    def approval(self, decision: ApprovalDecision) -> None:
        self.decision = decision


@workflow.defn(name=Workflows.REVOKE_ACCESS)
class FakeRevoke:
    @workflow.run
    async def run(self, grant_id: str) -> bool:
        if grant_id == "g-broken":
            raise ApplicationError("connector down", non_retryable=True)
        return grant_id != "g-ended"


@activity.defn(name=Activities.PLAN_LIFECYCLE)
async def fake_plan(request: LifecycleRequest) -> LifecyclePlan:
    calls.append(("plan", request.kind))
    return plans[request.kind]


@activity.defn(name=Activities.DISABLE_ACCOUNT)
async def fake_disable(request: LifecycleRequest) -> bool:
    calls.append(("disable", request.user_id))
    return True


@activity.defn(name=Activities.CANCEL_REQUESTS)
async def fake_cancel(request: LifecycleRequest) -> list[str]:
    calls.append(("cancel", request.user_id))
    return list(cancelled_runs)


@activity.defn(name=Activities.REROUTE_APPROVALS)
async def fake_reroute(request: LifecycleRequest) -> int:
    calls.append(("reroute", request.user_id))
    return 1


@activity.defn(name=Activities.CONFIRM_REVOKES)
async def fake_confirm(request: LifecycleRequest, plan: LifecyclePlan) -> list[PlannedRevoke]:
    calls.append(("confirm", len(plan.revokes)))
    return confirmed[0] if confirmed else plan.revokes


@activity.defn(name=Activities.HAND_OVER)
async def fake_hand_over(request: LifecycleRequest) -> dict:
    calls.append(("hand-over", request.user_id))
    return {"to": "carol"}


@activity.defn(name=Activities.RECORD_PROGRESS)
async def fake_progress(progress: LifecycleProgress) -> None:
    calls.append((f"progress-{progress.stage}", dict(progress.results)))


@activity.defn(name=Activities.FINISH_LIFECYCLE)
async def fake_finish(result: LifecycleResult) -> dict:
    calls.append(("finish", result.request.kind))
    results.append(result)
    return {"status": "COMPLETED"}


def workers(env: WorkflowEnvironment) -> tuple[Worker, Worker]:
    return (
        Worker(env.client, task_queue=AGENT, workflows=[FakeAgentRun]),
        Worker(
            env.client,
            task_queue=TOOLS,
            workflows=[JoinerWorkflow, MoverWorkflow, LeaverWorkflow, FakeRevoke],
            activities=[
                fake_plan,
                fake_disable,
                fake_cancel,
                fake_reroute,
                fake_confirm,
                fake_hand_over,
                fake_progress,
                fake_finish,
            ],
        ),
    )


def reset() -> None:
    calls.clear()
    plans.clear()
    results.clear()
    cancelled_runs.clear()
    confirmed.clear()


def request(kind: str, overlap: int = 0) -> LifecycleRequest:
    return LifecycleRequest("evt-1", kind, "nina", "helen", None, overlap)


async def test_a_joiner_starts_one_ordinary_request_per_birthright_and_reports_what_is_still_waiting() -> None:
    reset()
    grants = [grant("reports", "Finance reports"), grant("slow", "Slow"), grant("broken", "Broken")]
    plans["joiner"] = LifecyclePlan("joiner", "nina", "Nina", grants=grants, runs=birthright_runs(NINA, grants))
    async with await WorkflowEnvironment.start_time_skipping() as env:
        agent, tools = workers(env)
        async with agent, tools:
            outcome = await env.client.execute_workflow(
                Workflows.JOINER, request("joiner"), id="lifecycle-evt-1", task_queue=TOOLS
            )
            waiting = await env.client.get_workflow_handle("lifecycle-evt-1-grant-slow-read").describe()
    assert outcome == {"status": "COMPLETED"}
    assert results[0].granted == {
        "read on Finance reports": "COMPLETED",
        "read on Slow": "PENDING",
        "read on Broken": "FAILED",
    }
    assert waiting.status in (WorkflowExecutionStatus.RUNNING, WorkflowExecutionStatus.TIMED_OUT)
    assert [call[0] for call in calls] == ["plan", "progress-granted", "finish"]


async def test_a_mover_gets_new_access_first_and_loses_old_access_only_after_the_overlap() -> None:
    reset()
    grants = [grant("reports", "Finance reports")]
    plans["mover"] = LifecyclePlan(
        "mover",
        "nina",
        "Nina",
        grants=grants,
        runs=birthright_runs(NINA, grants),
        revokes=[revoke("g-1", "Eng artifacts"), revoke("g-2", "Analytics")],
        overlap_seconds=600,
    )
    confirmed.append([revoke("g-1", "Eng artifacts")])
    async with await WorkflowEnvironment.start_time_skipping() as env:
        agent, tools = workers(env)
        async with agent, tools:
            began = await env.get_current_time()
            await env.client.execute_workflow(
                Workflows.MOVER, request("mover", 600), id="lifecycle-evt-2", task_queue=TOOLS
            )
            ended = await env.get_current_time()
    assert [call[0] for call in calls] == [
        "plan",
        "reroute",
        "progress-granted",
        "confirm",
        "progress-removed",
        "finish",
    ]
    assert results[0].removed == {"read on Eng artifacts": "REVOKED"}
    assert ended - began >= timedelta(seconds=600)
    assert results[0].seconds >= 600


async def test_a_mover_with_nothing_to_remove_does_not_wait() -> None:
    reset()
    plans["mover"] = LifecyclePlan("mover", "nina", "Nina")
    async with await WorkflowEnvironment.start_time_skipping() as env:
        agent, tools = workers(env)
        async with agent, tools:
            await env.client.execute_workflow(Workflows.MOVER, request("mover"), id="lifecycle-evt-3", task_queue=TOOLS)
    assert [call[0] for call in calls] == ["plan", "reroute", "progress-granted", "finish"]
    assert results[0].removed == {}


async def test_a_leaver_is_locked_out_first_then_every_grant_is_revoked_in_parallel() -> None:
    reset()
    plans["leaver"] = LifecyclePlan(
        "leaver",
        "nina",
        "Nina",
        revokes=[revoke("g-1", "Wiki"), revoke("g-ended", "Old"), revoke("g-broken", "Ledger")],
    )
    cancelled_runs.extend(["run-waiting", "run-gone"])
    pending = AgentRunRequest(
        "ask", UserContext("nina", ["employees"]), [], birthright_runs(NINA, [grant("slow", "Slow")])[0].preset
    )
    async with await WorkflowEnvironment.start_time_skipping() as env:
        agent, tools = workers(env)
        async with agent, tools:
            waiting = await env.client.start_workflow(
                Workflows.AGENT_RUN, pending, id="run-waiting", task_queue=AGENT, result_type=AgentRunState
            )
            await env.client.execute_workflow(
                Workflows.LEAVER, request("leaver"), id="lifecycle-evt-4", task_queue=TOOLS
            )
            denied = await waiting.result()
    assert [call[0] for call in calls] == ["disable", "plan", "cancel", "progress-removed", "hand-over", "finish"]
    assert denied.status == "DENIED"
    assert results[0].removed == {"read on Wiki": "REVOKED", "read on Old": "ENDED", "read on Ledger": "FAILED"}


async def test_a_scheduled_leaver_waits_on_a_durable_timer_until_the_effective_time() -> None:
    reset()
    plans["leaver"] = LifecyclePlan("leaver", "nina", "Nina", revokes=[revoke("g-1", "Wiki")])
    async with await WorkflowEnvironment.start_time_skipping() as env:
        agent, tools = workers(env)
        async with agent, tools:
            began = await env.get_current_time()
            later = replace(request("leaver"), effective_at=(began + timedelta(days=3)).isoformat())
            await env.client.execute_workflow(Workflows.LEAVER, later, id="lifecycle-evt-5", task_queue=TOOLS)
            ended = await env.get_current_time()
    assert ended - began >= timedelta(days=3)
    assert [call[0] for call in calls] == ["disable", "plan", "cancel", "progress-removed", "hand-over", "finish"]
    assert results[0].seconds < 3600


async def test_a_joiner_who_starts_later_is_granted_access_on_their_first_day() -> None:
    reset()
    plans["joiner"] = LifecyclePlan("joiner", "nina", "Nina")
    async with await WorkflowEnvironment.start_time_skipping() as env:
        agent, tools = workers(env)
        async with agent, tools:
            began = await env.get_current_time()
            later = replace(request("joiner"), effective_at=(began + timedelta(days=4)).isoformat())
            await env.client.execute_workflow(Workflows.JOINER, later, id="lifecycle-evt-7", task_queue=TOOLS)
            ended = await env.get_current_time()
    assert ended - began >= timedelta(days=4)
    assert [call[0] for call in calls] == ["plan", "progress-granted", "finish"]


async def test_a_leaver_whose_effective_time_has_passed_runs_at_once() -> None:
    reset()
    plans["leaver"] = LifecyclePlan("leaver", "nina", "Nina")
    async with await WorkflowEnvironment.start_time_skipping() as env:
        agent, tools = workers(env)
        async with agent, tools:
            began = await env.get_current_time()
            past = replace(request("leaver"), effective_at=(began - timedelta(days=1)).isoformat())
            handle = await env.client.start_workflow(Workflows.LEAVER, past, id="lifecycle-evt-6", task_queue=TOOLS)
            await handle.result()
            history = await handle.fetch_history()
    assert not [event for event in history.events if event.HasField("timer_started_event_attributes")]
    assert calls[0][0] == "disable"
