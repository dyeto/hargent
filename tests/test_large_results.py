"""Tool results too large for the model are stored as files: the model gets a preview and the path,
the chat shows the full result."""

from __future__ import annotations

import json

from langchain.agents import create_agent

from hargent import Agent, ContextSpec, LangGraphAgent
from hargent.agents import LangGraphDeps
from hargent.config.settings import Settings
from hargent.tools import code_tools
from tests.conftest import running
from tests.helpers import run_ended

PREVIEW = "Tool result too large"


def big_report() -> str:
    """A long report."""
    return "\n".join(f"line {i}: " + "x" * 40 for i in range(400))


async def call(api, agent: str, text: str) -> tuple[str, list[dict]]:
    r = await api.post("/api/v1/threads", {"agent": agent, "message": text})
    thread_id = r.json()["thread"]["id"]
    events = await api.events(thread_id, run_ended)
    assert events[-1]["type"] == "run.completed", events[-1]
    return thread_id, events


def tool_results(events: list[dict]) -> list[dict]:
    return [e["data"]["message"] for e in events if e["type"] == "tool.completed"]


def answer(events: list[dict]) -> str:
    return [e for e in events if e["type"] == "message.completed"][-1]["data"]["message"]["content"]


async def test_large_result_stored_as_a_file(make_app):
    agent = Agent(name="a", tools=[code_tools([big_report])], context=ContextSpec(large_result_tokens=100))
    async with running(make_app([agent])) as (api, _):
        thread_id, events = await call(api, "a", "/tool big_report")
        result = tool_results(events)[0]
        assert result["content"] == big_report()  # the chat shows the full result
        path = result["stored_as"]
        assert path.startswith("/large_tool_results/")
        assert PREVIEW in answer(events) and path in answer(events)  # the model saw a preview

        history = (await api.get(f"/api/v1/threads/{thread_id}/messages")).json()["messages"]
        stored = next(m for m in history if m["role"] == "tool")
        assert (stored["content"], stored["stored_as"]) == (big_report(), path)

        # The model reads the rest with read_file.
        args = json.dumps({"file_path": path, "offset": 0, "limit": 3})
        r = await api.post(f"/api/v1/threads/{thread_id}/runs", {"message": f"/tool read_file {args}"})
        assert r.status_code in (200, 201, 202), r.text
        events = await api.events(thread_id, run_ended, since=str(events[-1]["seq"]))
        assert "line 2: xxxx" in tool_results(events)[0]["content"]


async def test_limit_from_the_server_and_turned_off(make_app, tmp_path):
    settings = Settings(
        data_dir=tmp_path / "data", default_model="fake", large_result_tokens=100, _env_file=None
    )
    agents = [
        Agent(name="server", tools=[code_tools([big_report])]),
        Agent(name="off", tools=[code_tools([big_report])], context=ContextSpec(large_result_tokens=0)),
        Agent(
            name="high", tools=[code_tools([big_report])], context=ContextSpec(large_result_tokens=100_000)
        ),
    ]
    async with running(make_app(agents, settings=settings)) as (api, _):
        _, events = await call(api, "server", "/tool big_report")
        assert "stored_as" in tool_results(events)[0]
        for name in ("off", "high"):
            _, events = await call(api, name, "/tool big_report")
            assert "stored_as" not in tool_results(events)[0]
            assert PREVIEW not in answer(events)


async def test_create_agent_graph_stores_large_results(make_app):
    def graph(deps: LangGraphDeps):
        return create_agent(deps.model, deps.tools, middleware=deps.middleware)

    agent = LangGraphAgent(
        name="g", graph=graph, tools=[code_tools([big_report])], context=ContextSpec(large_result_tokens=100)
    )
    async with running(make_app([agent])) as (api, _):
        _, events = await call(api, "g", "/tool big_report")
        assert tool_results(events)[0]["stored_as"].startswith("/large_tool_results/")
        assert PREVIEW in answer(events)
