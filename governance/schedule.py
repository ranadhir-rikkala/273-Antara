from datetime import timedelta

from temporalio.client import (
    Client,
    Schedule,
    ScheduleActionStartWorkflow,
    ScheduleAlreadyRunningError,
    ScheduleIntervalSpec,
    ScheduleOverlapPolicy,
    SchedulePolicy,
    ScheduleSpec,
    ScheduleUpdate,
)

from common.config import settings
from common.names import Workflows
from common.queues import TOOLS

SCHEDULE_ID = "antara-governance"
SCAN_ID = "governance-scan"


def governance_schedule() -> Schedule:
    return Schedule(
        action=ScheduleActionStartWorkflow(Workflows.GOVERNANCE_SCAN, "schedule", id=SCAN_ID, task_queue=TOOLS),
        spec=ScheduleSpec(intervals=[ScheduleIntervalSpec(every=timedelta(seconds=settings.governance_every_seconds))]),
        policy=SchedulePolicy(overlap=ScheduleOverlapPolicy.SKIP),
    )


async def ensure_schedule(client: Client) -> None:
    try:
        await client.create_schedule(SCHEDULE_ID, governance_schedule())
    except ScheduleAlreadyRunningError:
        await client.get_schedule_handle(SCHEDULE_ID).update(lambda _: ScheduleUpdate(schedule=governance_schedule()))
