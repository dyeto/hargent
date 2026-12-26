"""Per-thread model, limited to the agent's `allowed_models`."""

from __future__ import annotations

import pytest

from hargent import Agent
from hargent.testing.models import EchoChatModel
from tests.conftest import running
from tests.helpers import run_ended

MODELS = {"small": EchoChatModel(), "large": EchoChatModel(), "other": EchoChatModel()}


def app(make_app):
    agent = Agent(name="assistant", model="small", allowed_models=["large"])
    return make_app([agent], models=MODELS)


def run_model(events):
    return next(e for e in events if e["type"] == "run.started")["data"]["model"]


async def test_agent_lists_its_models(make_app):
    async with running(app(make_app)) as (api, _):
        agent = (await api.get("/api/v1/agents")).json()["agents"][0]
        assert agent["model"] == {"ref": "small", "title": "small"}
        assert agent["allowed_models"] == [{"ref": "large", "title": "large"}]


async def test_model_picked_for_a_new_thread(make_app):
    async with running(app(make_app)) as (api, _):
        r = await api.post("/api/v1/threads", {"agent": "assistant", "message": "hi", "model": "large"})
        thread = r.json()["thread"]
        assert thread["model_override"] == "large"
        assert run_model(await api.events(thread["id"], run_ended)) == "large"


async def test_model_changed_during_a_thread(make_app):
    async with running(app(make_app)) as (api, _):
        r = await api.post("/api/v1/threads", {"agent": "assistant", "message": "hi"})
        thread_id = r.json()["thread"]["id"]
        assert run_model(await api.events(thread_id, run_ended)) == "small"

        r = await api.patch(f"/api/v1/threads/{thread_id}", {"model": "large"})
        assert r.json()["thread"]["model_override"] == "large"
        await api.post(f"/api/v1/threads/{thread_id}/runs", {"message": "again"})
        ends = []
        events = await api.events(thread_id, lambda e: run_ended(e) and (ends.append(e) or len(ends) == 2))
        events = events[next(i for i, e in enumerate(events) if e["type"] == "thread.updated") :]
        assert run_model(events) == "large"
        assert any(e["type"] == "thread.updated" and e["data"] == {"model_override": "large"} for e in events)

        r = await api.patch(f"/api/v1/threads/{thread_id}", {"model": "small"})  # the default
        assert r.json()["thread"]["model_override"] is None


@pytest.mark.parametrize("model", ["other", "unknown"])
async def test_models_outside_the_list_are_refused(make_app, model):
    async with running(app(make_app)) as (api, _):
        r = await api.post("/api/v1/threads", {"agent": "assistant", "model": model})
        assert r.status_code == 400 and r.json()["error"]["code"] == "model_not_allowed"
        thread_id = (await api.post("/api/v1/threads", {"agent": "assistant"})).json()["thread"]["id"]
        r = await api.patch(f"/api/v1/threads/{thread_id}", {"model": model})
        assert r.status_code == 400 and r.json()["error"]["code"] == "model_not_allowed"


async def test_startup_builds_the_allowed_models(make_app):
    h = make_app([Agent(name="assistant", allowed_models=["nosuchprovider:x"])])
    with pytest.raises(RuntimeError, match="cannot use model 'nosuchprovider:x'"):
        async with h.app.router.lifespan_context(h.app):
            pass
