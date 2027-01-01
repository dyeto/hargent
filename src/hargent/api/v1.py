"""Chat API `/api/v1`."""

from __future__ import annotations

import json
import logging
from typing import TYPE_CHECKING, Any, Literal

from fastapi import APIRouter, Header, Query, Request
from pydantic import BaseModel, Field
from sse_starlette.sse import EventSourceResponse, ServerSentEvent

from hargent.api.deps import CurrentPrincipal, principal, services
from hargent.domain.errors import HargentError, NotFound
from hargent.domain.models import InboxItem, Run, ShareLink, Thread
from hargent.events.envelope import CHANNELS, parse_cursor
from hargent.events.messages import serialize_message
from hargent.inbox.service import Answer

if TYPE_CHECKING:
    from hargent.app import Services

router = APIRouter(prefix="/api/v1")
log = logging.getLogger(__name__)

HEARTBEAT_S = 15


class CreateThread(BaseModel):
    agent: str
    title: str | None = None
    message: str | None = None
    model: str | None = None  # one of the agent's `allowed_models`; None → its default model
    skills: list[str] = Field(default_factory=list)  # chosen with `/`, added before the message
    timezone: str | None = Field(default=None, max_length=64)  # the browser's IANA time zone


class UpdateThread(BaseModel):
    title: str | None = Field(default=None, max_length=300)
    archived: bool | None = None
    model: str | None = None  # model of the next runs; null → the agent's default model


class CreateRun(BaseModel):
    message: str = Field(min_length=1, max_length=100_000)
    multitask: Literal["reject"] = "reject"
    client_capabilities: list[str] = Field(default_factory=list)
    skills: list[str] = Field(default_factory=list)  # chosen with `/`, added before the message
    timezone: str | None = Field(default=None, max_length=64)  # the browser's IANA time zone (schedule tools)


class SetFeedback(BaseModel):
    rating: Literal["up", "down"] | None
    comment: str = Field(default="", max_length=2000)


class AnswerItem(Answer):
    item_id: str


class AnswerBatch(BaseModel):
    answers: list[AnswerItem]


def _thread(t: Thread) -> dict[str, Any]:
    return t.model_dump(mode="json")


def _run(r: Run, usage: dict[str, Any] | None = None) -> dict[str, Any]:
    """`usage`: the run's token counts and/or cost (all models), as `chat.show_usage` allows."""
    return {**r.model_dump(mode="json"), "usage": usage}


def _item(i: InboxItem) -> dict[str, Any]:
    return {
        "item_id": i.id,
        "thread_id": i.thread_id,
        "run_id": i.run_id,
        "status": i.status,
        **i.payload,
        "created_at": i.created_at.isoformat(),
    }


# --- agents and profile ------------------------------------------------------------------------


@router.get("/config")
async def config(request: Request, p: CurrentPrincipal) -> dict[str, Any]:
    """Chat settings for the UI."""
    svc = services(request)
    return {"chat": svc.chat.model_dump(), "schedules": {"enabled": svc.schedules.enabled}}


class ChangePassword(BaseModel):
    current_password: str
    new_password: str


@router.get("/me")
async def me(request: Request, p: CurrentPrincipal) -> dict[str, Any]:
    user = await services(request).repos.users.get(p.id)
    return {
        "id": p.id,
        "roles": p.roles,
        "email": p.claims.get("email"),
        "name": p.claims.get("name"),
        "has_password": bool(user and user.password_hash),
        "must_change_password": bool(p.claims.get("must_change_password")),
    }


@router.post("/me/password", status_code=204)
async def change_password(body: ChangePassword, request: Request, p: CurrentPrincipal) -> None:
    """Change one's own password (local accounts); the user's other sessions end."""
    svc = services(request)
    await svc.auth.change_password(p.id, body.current_password, body.new_password)
    await svc.sessions.end_others(request, p.id)


