"""Users' schedules: the rules for making them, and what happens at each of their times."""

from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import datetime
from typing import Any

from hargent.domain.errors import Conflict, Forbidden, HargentError, NotFound
from hargent.domain.ids import utcnow
from hargent.domain.models import Principal, Run, Schedule, ScheduleRun
from hargent.execution.runs import RunService
from hargent.interfaces.repositories import NameTaken, Repositories
from hargent.schedules import cron

log = logging.getLogger(__name__)

IN_PROGRESS = "previous run still in progress"
ACTIVE = ("pending", "running", "interrupted")
NAME_LENGTH = 100


class ScheduleService:
    def __init__(
        self,
        repos: Repositories,
        runs: RunService,
        *,
        enabled: bool = True,
        per_user: int = 20,
        min_interval_s: float = 300,
        clock: Callable[[], datetime] = utcnow,
    ) -> None:
        self.repos = repos
        self.runs = runs
        self.enabled = enabled
        self.per_user = per_user
        self.min_interval_s = min_interval_s
        self.clock = clock

    # --- the user's schedules ----------------------------------------------------------------------

    async def list(self, principal: Principal) -> list[Schedule]:
        self.check_enabled()
        return await self.repos.schedules.list(principal.id)

    async def get(self, principal: Principal, schedule_id: str) -> Schedule:
        self.check_enabled()
        schedule = await self.repos.schedules.get(schedule_id)
        if schedule is None or schedule.owner_id != principal.id:
            raise NotFound("Schedule not found", code="schedule_not_found")
        return schedule

    async def get_by_name(self, principal: Principal, name: str) -> Schedule:
        self.check_enabled()
        schedule = await self.repos.schedules.get_by_name(principal.id, name)
        if schedule is None:
            raise NotFound(f"You have no schedule named '{name}'", code="schedule_not_found")
        return schedule

    async def create(
        self,
        principal: Principal,
        *,
        name: str,
        agent: str,
        task: str,
        cron_expr: str,
        timezone: str,
        active: bool = True,
        model: str | None = None,
    ) -> Schedule:
        """`model`: one of the agent's models; None or its default model: the agent's default."""
        self.check_enabled()
        name = self.check_text(name, task)
        cron.check(cron_expr, timezone, self.min_interval_s)
        await self.check_agent(principal, agent)
        model = self.check_model(agent, model)
        await self.check_room(principal, name)
        async with self.repos.transaction():
            try:
                schedule = await self.repos.schedules.create(
                    owner_id=principal.id,
                    name=name,
                    agent=agent,
                    model=model,
                    task=task.strip(),
                    cron=cron_expr.strip(),
                    timezone=timezone,
                    status="active" if active else "paused",
                )
            except NameTaken:
                raise _name_taken(name) from None
            if active:
                await self.repos.schedules.plan(schedule.id, self._next(schedule))
        return await self._reload(schedule.id)

    async def check_changes(self, principal: Principal, schedule: Schedule, **changes: Any) -> Schedule:
        """Check `changes` as `update` does, without saving; returns the schedule as it would be."""
        fields = {k: v for k, v in changes.items() if v is not None and k not in ("active", "model")}
        merged = schedule.model_copy(update=fields)
        if "model" in changes:
            merged.model = self.check_model(merged.agent, changes["model"])
        elif "agent" in fields and merged.model not in self.runs.agents.get(merged.agent).spec.allowed_models:
            merged.model = None  # the new agent does not offer it: its default model
        self.check_text(merged.name, merged.task)
        if "cron" in fields or "timezone" in fields:
            cron.check(merged.cron, merged.timezone, self.min_interval_s)
        if "agent" in fields or (changes.get("active") is True and schedule.status == "paused"):
            await self.check_agent(principal, merged.agent)
        if "name" in fields:
            same = await self.repos.schedules.get_by_name(principal.id, merged.name.strip())
            if same is not None and same.id != schedule.id:
                raise _name_taken(merged.name)
        return merged

    async def update(self, principal: Principal, schedule_id: str, **changes: Any) -> Schedule:
        """`changes`: any of `name`, `agent`, `model`, `task`, `cron`, `timezone`, `active` (`model` None:
        the agent's default model; the others None: unchanged). Resuming, or a new cron or time zone, plans
        the next time from now."""
        schedule = await self.get(principal, schedule_id)
        merged = await self.check_changes(principal, schedule, **changes)
        fields = {k: v for k, v in changes.items() if v is not None and k not in ("active", "model")}
        if merged.model != schedule.model:
            fields["model"] = merged.model
        active = changes.get("active")
        resumed = active is True and schedule.status == "paused"
        if active is not None:
            fields["status"] = "active" if active else "paused"
            fields["paused_reason"] = None
        if "name" in fields:
            fields["name"] = merged.name.strip()
        async with self.repos.transaction():
            try:
                await self.repos.schedules.update(schedule.id, **fields)
            except NameTaken:
                raise _name_taken(merged.name) from None
            if active is False:
                await self.repos.schedules.plan(schedule.id, None)
            elif resumed or (schedule.status == "active" and ("cron" in fields or "timezone" in fields)):
                await self.repos.schedules.plan(schedule.id, self._next(merged))
        return await self._reload(schedule.id)

    async def pause(self, schedule: Schedule, reason: str | None = None) -> None:
        async with self.repos.transaction():
            await self.repos.schedules.update(schedule.id, status="paused", paused_reason=reason)
            await self.repos.schedules.plan(schedule.id, None)

    async def delete(self, principal: Principal, schedule_id: str) -> None:
        """The schedule and its times go; its chats stay with the owner."""
        schedule = await self.get(principal, schedule_id)
        await self.repos.schedules.delete(schedule.id)

    async def times(self, principal: Principal, schedule_id: str) -> list[ScheduleRun]:
        schedule = await self.get(principal, schedule_id)
        return await self.repos.schedules.times(schedule.id)

    async def run_now(self, principal: Principal, schedule_id: str) -> Run:
        """Start a run at once, besides the planned times; refused while one is in progress."""
        schedule = await self.get(principal, schedule_id)
        if await self.in_progress(schedule):
            raise Conflict(f"This schedule's {IN_PROGRESS}", code="schedule_busy")
        if reason := await self.cannot_run(schedule):
            raise Forbidden(reason, code="schedule_cannot_run")
        now = self.clock()
        async with self.repos.transaction():
            run, message = await self._create_run(schedule, now)
            await self.repos.schedules.record(schedule.id, now, "triggered", thread_id=run.thread_id)
            await self.repos.schedules.update(schedule.id, last_run_at=now)
        await self.runs.announce(run, message)
        return run

    def preview(self, cron_expr: str, timezone: str) -> dict[str, Any]:
        """A cron checked, in words, with its next three times."""
        cron.check(cron_expr, timezone, self.min_interval_s)
        return {
            "when": cron.describe(cron_expr),
            "next": cron.next_times(cron_expr, timezone, self.clock(), 3),
        }

    # --- admins --------------------------------------------------------------------------------------

    async def all(self) -> list[Schedule]:
        self.check_enabled()
        return await self.repos.schedules.list()

    async def set_active(self, schedule_id: str, active: bool) -> Schedule:
        """Pause or resume anyone's schedule (admins)."""
        self.check_enabled()
        schedule = await self.repos.schedules.get(schedule_id)
        if schedule is None:
            raise NotFound("Schedule not found", code="schedule_not_found")
        if not active:
            await self.pause(schedule, "Paused by an admin")
        elif schedule.status == "paused":
            async with self.repos.transaction():
                await self.repos.schedules.update(schedule.id, status="active", paused_reason=None)
                await self.repos.schedules.plan(schedule.id, self._next(schedule))
        return await self._reload(schedule.id)

    # --- the scheduler -------------------------------------------------------------------------------

    async def trigger(self, time: ScheduleRun) -> None:
        """A due time: start its run, or record why not (skipped, failed)."""
        now = self.clock()
        schedule = await self.repos.schedules.get(time.schedule_id)
        if schedule is None or schedule.status != "active":
            await self.repos.schedules.settle(time.id, "failed", error="The schedule is paused")
            return
        if reason := await self.cannot_run(schedule):
            async with self.repos.transaction():
                if await self.repos.schedules.settle(time.id, "failed", error=reason):
                    await self.repos.schedules.update(schedule.id, status="paused", paused_reason=reason)
                    await self.repos.schedules.plan(schedule.id, None)
            log.info("Schedule %s paused: %s", schedule.id, reason)
            return
        if await self.in_progress(schedule):
            async with self.repos.transaction():
                if await self.repos.schedules.settle(time.id, "skipped", error=IN_PROGRESS):
                    await self.repos.schedules.plan(schedule.id, self._next(schedule, now))
            return
        try:
            async with self.repos.transaction():
                run, message = await self._create_run(schedule, now)
                if not await self.repos.schedules.settle(time.id, "triggered", thread_id=run.thread_id):
                    raise _AlreadySettled
                await self.repos.schedules.plan(schedule.id, self._next(schedule, now))
                await self.repos.schedules.update(schedule.id, last_run_at=now)
        except _AlreadySettled:
            return  # another scheduler triggered it
        except Exception as exc:
            log.exception("Schedule %s could not start its run", schedule.id)
            async with self.repos.transaction():
                if await self.repos.schedules.settle(time.id, "failed", error=str(exc) or type(exc).__name__):
                    await self.repos.schedules.plan(schedule.id, self._next(schedule, now))
            return
        await self.runs.announce(run, message)

    async def cannot_run(self, schedule: Schedule) -> str | None:
        """Why the schedule's run cannot start now (its owner or agent changed), or None."""
        owner = await self.repos.users.get(schedule.owner_id)
        if owner is None or owner.disabled:
            return "The owner's account is disabled"
        agents = self.runs.agents
        if schedule.agent not in agents.agents:
            return f"The agent '{schedule.agent}' no longer exists"
        if schedule.agent in agents.disabled:
            return f"The agent '{schedule.agent}' is disabled"
        try:
            await self.runs.check_use(await self._principal(schedule), schedule.agent)
        except Forbidden:
            return f"You can no longer use the agent '{schedule.agent}'"
        return None

    async def in_progress(self, schedule: Schedule) -> bool:
        """Whether the run the schedule last started (with the runs resuming it after approvals) is still
        pending, running or waiting. Follow-ups the owner writes in its chat do not count."""
        last = next((t for t in await self.repos.schedules.times(schedule.id, 10) if t.thread_id), None)
        if last is None or last.thread_id is None:
            return False
        runs = await self.repos.runs.list_for_thread(last.thread_id, limit=50)
        started = next((r for r in reversed(runs) if r.source == "schedule"), None)
        if started is None:
            return False
        current = started
        while child := next((r for r in runs if r.parent_run_id == current.id), None):
            current = child
        return current.status in ACTIVE

    # --- helpers -------------------------------------------------------------------------------------

    async def _create_run(self, schedule: Schedule, now: datetime) -> tuple[Run, dict[str, Any]]:
        local = now.astimezone(cron.zone(schedule.timezone))
        title = f"{schedule.name} · {local.day} {local:%b %H:%M}"
        return await self.runs.create_scheduled(
            await self._principal(schedule), schedule.agent, schedule.task, title, schedule.id, schedule.model
        )

    async def _principal(self, schedule: Schedule) -> Principal:
        owner = await self.repos.users.get(schedule.owner_id)
        if owner is None:
            raise NotFound("The schedule's owner is gone", code="user_not_found")
        return owner.to_principal(await self.repos.groups.of_user(owner.id))

    async def check_agent(self, principal: Principal, agent: str) -> None:
        registry = self.runs.agents
        registry.get(agent)  # unknown: not found
        if agent in registry.disabled:
            raise Forbidden("This agent is disabled", code="agent_disabled")
        await self.runs.check_use(principal, agent)

    def check_model(self, agent: str, model: str | None) -> str | None:
        """The model a schedule stores: None for the agent's default; refused when the agent does not offer
        it."""
        return self.runs.model_override(self.runs.agents.get(agent), model)

    async def check_room(self, principal: Principal, name: str) -> None:
        """The user has room for one more schedule, and none named `name`."""
        if await self.repos.schedules.get_by_name(principal.id, name) is not None:
            raise _name_taken(name)
        if await self.repos.schedules.count_for_owner(principal.id) >= self.per_user:
            raise Conflict(f"You can have at most {self.per_user} schedules", code="schedule_limit")

    def check_text(self, name: str, task: str) -> str:
        name = name.strip()
        if not name or len(name) > NAME_LENGTH:
            raise HargentError(
                f"A schedule needs a name of 1 to {NAME_LENGTH} characters", code="invalid_name"
            )
        if not task.strip():
            raise HargentError("A schedule needs a task (the message sent to the agent)", code="invalid_task")
        return name

    def check_enabled(self) -> None:
        if not self.enabled:
            raise Forbidden("Schedules are turned off on this server", code="schedules_disabled")

    def _next(self, schedule: Schedule, after: datetime | None = None) -> datetime:
        return cron.next_time(schedule.cron, schedule.timezone, after or self.clock())

    async def _reload(self, schedule_id: str) -> Schedule:
        schedule = await self.repos.schedules.get(schedule_id)
        assert schedule is not None
        return schedule


class _AlreadySettled(Exception):
    pass


def _name_taken(name: str) -> Conflict:
    return Conflict(f"You already have a schedule named '{name.strip()}'", code="schedule_name_taken")
