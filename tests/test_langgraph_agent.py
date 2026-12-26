"""LangGraphAgent: a graph written by the user runs like a built-in agent (streaming, approvals,
questions, run context, model selection, history)."""

from __future__ import annotations

import json

from langchain.agents import create_agent
from langchain_core.messages import AIMessage
from langgraph.graph import END, START, MessagesState, StateGraph
from langgraph.prebuilt import ToolNode, tools_condition
from langgraph.runtime import Runtime
from langgraph.types import interrupt

from hargent import LangGraphAgent, McpServer
from hargent.agents import LangGraphDeps, RunContext
from hargent.testing.models import EchoChatModel
from hargent.tools import mcp_tools
from tests.conftest import running
from tests.helpers import run_ended


def hand_written(deps: LangGraphDeps) -> StateGraph:
    """Model ⇄ tools loop; `/ask` asks the user a question instead."""

    async def model(state: MessagesState, runtime: Runtime[RunContext]) -> dict:
        chat = await deps.chat_model(runtime.context)
        return {"messages": [await chat.bind_tools(deps.tools).ainvoke(state["messages"])]}

    def ask(state: MessagesState) -> dict:
        project = interrupt("Which project is this about?")
        return {"messages": [AIMessage(f"Project: {project}")]}

    def route(state: MessagesState) -> str:
        return "ask" if state["messages"][-1].content == "/ask" else "model"

    graph = StateGraph(MessagesState, context_schema=RunContext)
    graph.add_node("model", model)
    graph.add_node("tools", ToolNode(deps.tools))
    graph.add_node("ask", ask)
    graph.add_conditional_edges(START, route, ["ask", "model"])
    graph.add_conditional_edges("model", tools_condition, ["tools", END])
    graph.add_edge("tools", "model")
    graph.add_edge("ask", END)
    return graph


def demo_app(make_app, mcp_url, graph=hand_written):
    agent = LangGraphAgent(name="assistant", title="Custom", graph=graph, tools=[mcp_tools("demo")])
    return make_app([agent], mcp_servers=[McpServer(name="demo", url=mcp_url)])


async def start(api, text: str) -> tuple[str, list[dict]]:
    r = await api.post("/api/v1/threads", {"agent": "assistant", "message": text})
    assert r.status_code == 201, r.text
    thread_id = r.json()["thread"]["id"]
    return thread_id, await api.events(thread_id, run_ended)


async def answer(api, thread_id: str, events: list[dict], body: dict) -> list[dict]:
    item = next(e for e in events if e["type"] == "inbox.created")["data"]
    r = await api.post(f"/api/v1/threads/{thread_id}/inbox/{item['item_id']}", body)
    assert r.status_code == 200, r.text
    return await api.events(thread_id, run_ended, since=str(events[-1]["seq"]))


async def test_tools_stream_and_ask_for_approval(make_app, mcp_url):
    async with running(demo_app(make_app, mcp_url)) as (api, _):
        agent = (await api.get("/api/v1/agents")).json()["agents"][0]
        assert (agent["kind"], agent["title"]) == ("langgraph", "Custom")

        thread_id, events = await start(api, "/tool demo__get_time")
        assert events[-1]["type"] == "run.completed"
        assert any(e["type"] == "message.delta" for e in events)
        assert any(e["type"] == "tool.completed" for e in events)

        thread_id, events = await start(api, '/tool demo__create_ticket {"title": "VPN down"}')
        assert events[-1]["type"] == "run.interrupted"
        item = next(e for e in events if e["type"] == "inbox.created")["data"]
        assert item["kind"] == "tool_approval"
        assert item["action"] == {"name": "demo__create_ticket", "args": {"title": "VPN down"}}
        assert item["tool_call_id"]

        events = await answer(api, thread_id, events, {"type": "edit", "args": {"title": "VPN fixed"}})
        assert events[-1]["type"] == "run.completed"
        done = next(e for e in events if e["type"] == "tool.completed")
        assert json.loads(done["data"]["message"]["content"])["title"] == "VPN fixed"

        history = (await api.get(f"/api/v1/threads/{thread_id}/messages")).json()["messages"]
        assert [m["role"] for m in history] == ["user", "assistant", "tool", "assistant"]


async def test_rejected_tool_does_not_run(make_app, mcp_url):
    async with running(demo_app(make_app, mcp_url)) as (api, _):
        thread_id, events = await start(api, '/tool demo__create_ticket {"title": "VPN down"}')
        events = await answer(api, thread_id, events, {"type": "reject", "message": "Not now."})
        assert events[-1]["type"] == "run.completed"
        failed = next(e for e in events if e["type"] == "tool.failed")
        assert "Not now." in failed["data"]["message"]["content"]


async def test_question_from_the_graph(make_app, mcp_url):
    async with running(demo_app(make_app, mcp_url)) as (api, _):
        thread_id, events = await start(api, "/ask")
        assert events[-1]["type"] == "run.interrupted"
        item = next(e for e in events if e["type"] == "inbox.created")["data"]
        assert (item["kind"], item["message"]) == ("question", "Which project is this about?")

        events = await answer(api, thread_id, events, {"type": "respond", "value": "Apollo"})
        assert events[-1]["type"] == "run.completed"
        text = "".join(e["data"]["delta"] for e in events if e["type"] == "message.delta")
        assert text == "Project: Apollo"


async def test_nodes_get_the_run_context_and_model(make_app):
    models = {"small": EchoChatModel(), "large": EchoChatModel()}

    def graph(deps: LangGraphDeps) -> StateGraph:
        async def node(state: MessagesState, runtime: Runtime[RunContext]) -> dict:
            chat = await deps.chat_model(runtime.context)
            name = next(k for k, m in models.items() if m is chat)
            return {"messages": [AIMessage(f"{runtime.context.principal.id} {runtime.context.model} {name}")]}

        g = StateGraph(MessagesState)
        g.add_node("node", node)
        g.add_edge(START, "node")
        return g

    agent = LangGraphAgent(name="assistant", graph=graph, model="small", allowed_models=["large"])
    async with running(make_app([agent], models=models)) as (api, _):
        me = (await api.get("/api/v1/me")).json()["id"]
        r = await api.post("/api/v1/threads", {"agent": "assistant", "message": "hi", "model": "large"})
        thread_id = r.json()["thread"]["id"]
        events = await api.events(thread_id, run_ended)
        text = "".join(e["data"]["delta"] for e in events if e["type"] == "message.delta")
        assert text == f"{me} large large"


async def test_create_agent_graph_with_hargent_middleware(make_app, mcp_url):
    """A compiled graph without a checkpointer gets Hargent's, so approvals work."""

    def graph(deps: LangGraphDeps):
        return create_agent(deps.model, deps.tools, middleware=deps.middleware)

    async with running(demo_app(make_app, mcp_url, graph)) as (api, _):
        thread_id, events = await start(api, '/tool demo__create_ticket {"title": "VPN down"}')
        assert events[-1]["type"] == "run.interrupted"
        events = await answer(api, thread_id, events, {"type": "approve"})
        assert events[-1]["type"] == "run.completed"
        done = next(e for e in events if e["type"] == "tool.completed")
        assert json.loads(done["data"]["message"]["content"])["title"] == "VPN down"


async def test_graph_must_be_a_langgraph_graph(make_app):
    agent = LangGraphAgent(name="assistant", graph=lambda deps: "not a graph")
    async with running(make_app([agent])) as (api, _):
        _, events = await start(api, "hi")
        assert events[-1]["type"] == "run.failed"
        assert "must return a StateGraph or a compiled graph" in events[-1]["data"]["error"]
