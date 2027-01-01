"""WorkerExecutor: runs go through a Redis queue to workers; the database decides who runs each run.

- `submit` pushes the run id on `{prefix}:runs`. A worker takes ids while it has free slots and claims the run
  in the database (`pending → running`, with its id and a lease); a duplicate id is skipped.
- The worker renews the lease while the run executes, and stops the run when a cancel was asked
  (`cancel_requested_at`) or when it no longer holds the run.
- `cancel` marks the run and publishes its id on `{prefix}:cancel`, so the worker stops it at once.
- The reaper (in every worker) puts runs whose lease expired back in the queue (their worker stopped), up to
  `max_attempts`, and pushes again pending runs nobody claimed (their queue entry was lost).
- On shutdown a worker waits up to `drain_s` for its runs, then hands the others back to the queue.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import socket
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import timedelta

from hargent.domain.ids import new_id, utcnow
from hargent.domain.models import Run
from hargent.interfaces.executor import RunJob
from hargent.interfaces.repositories import Repositories

log = logging.getLogger(__name__)

RunHandler = Callable[[RunJob], Awaitable[None]]
FailHandler = Callable[[Run, str], Awaitable[None]]
CANCEL_CHANNEL = "cancel"
STOPPED = "The worker running this run stopped"


@dataclass(frozen=True)
class WorkerTimings:
    lease_s: float = 30  # how long a claim holds without renewal
    renew_s: float = 10  # how often a worker renews its claims
    reap_s: float = 15  # how often the reaper looks for runs whose worker stopped
    unclaimed_s: float = 60  # a pending run nobody claimed for this long is pushed again
    max_attempts: int = 3  # claims of one run before it fails


class WorkerExecutor:
    def __init__(
        self,
        repos: Repositories,
        redis: object,
        prefix: str,
        signals: object,
        handler: RunHandler,
        *,
        run_workers: bool,
        concurrency: int = 10,
        drain_s: float = 30,
        timings: WorkerTimings | None = None,
        on_failed: FailHandler | None = None,
        before_run: Callable[[], Awaitable[None]] | None = None,
    ) -> None:
        self.repos = repos
        self.redis = redis
        self.queue = f"{prefix}:runs"
        self.signals = signals
        self.handler = handler
        self.run_workers = run_workers  # False: this process only submits (an API process)
        self.concurrency = concurrency
        self.drain_s = drain_s
        self.timings = timings or WorkerTimings()
        self.on_failed = on_failed
        self.before_run = before_run  # e.g. reload the configuration if it changed
        self.id = f"{socket.gethostname()}:{os.getpid()}:{new_id()[-6:]}"
        self._slots = asyncio.Semaphore(concurrency)
        self._tasks: dict[str, asyncio.Task[None]] = {}
        self._handing_off: set[str] = set()
        self._loops: list[asyncio.Task[None]] = []
        self._accepting = False
        if run_workers:
            signals.on(CANCEL_CHANNEL, self._cancel_signal)  # type: ignore[attr-defined]

    # --- submitting (every process) --------------------------------------------------------------------

    async def submit(self, job: RunJob) -> None:
        await self.redis.lpush(self.queue, job.run_id)  # type: ignore[attr-defined]

    async def cancel(self, run_id: str, reason: str) -> None:
        await self.repos.runs.update(run_id, cancel_requested_at=utcnow())
        await self.signals.publish(CANCEL_CHANNEL, run_id)  # type: ignore[attr-defined]

    def handing_off(self, run_id: str) -> bool:
        """True while a run is stopped to be handed back to the queue (it must not end)."""
        return run_id in self._handing_off

    # --- running (workers) -----------------------------------------------------------------------------

    async def start(self) -> None:
        if not self.run_workers or self._accepting:
            return
        self._accepting = True
        log.info("Worker %s takes up to %s runs at once", self.id, self.concurrency)
        self._loops = [
            asyncio.create_task(self._take(), name="hargent:worker-take"),
            asyncio.create_task(self._reap(), name="hargent:worker-reap"),
        ]

    async def stop(self, drain: bool = True) -> None:
        if not self._accepting:
            return
        self._accepting = False
        for loop in self._loops:
            loop.cancel()
        for loop in self._loops:
            with contextlib.suppress(asyncio.CancelledError):
                await loop
        tasks = dict(self._tasks)
        if tasks and drain and self.drain_s > 0:
            await asyncio.wait(tasks.values(), timeout=self.drain_s)
        for run_id, task in tasks.items():
            if not task.done():
                await self._hand_back(run_id, task)

    async def _take(self) -> None:
        lease = timedelta(seconds=self.timings.lease_s)
        while self._accepting:
            await self._slots.acquire()
            started = False
            try:
                popped = await self.redis.brpop([self.queue], timeout=1)  # type: ignore[attr-defined]
                if not popped:
                    continue
                run_id = _text(popped[1])
                run = await self.repos.runs.claim(run_id, self.id, utcnow() + lease)
                if run is None:
                    continue  # already claimed, cancelled or finished
                task = asyncio.create_task(self._execute(run), name=f"run:{run.id}")
                self._tasks[run.id] = task
                started = True
            except asyncio.CancelledError:
                raise
            except Exception:
                log.warning("Taking a run from the queue failed; retrying", exc_info=True)
                await asyncio.sleep(1)
            finally:
                if not started:
                    self._slots.release()

    async def _execute(self, run: Run) -> None:
        renew = asyncio.create_task(self._renew(run.id), name=f"lease:{run.id}")
        try:
            if self.before_run is not None:
                await self.before_run()
            await self.handler(
                RunJob(run_id=run.id, thread_id=run.thread_id, tenant_id=run.tenant_id, attempt=run.attempts)
            )
        except asyncio.CancelledError:
            if not self.handing_off(run.id):
                raise
        except Exception:
            log.exception("Run %s crashed", run.id)
        finally:
            renew.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await renew
            self._tasks.pop(run.id, None)
            self._handing_off.discard(run.id)
            self._slots.release()

    async def _renew(self, run_id: str) -> None:
        lease = timedelta(seconds=self.timings.lease_s)
        while True:
            await asyncio.sleep(self.timings.renew_s)
            try:
                run = await self.repos.runs.renew(run_id, self.id, utcnow() + lease)
                current = run or await self.repos.runs.get(run_id)
            except Exception:
                log.warning("Renewing the lease of run %s failed", run_id, exc_info=True)
                continue
            task = self._tasks.get(run_id)
            if task is None:
                return
            if run is None:
                if current is None or current.status not in ("pending", "running"):
                    return  # the run ended: its last events are being written, let them be
                # Another worker has it now, or it is queued again: stop without ending it.
                log.warning("Worker %s no longer holds run %s; stopping it", self.id, run_id)
                self._handing_off.add(run_id)
                task.cancel("handoff")
                return
            if run.cancel_requested_at is not None:
                task.cancel("user")
                return

    async def _cancel_signal(self, run_id: str) -> None:
        if (task := self._tasks.get(run_id)) is not None:
            task.cancel("user")

    async def _hand_back(self, run_id: str, task: asyncio.Task[None]) -> None:
        """Stop a run without ending it and put it back in the queue (the attempt does not count)."""
        self._handing_off.add(run_id)
        task.cancel("handoff")
        with contextlib.suppress(asyncio.CancelledError, Exception):
            await task
        if await self.repos.runs.release(run_id, self.id):
            await self.redis.lpush(self.queue, run_id)  # type: ignore[attr-defined]
            log.info("Run %s handed back to the queue", run_id)

    async def _reap(self) -> None:
        while True:
            await asyncio.sleep(self.timings.reap_s)
            try:
                await self.reap()
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("The lease reaper failed")

    async def reap(self) -> None:
        """Runs whose worker stopped go back to the queue (or fail after `max_attempts`); pending runs nobody
        claimed are pushed again."""
        now = utcnow()
        for run in await self.repos.runs.expired(now):
            if not await self.repos.runs.requeue_expired(run.id, now):
                continue  # renewed meanwhile, or another reaper took it
            if run.attempts >= self.timings.max_attempts:
                failed = await self.repos.runs.transition(
                    run.id, ["pending"], "failed", error=STOPPED, ended_at=now
                )
                if failed and self.on_failed is not None:
                    await self.on_failed(run, STOPPED)
                continue
            log.warning("Run %s lost its worker (attempt %s); queued again", run.id, run.attempts)
            await self.redis.lpush(self.queue, run.id)  # type: ignore[attr-defined]
        stale = now - timedelta(seconds=self.timings.unclaimed_s)
        for run in await self.repos.runs.unclaimed(stale):
            await self.repos.runs.update(run.id)  # pushed now: not again before `unclaimed_s`
            await self.redis.lpush(self.queue, run.id)  # type: ignore[attr-defined]


def _text(value: object) -> str:
    return value.decode() if isinstance(value, bytes) else str(value)
