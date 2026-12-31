"""The timed jobs the scheduler runs at each check, schedules turned on or off: skills' automatic Git sync and
event retention."""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta

from hargent.interfaces.repositories import Repositories
from hargent.skills.service import SkillAdmin

log = logging.getLogger(__name__)

RETENTION_KEY = "events_pruned_at"
RETENTION_EVERY = timedelta(days=1)


class TimedJobs:
    def __init__(
        self,
        repos: Repositories,
        skills: SkillAdmin,
        changed: Callable[[], Awaitable[None]],
        *,
        retention_runs: int,
    ) -> None:
        self.repos = repos
        self.skills = skills
        self.changed = changed  # tells the other processes the configuration changed
        self.retention_runs = retention_runs

    async def run(self, now: datetime) -> None:
        for job in (self.sync_skills, self.prune_events):
            try:
                await job(now)
            except Exception:
                log.exception("Timed job %s failed", job.__name__)

    async def sync_skills(self, now: datetime) -> None:
        """Git skills whose *Sync automatically* interval has passed."""
        if await self.skills.sync_due(now):
            await self.changed()

    async def prune_events(self, now: datetime) -> None:
        """Once a day: each thread keeps the events of its last `retention_runs` runs."""
        last = await self.repos.system.get(RETENTION_KEY)
        if last is not None and now - datetime.fromisoformat(last) < RETENTION_EVERY:
            return
        async with self.repos.transaction():
            deleted = await self.repos.events.prune(self.retention_runs)
            await self.repos.system.put(RETENTION_KEY, now.isoformat())
        if deleted:
            log.info("Deleted %s events older than each thread's last %s runs", deleted, self.retention_runs)
