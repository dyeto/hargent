"""Chat UX backend: generated titles, regenerate, feedback, tool display info."""

from __future__ import annotations

import asyncio
from typing import ClassVar

import pytest
from langchain_core.messages import AIMessage, BaseMessage, SystemMessage

from hargent import Agent, ChatSettings, McpServer
from hargent.domain.usage import MERMAID_PROMPT
from hargent.events.messages import text_of
from hargent.testing.models import EchoChatModel, ScriptedChatModel
from hargent.tools import code_tools, mcp_tools
from tests.conftest import running
from tests.helpers import run_ended


class TitleEcho(EchoChatModel):
    generates_titles: ClassVar[bool] = True

    def _respond(self, messages: list[BaseMessage]) -> AIMessage:
        if isinstance(messages[0], SystemMessage) and "short title" in str(messages[0].content):
            assert len(messages) == 2  # instruction + first user message only
            return AIMessage(content='"Lisbon trip in May"')
        return super()._respond(messages)


async def wait_title(api, thread_id: str, expected: str) -> None:
    for _ in range(50):
        if (await api.get(f"/api/v1/threads/{thread_id}")).json()["thread"]["title"] == expected:
            return
        await asyncio.sleep(0.05)
    raise AssertionError(f"title never became {expected!r}")


async def test_title_generated_from_first_message(make_app):
    h = make_app([Agent(name="assistant", model="titled")], models={"titled": TitleEcho()})
    async with running(h) as (api, _):
        r = await api.post(
            "/api/v1/threads", {"agent": "assistant", "message": "Plan a trip to Lisbon in May"}
        )
        thread_id = r.json()["thread"]["id"]
        await api.events(thread_id, run_ended)
        await wait_title(api, thread_id, "Lisbon trip in May")
        events = await api.events(thread_id, lambda e: e["type"] == "thread.updated")
        assert events[-1]["data"] == {"title": "Lisbon trip in May"}


async def test_title_falls_back_to_first_line(make_app):
    async with running(make_app()) as (api, _):
        r = await api.post("/api/v1/threads", {"agent": "assistant", "message": "hello\nworld"})
        thread_id = r.json()["thread"]["id"]
        await api.events(thread_id, run_ended)
        await wait_title(api, thread_id, "hello world")


async def test_regenerate_replaces_the_last_answer(make_app):
    model = ScriptedChatModel(script=[AIMessage(content="first answer"), AIMessage(content="second answer")])
    async with running(make_app([Agent(name="assistant", model="s")], models={"s": model})) as (api, _):
        r = await api.post("/api/v1/threads", {"agent": "assistant", "message": "question"})
        thread_id = r.json()["thread"]["id"]
        events = await api.events(thread_id, run_ended)
        r = await api.post(f"/api/v1/threads/{thread_id}/regenerate", {})
        assert r.status_code == 202, r.text
        events = await api.events(thread_id, run_ended, since=str(events[-1]["seq"]))
        created = next(e for e in events if e["type"] == "run.created")
        assert created["data"]["regenerate"]["message_id"].startswith("msg_")
        assert events[-1]["type"] == "run.completed"
        history = (await api.get(f"/api/v1/threads/{thread_id}/messages")).json()["messages"]
        assert [(m["role"], m["content"]) for m in history] == [
            ("user", "question"),
            ("assistant", "second answer"),
        ]

        r = await api.post("/api/v1/threads", {"agent": "assistant"})
        empty = await api.post(f"/api/v1/threads/{r.json()['thread']['id']}/regenerate", {})
        assert empty.status_code == 409


async def test_feedback_per_message(make_app):
    async with running(make_app()) as (api, _):
        r = await api.post("/api/v1/threads", {"agent": "assistant", "message": "hi"})
        thread_id = r.json()["thread"]["id"]
        await api.events(thread_id, run_ended)
        answer = (await api.get(f"/api/v1/threads/{thread_id}/messages")).json()["messages"][-1]
        url = f"/api/v1/threads/{thread_id}/messages/{answer['id']}/feedback"
        assert (await api.post(url, {"rating": "up"})).status_code == 200
        assert (await api.post(url, {"rating": "down", "comment": "wrong"})).status_code == 200
        feedback = (await api.get(f"/api/v1/threads/{thread_id}/messages")).json()["feedback"]
        assert feedback == {answer["id"]: "down"}
        await api.post(url, {"rating": None})
        assert (await api.get(f"/api/v1/threads/{thread_id}/messages")).json()["feedback"] == {}
        assert (await api.post(url, {"rating": "meh"})).status_code == 422


def get_rate(currency: str) -> float:
    """Current exchange rate to EUR."""
    return 1.0


async def test_agent_tools_display_info(make_app, mcp_url):
    agent = Agent(
        name="assistant",
        starters=["What time is it?"],
        tools=[mcp_tools("demo", include=["get_time"]), code_tools([get_rate])],
    )
    h = make_app([agent], mcp_servers=[McpServer(name="demo", url=mcp_url)])
    async with running(h) as (api, _):
        tools = (await api.get("/api/v1/agents/assistant/tools")).json()["tools"]
        by_name = {t["name"]: t for t in tools}
        assert by_name["demo__get_time"] == {
            "name": "demo__get_time",
            "title": "Get the time",
            "source": "mcp",
            "server": "demo",
        }
        assert by_name["get_rate"]["source"] == "code"
        assert by_name["read_file"]["source"] == "builtin"
        agents = (await api.get("/api/v1/agents")).json()["agents"]
        assert agents[0]["starters"] == ["What time is it?"]


@pytest.mark.parametrize("chat, told", [(None, True), (ChatSettings(mermaid=False), False)])
async def test_agents_are_told_the_chat_draws_mermaid(make_app, chat, told):
    prompts: list[str] = []

    def answer(messages: list[BaseMessage]) -> AIMessage:
        prompts.append(text_of(messages[0].content))
        return AIMessage(content="ok")

    model = ScriptedChatModel(script=[answer])
    h = make_app([Agent(name="a", model="m", instructions="Be brief.")], models={"m": model}, chat=chat)
    async with running(h) as (api, _):
        r = await api.post("/api/v1/threads", {"agent": "a", "message": "hi"})
        await api.events(r.json()["thread"]["id"], run_ended)
    assert prompts[0].startswith("Be brief.")
    assert (MERMAID_PROMPT in prompts[0]) is told
