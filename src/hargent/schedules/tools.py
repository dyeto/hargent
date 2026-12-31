"""The `schedules` built-in tools: the user makes, lists and pauses their schedules by asking an agent.

They act for the signed-in user, with the checks of the form. Creating and pausing ask for approval
themselves, so the card shows the schedule in words."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from langchain.tools import ToolRuntime
from langchain_core.tools import BaseTool, tool
from langgraph.types import interrupt

from hargent.domain.context import RunContext
from hargent.domain.errors import HargentError
from hargent.domain.models import Schedule
from hargent.schedules import cron as crons
from hargent.schedules.service import ScheduleService

TITLES = {
    "create_schedule": "Create a schedule",
    "list_schedules": "List your schedules",
    "pause_schedule": "Pause a schedule",
}


def schedule_tools(service: ScheduleService, names: list[str]) -> list[BaseTool]:
    """The tools named in `names` (the agent's enabled `schedules` tools)."""

    @tool("create_schedule")
    async def create_schedule(
        name: str,
        task: str,
        cron: str,
        runtime: ToolRuntime[RunContext],
        timezone: str | None = None,
        agent: str | None = None,
    ) -> str:
        """Create a schedule for the user: an agent runs `task` at the times of `cron` (5 fields:
        minute hour day month weekday, e.g. "0 9 * * 1" for Mondays at 09:00), each time in a new chat.
        Ask the user for what is missing (task, day, time) before calling it. `name`: short and unique among
        the user's schedules. `timezone`: an IANA name; default: the user's. `agent`: default: you. The user
        approves it first."""
        ctx = runtime.context
        args = {"name": name, "task": task, "cron": cron, "timezone": timezone, "agent": agent}
        try:
            summary = await _check_new(service, ctx, args)
        except HargentError as exc:
            return f"Could not create the schedule: {exc.message}"
        decision = _ask(runtime, "create_schedule", args, summary)
        if decision.get("type") == "edit":
            args = {**args, **(decision.get("args") or {})}
        elif decision.get("type") != "approve":
            return _declined(decision, "The user did not create the schedule.")
        try:
            schedule = await service.create(
                ctx.principal,
                name=args["name"],
                agent=args.get("agent") or ctx.agent,
                task=args["task"],
                cron_expr=args["cron"],
                timezone=args.get("timezone") or ctx.timezone or "UTC",
            )
        except HargentError as exc:
            return f"Could not create the schedule: {exc.message}"
        times = crons.next_times(schedule.cron, schedule.timezone, service.clock(), 3)
        upcoming = ", ".join(_when(t, schedule.timezone) for t in times)
        return (
            f"Created the schedule '{schedule.name}': {crons.describe(schedule.cron)} ({schedule.timezone}), "
            f"with the agent '{schedule.agent}'. Next runs: {upcoming}. "
            "The user finds it under Scheduled; each run starts a new chat."
        )

    @tool("list_schedules")
    async def list_schedules(runtime: ToolRuntime[RunContext]) -> str:
        """The user's schedules: name, when, agent, next run and status."""
        try:
            schedules = await service.list(runtime.context.principal)
        except HargentError as exc:
            return exc.message
        if not schedules:
            return "The user has no schedules."
        return "\n".join(_line(s) for s in schedules)

    @tool("pause_schedule")
    async def pause_schedule(name: str, runtime: ToolRuntime[RunContext]) -> str:
        """Pause one of the user's schedules, by its name; it stops running until the user resumes it. The
        user approves it first."""
        ctx = runtime.context
        try:
            schedule = await service.get_by_name(ctx.principal, name)
        except HargentError as exc:
            return exc.message
        if schedule.status == "paused":
            return f"The schedule '{schedule.name}' is already paused."
        summary = f"Pause '{schedule.name}' · {crons.describe(schedule.cron)}, {schedule.timezone}"
        decision = _ask(runtime, "pause_schedule", {"name": name}, summary)
        if decision.get("type") != "approve":
            return _declined(decision, "The user did not pause the schedule.")
        await service.update(ctx.principal, schedule.id, active=False)
        return f"Paused the schedule '{schedule.name}'. The user can resume it under Scheduled."

    tools = {t.name: t for t in (create_schedule, list_schedules, pause_schedule)}
    return [tools[n] for n in names if n in tools]


async def _check_new(service: ScheduleService, ctx: RunContext, args: dict[str, Any]) -> str:
    """Check a new schedule as `create` will (before asking the user); the approval card's text."""
    agent = args.get("agent") or ctx.agent
    zone = args.get("timezone") or ctx.timezone or "UTC"
    name = str(args["name"]).strip()
    service.check_enabled()
    service.check_text(name, str(args["task"]))
    crons.check(args["cron"], zone, service.min_interval_s)
    await service.check_agent(ctx.principal, agent)
    await service.check_room(ctx.principal, name)
    first = crons.next_time(args["cron"], zone, service.clock())
    return f"{name} · {crons.describe(args['cron'])}, {zone} · next: {_when(first, zone)}"


def _ask(runtime: ToolRuntime[RunContext], name: str, args: dict[str, Any], summary: str) -> dict[str, Any]:
    decision = interrupt(
        {
            "type": "tool_approval",
            "tool_call_id": runtime.tool_call_id,
            "name": name,
            "args": args,
            "description": summary,
        }
    )
    return decision if isinstance(decision, dict) else {"type": "reject"}


def _declined(decision: dict[str, Any], default: str) -> str:
    if decision.get("type") == "respond" and decision.get("message"):
        return f"The user answered instead: {decision['message']}"
    return default


def _when(at: datetime, zone: str) -> str:
    local = at.astimezone(crons.zone(zone))
    return f"{local:%a} {local.day} {local:%b} {local:%H:%M}"


def _line(s: Schedule) -> str:
    state = f"next {_when(s.next_run_at, s.timezone)}" if s.status == "active" and s.next_run_at else "paused"
    if s.paused_reason:
        state += f" ({s.paused_reason})"
    return f"- {s.name}: {crons.describe(s.cron)} ({s.timezone}), agent '{s.agent}', {state}. Task: {s.task}"
