"""End to end over HTTP: real Hargent server, real MCP server, development model."""

from __future__ import annotations

import json

from tests.helpers import Api, run_ended


async def start(api: Api, text: str) -> tuple[str, list[dict]]:
    r = await api.post("/api/v1/threads", {"agent": "assistant", "message": text})
    assert r.status_code == 201, r.text
    thread_id = r.json()["thread"]["id"]
    return thread_id, await api.events(thread_id, run_ended)


async def send(api: Api, thread_id: str, text: str, since: int) -> list[dict]:
    r = await api.post(f"/api/v1/threads/{thread_id}/runs", {"message": text})
    assert r.status_code == 202, r.text
    return await api.events(thread_id, run_ended, since=str(since))


async def test_message_streams_and_is_stored(demo):
    api, _ = demo
    thread_id, events = await start(api, "hello world")
    types = [e["type"] for e in events]
    assert types[:3] == ["run.created", "message.completed", "run.started"]
    assert types[-1] == "run.completed"
    assert "message.delta" in types

    durable = [e for e in events if e["sub"] == 0]
    assert [e["seq"] for e in durable] == list(range(1, len(durable) + 1))
    deltas = [e for e in events if e["type"] == "message.delta"]
    assert all(d["sub"] > 0 for d in deltas)
    assert "".join(d["data"]["delta"] for d in deltas) == "Echo: hello world"

    user_event = events[1]["data"]["message"]
    history = (await api.get(f"/api/v1/threads/{thread_id}/messages")).json()["messages"]
    assert [(m["role"], m["content"]) for m in history] == [
        ("user", "hello world"),
        ("assistant", "Echo: hello world"),
    ]
    assert history[0]["id"] == user_event["id"]

    thread = (await api.get(f"/api/v1/threads/{thread_id}")).json()["thread"]
    assert thread["title"] == "hello world"
    assert thread["status"] == "idle"


async def test_read_only_tool_runs_without_approval(demo):
    api, _ = demo
    _, events = await start(api, "/tool demo__get_time")
    types = [e["type"] for e in events]
    assert "inbox.created" not in types
    assert "tool.started" in types and "tool.completed" in types
    assert types[-1] == "run.completed"


async def test_write_tool_needs_approval_then_runs(demo):
    api, _ = demo
    thread_id, events = await start(api, '/tool demo__create_ticket {"title": "VPN down"}')
    assert events[-1]["type"] == "run.interrupted"
    created = [e for e in events if e["type"] == "inbox.created"]
    assert len(created) == 1
    item = created[0]["data"]
    assert item["kind"] == "tool_approval"
    assert item["action"] == {"name": "demo__create_ticket", "args": {"title": "VPN down"}}
    assert item["allowed_decisions"] == ["approve", "edit", "reject", "respond"]
    assert item["tool_call_id"]
    assert item["metadata"] == {"server": "demo", "tool": "create_ticket"}

    detail = (await api.get(f"/api/v1/threads/{thread_id}")).json()
    assert detail["thread"]["status"] == "interrupted"
    assert [i["item_id"] for i in detail["inbox"]] == [item["item_id"]]
    assert [i["item_id"] for i in (await api.get("/api/v1/inbox")).json()["items"]] == [item["item_id"]]

    blocked = await api.post(f"/api/v1/threads/{thread_id}/runs", {"message": "hi"})
    assert blocked.status_code == 409
    assert blocked.json()["error"]["code"] == "thread_interrupted"

    last = events[-1]["seq"]
    r = await api.post(f"/api/v1/threads/{thread_id}/inbox/{item['item_id']}", {"type": "approve"})
    assert r.status_code == 200 and r.json()["resumed_run"]["parent_run_id"] == events[0]["run_id"]
    events = await api.events(thread_id, run_ended, since=str(last))
    types = [e["type"] for e in events]
    assert types[0] == "inbox.resolved"
    assert types[-1] == "run.completed"
    done = next(e for e in events if e["type"] == "tool.completed")
    assert json.loads(done["data"]["message"]["content"])["title"] == "VPN down"

    again = await api.post(f"/api/v1/threads/{thread_id}/inbox/{item['item_id']}", {"type": "approve"})
    assert again.status_code == 409


async def test_edit_decision_changes_arguments(demo):
    api, _ = demo
    thread_id, events = await start(api, '/tool demo__create_ticket {"title": "typo"}')
    item = next(e for e in events if e["type"] == "inbox.created")["data"]
    last = events[-1]["seq"]
    r = await api.post(
        f"/api/v1/threads/{thread_id}/inbox",
        {"answers": [{"item_id": item["item_id"], "type": "edit", "args": {"title": "Fixed"}}]},
    )
    assert r.status_code == 200, r.text
    events = await api.events(thread_id, run_ended, since=str(last))
    done = next(e for e in events if e["type"] == "tool.completed")
    content = done["data"]["message"]["content"]
    assert '"title": "Fixed"' in content  # the result is prefixed with a reviewer-edit notice
    assert '"title": "typo"' not in content


