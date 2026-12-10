import asyncio
from contextlib import suppress
from datetime import datetime, timedelta
from typing import Any

from temporalio import workflow

with workflow.unsafe.imports_passed_through():
    from common.models import (
        AccessScanOutcome,
        BindingRemoval,
        DriftOutcome,
        GovernanceScanReport,
        ReviewCampaign,
    )
    from common.names import Activities, Signals, Workflows
    from common.queues import TOOLS
    from common.retry import DEFAULT_RETRY, PATIENT_RETRY

SCAN_TIMEOUT = timedelta(minutes=5)
REVOKE_TIMEOUT = timedelta(seconds=30)
DEADLINE = "deadline"


async def revoke_all(grant_ids: list[str]) -> None:
    await asyncio.gather(
        *[
            workflow.execute_activity(
                Activities.REVOKE_ACCESS,
                grant_id,
                result_type=bool,
                task_queue=TOOLS,
                start_to_close_timeout=REVOKE_TIMEOUT,
                retry_policy=PATIENT_RETRY,
            )
            for grant_id in grant_ids
        ]
    )


@workflow.defn(name=Workflows.GOVERNANCE_SCAN)
class GovernanceScanWorkflow:
    @workflow.run
    async def run(self, trigger: str) -> GovernanceScanReport:
        drift = await workflow.execute_activity(
            Activities.SCAN_DRIFT,
            result_type=DriftOutcome,
            task_queue=TOOLS,
            start_to_close_timeout=SCAN_TIMEOUT,
            retry_policy=DEFAULT_RETRY,
        )
        access = await workflow.execute_activity(
            Activities.SCAN_ACCESS,
            trigger,
            result_type=AccessScanOutcome,
            task_queue=TOOLS,
            start_to_close_timeout=SCAN_TIMEOUT,
            retry_policy=DEFAULT_RETRY,
        )
        await revoke_all(list(dict.fromkeys(drift.close + access.cleanup)))
        explained = await workflow.execute_activity(
            Activities.EXPLAIN_FINDINGS,
            result_type=int,
            task_queue=TOOLS,
            start_to_close_timeout=SCAN_TIMEOUT,
            retry_policy=DEFAULT_RETRY,
        )
        report = GovernanceScanReport(
            scan_id=access.scan_id,
            trigger=trigger,
            opened=access.opened,
            resolved=access.resolved + drift.resolved,
            cleaned=len(access.cleanup),
            explained=explained,
            drift_repaired=drift.repaired,
            drift_flagged=drift.flagged,
            drift_closed=len(drift.close),
            errors=drift.errors,
        )
        await workflow.execute_activity(
            Activities.FINISH_SCAN,
            report,
            task_queue=TOOLS,
            start_to_close_timeout=SCAN_TIMEOUT,
            retry_policy=DEFAULT_RETRY,
        )
        return report


@workflow.defn(name=Workflows.ACCESS_REVIEW)
class AccessReviewWorkflow:
    def __init__(self) -> None:
        self._closed_by: str | None = None

    @workflow.run
    async def run(self, campaign: ReviewCampaign) -> int:
        remaining = datetime.fromisoformat(campaign.deadline) - workflow.now()
        if remaining > timedelta(0):
            with suppress(TimeoutError):
                await workflow.wait_condition(lambda: self._closed_by is not None, timeout=remaining)
        removed = await workflow.execute_activity(
            Activities.CLOSE_REVIEW,
            args=[campaign.review_id, self._closed_by or DEADLINE],
            result_type=list[str],
            task_queue=TOOLS,
            start_to_close_timeout=SCAN_TIMEOUT,
            retry_policy=PATIENT_RETRY,
        )
        await revoke_all(removed)
        return len(removed)

    @workflow.signal(name=Signals.CLOSE_REVIEW)
    def close(self, actor_id: str) -> None:
        self._closed_by = actor_id


@workflow.defn(name=Workflows.REMOVE_BINDING)
class RemoveBindingWorkflow:
    @workflow.run
    async def run(self, removal: BindingRemoval) -> dict[str, Any]:
        return await workflow.execute_activity(
            Activities.REMOVE_BINDING,
            removal,
            result_type=dict[str, Any],
            task_queue=TOOLS,
            start_to_close_timeout=REVOKE_TIMEOUT,
            retry_policy=DEFAULT_RETRY,
        )
