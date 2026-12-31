"""The scheduler: one loop that starts schedules' due times and runs the timed jobs, in the one process
holding the leader lock."""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any, Protocol

from hargent.schedules.jobs import TimedJobs
from hargent.schedules.service import ScheduleService

log = logging.getLogger(__name__)

SCHEDULER_LOCK = 0x4A5268  # Postgres advisory lock key of the scheduler


@dataclass(frozen=True)
class SchedulerTimings:
    """How often the scheduler looks for due times (tests use a short interval)."""

    interval_s: float = 30


class Lock(Protocol):
    async def held(self) -> bool: ...
    async def release(self) -> None: ...


class AlwaysHeld:
    """The lock of a single process (SQLite, or repositories without a shared lock)."""

    async def held(self) -> bool:
        return True

    async def release(self) -> None:
        pass


class Scheduler:
    def __init__(
        self,
        schedules: ScheduleService,
        lock: Lock,
        *,
        timings: SchedulerTimings | None = None,
        before_tick: Callable[[], Awaitable[Any]] | None = None,
        jobs: TimedJobs | None = None,
    ) -> None:
        self.schedules = schedules
        self.lock = lock
        self.timings = timings or SchedulerTimings()
        self.before_tick = before_tick
        self.jobs = jobs
        self._task: asyncio.Task[None] | None = None

    async def start(self) -> None:
        if self._task is None:
            self._task = asyncio.create_task(self._loop(), name="hargent:scheduler")

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task
            self._task = None
        await self.lock.release()

    async def _loop(self) -> None:
        while True:
            try:
                if await self.lock.held():
                    await self.tick()
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("Scheduler check failed")
            await asyncio.sleep(self.timings.interval_s)

    async def tick(self) -> None:
        """One check: admin changes first (agent access is current), the timed jobs, then the due times."""
        if self.before_tick is not None:
            await self.before_tick()
        if self.jobs is not None:
            await self.jobs.run(self.schedules.clock())
        if not self.schedules.enabled:
            return
        for time in await self.schedules.repos.schedules.due(self.schedules.clock()):
            try:
                await self.schedules.trigger(time)
            except Exception:
                log.exception("Schedule time %s failed", time.id)
