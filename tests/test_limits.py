"""Per-agent step and time limits stop a run with a readable error."""

from __future__ import annotations

import asyncio

from hargent import Agent, LimitsSpec
from hargent.config.settings import Settings
from hargent.tools import code_tools
from tests.conftest import running
from tests.helpers import run_ended


def get_time() -> str:
    """Current time."""
    return "12:00"


async def slow() -> str:
    """Takes a while."""
    await asyncio.sleep(5)
    return "done"


async def ended(api, agent: str, text: str) -> dict:
    r = await api.post("/api/v1/threads", {"agent": agent, "message": text})
    events = await api.events(r.json()["thread"]["id"], run_ended)
    return events[-1]


async def test_step_limit(make_app):
    agents = [
        Agent(name="short", tools=[code_tools([get_time])], limits=LimitsSpec(max_steps=2)),
        Agent(name="normal", tools=[code_tools([get_time])]),
    ]
    async with running(make_app(agents)) as (api, _):
        event = await ended(api, "short", "/tool get_time")
        assert event["type"] == "run.failed"
        assert event["data"] == {
            "code": "step_limit",
            "error": "The agent stopped after 2 steps, its step limit.",
        }
        assert (await ended(api, "normal", "/tool get_time"))["type"] == "run.completed"


async def test_time_limit_from_the_agent_and_the_server(make_app, tmp_path):
    settings = Settings(data_dir=tmp_path / "data", default_model="fake", run_timeout_s=60, _env_file=None)
    agents = [
        Agent(name="quick", tools=[code_tools([slow])], limits=LimitsSpec(timeout_s=0.3)),
        Agent(name="plain", tools=[code_tools([get_time])]),
    ]
    async with running(make_app(agents, settings=settings)) as (api, h):
        event = await ended(api, "quick", "/tool slow")
        assert event["type"] == "run.failed"
        assert event["data"] == {
            "code": "time_limit",
            "error": "The agent stopped after 0.3 seconds, its time limit.",
        }
        thread = (await api.get("/api/v1/threads")).json()["threads"][0]
        assert thread["status"] == "error"
        assert (await ended(api, "plain", "/tool get_time"))["type"] == "run.completed"


async def test_server_default_step_limit(make_app, tmp_path):
    settings = Settings(data_dir=tmp_path / "data", default_model="fake", max_steps=2, _env_file=None)
    async with running(make_app([Agent(name="a", tools=[code_tools([get_time])])], settings=settings)) as (
        api,
        _,
    ):
        event = await ended(api, "a", "/tool get_time")
        assert event["data"]["code"] == "step_limit"
