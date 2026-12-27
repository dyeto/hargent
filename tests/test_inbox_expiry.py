"""Pending approvals and questions expire: the run goes on as if rejected or left unanswered."""

from __future__ import annotations

import json

from hargent import Agent, HumanInTheLoop, McpServer
from hargent.config.settings import Settings
from hargent.tools import mcp_tools
from tests.conftest import running
from tests.helpers import run_ended


def settings(tmp_path, expiry: float = 0) -> Settings:
    return Settings(data_dir=tmp_path / "data", default_model="fake", inbox_expiry_s=expiry, _env_file=None)


async def interrupted(api, text: str) -> tuple[str, list[dict]]:
    r = await api.post("/api/v1/threads", {"agent": "a", "message": text})
    thread_id = r.json()["thread"]["id"]
    events = await api.events(thread_id, run_ended)
    assert events[-1]["type"] == "run.interrupted", events[-1]
    return thread_id, events


def agent(mcp_url):
    return Agent(name="a", tools=[mcp_tools("demo")], human_in_the_loop=HumanInTheLoop(ask_user=True))


async def test_expired_approval_rejects_and_the_run_goes_on(make_app, mcp_url, tmp_path):
    h = make_app(
        [agent(mcp_url)], mcp_servers=[McpServer(name="demo", url=mcp_url)], settings=settings(tmp_path, 0.4)
    )
    async with running(h) as (api, _):
        thread_id, events = await interrupted(api, '/tool demo__create_ticket {"title": "VPN down"}')
        item = next(e for e in events if e["type"] == "inbox.created")["data"]
        assert item["expires_at"] is not None

        events = await api.events(thread_id, run_ended, since=str(events[-1]["seq"]))
        types = [e["type"] for e in events]
        assert "inbox.expired" in types and events[-1]["type"] == "run.completed"
        result = next(e for e in events if e["type"] in ("tool.completed", "tool.failed"))["data"]["message"]
        assert "expired" in result["content"]
        assert (await api.get("/api/v1/inbox")).json()["items"] == []
        thread = (await api.get(f"/api/v1/threads/{thread_id}")).json()["thread"]
        assert thread["status"] == "idle"


async def test_expired_question_gets_no_answer(make_app, mcp_url, tmp_path):
    h = make_app(
        [agent(mcp_url)], mcp_servers=[McpServer(name="demo", url=mcp_url)], settings=settings(tmp_path, 0.4)
    )
    async with running(h) as (api, _):
        ask = "/tool ask_user " + json.dumps({"question": "Which team?"})
        thread_id, events = await interrupted(api, ask)
        events = await api.events(thread_id, run_ended, since=str(events[-1]["seq"]))
        assert events[-1]["type"] == "run.completed"
        result = next(e for e in events if e["type"] == "tool.completed")["data"]["message"]
        assert result["content"] == "(No answer: the question expired.)"


async def test_no_expiry_by_default(make_app, mcp_url, tmp_path):
    h = make_app(
        [agent(mcp_url)], mcp_servers=[McpServer(name="demo", url=mcp_url)], settings=settings(tmp_path)
    )
    async with running(h) as (api, _):
        _, events = await interrupted(api, '/tool demo__create_ticket {"title": "VPN down"}')
        item = next(e for e in events if e["type"] == "inbox.created")["data"]
        assert item["expires_at"] is None
