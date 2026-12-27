"""`ask_user`: the model asks the user a question, the run waits, the answer resumes it."""

from __future__ import annotations

import json

from langchain.agents import create_agent

from hargent import Agent, LangGraphAgent
from hargent.agents import LangGraphDeps
from hargent.domain.agent import HumanInTheLoop
from tests.conftest import running
from tests.helpers import run_ended

ASK = "/tool ask_user " + json.dumps({"question": "Which team?", "options": ["Support", "Billing"]})


async def start(api, agent: str, text: str) -> tuple[str, list[dict]]:
    r = await api.post("/api/v1/threads", {"agent": agent, "message": text})
    assert r.status_code == 201, r.text
    thread_id = r.json()["thread"]["id"]
    return thread_id, await api.events(thread_id, run_ended)


async def test_question_with_options_and_the_answer(make_app):
    agents = [Agent(name="a", human_in_the_loop=HumanInTheLoop(ask_user=True))]
    async with running(make_app(agents)) as (api, _):
        tools = (await api.get("/api/v1/agents/a/tools")).json()["tools"]
        assert {"name": "ask_user", "title": "Ask a question"}.items() <= next(
            t for t in tools if t["name"] == "ask_user"
        ).items()

        thread_id, events = await start(api, "a", ASK)
        assert events[-1]["type"] == "run.interrupted"  # waits for the user, no approval asked
        item = next(e for e in events if e["type"] == "inbox.created")["data"]
        assert (item["kind"], item["message"], item["options"]) == (
            "question",
            "Which team?",
            ["Support", "Billing"],
        )
        inbox = (await api.get("/api/v1/inbox")).json()["items"]
        assert inbox[0]["options"] == ["Support", "Billing"]

        r = await api.post(
            f"/api/v1/threads/{thread_id}/inbox/{item['item_id']}", {"type": "respond", "value": "Billing"}
        )
        assert r.status_code == 200, r.text
        events = await api.events(thread_id, run_ended, since=str(events[-1]["seq"]))
        assert events[-1]["type"] == "run.completed"
        result = next(e for e in events if e["type"] == "tool.completed")["data"]["message"]
        assert result["content"] == "Billing"
        answer = [e for e in events if e["type"] == "message.completed"][-1]["data"]["message"]["content"]
        assert "Billing" in answer


async def test_off_by_default(make_app):
    async with running(make_app([Agent(name="a")])) as (api, _):
        tools = (await api.get("/api/v1/agents/a/tools")).json()["tools"]
        assert "ask_user" not in [t["name"] for t in tools]


async def test_create_agent_graph_gets_ask_user(make_app):
    def graph(deps: LangGraphDeps):
        return create_agent(deps.model, deps.tools, middleware=deps.middleware)

    agent = LangGraphAgent(name="g", graph=graph, human_in_the_loop=HumanInTheLoop(ask_user=True))
    async with running(make_app([agent])) as (api, _):
        _, events = await start(api, "g", ASK)
        assert events[-1]["type"] == "run.interrupted"
        item = next(e for e in events if e["type"] == "inbox.created")["data"]
        assert item["options"] == ["Support", "Billing"]
