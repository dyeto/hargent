"""The `schedules` built-in tools: the user makes, lists and changes (pauses, resumes) their schedules by
asking an agent.

They act for the signed-in user, with the checks of the form. Creating and changing ask for approval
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
    "update_schedule": "Change a schedule",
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
        Ask the user for what is missing (task, day, time) before calling it. `name`: a short readable title,
        unique among the user's schedules (e.g. "Daily joke", not "joke-task"). `timezone`: an IANA name;
        default: the user's. `agent`: default: you. The user approves it first."""
        ctx = runtime.context
        args = {"name": name, "task": task, "cron": cron, "timezone": timezone, "agent": agent}
        args["model"] = _chat_model(service, ctx, agent or ctx.agent)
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
                model=args.get("model"),
            )
        except HargentError as exc:
            return f"Could not create the schedule: {exc.message}"
        times = crons.next_times(schedule.cron, schedule.timezone, service.clock(), 3)
        upcoming = ", ".join(_when(t, schedule.timezone) for t in times)
        return (
            f"Created the schedule '{schedule.name}': {crons.describe(schedule.cron)} ({schedule.timezone}), "
            f"with the agent '{schedule.agent}'{_model(schedule)}. Next runs: {upcoming}. "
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

    @tool("update_schedule")
    async def update_schedule(
        name: str,
        runtime: ToolRuntime[RunContext],
        cron: str | None = None,
        task: str | None = None,
        timezone: str | None = None,
        agent: str | None = None,
        model: str | None = None,
        active: bool | None = None,
        new_name: str | None = None,
    ) -> str:
        """Change one of the user's schedules, found by its `name`: give only what changes. `cron`: the new
        times (5 fields, as for create_schedule); `timezone`: an IANA name; `agent`: the agent that runs it;
        `model`: one of that agent's models; `active`: false pauses it, true resumes it. `new_name`: renames
        it. The user approves it first."""
        ctx = runtime.context
        changes = {"cron": cron, "task": task, "timezone": timezone, "agent": agent, "active": active}
        changes["name"] = new_name
        changes["model"] = model
        try:
            schedule = await service.get_by_name(ctx.principal, name)
            summary = await _check_changes(service, ctx, schedule, changes)
        except HargentError as exc:
            return f"Could not update the schedule: {exc.message}"
        if summary is None:
            return f"Nothing to change: the schedule '{schedule.name}' is already like that."
        decision = _ask(runtime, "update_schedule", {"name": name, **_given(changes)}, summary)
        if decision.get("type") == "edit":
            edited = decision.get("args") or {}
            changes = {k: edited.get(k, v) for k, v in changes.items()}
        elif decision.get("type") != "approve":
            return _declined(decision, "The user did not change the schedule.")
        try:
            updated = await service.update(ctx.principal, schedule.id, **_given(changes))
        except HargentError as exc:
            return f"Could not update the schedule: {exc.message}"
        if updated.status == "paused":
            return f"Updated the schedule: {_line(updated)} The user can resume it under Scheduled."
        return f"Updated the schedule: {_line(updated)}"

    tools = {t.name: t for t in (create_schedule, list_schedules, update_schedule)}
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
    model = f" · model: {args['model']}" if args.get("model") else ""
    return f"{name} · {crons.describe(args['cron'])}, {zone}{model} · next: {_when(first, zone)}"


async def _check_changes(
    service: ScheduleService, ctx: RunContext, schedule: Schedule, changes: dict[str, Any]
) -> str | None:
    """Check the changes as `update` will (before asking the user); the approval card's text, or None when
    nothing would change."""
    if changes.get("active") is not None and changes["active"] == (schedule.status == "active"):
        changes["active"] = None
    for key in ("cron", "task", "timezone", "agent", "name"):
        if changes.get(key) is not None and changes[key] == getattr(schedule, key):
            changes[key] = None
    if changes["model"] is not None:
        agent = changes["agent"] or schedule.agent
        if service.check_model(agent, changes["model"]) == schedule.model and agent == schedule.agent:
            changes["model"] = None
    if changes["name"] is not None:
        changes["name"] = changes["name"].strip()
    if not _given(changes):
        return None
    after = await service.check_changes(ctx.principal, schedule, **_given(changes))
    before_when = f"{crons.describe(schedule.cron)}, {schedule.timezone}"
    after_when = f"{crons.describe(after.cron)}, {after.timezone}"
    verb = {False: "Pause", True: "Resume", None: "Change"}[changes["active"]]
    parts = []
    if changes["name"] is not None:
        parts.append(f"name: {schedule.name} → {after.name}")
    if after_when != before_when:
        parts.append(f"{before_when} → {after_when}")
    if changes["agent"] is not None:
        parts.append(f"agent: {schedule.agent} → {after.agent}")
    if after.model != schedule.model:
        parts.append(f"model: {schedule.model or 'default'} → {after.model or 'default'}")
    if changes["task"] is not None:
        parts.append(f"task: {after.task}")
    resumed = changes["active"] is True
    if resumed or (schedule.status == "active" and changes["active"] is None and after_when != before_when):
        first = crons.next_time(after.cron, after.timezone, service.clock())
        parts.append(f"next: {_when(first, after.timezone)}")
    if verb != "Change" and after_when == before_when:
        parts.insert(0, before_when)
    return f"{verb} '{schedule.name}' · " + " · ".join(parts)


def _chat_model(service: ScheduleService, ctx: RunContext, agent: str) -> str | None:
    """The chat's model, when the schedule's agent offers it (None: the agent's default)."""
    try:
        return service.check_model(agent, ctx.model)
    except HargentError:
        return None


def _model(s: Schedule) -> str:
    return f" (model {s.model})" if s.model else ""


def _given(changes: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in changes.items() if v is not None}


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
    agent = f"agent '{s.agent}'{_model(s)}"
    return f"- {s.name}: {crons.describe(s.cron)} ({s.timezone}), {agent}, {state}. Task: {s.task}"
