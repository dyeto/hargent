"""Unit tests: event cursors and bus, inbox resume mapping, approval rules."""

from __future__ import annotations

import asyncio

from hargent.auth.policy import DefaultPolicy
from hargent.domain.agent import AgentSpec, McpToolsRef, ToolsSpec
from hargent.domain.ids import utcnow
from hargent.domain.mcp import McpToolSchema
from hargent.domain.models import Event, InboxItem
from hargent.events.bus import InMemoryEventBus
from hargent.events.envelope import channel_of, parse_cursor
from hargent.inbox.service import _resume_map


def ev(seq: int, sub: int = 0, type: str = "run.started") -> Event:
    return Event(id=f"{seq}.{sub}", thread_id="t", seq=seq, sub=sub, type=type, ts=utcnow())


def test_parse_cursor_and_channels():
    assert parse_cursor("42") == (42, 0)
    assert parse_cursor("42.3") == (42, 3)
    assert parse_cursor("x") is None and parse_cursor(None) is None
    assert channel_of("message.delta") == "messages"
    assert channel_of("inbox.created") == "inbox"
    assert channel_of("custom.progress") == "custom"


async def test_bus_replays_buffer_then_live_without_gaps_or_duplicates():
    bus = InMemoryEventBus()
    for e in (ev(1), ev(1, 1, "message.delta"), ev(2)):
        await bus.publish("t", e)
    seen: list[str] = []

    async def consume() -> None:
        async for e in bus.subscribe("t", (1, 0), None):
            seen.append(e.id)
            if e.id == "3.0":
                return

    task = asyncio.create_task(consume())
    await asyncio.sleep(0.01)
    await bus.publish("t", ev(2))  # duplicate cursor: skipped
    await bus.publish("t", ev(3))
    await asyncio.wait_for(task, 1)
    assert seen == ["1.1", "2.0", "3.0"]
    assert [e.id for e in await bus.recent("t", (1, 1))] == ["2.0", "2.0", "3.0"]


def item(
    interrupt_id: str, index: int, response: dict | None, kind: str = "tool_approval", **payload
) -> InboxItem:
    return InboxItem(
        id=f"{interrupt_id}-{index}",
        tenant_id="d",
        thread_id="t",
        run_id="r",
        interrupt_id=interrupt_id,
        action_index=index,
        kind=kind,
        payload=payload,
        allowed_decisions=["approve"],
        status="resolved",
        response=response,
        created_at=utcnow(),
    )


def test_resume_map_orders_actions_and_rejects_cancelled():
    items = [
        item("i1", 1, None),
        item("i1", 0, {"type": "approve"}),
        item("q", 0, {"type": "respond", "value": "blue"}, kind="question"),
    ]
    assert _resume_map(items) == {
        "i1": {"decisions": [{"type": "approve"}, {"type": "reject"}]},
        "q": "blue",
    }
    per_call = [item("p", 0, {"type": "approve"}, mode="per_call")]
    assert _resume_map(per_call) == {"p": {"type": "approve"}}


def test_approval_rules_default_and_explicit():
    tools = [
        McpToolSchema(server="s", name="read", annotations={"readOnlyHint": True}),
        McpToolSchema(
            server="s", name="write", annotations={"readOnlyHint": False, "destructiveHint": False}
        ),
        McpToolSchema(server="s", name="unknown"),
    ]
    policy = DefaultPolicy()
    default = AgentSpec(tools=ToolsSpec(mcp=[McpToolsRef(server="s")]))
    assert set(policy.interrupt_on(default, tools)) == {"s__write", "s__unknown"}
    explicit = AgentSpec(tools=ToolsSpec(mcp=[McpToolsRef(server="s", approval=["read"])]))
    assert set(policy.interrupt_on(explicit, tools)) == {"s__read"}
    none = AgentSpec(tools=ToolsSpec(mcp=[McpToolsRef(server="s", approval=[])]))
    assert policy.interrupt_on(none, tools) == {}
