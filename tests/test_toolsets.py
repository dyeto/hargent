"""MCP tools worked out at each model call, stored tool lists, and toolsets loaded when needed."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from hargent import Agent, McpServer
from hargent.domain.mcp import McpToolSchema
from hargent.mcp.catalog import McpToolCatalog
from hargent.mcp.errors import McpAuthRequired
from hargent.testing.mcp_auth import secured_demo_app
from hargent.testing.servers import serve
from hargent.tools import mcp_tools
from tests.conftest import running
from tests.test_mcp_connections import WHOAMI, answer_of, ask, tix


async def test_a_per_user_servers_tools_reach_agents_once_someone_connects(make_app):
    async with serve(secured_demo_app("api_key")) as base:
        h = make_app([Agent(name="a", tools=[mcp_tools("tix")])], mcp_servers=[tix(f"{base}/mcp", "api_key")])
        async with running(h) as (api, _):
            thread_id, events = await ask(api, "/tools")
            assert "tix__whoami" not in answer_of(events)  # nobody has connected: its tools are unknown
            graphs = dict(h.services.agents._graphs)

            assert (await api.put("/api/v1/me/mcp/tix/key", {"key": "demo-ada"})).status_code == 200
            _, events = await ask(api, WHOAMI, thread_id, events[-1]["seq"])
            assert "returned: ada" in answer_of(events)
            assert h.services.agents._graphs == graphs  # the agent was not rebuilt

            # Stored: the last user disconnecting keeps the tools, and calling one asks to connect again.
            await api.delete("/api/v1/me/mcp/tix")
            h.services.mcp.catalog._cache.clear()  # as in a process that never listed them
            _, events = await ask(api, WHOAMI, thread_id, events[-1]["seq"])
            assert events[-1]["type"] == "run.interrupted"
            item = next(e for e in events if e["type"] == "inbox.created")["data"]
            assert item["kind"] == "mcp_auth"


class FakeServer:
    """Lists `tools` (names), or fails with `error`; counts the lists."""

    def __init__(self, tools: list[str]) -> None:
        self.tools = tools
        self.error: Exception | None = None
        self.lists = 0

    def schemas(self) -> list[McpToolSchema]:
        if self.error is not None:
            raise self.error
        self.lists += 1
        return [McpToolSchema(server="crm", name=name) for name in self.tools]


class Store:
    def __init__(self) -> None:
        self.rows: dict[str, Any] = {}

    async def get(self, server: str) -> Any:
        return self.rows.get(server)

    async def put(self, tools: Any) -> None:
        self.rows[tools.server] = tools


def catalog(fake: FakeServer, store: Store, clock: list[datetime]) -> McpToolCatalog:
    c = McpToolCatalog(pool=None, store=store, clock=lambda: clock[0])  # type: ignore[arg-type]

    async def discover(server: McpServer) -> list[McpToolSchema]:
        return fake.schemas()

    c.discover = discover  # type: ignore[method-assign]
    return c


async def test_tool_lists_are_stored_and_listed_again_after_an_hour():
    fake, store = FakeServer(["find"]), Store()
    clock = [datetime(2027, 1, 1, 9, tzinfo=UTC)]
    server = McpServer(name="crm", url="http://crm.example.com/mcp")
    first = catalog(fake, store, clock)
    assert [t.name for t in await first.tools(server)] == ["find"]
    assert fake.lists == 1 and store.rows["crm"].tools[0].name == "find"

    # Another process gets the stored list without listing the server.
    other = catalog(fake, store, clock)
    assert await other.known(server)
    assert [t.name for t in await other.tools(server)] == ["find"] and fake.lists == 1

    # After an hour, the next use lists it again: a new tool appears.
    fake.tools = ["find", "update"]
    clock[0] += timedelta(minutes=61)
    assert [t.name for t in await other.tools(server)] == ["find", "update"] and fake.lists == 2

    # A failed list keeps the stored one, without trying again for 5 minutes.
    clock[0] += timedelta(minutes=61)
    fake.error = OSError("unreachable")
    assert [t.name for t in await other.tools(server)] == ["find", "update"]
    fake.error = None
    await other.tools(server)
    assert fake.lists == 2

    # Changed settings: listed again at once.
    moved = server.model_copy(update={"url": "http://crm2.example.com/mcp"})
    assert not await first.known(moved)
    await first.tools(moved)
    assert fake.lists == 3


async def test_a_per_user_server_nobody_connected_to():
    fake, store = FakeServer(["find"]), Store()
    clock = [datetime(2027, 1, 1, 9, tzinfo=UTC)]
    server = McpServer(name="crm", url="http://crm.example.com/mcp", auth_type="api_key")
    fake.error = McpAuthRequired("crm")
    with pytest.raises(McpAuthRequired):
        await catalog(fake, store, clock).tools(server)
    fake.error = None
    await catalog(fake, store, clock).tools(server)  # someone connected
    fake.error = McpAuthRequired("crm")  # and disconnected: the stored list stays
    clock[0] += timedelta(hours=2)
    assert [t.name for t in await catalog(fake, store, clock).tools(server)] == ["find"]
