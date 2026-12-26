"""Tool sources: MCP servers by name, code tools, built-in tools, startup checks."""

from __future__ import annotations

import json
from typing import Annotated

import pytest
from langchain.agents.middleware.types import ToolCallRequest
from langchain.tools import ToolRuntime
from pydantic import ValidationError

from hargent import Agent, McpServer
from hargent.domain.agent import BuiltinTools
from hargent.runtime.middleware import ToolFilterMiddleware
from hargent.tools import code_tools, mcp_tools
from tests.conftest import running
from tests.helpers import run_ended


def get_rate(currency: Annotated[str, "ISO code, e.g. USD"]) -> float:
    """Current exchange rate to EUR."""
    return {"USD": 0.9}.get(currency, 1.0)


async def whoami(runtime: ToolRuntime) -> str:
    """Id of the signed-in user."""
    return runtime.context.principal.id


def create_invoice(customer: str, amount: float) -> str:
    """Create an invoice.

    Args:
        customer: CRM id of the customer.
        amount: Total amount.
    """
    return f"invoice for {customer}: {amount}"


async def chat(api, text: str) -> tuple[str, list[dict]]:
    r = await api.post("/api/v1/threads", {"agent": "assistant", "message": text})
    assert r.status_code == 201, r.text
    thread_id = r.json()["thread"]["id"]
    return thread_id, await api.events(thread_id, run_ended)


def tool_result(events: list[dict]) -> str:
    done = next(e for e in events if e["type"] in ("tool.completed", "tool.failed"))
    return done["data"]["message"]["content"]


def listed_tools(events: list[dict]) -> list[str]:
    text = "".join(e["data"]["delta"] for e in events if e["type"] == "message.delta")
    return sorted(text.split(":", 1)[1].replace(" ", "").replace("`", "").rstrip(".").split(","))


async def test_code_tools_run_with_the_run_context(make_app):
    agent = Agent(name="assistant", tools=[code_tools([get_rate, whoami])])
    async with running(make_app([agent])) as (api, _):
        _, events = await chat(api, '/tool get_rate {"currency": "USD"}')
        assert events[-1]["type"] == "run.completed"
        assert tool_result(events) == "0.9"
        me = (await api.get("/api/v1/me")).json()
        _, events = await chat(api, "/tool whoami")
        assert tool_result(events) == me["id"]


async def test_code_tool_approval(make_app):
    agent = Agent(
        name="assistant", tools=[code_tools([get_rate, create_invoice], approval=["create_invoice"])]
    )
    async with running(make_app([agent])) as (api, _):
        _, events = await chat(api, "/tool get_rate {}")
        assert "inbox.created" not in [e["type"] for e in events]
        thread_id, events = await chat(api, '/tool create_invoice {"customer": "c1", "amount": 10}')
        assert events[-1]["type"] == "run.interrupted"
        item = next(e for e in events if e["type"] == "inbox.created")["data"]
        assert item["action"]["name"] == "create_invoice" and item["metadata"] == {}
        await api.post(f"/api/v1/threads/{thread_id}/inbox/{item['item_id']}", {"type": "approve"})
        events = await api.events(thread_id, run_ended, since=str(events[-1]["seq"]))
        assert tool_result(events) == "invoice for c1: 10.0"


async def test_builtin_tools_default_and_narrowed(make_app, mcp_url):
    servers = [McpServer(name="demo", url=mcp_url)]
    agents = [
        Agent(name="assistant", tools=[mcp_tools("demo", include=["get_time"])]),
        Agent(name="reader", builtin_tools=BuiltinTools(todos=False, files=["read_file", "ls"])),
    ]
    async with running(make_app(agents, mcp_servers=servers)) as (api, _):
        _, events = await chat(api, "/tools")
        assert listed_tools(events) == sorted(
            [
                "demo__get_time",
                "write_todos",
                "ls",
                "read_file",
                "write_file",
                "edit_file",
                "delete",
                "glob",
                "grep",
            ]
        )
        r = await api.post("/api/v1/threads", {"agent": "reader", "message": "/tools"})
        events = await api.events(r.json()["thread"]["id"], run_ended)
        assert listed_tools(events) == ["ls", "read_file"]


async def test_hidden_tool_calls_are_refused():
    middleware = ToolFilterMiddleware({"task"})
    request = ToolCallRequest(
        tool_call={"name": "task", "args": {}, "id": "c1"}, tool=None, state={}, runtime=None
    )

    async def handler(_):
        raise AssertionError("hidden tool executed")

    result = await middleware.awrap_tool_call(request, handler)
    assert result.status == "error" and "not available" in result.content


def test_startup_checks(make_app, tmp_path):
    with pytest.raises(ValueError, match="not in Hargent"):
        make_app([Agent(name="a", tools=[mcp_tools("crm")])])
    with pytest.raises(ValueError, match="Duplicate MCP server"):
        make_app([], mcp_servers=[McpServer(name="x", url="http://a"), McpServer(name="x", url="http://b")])
    with pytest.raises(ValidationError, match="mcp_tools"):
        Agent(name="a", tools=[get_rate])
    with pytest.raises(ValidationError, match="read_file"):
        BuiltinTools(files=False)
    with pytest.raises(ValidationError, match="unknown tools"):
        BuiltinTools(files=["rm"])
    with pytest.raises(ValidationError, match="duplicate tool names"):
        Agent(name="a", tools=[code_tools([get_rate]), code_tools([get_rate])])

    def read_file(path: str) -> str:
        """Clashes with the built-in tool."""
        return path

    with pytest.raises(ValidationError, match="duplicate tool names"):
        Agent(name="a", tools=[code_tools([read_file])])
    with pytest.raises(ValueError, match="docstring"):
        code_tools([lambda x: x])
    with pytest.raises(ValueError, match="not one of"):
        code_tools([get_rate], approval=["nope"])
    assert json.loads(Agent(name="a", tools=[code_tools([get_rate])]).current().model_dump_json())["spec"]
