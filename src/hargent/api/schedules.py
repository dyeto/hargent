"""Schedules: `/api/v1/schedules` (the user's own) and `/api/admin/schedules` (everyone's, admins)."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request, Response
from pydantic import BaseModel, Field

from hargent.api.admin import Admin
from hargent.api.deps import CurrentPrincipal, services
from hargent.domain.models import Schedule, ScheduleRun
from hargent.schedules import cron
from hargent.schedules.service import ScheduleService

router = APIRouter()


class ScheduleInput(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    agent: str
    model: str | None = None  # one of the agent's models; None: its default
    task: str = Field(min_length=1, max_length=100_000)
    cron: str = Field(min_length=1, max_length=100)
    timezone: str = Field(min_length=1, max_length=64)
    active: bool = True


class ScheduleChange(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=100)
    agent: str | None = None
    model: str | None = None  # given as null: the agent's default
    task: str | None = Field(default=None, min_length=1, max_length=100_000)
    cron: str | None = Field(default=None, min_length=1, max_length=100)
    timezone: str | None = Field(default=None, min_length=1, max_length=64)
    active: bool | None = None


class CronPreview(BaseModel):
    cron: str = Field(min_length=1, max_length=100)
    timezone: str = Field(min_length=1, max_length=64)


class ActiveInput(BaseModel):
    active: bool


def schedules(request: Request) -> ScheduleService:
    return services(request).schedules


def view(s: Schedule, owner: dict[str, str] | None = None) -> dict[str, Any]:
    data = s.model_dump(mode="json", exclude={"tenant_id"})
    data["when"] = cron.describe(s.cron)
    if owner is not None:
        data["owner"] = owner
    return data


def time_view(t: ScheduleRun) -> dict[str, Any]:
    return t.model_dump(mode="json", include={"id", "scheduled_for", "status", "thread_id", "error"})


@router.get("/api/v1/schedules")
async def list_schedules(request: Request, p: CurrentPrincipal) -> dict[str, Any]:
    return {"schedules": [view(s) for s in await schedules(request).list(p)]}


@router.post("/api/v1/schedules", status_code=201)
async def create_schedule(body: ScheduleInput, request: Request, p: CurrentPrincipal) -> dict[str, Any]:
    schedule = await schedules(request).create(
        p,
        name=body.name,
        agent=body.agent,
        task=body.task,
        cron_expr=body.cron,
        timezone=body.timezone,
        active=body.active,
        model=body.model,
    )
    return {"schedule": view(schedule)}


@router.post("/api/v1/schedules/preview")
async def preview_schedule(body: CronPreview, request: Request, p: CurrentPrincipal) -> dict[str, Any]:
    """A cron in words with its next three times (for the form)."""
    return schedules(request).preview(body.cron, body.timezone)


@router.get("/api/v1/schedules/{schedule_id}")
async def get_schedule(schedule_id: str, request: Request, p: CurrentPrincipal) -> dict[str, Any]:
    svc = schedules(request)
    schedule = await svc.get(p, schedule_id)
    return {"schedule": view(schedule)}


@router.patch("/api/v1/schedules/{schedule_id}")
async def update_schedule(
    schedule_id: str, body: ScheduleChange, request: Request, p: CurrentPrincipal
) -> dict[str, Any]:
    schedule = await schedules(request).update(p, schedule_id, **body.model_dump(exclude_unset=True))
    return {"schedule": view(schedule)}


@router.delete("/api/v1/schedules/{schedule_id}", status_code=204)
async def delete_schedule(schedule_id: str, request: Request, p: CurrentPrincipal) -> Response:
    await schedules(request).delete(p, schedule_id)
    return Response(status_code=204)


@router.post("/api/v1/schedules/{schedule_id}/run", status_code=201)
async def run_schedule(schedule_id: str, request: Request, p: CurrentPrincipal) -> dict[str, Any]:
    """*Run now*: a run at once, besides the planned times."""
    run = await schedules(request).run_now(p, schedule_id)
    return {"thread_id": run.thread_id, "run_id": run.id}


@router.get("/api/v1/schedules/{schedule_id}/runs")
async def schedule_runs(schedule_id: str, request: Request, p: CurrentPrincipal) -> dict[str, Any]:
    """Recent times: triggered (with their chat), skipped and failed (with the reason)."""
    svc = schedules(request)
    times = await svc.times(p, schedule_id)
    titles = {}
    for t in times:
        if t.thread_id and (thread := await svc.repos.threads.get(t.thread_id)) is not None:
            titles[t.thread_id] = thread.title
    return {"runs": [{**time_view(t), "thread_title": titles.get(t.thread_id or "")} for t in times]}


@router.get("/api/admin/schedules", tags=["admin"])
async def admin_list(request: Request, p: Admin) -> dict[str, Any]:
    svc = schedules(request)
    out = []
    for s in await svc.all():
        user = await svc.repos.users.get(s.owner_id)
        owner = {"id": s.owner_id, "email": user.email if user else "", "name": user.name if user else ""}
        out.append(view(s, owner))
    return {"schedules": out}


@router.patch("/api/admin/schedules/{schedule_id}", tags=["admin"])
async def admin_set_active(schedule_id: str, body: ActiveInput, request: Request, p: Admin) -> dict[str, Any]:
    """Pause or resume anyone's schedule."""
    return {"schedule": view(await schedules(request).set_active(schedule_id, body.active))}
