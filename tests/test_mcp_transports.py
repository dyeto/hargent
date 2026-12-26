"""MCP servers over SSE and stdio, next to streamable HTTP."""

from __future__ import annotations

import sys

import pytest
from pydantic import ValidationError

from hargent import Agent, McpServer
from hargent.testing.mcp_server import demo_sse_app
from hargent.testing.servers import serve
from hargent.tools import mcp_tools
from tests.conftest import running
from tests.test_tool_sources import chat, tool_result


async def check_demo_tool(make_app, server: McpServer) -> None:
    agent = Agent(name="assistant", tools=[mcp_tools("demo")])
    async with running(make_app([agent], mcp_servers=[server])) as (api, _):
        _, events = await chat(api, "/tool demo__get_time")
        assert events[-1]["type"] == "run.completed"
        assert tool_result(events).startswith("20")


async def test_sse_server(make_app):
    async with serve(demo_sse_app()) as base:
        await check_demo_tool(make_app, McpServer(name="demo", transport="sse", url=f"{base}/sse"))


async def test_stdio_server(make_app):
    server = McpServer(
        name="demo", transport="stdio", command=sys.executable, args=["-m", "hargent.testing.mcp_server"]
    )
    await check_demo_tool(make_app, server)


def test_transport_needs_its_endpoint():
    with pytest.raises(ValidationError, match="stdio needs `command`"):
        McpServer(name="x", transport="stdio")
    with pytest.raises(ValidationError, match="sse needs `url`"):
        McpServer(name="x", transport="sse")
