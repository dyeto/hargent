"""One active run per thread, cancellation, model selection."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from typing import Any

from langchain_core.outputs import ChatGenerationChunk

from hargent import Agent
from hargent.testing.models import EchoChatModel
from tests.conftest import running
from tests.helpers import run_ended


class SlowEcho(EchoChatModel):
    delay: float = 0.3

    async def _astream(
        self, messages, stop=None, run_manager=None, **kwargs: Any
    ) -> AsyncIterator[ChatGenerationChunk]:
        async for chunk in super()._astream(messages, stop, run_manager, **kwargs):
            await asyncio.sleep(self.delay)
            yield chunk


async def test_second_run_is_rejected_while_busy_and_cancel_works(make_app):
    h = make_app([Agent(name="assistant", model="slow")], models={"slow": SlowEcho()})
    async with running(h) as (api, _):
        r = await api.post("/api/v1/threads", {"agent": "assistant", "message": "a b c d e f g h"})
        thread_id = r.json()["thread"]["id"]
        run_id = r.json()["run"]["id"]

        busy = await api.post(f"/api/v1/threads/{thread_id}/runs", {"message": "again"})
        assert busy.status_code == 409 and busy.json()["error"]["code"] == "thread_busy"

        await api.events(thread_id, lambda e: e["type"] == "message.delta")
        r = await api.post(f"/api/v1/runs/{run_id}/cancel")
        assert r.status_code == 200
        events = await api.events(thread_id, run_ended)
        assert events[-1]["type"] == "run.cancelled"
        run = (await api.get(f"/api/v1/runs/{run_id}")).json()["run"]
        assert run["status"] == "cancelled"

        ok = await api.post(f"/api/v1/threads/{thread_id}/runs", {"message": "after cancel"})
        assert ok.status_code == 202


async def test_model_alias_is_used_for_the_agent(make_app):
    h = make_app([Agent(name="assistant", model="slow")], models={"slow": SlowEcho(delay=0)})
    async with running(h) as (api, _):
        r = await api.post("/api/v1/threads", {"agent": "assistant", "message": "x"})
        events = await api.events(r.json()["thread"]["id"], run_ended)
        assert next(e for e in events if e["type"] == "run.started")["data"]["model"] == "slow"
        assert events[-1]["type"] == "run.completed"


async def test_unknown_agent_is_404(demo):
    api, _ = demo
    r = await api.post("/api/v1/threads", {"agent": "nope"})
    assert r.status_code == 404 and r.json()["error"]["code"] == "agent_not_found"


async def test_history_includes_the_message_of_a_starting_run(make_app):
    h = make_app([Agent(name="assistant", model="slow")], models={"slow": SlowEcho()})
    async with running(h) as (api, _):
        r = await api.post("/api/v1/threads", {"agent": "assistant", "message": "early"})
        thread_id = r.json()["thread"]["id"]
        history = (await api.get(f"/api/v1/threads/{thread_id}/messages")).json()["messages"]
        assert [(m["role"], m["content"]) for m in history if m["role"] == "user"] == [("user", "early")]
        await api.events(thread_id, run_ended)


async def test_a_stopped_answer_keeps_what_it_streamed(make_app):
    h = make_app([Agent(name="assistant", model="slow")], models={"slow": SlowEcho()})
    async with running(h) as (api, _):
        r = await api.post("/api/v1/threads", {"agent": "assistant", "message": "/think a b c d e f g h"})
        thread_id, run_id = r.json()["thread"]["id"], r.json()["run"]["id"]
        await api.events(thread_id, lambda e: e["type"] == "message.delta")
        await api.post(f"/api/v1/runs/{run_id}/cancel")
        events = await api.events(thread_id, run_ended)
        assert events[-1]["type"] == "run.cancelled"
        # The chat gets the stopped answer as complete, so nothing keeps streaming.
        stopped = [e for e in events if e["type"] == "message.completed"][-1]["data"]["message"]
        assert stopped["reasoning"] == "The user said “a b c d e f g h”."
        assert stopped["content"].startswith("Echo:") and not stopped["content"].endswith("h")

        # After a reload it is still there, and the conversation goes on after it.
        history = (await api.get(f"/api/v1/threads/{thread_id}/messages")).json()["messages"]
        assert [m["role"] for m in history] == ["user", "assistant"]
        assert history[-1]["id"] == stopped["id"] and history[-1]["reasoning"] == stopped["reasoning"]
        last = events[-1]["seq"]
        await api.post(f"/api/v1/threads/{thread_id}/runs", {"message": "again"})
        events = await api.events(thread_id, run_ended, since=str(last))
        assert events[-1]["type"] == "run.completed"
        history = (await api.get(f"/api/v1/threads/{thread_id}/messages")).json()["messages"]
        assert [m["role"] for m in history] == ["user", "assistant", "user", "assistant"]
        assert history[-1]["content"] == "Echo: again"
