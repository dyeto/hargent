"""MCP tools worked out at each model call, stored tool lists, and toolsets loaded when needed."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any, ClassVar

import pytest
from langchain_core.messages import AIMessage, BaseMessage, ToolMessage
from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations

from hargent import Agent, ContextSpec, McpServer
from hargent.domain.agent import AgentSpec, McpToolsRef, ToolsSpec
from hargent.domain.mcp import McpToolSchema
from hargent.domain.tools import ToolInfo, Toolset, first_sentence
from hargent.mcp.catalog import McpToolCatalog
from hargent.mcp.errors import McpAuthRequired
from hargent.runtime.toolsets import ToolsetMiddleware
from hargent.testing.mcp_auth import secured_demo_app
from hargent.testing.models import EchoChatModel
from hargent.testing.servers import serve
from hargent.tools import mcp_tools
from tests.conftest import running
from tests.helpers import Api, run_ended
from tests.test_mcp_connections import WHOAMI, answer_of, ask, tix

INSTRUCTIONS = (
    "Tools for the warehouse: stock levels, orders and shipments, for every site of the company and all of "
    "its partners around the world, with their history. Call them with care."
)


class Seen(EchoChatModel):
    """The echo model, keeping the tools and the system prompt of every call."""

    calls: ClassVar[list[tuple[list[str], str]]] = []

    def _respond(self, messages: list[BaseMessage]) -> AIMessage:
        Seen.calls.append((list(self.tool_names), str(messages[0].content) if messages else ""))
        return super()._respond(messages)


def wide_app(tools: int = 50):
    """An MCP server with `tools` tools (`t0`, `t1`, ...) and long instructions; `t0` returns a long text."""
    server = FastMCP("wide", instructions=INSTRUCTIONS, stateless_http=False)

    def tool(i: int) -> Any:
        def run(item: str = "") -> str:
            return "\n".join(f"line {n}: " + "x" * 40 for n in range(400)) if i == 0 else f"t{i} ran"

        return run

    for i in range(tools):
        server.add_tool(
            tool(i),
            name=f"t{i}",
            title=f"Tool {i}",
            description=f"Runs step {i} of the warehouse process. Then it reports what changed in detail.",
            annotations=ToolAnnotations(readOnlyHint=True),
        )
    return server.streamable_http_app()


@asynccontextmanager
async def wide(make_app, servers: int = 10, **agent: Any) -> AsyncIterator[tuple[Api, Any]]:
    """An agent with `servers` MCP servers of 50 tools each (s0, s1, ...), the model `Seen`."""
    Seen.calls.clear()
    async with serve(wide_app()) as base:
        refs = [mcp_tools(f"s{i}") for i in range(servers)]
        h = make_app(
            [Agent(name="a", model="seen", tools=refs, **agent)],
            mcp_servers=[McpServer(name=f"s{i}", url=f"{base}/mcp") for i in range(servers)],
            models={"seen": Seen()},
        )
        async with running(h) as pair:
            yield pair


def mcp_names(tools: list[str]) -> list[str]:
    return [t for t in tools if "__" in t]


def tool_results(events: list[dict]) -> list[str]:
    return [e["data"]["message"]["content"] for e in events if e["type"] == "tool.completed"]


def load(toolset: str, **args: Any) -> str:
    return "/tool load_toolset " + json.dumps({"toolset": toolset, **args})


async def test_many_toolsets_are_listed_and_loaded_when_needed(make_app):
    async with wide(make_app, context=ContextSpec(large_result_tokens=100)) as (api, _):
        thread_id, events = await ask(api, "hello")
        tools, prompt = Seen.calls[0]
        assert mcp_names(tools) == [] and "load_toolset" in tools and "read_file" in tools
        assert "Toolsets (call load_toolset to use one):" in prompt
        assert "- s3: Tools for the warehouse: stock levels" in prompt and "s9:" in prompt
        assert first_sentence(INSTRUCTIONS, 150) in prompt and "Call them with care" not in prompt

        # A large toolset: its list, a page at a time; nothing is loaded.
        _, events = await ask(api, load("s0"), thread_id, events[-1]["seq"])
        page = tool_results(events)[0]
        assert page.startswith("s0 has 50 tools, too many to load at once. Page 1/2: s0__t0 (Runs step 0")
        assert "s0__t24" in page and "s0__t25" not in page and "or page=2 for more" in page
        _, events = await ask(api, load("s0", page=2), thread_id, events[-1]["seq"])
        assert "Page 2/2: s0__t25" in tool_results(events)[0]
        assert mcp_names(Seen.calls[-1][0]) == []

        # Named tools load (model-facing or the server's names); unknown names are reported.
        calls = len(Seen.calls)
        text = load("s0", tools=["s0__t0", "t1", "nope"]) + " ; /tool s0__t1 {}"
        _, events = await ask(api, text, thread_id, events[-1]["seq"])
        loaded, ran = tool_results(events)
        assert loaded.startswith("Loaded 2 tools from s0: s0__t0, s0__t1. You can call them now.")
        assert "s0 has no tool nope" in loaded
        assert ran == "t1 ran"
        assert mcp_names(Seen.calls[calls][0]) == []  # before loading
        assert mcp_names(Seen.calls[calls + 1][0]) == ["s0__t0", "s0__t1"]
        listed = {t["name"]: t for t in (await api.get("/api/v1/agents/a/tools")).json()["tools"]}
        assert listed["s0__t1"]["title"] == "Tool 1"  # the chat's tool step title

        # A follow-up run keeps them; a loaded tool's large result is stored as a file.
        _, events = await ask(api, "/tool s0__t0 {}", thread_id, events[-1]["seq"])
        result = next(e for e in events if e["type"] == "tool.completed")["data"]["message"]
        assert result["stored_as"].startswith("/large_tool_results/")
        _, events = await ask(api, load("s0", tools=["t1"]), thread_id, events[-1]["seq"])
        assert tool_results(events)[0] == "Already loaded: s0__t1. You can call them."

        # Editing the first message starts from before anything was loaded.
        first = (await api.get(f"/api/v1/threads/{thread_id}/messages")).json()["messages"][0]["id"]
        calls = len(Seen.calls)
        r = await api.post(f"/api/v1/threads/{thread_id}/messages/{first}/edit", {"content": "hi"})
        assert r.status_code == 202, r.text
        await api.events(thread_id, run_ended, since=str(events[-1]["seq"]))
        assert mcp_names(Seen.calls[calls][0]) == []


async def test_a_list_on_one_page_has_no_page_number(make_app):
    Seen.calls.clear()
    async with serve(wide_app(tools=20)) as base:
        h = make_app(
            [Agent(name="a", model="seen", toolsets="on", tools=[mcp_tools("s0")])],
            mcp_servers=[McpServer(name="s0", url=f"{base}/mcp")],
            models={"seen": Seen()},
        )
        async with running(h) as (api, _):
            _, events = await ask(api, load("s0"))
            listed = tool_results(events)[0]
            assert listed.startswith("s0 has 20 tools, too many to load at once: s0__t0 (Runs step 0")
            assert "Page" not in listed and "page=" not in listed and "s0__t19" in listed


async def test_an_unknown_toolset(make_app):
    async with wide(make_app, servers=2, toolsets="on") as (api, _):
        _, events = await ask(api, load("nope"))
        assert tool_results(events) == ["There is no toolset 'nope'. Toolsets: s0, s1."]


async def test_a_small_toolset_loads_whole_and_its_tools_keep_their_approvals(make_app, mcp_url):
    Seen.calls.clear()
    agent = Agent(name="a", model="seen", toolsets="on", tools=[mcp_tools("demo", always_load=["get_time"])])
    server = McpServer(name="demo", url=mcp_url, description="Tickets of the help desk")
    h = make_app([agent], mcp_servers=[server], models={"seen": Seen()})
    async with running(h) as (api, _):
        thread_id, events = await ask(api, load("demo"))
        assert mcp_names(Seen.calls[0][0]) == ["demo__get_time"]  # pinned
        assert "- demo: Tickets of the help desk" in Seen.calls[0][1]
        loaded = tool_results(events)[0]
        assert loaded.startswith("Loaded demo's 4 tools: demo__get_time (Current UTC time (read-only).)")
        assert loaded.endswith("You can call them now.")

        _, events = await ask(
            api, '/tool demo__create_ticket {"title": "VPN down"}', thread_id, events[-1]["seq"]
        )
        assert sorted(mcp_names(Seen.calls[-1][0])) == [
            "demo__create_ticket",
            "demo__fail",
            "demo__get_time",
            "demo__list_tickets",
        ]
        assert events[-1]["type"] == "run.interrupted"
        item = next(e for e in events if e["type"] == "inbox.created")["data"]
        assert item["kind"] == "tool_approval"
        last = events[-1]["seq"]
        r = await api.post(
            f"/api/v1/threads/{thread_id}/inbox/{item['item_id']}", {"type": "approve", "allow_thread": True}
        )
        assert r.status_code == 200, r.text
        events = await api.events(thread_id, run_ended, since=str(last))
        assert "returned" in answer_of(events) and "VPN down" in answer_of(events)

        # "Allow for this thread": the next call runs at once.
        _, events = await ask(
            api, '/tool demo__create_ticket {"title": "Printer"}', thread_id, events[-1]["seq"]
        )
        assert events[-1]["type"] == "run.completed" and "Printer" in answer_of(events)


@pytest.mark.parametrize("toolsets", ["auto", "off"])
async def test_few_tools_are_sent_directly(make_app, mcp_url, toolsets):
    Seen.calls.clear()
    agent = Agent(name="a", model="seen", toolsets=toolsets, tools=[mcp_tools("demo")])
    h = make_app([agent], mcp_servers=[McpServer(name="demo", url=mcp_url)], models={"seen": Seen()})
    async with running(h) as (api, _):
        await ask(api, "hello")
        tools, prompt = Seen.calls[0]
        assert len(mcp_names(tools)) == 4 and "load_toolset" not in tools and "Toolsets" not in prompt


async def test_a_per_user_toolset_asks_to_connect_then_loads(make_app):
    async with serve(secured_demo_app("api_key")) as base:
        Seen.calls.clear()
        h = make_app(
            [Agent(name="a", model="seen", tools=[mcp_tools("tix")])],
            mcp_servers=[tix(f"{base}/mcp", "api_key")],
            models={"seen": Seen()},
        )
        async with running(h) as (api, _):
            # Nobody has connected: the toolset is listed; loading it asks the user to connect.
            thread_id, events = await ask(api, load("tix") + " ; " + WHOAMI)
            assert "- tix: Tickets" in Seen.calls[0][1]
            assert events[-1]["type"] == "run.interrupted"
            item = next(e for e in events if e["type"] == "inbox.created")["data"]
            assert (item["kind"], item["server"]) == ("mcp_auth", "tix")
            await api.put("/api/v1/me/mcp/tix/key", {"key": "demo-ada"})
            last = events[-1]["seq"]
            r = await api.post(
                f"/api/v1/threads/{thread_id}/inbox/{item['item_id']}",
                {"type": "respond", "value": "connected"},
            )
            assert r.status_code == 200, r.text
            events = await api.events(thread_id, run_ended, since=str(last))
            assert tool_results(events)[0].startswith("Loaded tix's")
            assert "returned: ada" in answer_of(events)  # in the same run, without a restart


def toolset(name: str, tools: list[str], **fields: Any) -> Toolset:
    pairs = [
        (ToolInfo(name=f"{name}__{t}", source="mcp", server=name), SimpleNamespace(name=f"{name}__{t}"))
        for t in tools
    ]
    return Toolset(name=name, title=name, summary=name, tools=pairs, **fields)  # type: ignore[arg-type]


class Provider:
    def __init__(self, toolsets: list[Toolset]) -> None:
        self.sets = toolsets

    async def toolsets(self, spec: Any) -> list[Toolset]:
        return self.sets


async def test_which_tools_are_sent():
    spec = AgentSpec(tools=ToolsSpec(mcp=[McpToolsRef(server="a"), McpToolsRef(server="b")]))
    small = [toolset("a", ["x", "y"], tokens=100), toolset("b", ["z"], tokens=100)]
    provider = Provider(small)
    middleware = ToolsetMiddleware(provider, spec, threshold_tokens=1000)  # type: ignore[arg-type]

    async def names(state: dict[str, Any]) -> tuple[list[str], list[str]]:
        now = await middleware.current(state)
        return [i.name for i, _ in now.send], [s.name for s in now.deferred]

    # Under the threshold, every tool is sent; a toolset whose tools are not known yet is listed.
    assert await names({}) == (["a__x", "a__y", "b__z"], [])
    provider.sets = [*small, Toolset(name="c", title="c", summary="c", tools=None)]
    assert await names({}) == (["a__x", "a__y", "b__z"], ["c"])

    # Over it, every toolset is deferred: pinned, loaded and called tools are still sent.
    provider.sets = [toolset("a", ["x", "y"], tokens=900, pinned={"a__y"}), toolset("b", ["z"], tokens=200)]
    called = AIMessage(content="", tool_calls=[{"name": "b__z", "args": {}, "id": "1"}])
    result = ToolMessage("done", tool_call_id="1")
    assert await names({}) == (["a__y"], ["a", "b"])
    assert await names({"loaded_tools": {"a": ["a__x"]}, "messages": [called, result]}) == (
        ["a__x", "a__y", "b__z"],
        ["a", "b"],
    )
    # The calls of the latest model response were made with the tools sent before it.
    assert await names({"messages": [called]}) == (["a__y"], ["a", "b"])

    # A loaded tool its server no longer lists is not sent.
    provider.sets = [toolset("a", ["y"], tokens=1100)]
    assert await names({"loaded_tools": {"a": ["a__x"]}}) == ([], ["a"])

    # `on` defers small toolsets too; `off` sends everything.
    provider.sets = small
    middleware.spec = spec.model_copy(update={"toolsets": "on"})
    assert await names({}) == ([], ["a", "b"])
    middleware.spec = spec.model_copy(update={"toolsets": "off"})
    assert await names({}) == (["a__x", "a__y", "b__z"], [])


async def test_a_tool_that_was_not_sent_is_loaded_instead_of_run():
    spec = AgentSpec(toolsets="on", tools=ToolsSpec(mcp=[McpToolsRef(server="a")]))
    middleware = ToolsetMiddleware(Provider([toolset("a", ["x", "y"], pinned={"a__y"})]), spec)  # type: ignore[arg-type]
    asks = SimpleNamespace(interrupt_on=lambda infos: {i.name: {} for i in infos})

    def request(name: str) -> Any:
        call = {"name": name, "args": {}, "id": "c1"}
        state = {"messages": [AIMessage(content="", tool_calls=[call])]}
        return SimpleNamespace(
            tool_call=call, tool=None, state=state, override=lambda tool: ("run", tool.name)
        )

    async def handler(req: Any) -> Any:
        return req

    # Only the tools sent to the model can ask for approval and run.
    assert set(await middleware.approvals(asks)(request("a__x").state)) == {"a__y"}  # type: ignore[arg-type]
    assert await middleware.awrap_tool_call(request("a__y"), handler) == ("run", "a__y")

    # A listed tool the model called anyway: not run, loaded for its next call.
    result = await middleware.awrap_tool_call(request("a__x"), handler)
    assert result.update["loaded_tools"] == {"a": ["a__x"]}
    message = result.update["messages"][0]
    assert message.content == "a__x was not loaded, so it did not run. It is loaded now: call it again."
    assert message.status == "error"


def test_first_sentences():
    assert first_sentence("Search emails. Returns ids.", 100) == "Search emails."
    assert first_sentence("Line one\nLine two", 100) == "Line one"
    assert first_sentence("v1.2 of the API is used here", 100) == "v1.2 of the API is used here"
    assert first_sentence("word " * 40, 20) == "word word word word…"
    assert first_sentence("", 100) == ""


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
    pool = SimpleNamespace(instructions={"crm": "Customers and deals. Use it for accounts."})
    c = McpToolCatalog(pool=pool, store=store, clock=lambda: clock[0])  # type: ignore[arg-type]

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
    assert store.rows["crm"].instructions == "Customers and deals. Use it for accounts."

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


async def test_a_new_description_reaches_a_running_chat(make_app, mcp_url):
    Seen.calls.clear()
    async with running(make_app(models={"seen": Seen()})) as (api, _):
        r = await api.post(
            "/api/admin/mcp-servers", {"name": "tickets", "url": mcp_url, "description": "Old"}
        )
        assert r.status_code == 201, r.text
        agent = {
            "name": "helper",
            "model": "seen",
            "toolsets": "on",
            "tools": {"mcp": [{"server": "tickets"}]},
        }
        assert (await api.post("/api/admin/agents", agent)).status_code == 201
        r = await api.post("/api/v1/threads", {"agent": "helper", "message": "hi"})
        thread_id = r.json()["thread"]["id"]
        events = await api.events(thread_id, run_ended)
        assert "- tickets: Old" in Seen.calls[-1][1]

        r = await api.put(
            "/api/admin/mcp-servers/tickets", {"name": "tickets", "url": mcp_url, "description": "New"}
        )
        assert r.status_code == 200, r.text
        await api.post(f"/api/v1/threads/{thread_id}/runs", {"message": "again"})
        await api.events(thread_id, run_ended, since=str(events[-1]["seq"]))
        assert "- tickets: New" in Seen.calls[-1][1]
