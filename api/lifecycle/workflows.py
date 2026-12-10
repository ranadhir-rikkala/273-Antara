import asyncio
from datetime import datetime, timedelta
from typing import Any

from temporalio import workflow
from temporalio.exceptions import ChildWorkflowError
from temporalio.workflow import ParentClosePolicy

with workflow.unsafe.imports_passed_through():
    from common.models import (
        AgentRunState,
        ApprovalDecision,
        LifecyclePlan,
        LifecycleProgress,
        LifecycleRequest,
        LifecycleResult,
        PlannedRevoke,
    )
    from common.names import Activities, Signals, Workflows
    from common.queues import AGENT, TOOLS
    from common.retry import DEFAULT_RETRY

GRANT_WAIT = timedelta(minutes=2)
STEP_TIMEOUT = timedelta(seconds=30)
PENDING, FAILED, REVOKED, ENDED = "PENDING", "FAILED", "REVOKED", "ENDED"
CANCELLED_BY = "lifecycle"
CANCEL_NOTE = "The requester left the company"


async def _step(name: str, *args: Any, result_type: type | None = None) -> Any:
    return await workflow.execute_activity(
        name,
        args=list(args),
        result_type=result_type,
        task_queue=TOOLS,
        start_to_close_timeout=STEP_TIMEOUT,
        retry_policy=DEFAULT_RETRY,
    )


async def _grant(plan: LifecyclePlan) -> dict[str, str]:
    prefix = workflow.info().workflow_id
    results: dict[str, str] = {}

    async def follow(label: str, key: str, index: int) -> None:
        handle = await workflow.start_child_workflow(
            Workflows.AGENT_RUN,
            plan.runs[index],
            id=f"{prefix}-grant-{key}",
            task_queue=AGENT,
            result_type=AgentRunState,
            parent_close_policy=ParentClosePolicy.ABANDON,
        )
        try:
            results[label] = (await handle).status
        except ChildWorkflowError:
            results[label] = FAILED

    tasks = [
        asyncio.create_task(follow(grant.label, f"{grant.resource_id}-{grant.role}", index))
        for index, grant in enumerate(plan.grants)
    ]
    try:
        await workflow.wait_condition(lambda: len(results) == len(plan.grants), timeout=GRANT_WAIT)
    except TimeoutError:
        workflow.logger.info("%d of %d birthright grants still wait", len(tasks) - len(results), len(tasks))
    return {grant.label: results.get(grant.label, PENDING) for grant in plan.grants}


async def _revoke(revokes: list[PlannedRevoke]) -> dict[str, str]:
    prefix = workflow.info().workflow_id

    async def one(revoke: PlannedRevoke) -> str:
        try:
            ended = await workflow.execute_child_workflow(
                Workflows.REVOKE_ACCESS,
                revoke.grant_id,
                id=f"{prefix}-revoke-{revoke.grant_id}",
                task_queue=TOOLS,
                result_type=bool,
            )
        except ChildWorkflowError:
            return FAILED
        return REVOKED if ended else ENDED

    outcomes = await asyncio.gather(*(one(revoke) for revoke in revokes))
    return {revoke.label: outcome for revoke, outcome in zip(revokes, outcomes, strict=True)}


async def _wait_until(moment: str) -> None:
    if moment:
        wait = datetime.fromisoformat(moment) - workflow.now()
        if wait > timedelta(0):
            await workflow.sleep(wait)


async def _finish(request: LifecycleRequest, plan: LifecyclePlan, granted: dict, removed: dict, started) -> dict:
    seconds = (workflow.now() - started).total_seconds()
    result = LifecycleResult(request, plan, granted, removed, seconds)
    return await _step(Activities.FINISH_LIFECYCLE, result, result_type=dict)


@workflow.defn(name=Workflows.JOINER)
class JoinerWorkflow:
    @workflow.run
    async def run(self, request: LifecycleRequest) -> dict:
        await _wait_until(request.effective_at)
        started = workflow.now()
        plan = await _step(Activities.PLAN_LIFECYCLE, request, result_type=LifecyclePlan)
        granted = await _grant(plan)
        await _step(Activities.RECORD_PROGRESS, LifecycleProgress(request, "granted", granted))
        return await _finish(request, plan, granted, {}, started)


@workflow.defn(name=Workflows.MOVER)
class MoverWorkflow:
    @workflow.run
    async def run(self, request: LifecycleRequest) -> dict:
        started = workflow.now()
        plan = await _step(Activities.PLAN_LIFECYCLE, request, result_type=LifecyclePlan)
        await _step(Activities.REROUTE_APPROVALS, request, result_type=int)
        granted = await _grant(plan)
        await _step(Activities.RECORD_PROGRESS, LifecycleProgress(request, "granted", granted))
        removed: dict[str, str] = {}
        if plan.revokes:
            await workflow.sleep(timedelta(seconds=plan.overlap_seconds))
            still = await _step(Activities.CONFIRM_REVOKES, request, plan, result_type=list[PlannedRevoke])
            removed = await _revoke(still)
            await _step(Activities.RECORD_PROGRESS, LifecycleProgress(request, "removed", removed))
        return await _finish(request, plan, granted, removed, started)


@workflow.defn(name=Workflows.LEAVER)
class LeaverWorkflow:
    @workflow.run
    async def run(self, request: LifecycleRequest) -> dict:
        await _wait_until(request.effective_at)
        started = workflow.now()
        await _step(Activities.DISABLE_ACCOUNT, request, result_type=bool)
        plan = await _step(Activities.PLAN_LIFECYCLE, request, result_type=LifecyclePlan)
        runs = await _step(Activities.CANCEL_REQUESTS, request, result_type=list[str])
        for run_id in runs:
            await self._deny(run_id)
        removed = await _revoke(plan.revokes)
        await _step(Activities.RECORD_PROGRESS, LifecycleProgress(request, "removed", removed))
        await _step(Activities.HAND_OVER, request, result_type=dict)
        return await _finish(request, plan, {}, removed, started)

    async def _deny(self, run_id: str) -> None:
        decision = ApprovalDecision(approved=False, approver_id=CANCELLED_BY, comment=CANCEL_NOTE)
        try:
            await workflow.get_external_workflow_handle(run_id).signal(Signals.APPROVAL, decision)
        except Exception as error:
            workflow.logger.info("Run %s was already closed: %s", run_id, error)