async def test_reject_decision_skips_the_tool(demo):
    api, _ = demo
    thread_id, events = await start(api, '/tool demo__create_ticket {"title": "nope"}')
    item = next(e for e in events if e["type"] == "inbox.created")["data"]
    last = events[-1]["seq"]
    await api.post(
        f"/api/v1/threads/{thread_id}/inbox/{item['item_id']}", {"type": "reject", "message": "No."}
    )
    events = await api.events(thread_id, run_ended, since=str(last))
    assert "tool.started" not in [e["type"] for e in events]
    assert events[-1]["type"] == "run.completed"

    _, listed = await start(api, "/tool demo__list_tickets")
    result = next(e for e in listed if e["type"] == "tool.completed")["data"]["message"]["content"]
    assert "nope" not in result


async def test_decision_not_allowed_and_invalid_edit(demo):
    api, _ = demo
    thread_id, events = await start(api, '/tool demo__create_ticket {"title": "x"}')
    item = next(e for e in events if e["type"] == "inbox.created")["data"]
    r = await api.post(f"/api/v1/threads/{thread_id}/inbox/{item['item_id']}", {"type": "explode"})
    assert r.status_code == 400 and r.json()["error"]["code"] == "decision_not_allowed"
    r = await api.post(f"/api/v1/threads/{thread_id}/inbox/{item['item_id']}", {"type": "edit"})
    assert r.status_code == 400 and r.json()["error"]["code"] == "invalid_decision"


async def test_cancel_inbox_lets_the_conversation_continue(demo):
    api, _ = demo
    thread_id, events = await start(api, '/tool demo__create_ticket {"title": "later"}')
    assert (await api.post(f"/api/v1/threads/{thread_id}/inbox/cancel")).status_code == 200
    events = await send(api, thread_id, "carry on", since=events[-1]["seq"])
    assert events[-1]["type"] == "run.completed"
    texts = [e["data"]["message"]["content"] for e in events if e["type"] == "message.completed"]
    assert "Echo: carry on" in texts


async def test_tool_error_is_reported(demo):
    api, _ = demo
    thread_id, events = await start(api, '/tool demo__fail {"message": "kaput"}')
    item = next(e for e in events if e["type"] == "inbox.created")["data"]
    last = events[-1]["seq"]
    await api.post(f"/api/v1/threads/{thread_id}/inbox/{item['item_id']}", {"type": "approve"})
    events = await api.events(thread_id, run_ended, since=str(last))
    failed = next(e for e in events if e["type"] == "tool.failed")
    assert "kaput" in failed["data"]["message"]["content"]
    assert events[-1]["type"] == "run.completed"


async def test_replay_from_cursor(demo):
    api, _ = demo
    thread_id, events = await start(api, "one two three")
    cut = events[3]  # message.started
    replay = await api.events(thread_id, run_ended, since=str(cut["seq"]))
    assert [e["id"] for e in replay] == [e["id"] for e in events[4:]]

    delta = next(e for e in events if e["type"] == "message.delta")
    replay = await api.events(thread_id, run_ended, since=f"{delta['seq']}.{delta['sub']}")
    assert replay[0]["seq"] == delta["seq"] + 1

    only = await api.events(thread_id, lambda e: e["type"] == "run.completed", channels="lifecycle")
    assert {e["type"].split(".")[0] for e in only} <= {"run", "thread"}


async def test_thread_crud_and_upgrade(demo):
    api, _ = demo
    thread_id, _ = await start(api, "hi")
    r = await api.patch(f"/api/v1/threads/{thread_id}", {"title": "Renamed"})
    assert r.json()["thread"]["title"] == "Renamed"
    r = await api.post(f"/api/v1/threads/{thread_id}/upgrade")
    assert r.status_code == 200 and r.json()["thread"]["agent_version"] == 1
    runs = (await api.get(f"/api/v1/threads/{thread_id}/runs")).json()["runs"]
    assert len(runs) == 1 and runs[0]["status"] == "completed"
    assert runs[0]["usage"] is None  # chat.show_usage is empty by default
    assert (await api.delete(f"/api/v1/threads/{thread_id}")).status_code == 204
    assert (await api.get(f"/api/v1/threads/{thread_id}")).status_code == 404
