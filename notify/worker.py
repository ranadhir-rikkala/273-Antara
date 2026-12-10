import asyncio
import contextlib
import logging
import random
import socket
import uuid
from collections.abc import Awaitable, Callable, Mapping
from typing import Any

from common.db import pool
from common.telemetry import setup_tracing
from common.worker_runtime import run_until_stopped
from notify import services
from notify.config import ChannelSettings, NotifierSettings
from notify.ports import Channel, DeliveryQueue, Outbox, Replicas
from notify.postgres import PostgresDeliveryQueue, PostgresOutbox, PostgresReplicas
from notify.routing import status_from

log = logging.getLogger("antara.notifier")


class Dispatcher:
    def __init__(
        self,
        outbox: Outbox,
        queue: DeliveryQueue,
        replicas: Replicas,
        channels: Mapping[str, Channel],
        described: dict[str, Any],
        settings: NotifierSettings,
        replica: str,
        host: str,
    ) -> None:
        self._outbox, self._queue, self._replicas = outbox, queue, replicas
        self._channels, self._described = channels, described
        self._status = status_from(described)
        self._settings = settings
        self._policy = services.RetryPolicy(max_attempts=settings.notify_max_attempts)
        self.replica, self._host = replica, host
        self._stop = asyncio.Event()

    async def _every(self, seconds: float, step: Callable[[], Awaitable[bool]]) -> None:
        while not self._stop.is_set():
            busy = False
            try:
                busy = await step()
            except Exception:
                log.exception("notifier %s: %s failed, trying again", self.replica, step.__name__)
            if not busy:
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(self._stop.wait(), seconds)

    async def fan_out(self) -> bool:
        batch = self._settings.notify_batch
        claimed = await services.fan_out(self._outbox, self._status, self._settings.antara_public_url, batch)
        if claimed:
            log.info("notifier %s fanned out %d notifications", self.replica, claimed)
        return claimed >= batch

    async def send(self) -> bool:
        report = await services.send_due(
            self._queue,
            self._channels,
            self._policy,
            self.replica,
            self._settings.notify_lease_seconds,
            self._settings.notify_batch,
            random.random,
        )
        if report:
            log.info("notifier %s delivered %s", self.replica, report)
        return sum(report.values()) >= self._settings.notify_batch

    async def beat(self) -> bool:
        await self._replicas.beat(self.replica, self._host, self._described)
        return False

    async def run(self) -> None:
        poll = self._settings.notify_poll_seconds
        await asyncio.gather(
            self._every(poll, self.fan_out),
            self._every(poll, self.send),
            self._every(self._settings.notify_heartbeat_seconds, self.beat),
        )

    async def shutdown(self) -> None:
        self._stop.set()


def replica_name() -> str:
    return f"{socket.gethostname()}-{uuid.uuid4().hex[:6]}"


async def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    setup_tracing()
    db = await pool()
    channels, settings = ChannelSettings(), NotifierSettings()
    described = channels.described()
    dispatcher = Dispatcher(
        PostgresOutbox(db),
        PostgresDeliveryQueue(db),
        PostgresReplicas(db),
        channels.channels(),
        described,
        settings,
        replica_name(),
        settings.node_name or socket.gethostname(),
    )
    connected = [name for name, entry in described.items() if entry["configured"]] or ["preview only"]
    log.info("notifier %s started; channels: %s", dispatcher.replica, ", ".join(connected))
    await run_until_stopped(dispatcher)


if __name__ == "__main__":
    asyncio.run(main())