@router.get("/agents")
async def agents(request: Request, p: CurrentPrincipal) -> dict[str, Any]:
    svc = services(request)
    titles = {m.ref: m.title for m in await svc.models.list_models()}

    def choice(ref: str) -> dict[str, str]:
        return {"ref": ref, "title": titles.get(ref, ref)}

    def schedules(a: Any) -> bool:
        """The agent can create schedules (*Describe it* opens a chat with it)."""
        builtin = a.spec.builtin_tools
        return (
            svc.schedules.enabled
            and builtin is not None
            and "create_schedule" in builtin.enabled_in("schedules")
        )

    return {
        "agents": [
            {
                "name": a.name,
                "title": a.title or a.name,
                "description": a.description,
                "kind": a.kind,
                "version": a.version,
                "starters": a.starters,
                "model": choice(svc.runs.default_model_of(a)),
                "allowed_models": [choice(ref) for ref in a.allowed_models],
                "schedules": schedules(a),
            }
            for a in svc.agents.visible(await svc.policy.filter(p, "agent", "use"))
        ]
    }


@router.get("/agents/{name}/tools")
async def agent_tools(name: str, request: Request, p: CurrentPrincipal) -> dict[str, Any]:
    """Display info for the agent's tools (title, source, MCP server)."""
    svc = services(request)
    agent = svc.agents.get(name)
    version = agent.current()
    try:
        catalog = await svc.tools.catalog_for(version.spec, version.code)
    except Exception as exc:  # an unreachable MCP server must not break the chat
        log.warning("Tool catalog for agent %s unavailable: %s", name, exc)
        return {"tools": []}
    return {"tools": [i.model_dump(include={"name", "title", "source", "server"}) for i in catalog]}


@router.get("/agents/{name}/skills")
async def agent_skills(name: str, request: Request, p: CurrentPrincipal) -> dict[str, Any]:
    """The skills of the agent the user can choose with `/`."""
    svc = services(request)
    agent = svc.agents.get(name)
    await svc.runs.check_use(p, agent.name)
    skills = await svc.runs.choosable_skills(agent)
    return {"skills": [{"name": s.name, "description": s.description} for s in skills]}


# --- threads -----------------------------------------------------------------------------------


@router.post("/threads", status_code=201)
async def create_thread(body: CreateThread, request: Request, p: CurrentPrincipal) -> dict[str, Any]:
    svc = services(request)
    if body.message:
        await svc.limits.message_sent(p.id)
    if body.skills:  # refused before the thread exists
        svc.runs.check_skills(svc.agents.get(body.agent).spec.skills, body.skills)
    thread = await svc.runs.create_thread(p, body.agent, body.title, body.model)
    out: dict[str, Any] = {"thread": _thread(thread)}
    if body.message:
        out["run"] = _run(
            await svc.runs.start_run(p, thread.id, body.message, skills=body.skills, timezone=body.timezone)
        )
    return out


@router.get("/threads")
async def list_threads(request: Request, p: CurrentPrincipal, archived: bool = False) -> dict[str, Any]:
    svc = services(request)
    where = await svc.policy.filter(p, "thread", "read")
    return {"threads": [_thread(t) for t in await svc.repos.threads.list(where, archived=archived)]}


@router.get("/threads/{thread_id}")
async def get_thread(thread_id: str, request: Request, p: CurrentPrincipal) -> dict[str, Any]:
    svc = services(request)
    thread = await svc.runs.thread_for(p, thread_id)
    pending = await svc.repos.inbox.list_pending(
        await svc.policy.filter(p, "inbox", "read"), thread_id=thread.id
    )
    active = await svc.repos.runs.get_active(thread.id)
    agent = svc.agents.agents.get(thread.agent_id)
    return {
        "thread": _thread(thread),
        "inbox": [_item(i) for i in pending],
        "active_run": _run(active) if active else None,
        "latest_agent_version": agent.version if agent else None,
    }


@router.patch("/threads/{thread_id}")
async def update_thread(thread_id: str, body: UpdateThread, request: Request, p: CurrentPrincipal) -> dict:
    svc = services(request)
    thread = await svc.runs.thread_for(p, thread_id, "update")
    if "model" in body.model_fields_set:
        await svc.runs.set_model(p, thread.id, body.model)
    fields = body.model_dump(exclude_none=True, exclude={"model"})
    if fields:
        await svc.repos.threads.update(thread.id, **fields)
        await svc.events.append(thread.id, "thread.updated", fields)
    return {"thread": _thread(await svc.runs.thread_for(p, thread_id))}


