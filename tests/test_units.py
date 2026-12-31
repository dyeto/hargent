"""Unit tests: event cursors and bus, inbox resume mapping, approval rules."""

from __future__ import annotations

import asyncio

import pytest

from hargent import Agent
from hargent.auth.policy import DefaultPolicy
from hargent.domain.ids import utcnow
from hargent.domain.models import Event, InboxItem
from hargent.domain.tools import ToolInfo
from hargent.events.bus import InMemoryEventBus
from hargent.events.envelope import channel_of, parse_cursor
from hargent.inbox.service import resume_map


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


def testresume_map_orders_actions_and_rejects_cancelled():
    items = [
        item("i1", 1, None),
        item("i1", 0, {"type": "approve"}),
        item("q", 0, {"type": "respond", "value": "blue"}, kind="question"),
    ]
    assert resume_map(items) == {
        "i1": {"decisions": [{"type": "approve"}, {"type": "reject"}]},
        "q": "blue",
    }
    per_call = [item("p", 0, {"type": "approve"}, mode="per_call")]
    assert resume_map(per_call) == {"p": {"type": "approve"}}


def test_approval_rules_default_and_explicit():
    def mcp(name: str, tags: list[str], approval: bool | None = None) -> ToolInfo:
        return ToolInfo(name=f"s__{name}", source="mcp", server="s", tags=tags, approval=approval)

    policy = DefaultPolicy()
    catalog = [
        mcp("read", ["@read_only"]),
        mcp("write", ["@write"]),
        mcp("unknown", ["@write", "@destructive"]),
        ToolInfo(name="get_rate", source="code"),
        ToolInfo(name="write_file", source="builtin"),
    ]
    assert set(policy.interrupt_on(catalog)) == {"s__write", "s__unknown"}
    explicit = [mcp("read", ["@read_only"], True), mcp("write", ["@write"], False)]
    assert set(policy.interrupt_on(explicit)) == {"s__read"}
    assert policy.interrupt_on([ToolInfo(name="get_rate", source="code", approval=True)]).keys() == {
        "get_rate"
    }

    rules = DefaultPolicy(["builtin:write_*", "code:create_*", "mcp:s:read"])
    catalog.append(ToolInfo(name="create_invoice", source="code"))
    assert set(rules.interrupt_on(catalog)) == {"write_file", "create_invoice", "s__read"}
    label = policy.interrupt_on([mcp("write", ["@write"])])["s__write"]["description"]
    assert label == "s: write"


def started(h):
    """The app's startup and shutdown, without serving."""
    return h.app.router.lifespan_context(h.app)


async def test_startup_fails_on_a_model_it_cannot_build(make_app):
    h = make_app([Agent(name="assistant", model="nosuchprovider:some-model")])
    with pytest.raises(RuntimeError, match="Agent 'assistant' cannot use model 'nosuchprovider:some-model'"):
        async with started(h):
            pass


@pytest.mark.sqlite_only  # a fresh SQLite file
async def test_startup_without_auto_migrate_needs_an_upgraded_database(make_app, tmp_path):
    from hargent.commands import db_upgrade
    from hargent.config.settings import Settings

    settings = Settings(data_dir=tmp_path / "fresh", auto_migrate=False, _env_file=None)
    with pytest.raises(RuntimeError, match="hargent db upgrade"):
        async with started(make_app(settings=settings)):
            pass
    await db_upgrade(settings)
    async with started(make_app(settings=settings)):
        pass


@pytest.mark.sqlite_only  # the key file of the SQLite setup
async def test_generated_secret_key_is_reported(make_app, caplog):
    with caplog.at_level("WARNING", logger="hargent"):
        async with started(make_app()):
            pass
    assert "HARGENT_SECRET_KEY is not set" in caplog.text
