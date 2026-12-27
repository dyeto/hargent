"""Subagents: the `task` tool runs a declared subagent with its own tools; its steps stream as its own."""

from __future__ import annotations

import json

import pytest

from hargent import Agent, McpServer, Subagent
from hargent.config.loader import AgentEntry
from hargent.tools import code_tools, mcp_tools
from tests.conftest import running
from tests.helpers import run_ended


def get_weather(city: str) -> str:
    """Weather of a city.

    Args:
        city: The city.
    """
    return f"Sunny in {city}"


def task(description: str, subagent: str = "researcher") -> str:
    return "/tool task " + json.dumps({"description": description, "subagent_type": subagent})


def agent(**kwargs) -> Agent:
    researcher = Subagent(
        name="researcher",
        description="Looks things up",
        instructions="You research.",
        tools=[code_tools([get_weather]), *kwargs.pop("sub_tools", [])],
    )
    return Agent(name="a", subagents=[researcher], **kwargs)


async def start(api, text: str) -> tuple[str, list[dict]]:
    r = await api.post("/api/v1/threads", {"agent": "a", "message": text})
    assert r.status_code == 201, r.text
    thread_id = r.json()["thread"]["id"]
    return thread_id, await api.events(thread_id, run_ended)


async def test_task_runs_the_subagent_with_its_own_tools(make_app):
    async with running(make_app([agent()])) as (api, _):
        tools = [t["name"] for t in (await api.get("/api/v1/agents/a/tools")).json()["tools"]]
        assert "task" in tools and "get_weather" not in tools  # the subagent's tools are its own

        _, events = await start(api, task('/tool get_weather {"city": "Lyon"}'))
        assert events[-1]["type"] == "run.completed"
        started = next(e for e in events if e["type"] == "subagent.started")
        assert started["ns"] == [] and started["data"]["name"] == "researcher"
        call_id = started["data"]["tool_call_id"]

        inner = [e for e in events if e["ns"] == ["researcher"]]
        tool = next(e for e in inner if e["type"] == "tool.completed")["data"]
        assert (tool["name"], tool["message"]["content"]) == ("get_weather", "Sunny in Lyon")
        assert any(e["type"] == "message.completed" for e in inner)

        done = next(e for e in events if e["type"] == "subagent.completed")["data"]
        assert done == {"tool_call_id": call_id, "name": "researcher"}
        result = next(e for e in events if e["type"] == "tool.completed" and e["ns"] == [])["data"]
        assert result["tool_call_id"] == call_id and "Sunny in Lyon" in result["message"]["content"]
        usage = [e for e in events if e["type"] == "usage.updated"][-1]["data"]
        assert usage["input_tokens"] > 0  # the subagent's model calls count too


async def test_approval_inside_a_subagent(make_app, mcp_url):
    servers = [McpServer(name="demo", url=mcp_url)]
    async with running(make_app([agent(sub_tools=[mcp_tools("demo")])], mcp_servers=servers)) as (api, _):
        thread_id, events = await start(api, task('/tool demo__create_ticket {"title": "VPN down"}'))
        assert events[-1]["type"] == "run.interrupted"
        item = next(e for e in events if e["type"] == "inbox.created")["data"]
        assert item["action"]["name"] == "demo__create_ticket"
        step = next(e for e in events if e["type"] == "message.completed" and e["ns"] == ["researcher"])
        assert item["tool_call_id"] == step["data"]["message"]["tool_calls"][0]["id"]  # the subagent's call

        r = await api.post(f"/api/v1/threads/{thread_id}/inbox/{item['item_id']}", {"type": "approve"})
        assert r.status_code == 200, r.text
        events = await api.events(thread_id, run_ended, since=str(events[-1]["seq"]))
        assert events[-1]["type"] == "run.completed"
        inner = next(e for e in events if e["type"] == "tool.completed" and e["ns"] == ["researcher"])
        assert "VPN down" in inner["data"]["message"]["content"]
        assert any(e["type"] == "subagent.completed" for e in events)


def test_subagent_names_are_unique():
    with pytest.raises(ValueError, match="duplicate subagent names"):
        Agent(name="a", subagents=[Subagent(name="r", description="x"), Subagent(name="r", description="y")])


def test_yaml_subagents():
    entry = AgentEntry.model_validate(
        {
            "name": "a",
            "subagents": [
                {
                    "name": "researcher",
                    "description": "Looks things up",
                    "tools": {"mcp": [{"server": "demo"}]},
                }
            ],
        }
    )
    sub = entry.to_agent().subagents[0]
    assert (sub.name, sub.spec.tools.mcp[0].server) == ("researcher", "demo")
