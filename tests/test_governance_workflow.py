from datetime import timedelta
from typing import Any

from temporalio import activity
from temporalio.testing import WorkflowEnvironment
from temporalio.worker import Worker

from common.models import AccessScanOutcome, BindingRemoval, DriftOutcome, GovernanceScanReport, ReviewCampaign
from common.names import Activities, Signals, Workflows
from common.queues import TOOLS
from governance.schedule import SCAN_ID, governance_schedule
from governance.workflows import AccessReviewWorkflow, GovernanceScanWorkflow, RemoveBindingWorkflow

revoked: list[str] = []
finished: list[GovernanceScanReport] = []
closed: list[tuple[str, str]] = []


@activity.defn(name=Activities.SCAN_DRIFT)
async def fake_scan_drift() -> DriftOutcome:
    return DriftOutcome(close=["g-gone", "g-late"], repaired=2, flagged=1, resolved=1, errors=["x: boom"])


@activity.defn(name=Activities.SCAN_ACCESS)
async def fake_scan_access(trigger: str) -> AccessScanOutcome:
    return AccessScanOutcome(f"scan-{trigger}", opened=3, resolved=2, cleanup=["g-late", "g-old"])


@activity.defn(name=Activities.EXPLAIN_FINDINGS)
async def fake_explain() -> int:
    return 2


@activity.defn(name=Activities.FINISH_SCAN)
async def fake_finish(report: GovernanceScanReport) -> None:
    finished.append(report)


@activity.defn(name=Activities.REVOKE_ACCESS)
async def fake_revoke(grant_id: str) -> bool:
    revoked.append(grant_id)
    return True


@activity.defn(name=Activities.CLOSE_REVIEW)
async def fake_close(review_id: str, closed_by: str) -> list[str]:
    closed.append((review_id, closed_by))
    return ["g-unreviewed"]


@activity.defn(name=Activities.REMOVE_BINDING)
async def fake_remove(removal: BindingRemoval) -> dict[str, Any]:
    return {"removed": True, "by": removal.actor_id}


def worker(env: WorkflowEnvironment) -> Worker:
    return Worker(
        env.client,
        task_queue=TOOLS,
        workflows=[GovernanceScanWorkflow, AccessReviewWorkflow, RemoveBindingWorkflow],
        activities=[
            fake_scan_drift,
            fake_scan_access,
            fake_explain,
            fake_finish,
            fake_revoke,
            fake_close,
            fake_remove,
        ],
    )


async def test_a_scan_repairs_drift_finds_risks_cleans_each_ended_grant_once_and_reports() -> None:
    revoked.clear()
    finished.clear()
    async with await WorkflowEnvironment.start_time_skipping() as env, worker(env):
        report = await env.client.execute_workflow(
            Workflows.GOVERNANCE_SCAN,
            "manual",
            id="governance-scan-now",
            task_queue=TOOLS,
            result_type=GovernanceScanReport,
        )
    assert sorted(revoked) == ["g-gone", "g-late", "g-old"]
    assert report == GovernanceScanReport(
        scan_id="scan-manual",
        trigger="manual",
        opened=3,
        resolved=3,
        cleaned=2,
        explained=2,
        drift_repaired=2,
        drift_flagged=1,
        drift_closed=2,
        errors=["x: boom"],
    )
    assert finished == [report]


async def test_a_review_closes_at_its_deadline_and_revokes_what_nobody_certified() -> None:
    revoked.clear()
    closed.clear()
    async with await WorkflowEnvironment.start_time_skipping() as env, worker(env):
        deadline = (await env.get_current_time()) + timedelta(days=14)
        started = await env.get_current_time()
        removed = await env.client.execute_workflow(
            Workflows.ACCESS_REVIEW, ReviewCampaign("rev-1", deadline.isoformat()), id="review-rev-1", task_queue=TOOLS
        )
        elapsed = await env.get_current_time() - started
    assert (removed, closed, revoked) == (1, [("rev-1", "deadline")], ["g-unreviewed"])
    assert elapsed >= timedelta(days=14)


async def test_a_security_lead_can_close_a_review_early() -> None:
    closed.clear()
    async with await WorkflowEnvironment.start_time_skipping() as env, worker(env):
        deadline = (await env.get_current_time()) + timedelta(days=14)
        handle = await env.client.start_workflow(
            Workflows.ACCESS_REVIEW, ReviewCampaign("rev-2", deadline.isoformat()), id="review-rev-2", task_queue=TOOLS
        )
        await handle.signal(Signals.CLOSE_REVIEW, "dave")
        assert await handle.result() == 1
    assert closed == [("rev-2", "dave")]


async def test_a_review_whose_deadline_already_passed_closes_at_once() -> None:
    closed.clear()
    async with await WorkflowEnvironment.start_time_skipping() as env, worker(env):
        past = (await env.get_current_time()) - timedelta(days=1)
        await env.client.execute_workflow(
            Workflows.ACCESS_REVIEW, ReviewCampaign("rev-3", past.isoformat()), id="review-rev-3", task_queue=TOOLS
        )
    assert closed == [("rev-3", "deadline")]


async def test_removing_a_flagged_binding_runs_on_the_tools_queue() -> None:
    async with await WorkflowEnvironment.start_time_skipping() as env, worker(env):
        outcome = await env.client.execute_workflow(
            Workflows.REMOVE_BINDING, BindingRemoval("rec-1", "dave"), id="remove-binding-rec-1", task_queue=TOOLS
        )
    assert outcome == {"removed": True, "by": "dave"}


def test_the_scan_runs_on_a_schedule_that_never_overlaps() -> None:
    schedule = governance_schedule()
    assert (schedule.action.workflow, schedule.action.id, schedule.action.task_queue) == (
        Workflows.GOVERNANCE_SCAN,
        SCAN_ID,
        TOOLS,
    )
    assert schedule.spec.intervals[0].every == timedelta(seconds=900)
    assert schedule.policy.overlap.name == "SKIP"
