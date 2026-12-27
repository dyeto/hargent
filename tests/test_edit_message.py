"""Editing a user message restarts the conversation from it; later messages are removed."""

from __future__ import annotations

from hargent import Agent
from tests.conftest import running
from tests.helpers import run_ended


async def history(api, thread_id: str) -> list[tuple[str, str]]:
    messages = (await api.get(f"/api/v1/threads/{thread_id}/messages")).json()["messages"]
    return [(m["role"], m["content"]) for m in messages]


async def turn(api, thread_id: str, text: str, since: str) -> list[dict]:
    r = await api.post(f"/api/v1/threads/{thread_id}/runs", {"message": text})
    assert r.status_code == 202, r.text
    return await api.events(thread_id, run_ended, since=since)


async def test_edit_an_older_message(make_app):
    async with running(make_app([Agent(name="a")])) as (api, _):
        r = await api.post("/api/v1/threads", {"agent": "a", "message": "one"})
        thread_id = r.json()["thread"]["id"]
        events = await api.events(thread_id, run_ended)
        events = await turn(api, thread_id, "two", str(events[-1]["seq"]))
        messages = (await api.get(f"/api/v1/threads/{thread_id}/messages")).json()["messages"]
        first = messages[0]["id"]

        r = await api.post(f"/api/v1/threads/{thread_id}/messages/{first}/edit", {"content": "uno"})
        assert r.status_code == 202, r.text
        events = await api.events(thread_id, run_ended, since=str(events[-1]["seq"]))
        created = next(e for e in events if e["type"] == "run.created")
        assert created["data"]["edit"] == {"message_id": first}
        assert events[-1]["type"] == "run.completed"
        assert await history(api, thread_id) == [("user", "uno"), ("assistant", "Echo: uno")]

        # The last message can be edited too, and the conversation goes on from there.
        last = (await api.get(f"/api/v1/threads/{thread_id}/messages")).json()["messages"][0]["id"]
        events = await turn(api, thread_id, "dos", str(events[-1]["seq"]))
        messages = (await api.get(f"/api/v1/threads/{thread_id}/messages")).json()["messages"]
        r = await api.post(
            f"/api/v1/threads/{thread_id}/messages/{messages[2]['id']}/edit", {"content": "tres"}
        )
        assert r.status_code == 202, r.text
        await api.events(thread_id, run_ended, since=str(events[-1]["seq"]))
        assert await history(api, thread_id) == [
            ("user", "uno"),
            ("assistant", "Echo: uno"),
            ("user", "tres"),
            ("assistant", "Echo: tres"),
        ]
        assert messages[0]["id"] == last


async def test_edit_refused_for_unknown_or_assistant_messages(make_app):
    async with running(make_app([Agent(name="a")])) as (api, _):
        r = await api.post("/api/v1/threads", {"agent": "a", "message": "one"})
        thread_id = r.json()["thread"]["id"]
        await api.events(thread_id, run_ended)
        messages = (await api.get(f"/api/v1/threads/{thread_id}/messages")).json()["messages"]
        for message_id in ["nope", messages[1]["id"]]:
            r = await api.post(f"/api/v1/threads/{thread_id}/messages/{message_id}/edit", {"content": "x"})
            assert r.status_code == 404, r.text