@router.delete("/threads/{thread_id}", status_code=204)
async def delete_thread(thread_id: str, request: Request, p: CurrentPrincipal) -> None:
    svc = services(request)
    thread = await svc.runs.thread_for(p, thread_id, "delete")
    if thread.status == "busy":
        raise HargentError("Cancel the active run first", code="thread_busy")
    await svc.repos.threads.delete(thread.id)
    await svc.checkpoints.checkpointer().adelete_thread(thread.id)
    await svc.events.to_owner(thread, "thread.deleted")


@router.post("/threads/{thread_id}/upgrade")
async def upgrade_thread(thread_id: str, request: Request, p: CurrentPrincipal) -> dict[str, Any]:
    return {"thread": _thread(await services(request).runs.upgrade_thread(p, thread_id))}


async def _history(svc: Services, thread: Thread) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """The thread's messages as serialized for the chat, and its graph state values."""
    try:
        graph = await svc.agents.graph(thread.agent_id, thread.agent_version)
    except NotFound:
        return [], {}
    state = await graph.aget_state({"configurable": {"thread_id": thread.id}})
    values = state.values or {}
    files = values.get("files")
    agent = svc.agents.get(thread.agent_id) if thread.agent_id in svc.agents.agents else None
    model = thread.model_override or (agent.spec.model if agent else None) or svc.settings.default_model
    items = [serialize_message(m, files, model) for m in values.get("messages", []) if m.type != "system"]
    return items, values


@router.get("/threads/{thread_id}/messages")
async def messages(thread_id: str, request: Request, p: CurrentPrincipal) -> dict[str, Any]:
    svc = services(request)
    thread = await svc.runs.thread_for(p, thread_id)
    items, values = await _history(svc, thread)
    items = [svc.usage_view.apply(m) for m in items]
    # The user message of a run that has not reached its first checkpoint yet: its event is
    # older than `last_seq`, so the stream will not replay it.
    active = await svc.repos.runs.get_active(thread.id)
    pending = (active.input or {}) if active else {}
    for message in [*pending.get("skills", []), pending.get("message")]:
        if message and all(m["id"] != message["id"] for m in items):
            items.append(message)
    return {
        "messages": items,
        "todos": values.get("todos", []),
        "feedback": await svc.repos.feedback.for_thread(thread.id, p.id),
        "last_seq": thread.last_seq,
    }


# --- share links -------------------------------------------------------------------------------


def _share(link: ShareLink) -> dict[str, Any]:
    return {
        "token": link.token,
        "thread_id": link.thread_id,
        "title": link.snapshot.get("title", ""),
        "created_at": link.created_at.isoformat(),
        "updated_at": link.updated_at.isoformat(),
    }


@router.get("/threads/{thread_id}/share")
async def get_share(thread_id: str, request: Request, p: CurrentPrincipal) -> dict[str, Any]:
    svc = services(request)
    thread = await svc.runs.thread_for(p, thread_id)
    link = await svc.repos.shares.get_by_thread(thread.id)
    if link is None:
        return {"share": None, "public": svc.settings.public_share}
    items, _ = await _history(svc, thread)
    shared = {m["id"] for m in link.snapshot.get("messages", [])}
    newer = sum(1 for m in items if m["id"] not in shared and _visible(m))
    return {"share": {**_share(link), "newer": newer}, "public": svc.settings.public_share}


def _visible(message: dict[str, Any]) -> bool:
    """A message the chat shows as one: the user's, or an answer with text."""
    return message["role"] == "user" or (message["role"] == "assistant" and bool(message.get("content")))


