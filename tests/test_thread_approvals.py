""" "Allow for this thread": an approved tool runs without asking for the rest of the conversation."""

from __future__ import annotations

from datetime import UTC, datetime

from hargent import McpServer
from hargent.domain.models import Thread
from hargent.execution.approvals import ThreadApprovals
from tests.helpers import run_ended

TICKET = '/tool demo__create_ticket {"title": "VPN down"}'


async def send(api, text: str, thread_id: str | None = None, since: int = 0):
    if thread_id is None:
        thread_id = (await api.post("/api/v1/threads", {"agent": "assistant", "message": text})).json()[
            "thread"
        ]["id"]
    else:
        await api.post(f"/api/v1/threads/{thread_id}/runs", {"message": text})
    return thread_id, await api.events(thread_id, run_ended, since=str(since))


async def test_allow_for_this_thread(demo):
    api, _ = demo
    thread_id, events = await send(api, TICKET)
    item = next(e for e in events if e["type"] == "inbox.created")["data"]
    last = events[-1]["seq"]
    r = await api.post(
        f"/api/v1/threads/{thread_id}/inbox/{item['item_id']}", {"type": "approve", "allow_thread": True}
    )
    assert r.status_code == 200, r.text
    events = await api.events(thread_id, run_ended, since=str(last))
    assert events[-1]["type"] == "run.completed"
    thread = (await api.get(f"/api/v1/threads/{thread_id}")).json()["thread"]
    assert thread["allowed_tools"] == {"demo__create_ticket": "mcp:demo:1"}

    # The next call in this thread runs at once, in the same run.
    _, events = await send(api, TICKET, thread_id, events[-1]["seq"])
    types = [e["type"] for e in events]
    assert "inbox.created" not in types and "tool.completed" in types
    assert types[-1] == "run.completed" and len({e["run_id"] for e in events if e.get("run_id")}) == 1
    assert (await api.get("/api/v1/inbox")).json()["items"] == []

    # Another thread still asks.
    _, events = await send(api, TICKET)
    assert events[-1]["type"] == "run.interrupted"


def test_an_allowance_lapses_when_its_source_changes():
    servers = {"demo": McpServer(name="demo", url="http://localhost/mcp")}
    approvals = ThreadApprovals(servers.get)
    now = datetime.now(UTC)
    thread = Thread(
        id="t",
        tenant_id="d",
        agent_id="a",
        agent_version=1,
        owner_id="u",
        title="",
        status="idle",
        last_seq=0,
        archived=False,
        created_at=now,
        updated_at=now,
    )
    thread.allowed_tools = approvals.allow(thread, {"demo__create_ticket", "create_invoice"})
    assert thread.allowed_tools == {"demo__create_ticket": "mcp:demo:1", "create_invoice": "agent:1"}
    assert approvals.allowed(thread, "demo__create_ticket") and approvals.allowed(thread, "create_invoice")

    servers["demo"] = servers["demo"].model_copy(update={"version": 2})  # an admin edited the server
    assert not approvals.allowed(thread, "demo__create_ticket")
    assert approvals.allowed(thread, "create_invoice")
    upgraded = thread.model_copy(update={"agent_version": 2})  # the thread moved to a new agent version
    assert not approvals.allowed(upgraded, "create_invoice")
    assert approvals.allow(upgraded, {"other"}) == {"other": "agent:2"}  # lapsed entries are dropped
