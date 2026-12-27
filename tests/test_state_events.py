"""State events: the todo list, changed files and other state keys of a graph."""

from __future__ import annotations

import json
from typing import Annotated, TypedDict

from langchain_core.messages import AIMessage
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages

from hargent import Agent, LangGraphAgent
from tests.conftest import running
from tests.helpers import run_ended

TODOS = [{"content": "Find the logs", "status": "completed"}, {"content": "Fix VPN", "status": "in_progress"}]


async def start(api, agent: str, text: str) -> tuple[str, list[dict]]:
    r = await api.post("/api/v1/threads", {"agent": agent, "message": text})
    assert r.status_code == 201, r.text
    thread_id = r.json()["thread"]["id"]
    return thread_id, await api.events(thread_id, run_ended)


async def test_todos_and_files(make_app):
    async with running(make_app([Agent(name="a")])) as (api, _):
        write = {"file_path": "/notes.md", "content": "hello"}
        text = f"/tool write_todos {json.dumps({'todos': TODOS})} ; /tool write_file {json.dumps(write)}"
        thread_id, events = await start(api, "a", text)
        assert events[-1]["type"] == "run.completed"
        todos = next(e for e in events if e["type"] == "state.todos")["data"]["todos"]
        assert [t["status"] for t in todos] == ["completed", "in_progress"]
        files = next(e for e in events if e["type"] == "state.files")["data"]["files"]
        assert files == {"/notes.md": {"size": 5}}
        assert not any(e["type"] == "state.updated" for e in events)

        history = (await api.get(f"/api/v1/threads/{thread_id}/messages")).json()
        assert history["todos"][1]["content"] == "Fix VPN"


class Draft(TypedDict):
    messages: Annotated[list, add_messages]
    stage: str


def build(deps):
    graph = StateGraph(Draft)
    graph.add_node("work", lambda state: {"stage": "drafted", "messages": [AIMessage(content="Done")]})
    graph.add_edge(START, "work")
    graph.add_edge("work", END)
    return graph


async def test_other_state_keys_as_json_patch(make_app):
    async with running(make_app([LangGraphAgent(name="g", graph=build)])) as (api, _):
        _, events = await start(api, "g", "go")
        patch = next(e for e in events if e["type"] == "state.updated")["data"]["patch"]
        assert patch == [{"op": "replace", "path": "/stage", "value": "drafted"}]