@router.put("/threads/{thread_id}/share")
async def put_share(thread_id: str, request: Request, p: CurrentPrincipal) -> dict[str, Any]:
    """Share the chat as it is now: creates its link, or updates the copy behind it."""
    svc = services(request)
    thread = await svc.runs.thread_for(p, thread_id, "update")
    items, values = await _history(svc, thread)
    agent = svc.agents.agents.get(thread.agent_id)
    tools: list[dict[str, Any]] = []
    if agent is not None:
        try:
            version = await svc.agents.version(thread.agent_id, thread.agent_version)
            catalog = await svc.tools.catalog_for(version.spec, version.code)
            tools = [i.model_dump(include={"name", "title", "source", "server"}) for i in catalog]
        except Exception as exc:  # tool titles are a nicety; the copy is made without them
            log.warning("Tool catalog for shared thread %s unavailable: %s", thread.id, exc)
    snapshot = {
        "title": thread.title,
        "agent": {"name": thread.agent_id, "title": (agent.title if agent else "") or thread.agent_id},
        "messages": [{k: v for k, v in m.items() if k != "usage"} for m in items],
        "todos": values.get("todos", []),
        "tools": tools,
    }
    link = await svc.repos.shares.put(thread.id, thread.owner_id, snapshot)
    return {"share": {**_share(link), "newer": 0}}


@router.delete("/threads/{thread_id}/share", status_code=204)
async def delete_share(thread_id: str, request: Request, p: CurrentPrincipal) -> None:
    svc = services(request)
    thread = await svc.runs.thread_for(p, thread_id, "update")
    await svc.repos.shares.delete(thread.id)


@router.get("/shares")
async def list_shares(request: Request, p: CurrentPrincipal) -> dict[str, Any]:
    """The links the user shared."""
    return {"shares": [_share(link) for link in await services(request).repos.shares.list_for_owner(p.id)]}


@router.get("/shares/{token}")
async def open_share(token: str, request: Request) -> dict[str, Any]:
    """A shared chat: for signed-in users, or anyone with the link when HARGENT_PUBLIC_SHARE is on."""
    svc = services(request)
    if not svc.settings.public_share:
        await principal(request)
    link = await svc.repos.shares.get_by_token(token)
    if link is None:
        raise NotFound("This shared chat does not exist or is no longer shared", code="share_not_found")
    shared = {k: v for k, v in _share(link).items() if k != "thread_id"}
    return {"share": {**shared, **link.snapshot}}


@router.post("/threads/{thread_id}/messages/{message_id}/feedback")
async def set_feedback(
    thread_id: str, message_id: str, body: SetFeedback, request: Request, p: CurrentPrincipal
) -> dict[str, Any]:
    svc = services(request)
    thread = await svc.runs.thread_for(p, thread_id)
    await svc.repos.feedback.set(
        thread_id=thread.id, message_id=message_id, user_id=p.id, rating=body.rating, comment=body.comment
    )
    return {"message_id": message_id, "rating": body.rating}


class EditMessage(BaseModel):
    content: str = Field(min_length=1)


@router.post("/threads/{thread_id}/messages/{message_id}/edit", status_code=202)
async def edit_message(
    thread_id: str, message_id: str, body: EditMessage, request: Request, p: CurrentPrincipal
) -> dict[str, Any]:
    svc = services(request)
    await svc.limits.message_sent(p.id)
    run = await svc.runs.edit_message(p, thread_id, message_id, body.content)
    return {"run": _run(run)}


@router.post("/threads/{thread_id}/regenerate", status_code=202)
async def regenerate(thread_id: str, request: Request, p: CurrentPrincipal) -> dict[str, Any]:
    svc = services(request)
    await svc.limits.message_sent(p.id)
    return {"run": _run(await svc.runs.regenerate(p, thread_id))}


# --- runs --------------------------------------------------------------------------------------


@router.post("/threads/{thread_id}/runs", status_code=202)
async def create_run(
    thread_id: str, body: CreateRun, request: Request, p: CurrentPrincipal
) -> dict[str, Any]:
    svc = services(request)
    await svc.limits.message_sent(p.id)
    run = await svc.runs.start_run(
        p, thread_id, body.message, body.client_capabilities, body.skills, timezone=body.timezone
    )
    return {"run": _run(run)}


@router.get("/threads/{thread_id}/runs")
async def list_runs(thread_id: str, request: Request, p: CurrentPrincipal) -> dict[str, Any]:
    svc = services(request)
    thread = await svc.runs.thread_for(p, thread_id)
    runs = await svc.repos.runs.list_for_thread(thread.id)
    usage = await svc.repos.usage.for_runs([r.id for r in runs])
    return {"runs": [_run(r, svc.usage_view.totals(usage.get(r.id))) for r in runs]}


