"""Groups and agent access: every user, or only chosen groups and users; admins use every agent."""

from __future__ import annotations

from hargent import Agent
from tests.conftest import running
from tests.helpers import Api, signed_in


async def sign_in(api: Api, email: str) -> tuple[Api, str]:
    return await signed_in(api, email, "user-password-1", email.split("@")[0])


async def agent_names(api: Api) -> list[str]:
    return [a["name"] for a in (await api.get("/api/v1/agents")).json()["agents"]]


async def test_agent_access(make_app):
    h = make_app([Agent(name="general"), Agent(name="finance"), Agent(name="hr")])
    async with running(h) as (api, _):
        ann, ann_id = await sign_in(api, "ann@example.com")
        bob, bob_id = await sign_in(api, "bob@example.com")

        # Groups: made by hand; Users shows each user's groups.
        r = await api.post(
            "/api/admin/groups", {"name": "Finance", "description": "Money", "members": [ann_id]}
        )
        assert r.status_code == 201, r.text
        finance = r.json()["group"]
        assert (await api.post("/api/admin/groups", {"name": "Finance"})).json()["error"][
            "code"
        ] == "group_name_taken"
        users = {u["email"]: u for u in (await api.get("/api/admin/users")).json()["users"]}
        assert users["ann@example.com"]["groups"] == [{"id": finance["id"], "name": "Finance"}]
        assert users["bob@example.com"]["groups"] == []

        # Search, for the pickers: by email or name, and by group name or description, case ignored.
        found = (await api.get("/api/admin/users", params={"q": "ANN", "limit": 5})).json()["users"]
        assert [u["email"] for u in found] == ["ann@example.com"]
        assert (
            len((await api.get("/api/admin/users", params={"q": "example", "limit": 2})).json()["users"]) == 2
        )
        assert (await api.get("/api/admin/users", params={"q": "%"})).json()["users"] == []
        assert [
            g["name"] for g in (await api.get("/api/admin/groups", params={"q": "mon"})).json()["groups"]
        ] == ["Finance"]
        detail = (await api.get(f"/api/admin/groups/{finance['id']}")).json()["group"]
        assert detail["members"] == [{"id": ann_id, "name": "ann", "email": "ann@example.com"}]

        # Everyone by default.
        assert await agent_names(bob) == ["general", "finance", "hr"]

        # Only a group, or only a user (agents declared in code too).
        r = await api.put("/api/admin/agents/finance/access", {"everyone": False, "groups": [finance["id"]]})
        assert r.json()["agent"]["access"] == {"everyone": False, "groups": [finance["id"]], "users": []}
        await api.put("/api/admin/agents/hr/access", {"everyone": False, "users": [bob_id]})
        assert (await api.get("/api/admin/agents/hr/access")).json()["access"] == {
            "everyone": False,
            "groups": [],
            "users": [{"id": bob_id, "name": "bob", "email": "bob@example.com"}],
        }
        assert await agent_names(ann) == ["general", "finance"]
        assert await agent_names(bob) == ["general", "hr"]
        assert await agent_names(api) == ["general", "finance", "hr"]  # admins use every agent

        r = await bob.post("/api/v1/threads", {"agent": "finance", "message": "hi"})
        assert r.status_code == 403 and r.json()["error"]["code"] == "agent_forbidden"
        assert (await ann.post("/api/v1/threads", {"agent": "finance"})).status_code == 201

        # Leaving the group closes the agent, also in a conversation already started.
        thread = (await ann.post("/api/v1/threads", {"agent": "finance"})).json()["thread"]
        await api.put(f"/api/admin/groups/{finance['id']}", {"name": "Finance", "members": [bob_id]})
        assert await agent_names(ann) == ["general"]
        r = await ann.post(f"/api/v1/threads/{thread['id']}/runs", {"message": "still there?"})
        assert r.status_code == 403
        assert await agent_names(bob) == ["general", "finance", "hr"]

        # "Only" needs someone; a group in an agent's access cannot be deleted (the agent would open to
        # everyone) until it leaves that access.
        r = await api.put("/api/admin/agents/general/access", {"everyone": False})
        assert r.json()["error"]["code"] == "access_empty"
        r = await api.delete(f"/api/admin/groups/{finance['id']}")
        assert r.status_code == 409 and r.json()["error"]["details"] == {"agents": ["finance"]}
        assert "finance" in r.json()["error"]["message"]
        await api.put("/api/admin/agents/finance/access", {"everyone": True})
        assert (await api.delete(f"/api/admin/groups/{finance['id']}")).status_code == 204
        await api.put("/api/admin/agents/hr/access", {"everyone": True})
        assert await agent_names(ann) == ["general", "finance", "hr"]

        # Access lasts across restarts.
        await api.put("/api/admin/agents/hr/access", {"everyone": False, "users": [bob_id]})
        await ann.client.aclose()
        await bob.client.aclose()

    again = make_app([Agent(name="general"), Agent(name="finance"), Agent(name="hr")], settings=h.settings)
    async with running(again, setup=False) as (api2, _):
        await api2.post("/auth/local/login", {"email": "ann@example.com", "password": "user-password-1"})
        assert await agent_names(api2) == ["general", "finance"]
