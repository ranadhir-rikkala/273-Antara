from temporalio.api.enums.v1 import DescribeTaskQueueMode, TaskQueueType
from temporalio.api.taskqueue.v1 import TaskQueue
from temporalio.api.workflowservice.v1 import DescribeTaskQueueRequest
from temporalio.client import Client
from temporalio.service import RPCError

from common.models import QueueStats


async def queue_stats(
    client: Client, queue: str, kind: TaskQueueType.ValueType = TaskQueueType.TASK_QUEUE_TYPE_ACTIVITY
) -> QueueStats:
    response = await client.workflow_service.describe_task_queue(
        DescribeTaskQueueRequest(
            namespace=client.namespace,
            task_queue=TaskQueue(name=queue),
            api_mode=DescribeTaskQueueMode.DESCRIBE_TASK_QUEUE_MODE_ENHANCED,
            task_queue_types=[kind],
            report_stats=True,
            report_pollers=True,
        )
    )
    found = [info for version in response.versions_info.values() for info in version.types_info.values()]
    return QueueStats(
        backlog=sum(info.stats.approximate_backlog_count for info in found),
        pollers=sum(len(info.pollers) for info in found),
    )


class TemporalQueueInspector:
    def __init__(self, client: Client) -> None:
        self._client = client

    async def stats(self, queue: str) -> QueueStats:
        return await queue_stats(self._client, queue)


class TemporalBacklogReader:
    def __init__(self, client: Client) -> None:
        self._client = client

    async def backlog(self, queue: str) -> int | None:
        try:
            return (await queue_stats(self._client, queue)).backlog
        except RPCError:
            return None
