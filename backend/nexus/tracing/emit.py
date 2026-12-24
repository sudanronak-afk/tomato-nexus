"""Non-blocking trace emission: bounded in-process queue -> Redis Stream -> worker -> PostgreSQL.

Delivery is at most once from the gateway to Redis and at least once from Redis to PostgreSQL. If Redis is down or the
queue is full, events are dropped and counted; requests are never delayed.
"""
import asyncio
import json
import logging

from ..config import get_settings
from ..redis_client import redis

log = logging.getLogger("nexus.trace")


class Emitter:
    def __init__(self) -> None:
        self.queue: asyncio.Queue[tuple[str, dict]] = asyncio.Queue(get_settings().trace_queue_size)
        self.dropped = 0
        self.sent = 0
        self.task: asyncio.Task | None = None

    def start(self) -> None:
        self.task = asyncio.create_task(self._run())

    async def stop(self) -> None:
        try:
            await asyncio.wait_for(self.queue.join(), 3)
        except TimeoutError:
            pass
        if self.task:
            self.task.cancel()

    def emit(self, kind: str, event: dict) -> bool:
        try:
            self.queue.put_nowait((kind, event))
            return True
        except asyncio.QueueFull:
            self.dropped += 1
            return False

    async def _run(self) -> None:
        s = get_settings()
        while True:
            batch = [await self.queue.get()]
            while len(batch) < 100 and not self.queue.empty():
                batch.append(self.queue.get_nowait())
            try:
                async with redis().pipeline(transaction=False) as p:
                    for kind, ev in batch:
                        p.xadd(s.trace_stream, {"kind": kind, "data": json.dumps(ev, default=str)}, maxlen=s.trace_stream_maxlen, approximate=True)
                    await p.execute()
                self.sent += len(batch)
            except Exception as e:  # noqa: BLE001
                self.dropped += len(batch)
                log.warning("trace events dropped: %d (%s)", len(batch), type(e).__name__)
            finally:
                for _ in batch:
                    self.queue.task_done()
