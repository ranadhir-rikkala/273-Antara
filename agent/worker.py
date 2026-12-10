import asyncio
from datetime import timedelta

from temporalio.worker import Worker

from agent.activities import (
    activate_approval_step,
    answer_clarification,
    apply_policy,
    check_eligibility,
    classify_request,
    escalate_approval,
    escalate_approval_step,
    execute_tool,
    expire_approval,
    expire_approval_chain,
    generate_answer,
    lookup_cached_answer,
    open_approval,
    open_approval_chain,
    report_incident,
    retrieve_documents,
    revoke_access,
    store_cached_answer,
    verify_access,
)
from agent.workflows import (
    AccessLeaseWorkflow,
    AgentRunWorkflow,
    ApprovalChainWorkflow,
    IncidentReportWorkflow,
    RevokeAccessWorkflow,
    VerifyAccessWorkflow,
)
from api.lifecycle.activities import ACTIVITIES as LIFECYCLE_ACTIVITIES
from api.lifecycle.workflows import JoinerWorkflow, LeaverWorkflow, MoverWorkflow
from common.config import settings
from common.queues import AGENT, TOOLS
from common.temporal_client import connect
from common.worker_runtime import run_until_stopped
from governance.activities import (
    close_review,
    explain_findings,
    finish_scan,
    remove_binding,
    scan_access,
    scan_drift,
)
from governance.schedule import ensure_schedule
from governance.workflows import AccessReviewWorkflow, GovernanceScanWorkflow, RemoveBindingWorkflow


async def main() -> None:
    client = await connect()
    if settings.worker_queue == TOOLS:
        await ensure_schedule(client)
        worker = Worker(
            client,
            task_queue=TOOLS,
            workflows=[
                IncidentReportWorkflow,
                AccessLeaseWorkflow,
                VerifyAccessWorkflow,
                RevokeAccessWorkflow,
                JoinerWorkflow,
                MoverWorkflow,
                LeaverWorkflow,
                ApprovalChainWorkflow,
                GovernanceScanWorkflow,
                AccessReviewWorkflow,
                RemoveBindingWorkflow,
            ],
            activities=[
                revoke_access,
                execute_tool,
                open_approval,
                apply_policy,
                escalate_approval,
                expire_approval,
                report_incident,
                verify_access,
                check_eligibility,
                *LIFECYCLE_ACTIVITIES,
                open_approval_chain,
                activate_approval_step,
                escalate_approval_step,
                expire_approval_chain,
                scan_drift,
                scan_access,
                explain_findings,
                finish_scan,
                close_review,
                remove_binding,
            ],
            max_concurrent_activities=settings.max_concurrent_activities,
            graceful_shutdown_timeout=timedelta(seconds=25),
        )
    else:
        worker = Worker(
            client,
            task_queue=AGENT,
            workflows=[AgentRunWorkflow],
            activities=[
                classify_request,
                lookup_cached_answer,
                retrieve_documents,
                generate_answer,
                store_cached_answer,
                answer_clarification,
            ],
            max_concurrent_activities=settings.max_concurrent_activities,
            graceful_shutdown_timeout=timedelta(seconds=25),
        )
    await run_until_stopped(worker)


if __name__ == "__main__":
    asyncio.run(main())
