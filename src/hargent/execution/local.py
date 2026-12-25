"""LocalExecutor: runs in asyncio tasks of the API process (ARCHITECTURE 8.3)."""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import Awaitable, Callable

from hargent.interfaces.executor import RunJob

log = logging.getLogger(__name__)

RunHandler = Callable[[RunJob], Awaitable[None]]


class LocalExecutor:
    def __init__(self, handler: RunHandler, max_concurrency: int = 8) -> None:
        self.handler = handler
        self._semaphore = asyncio.Semaphore(max_concurrency)
        self._tasks: dict[str, asyncio.Task[None]] = {}
        self._accepting = False

    async def start(self) -> None:
        self._accepting = True

    async def submit(self, job: RunJob) -> None:
        if not self._accepting:
            raise RuntimeError("Executor is not running")
        task = asyncio.create_task(self._run(job), name=f"run:{job.run_id}")
        self._tasks[job.run_id] = task
        task.add_done_callback(lambda _: self._tasks.pop(job.run_id, None))

    async def cancel(self, run_id: str, reason: str) -> None:
        if task := self._tasks.get(run_id):
            task.cancel(reason)

    async def stop(self, drain: bool = True) -> None:
        self._accepting = False
        tasks = list(self._tasks.values())
        if not drain:
            for task in tasks:
                task.cancel("shutdown")
        with contextlib.suppress(Exception):
            await asyncio.gather(*tasks, return_exceptions=True)

    async def _run(self, job: RunJob) -> None:
        async with self._semaphore:
            try:
                await self.handler(job)
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("Run %s crashed", job.run_id)
