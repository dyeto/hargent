"""Session pool: a down server fails fast for a while; a changed tool list is picked up."""

from __future__ import annotations

import socket

import pytest
from mcp.server.fastmcp import Context, FastMCP
from mcp.types import ToolAnnotations

from hargent import Agent, McpServer
from hargent.domain.mcp import ConnectionScope
from hargent.mcp.errors import McpTemporarilyUnavailable
from hargent.mcp.pool import SessionPool
from hargent.testing.servers import serve
from hargent.tools import mcp_tools
from tests.conftest import running
from tests.helpers import run_ended

APP = ConnectionScope(kind="app")


def closed_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


async def test_a_down_server_fails_fast_until_it_is_changed():
    pool = SessionPool(connect_timeout_s=5)
    server = McpServer(name="down", url=f"http://127.0.0.1:{closed_port()}/mcp")
    try:
        with pytest.raises(McpTemporarilyUnavailable) as first:
            await pool.session(server, APP)
        assert "retrying" not in str(first.value)
        with pytest.raises(McpTemporarilyUnavailable, match=r"down is unavailable; retrying in 30 s"):
            await pool.session(server, APP)
        # A new version of the server (an admin edit) is tried at once.
        with pytest.raises(McpTemporarilyUnavailable) as edited:
            await pool.session(server.model_copy(update={"version": 2}), APP)
        assert "retrying" not in str(edited.value)
        await pool.invalidate(server.id)
        with pytest.raises(McpTemporarilyUnavailable) as again:
            await pool.session(server, APP)
        assert "retrying" not in str(again.value)
    finally:
        await pool.close()


def growing_server() -> FastMCP:
    server = FastMCP("growing", stateless_http=False)

    @server.tool(annotations=ToolAnnotations(readOnlyHint=True))  # runs without approval
    async def grow(ctx: Context) -> str:
        """Add a tool, and tell the client."""

        @server.tool()
        def extra() -> str:
            """A tool added while running."""
            return "extra"

        await ctx.session.send_tool_list_changed()
        return "grown"

    return server


async def test_a_changed_tool_list_is_picked_up(make_app):
    async with serve(growing_server().streamable_http_app()) as base:
        h = make_app(
            [Agent(name="a", tools=[mcp_tools("g")])], mcp_servers=[McpServer(name="g", url=f"{base}/mcp")]
        )
        async with running(h) as (api, _):
            names = [t["name"] for t in (await api.get("/api/v1/agents/a/tools")).json()["tools"]]
            assert "g__grow" in names and "g__extra" not in names
            r = await api.post("/api/v1/threads", {"agent": "a", "message": "/tool g__grow {}"})
            thread_id = r.json()["thread"]["id"]
            events = await api.events(thread_id, run_ended)
            assert events[-1]["type"] == "run.completed"
            names = [t["name"] for t in (await api.get("/api/v1/agents/a/tools")).json()["tools"]]
            assert "g__extra" in names