@router.get("/runs/{run_id}")
async def get_run(run_id: str, request: Request, p: CurrentPrincipal) -> dict[str, Any]:
    svc = services(request)
    run = await svc.runs.run_for(p, run_id)
    usage = (await svc.repos.usage.for_runs([run.id])).get(run.id)
    return {"run": _run(run, svc.usage_view.totals(usage))}


@router.post("/runs/{run_id}/cancel")
async def cancel_run(run_id: str, request: Request, p: CurrentPrincipal) -> dict[str, Any]:
    return {"run": _run(await services(request).runs.cancel_run(p, run_id))}


# --- events ------------------------------------------------------------------------------------


@router.get("/threads/{thread_id}/stream")
async def stream(
    thread_id: str,
    request: Request,
    p: CurrentPrincipal,
    since: str | None = Query(default=None, description="Cursor `seq` or `seq.sub`"),
    channels: str | None = Query(default=None, description="Comma-separated channels"),
    last_event_id: str | None = Header(default=None),
) -> EventSourceResponse:
    svc = services(request)
    thread = await svc.runs.thread_for(p, thread_id)
    cursor = parse_cursor(last_event_id) or parse_cursor(since)
    wanted = {c.strip() for c in channels.split(",") if c.strip()} if channels else None
    if wanted and not wanted <= CHANNELS:
        raise HargentError("Unknown channel", code="unknown_channel", details={"allowed": sorted(CHANNELS)})

    async def events():
        async for event in svc.events.stream(thread.id, cursor, wanted):
            if await request.is_disconnected():
                break
            yield ServerSentEvent(id=event.cursor, data=json.dumps(event.model_dump(mode="json")))

    return EventSourceResponse(events(), ping=HEARTBEAT_S, send_timeout=30)


@router.get("/me/stream")
async def my_stream(request: Request, p: CurrentPrincipal) -> EventSourceResponse:
    """The signed-in user's list events (SSE), without replay: `ready` once subscribed (load the thread list
    and the inbox then), then `thread.created`, `thread.updated`, `thread.deleted` (with `thread`) and
    `inbox.created`, `inbox.resolved`, `inbox.expired` (with `thread` and `item`). It ends when events may
    have been missed; connect again and reload."""
    svc = services(request)

    async def events():
        async for event in svc.bus.subscribe_user(p.id):
            if await request.is_disconnected():
                break
            yield ServerSentEvent(data=json.dumps(event))

    return EventSourceResponse(events(), ping=HEARTBEAT_S, send_timeout=30)


# --- inbox -------------------------------------------------------------------------------------


@router.get("/inbox")
async def inbox(request: Request, p: CurrentPrincipal) -> dict[str, Any]:
    svc = services(request)
    return {
        "items": [
            _item(i) for i in await svc.repos.inbox.list_pending(await svc.policy.filter(p, "inbox", "read"))
        ]
    }


@router.post("/threads/{thread_id}/inbox")
async def answer_batch(
    thread_id: str, body: AnswerBatch, request: Request, p: CurrentPrincipal
) -> dict[str, Any]:
    answers = {a.item_id: Answer.model_validate(a.model_dump(exclude={"item_id"})) for a in body.answers}
    run = await services(request).runs.answer_inbox(p, thread_id, answers)
    return {"resumed_run": _run(run) if run else None}


@router.post("/threads/{thread_id}/inbox/cancel")
async def cancel_inbox(thread_id: str, request: Request, p: CurrentPrincipal) -> dict[str, str]:
    await services(request).runs.cancel_inbox(p, thread_id)
    return {"status": "ok"}


@router.post("/threads/{thread_id}/inbox/{item_id}")
async def answer_one(
    thread_id: str, item_id: str, body: Answer, request: Request, p: CurrentPrincipal
) -> dict:
    run = await services(request).runs.answer_inbox(p, thread_id, {item_id: body})
    return {"resumed_run": _run(run) if run else None}
