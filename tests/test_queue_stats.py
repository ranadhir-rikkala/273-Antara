from temporalio.service import RPCError, RPCStatusCode

from common import queue_stats
from common.models import QueueStats
from common.queue_stats import TemporalBacklogReader


async def test_backlog_reader_returns_the_backlog_and_none_when_temporal_is_unreachable(monkeypatch) -> None:
    answers: list[QueueStats | Exception] = [
        QueueStats(backlog=7, pollers=1),
        RPCError("down", RPCStatusCode.UNAVAILABLE, b""),
    ]

    async def fake_stats(client: object, queue: str) -> QueueStats:
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr(queue_stats, "queue_stats", fake_stats)
    reader = TemporalBacklogReader(client=None)
    assert await reader.backlog("agent") == 7
    assert await reader.backlog("agent") is None


class FakeWorkflowService:
    def __init__(self, response: object) -> None:
        self.response = response
        self.requests: list[object] = []

    async def describe_task_queue(self, request: object) -> object:
        self.requests.append(request)
        return self.response


class FakeClient:
    namespace = "default"

    def __init__(self, response: object) -> None:
        self.workflow_service = FakeWorkflowService(response)


async def test_queue_stats_sums_the_backlog_and_pollers_of_every_version_in_enhanced_mode() -> None:
    from temporalio.api.enums.v1 import DescribeTaskQueueMode, TaskQueueType
    from temporalio.api.taskqueue.v1 import PollerInfo, TaskQueueStats, TaskQueueTypeInfo, TaskQueueVersionInfo
    from temporalio.api.workflowservice.v1 import DescribeTaskQueueResponse

    activity = TaskQueueType.TASK_QUEUE_TYPE_ACTIVITY

    def version(backlog: int, pollers: int) -> TaskQueueVersionInfo:
        info = TaskQueueTypeInfo(
            pollers=[PollerInfo(identity=f"p{n}") for n in range(pollers)],
            stats=TaskQueueStats(approximate_backlog_count=backlog),
        )
        return TaskQueueVersionInfo(types_info={activity: info})

    response = DescribeTaskQueueResponse(versions_info={"": version(12, 2), "build-2": version(3, 1)})
    client = FakeClient(response)

    stats = await queue_stats.queue_stats(client, "ingest-gpu")

    assert stats == QueueStats(backlog=15, pollers=3)
    request = client.workflow_service.requests[0]
    assert request.api_mode == DescribeTaskQueueMode.DESCRIBE_TASK_QUEUE_MODE_ENHANCED
    assert request.report_stats and request.report_pollers
    assert list(request.task_queue_types) == [activity]
    assert request.task_queue.name == "ingest-gpu"
