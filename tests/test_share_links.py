"""Chats shared by link: a read-only copy, updated or deleted by the user who shared it."""

from __future__ import annotations

import httpx

from hargent import Agent
from hargent.config.settings import Settings
from tests.conftest import running
from tests.helpers import Api, run_ended


async def ask(api: Api, text: str, thread_id: str | None = None) -> str:
    if thread_id is None:
        r = await api.post("/api/v1/threads", {"agent": "a", "message": text})
        thread_id = r.json()["thread"]["id"]
        await api.events(thread_id, run_ended)
        return thread_id
    since = (await api.get(f"/api/v1/threads/{thread_id}/messages")).json()["last_seq"]
    await api.post(f"/api/v1/threads/{thread_id}/runs", {"message": text})
    await api.events(thread_id, run_ended, since=str(since))
    return thread_id


def texts(share: dict) -> list[str]:
    return [m["content"] for m in share["messages"] if m["role"] == "user"]


async def other_user(api: Api, email: str) -> Api:
    password = "user-password-1"
    r = await api.post("/api/admin/users", {"email": email, "password": password})
    assert r.status_code == 201, r.text
    user = Api(httpx.AsyncClient(base_url=str(api.client.base_url), timeout=30))
    await user.post("/auth/local/login", {"email": email, "password": password})
    return user


async def test_share_links(make_app):
    async with running(make_app([Agent(name="a", title="Desk")])) as (api, _):
        bob = await other_user(api, "bob@example.com")
        thread = await ask(bob, "first question")
        assert (await bob.get(f"/api/v1/threads/{thread}/share")).json()["share"] is None

        shared = (await bob.put(f"/api/v1/threads/{thread}/share")).json()["share"]
        token = shared["token"]
        assert shared["thread_id"] == thread

        # Anyone signed in opens the copy; it does not follow the chat until it is updated.
        await ask(bob, "second question", thread)
        seen = (await api.get(f"/api/v1/shares/{token}")).json()["share"]
        assert texts(seen) == ["first question"]
        assert seen["agent"] == {"name": "a", "title": "Desk"} and "thread_id" not in seen
        assert all("usage" not in m for m in seen["messages"])
        again = (await bob.put(f"/api/v1/threads/{thread}/share")).json()["share"]
        assert again["token"] == token
        assert texts((await api.get(f"/api/v1/shares/{token}")).json()["share"]) == [
            "first question",
            "second question",
        ]

        # Signed-out visitors need HARGENT_PUBLIC_SHARE.
        async with httpx.AsyncClient(base_url=str(api.client.base_url)) as anonymous:
            assert (await anonymous.get(f"/api/v1/shares/{token}")).status_code == 401

        # Only the owner shares or unshares; Settings lists the owner's links.
        ann = await other_user(api, "ann@example.com")
        assert (await ann.put(f"/api/v1/threads/{thread}/share")).status_code == 404
        assert (await ann.delete(f"/api/v1/threads/{thread}/share")).status_code == 404
        assert [s["token"] for s in (await bob.get("/api/v1/shares")).json()["shares"]] == [token]
        assert (await ann.get("/api/v1/shares")).json()["shares"] == []

        assert (await bob.delete(f"/api/v1/threads/{thread}/share")).status_code == 204
        r = await api.get(f"/api/v1/shares/{token}")
        assert r.status_code == 404 and r.json()["error"]["code"] == "share_not_found"

        # Deleting the chat deletes its link.
        token = (await bob.put(f"/api/v1/threads/{thread}/share")).json()["share"]["token"]
        assert token != again["token"]
        await bob.delete(f"/api/v1/threads/{thread}")
        assert (await api.get(f"/api/v1/shares/{token}")).status_code == 404
        for client in (bob, ann):
            await client.client.aclose()


async def test_public_share(make_app, tmp_path):
    settings = Settings(data_dir=tmp_path, default_model="fake", public_share=True, _env_file=None)
    async with running(make_app([Agent(name="a")], settings=settings)) as (api, _):
        thread = await ask(api, "hello")
        token = (await api.put(f"/api/v1/threads/{thread}/share")).json()["share"]["token"]
        async with httpx.AsyncClient(base_url=str(api.client.base_url)) as anonymous:
            r = await anonymous.get(f"/api/v1/shares/{token}")
            assert r.status_code == 200 and texts(r.json()["share"]) == ["hello"]
