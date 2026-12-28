"""Admin API: MCP servers, model providers, agents with versions and users, applied without restart."""

from __future__ import annotations

import httpx

from hargent import Agent, McpServer
from hargent.config.settings import Settings
from hargent.testing.servers import serve
from hargent.tools import mcp_tools
from tests.conftest import running
from tests.fake_openai import build_fake_openai
from tests.helpers import Api, run_ended

KEY = "sk-test-1234567890"


def app(make_app, mcp_url, **kwargs):
    return make_app(
        [Agent(name="assistant", tools=[mcp_tools("demo")])],
        mcp_servers=[McpServer(name="demo", url=mcp_url)],
        **kwargs,
    )


def agent_body(name="helper", **fields):
    return {"name": name, "title": "Helper", "tools": {"mcp": [{"server": "tickets"}]}, **fields}


async def chat(api, agent: str, text: str) -> tuple[str, list[dict]]:
    r = await api.post("/api/v1/threads", {"agent": agent, "message": text})
    assert r.status_code == 201, r.text
    thread_id = r.json()["thread"]["id"]
    return thread_id, await api.events(thread_id, run_ended)


async def send(api, thread_id: str, text: str) -> list[dict]:
    last = (await api.get(f"/api/v1/threads/{thread_id}")).json()["thread"]["last_seq"]
    r = await api.post(f"/api/v1/threads/{thread_id}/runs", {"message": text})
    assert r.status_code in (200, 201, 202), r.text
    return await api.events(thread_id, run_ended, since=str(last))


def error(r: httpx.Response) -> str:
    return r.json()["error"]["code"]


async def test_admin_only(make_app, mcp_url):
    async with running(app(make_app, mcp_url)) as (api, _):
        r = await api.post(
            "/api/admin/users", {"email": "bob@example.com", "password": "bob-password-1", "name": "Bob"}
        )
        assert r.status_code == 201, r.text
        async with httpx.AsyncClient(base_url=str(api.client.base_url)) as client:
            bob = Api(client)
            assert (await bob.get("/api/admin/agents")).status_code == 401
            await bob.post("/auth/local/login", {"email": "bob@example.com", "password": "bob-password-1"})
            new = {"current_password": "bob-password-1", "new_password": "bob-own-password"}
            assert (await bob.post("/api/v1/me/password", new)).status_code == 204
            r = await bob.get("/api/admin/agents")
            assert r.status_code == 403 and error(r) == "admin_required"


async def test_mcp_server_added_and_used_without_restart(make_app, mcp_url):
    async with running(app(make_app, mcp_url)) as (api, _):
        server = {"name": "tickets", "url": mcp_url, "headers": {"X-Token": "secret-token-1234"}}
        tools = (await api.post("/api/admin/mcp-servers/test", server)).json()["tools"]
        assert {"get_time", "create_ticket"} <= {t["name"] for t in tools}

        r = await api.post("/api/admin/mcp-servers", server)
        assert r.status_code == 201, r.text
        created = r.json()["server"]
        assert created["headers"] == {"X-Token": "••••1234"} and created["source"] == "admin"
        taken = await api.post("/api/admin/mcp-servers", {**server, "name": "demo"})
        assert taken.status_code == 409 and error(taken) == "name_taken"
        listed = {s["name"]: s for s in (await api.get("/api/admin/mcp-servers")).json()["servers"]}
        assert (listed["demo"]["source"], listed["demo"]["editable"]) == ("code", False)

        r = await api.post("/api/admin/agents", agent_body())
        assert r.status_code == 201, r.text
        assert "helper" in [a["name"] for a in (await api.get("/api/v1/agents")).json()["agents"]]
        _, events = await chat(api, "helper", "/tool tickets__get_time")
        assert events[-1]["type"] == "run.completed"

        # Server approval rules apply to agents that set none; the masked header keeps its value.
        r = await api.put(
            "/api/admin/mcp-servers/tickets",
            {**server, "headers": created["headers"], "approval": ["get_time"]},
        )
        assert r.status_code == 200 and r.json()["server"]["version"] == 2
        _, events = await chat(api, "helper", "/tool tickets__get_time")
        assert events[-1]["type"] == "run.interrupted"
        _, events = await chat(api, "helper", '/tool tickets__create_ticket {"title": "x"}')
        assert events[-1]["type"] == "run.completed"

        r = await api.delete("/api/admin/mcp-servers/tickets")
        assert r.status_code == 409 and error(r) == "in_use"


async def test_agent_versions_disable_delete_and_restart(make_app, mcp_url):
    async with running(app(make_app, mcp_url)) as (api, h):
        await api.post("/api/admin/mcp-servers", {"name": "tickets", "url": mcp_url})
        await api.post("/api/admin/agents", agent_body(instructions="First."))
        thread_id, _ = await chat(api, "helper", "hello")

        r = await api.put("/api/admin/agents/helper", agent_body(instructions="Second."))
        assert r.json()["agent"]["version"] == 2
        r = await api.put("/api/admin/agents/helper", agent_body(instructions="Second.", title="Renamed"))
        assert r.json()["agent"]["version"] == 2  # title is not versioned

        detail = (await api.get(f"/api/v1/threads/{thread_id}")).json()
        assert (detail["thread"]["agent_version"], detail["latest_agent_version"]) == (1, 2)
        events = await send(api, thread_id, "still on v1")
        assert events[-1]["type"] == "run.completed"
        r = await api.post(f"/api/v1/threads/{thread_id}/upgrade")
        assert r.json()["thread"]["agent_version"] == 2

        await api.put("/api/admin/agents/helper", agent_body(instructions="Second.", enabled=False))
        assert "helper" not in [a["name"] for a in (await api.get("/api/v1/agents")).json()["agents"]]
        r = await api.post("/api/v1/threads", {"agent": "helper", "message": "hi"})
        assert r.status_code == 403 and error(r) == "agent_disabled"
        assert (await send(api, thread_id, "existing threads keep working"))[-1]["type"] == "run.completed"

        r = await api.delete("/api/admin/agents/helper")
        assert r.status_code == 409 and error(r) == "agent_in_use"
        r = await api.put("/api/admin/agents/assistant", agent_body("assistant"))
        assert r.status_code == 409 and error(r) == "read_only"
        await api.post("/api/admin/agents", agent_body("spare"))
        assert (await api.delete("/api/admin/agents/spare")).status_code == 204

    async with running(app(make_app, mcp_url), setup=False) as (api, _):
        await api.post(
            "/auth/local/login", {"email": "admin@example.com", "password": "correct-horse-battery"}
        )
        agents = {a["name"]: a for a in (await api.get("/api/admin/agents")).json()["agents"]}
        assert (agents["helper"]["version"], agents["helper"]["enabled"]) == (2, False)
        assert (await send(api, thread_id, "after a restart"))[-1]["type"] == "run.completed"


async def test_model_provider_test_save_and_use(make_app, mcp_url):
    fake_app, requests = build_fake_openai()
    async with serve(fake_app) as base, running(app(make_app, mcp_url)) as (api, _):
        provider = {"name": "local", "base_url": f"{base}/v1", "api_key": KEY}
        assert (await api.post("/api/admin/models/test", provider)).json() == {"models": ["large", "small"]}
        bad = await api.post("/api/admin/models/test", {**provider, "api_key": "wrong"})
        assert bad.status_code == 400 and error(bad) == "provider_unreachable"

        r = await api.post("/api/admin/models", {**provider, "models": [{"key": "small", "title": "Small"}]})
        assert r.status_code == 201, r.text
        masked = r.json()["provider"]["api_key"]
        assert masked == "••••7890"
        # A masked key sent back means "keep the stored key".
        assert (await api.post("/api/admin/models/test", {**provider, "api_key": masked})).status_code == 200
        choices = (await api.get("/api/admin/models/choices")).json()["models"]
        assert {"ref": "local:small", "title": "Small"} in choices

        await api.post("/api/admin/mcp-servers", {"name": "tickets", "url": mcp_url})
        r = await api.post("/api/admin/agents", agent_body(model="local:large"))
        assert r.status_code == 400 and error(r) == "invalid_model"  # not in the provider's models
        await api.post("/api/admin/agents", agent_body(model="local:small"))
        _, events = await chat(api, "helper", "hello")
        text = "".join(e["data"]["delta"] for e in events if e["type"] == "message.delta")
        assert text.strip() == "Hi from small"
        assert requests[-1]["authorization"] == f"Bearer {KEY}"

        r = await api.delete("/api/admin/models/local")
        assert r.status_code == 409 and error(r) == "in_use"


async def test_users(make_app, mcp_url):
    async with running(app(make_app, mcp_url)) as (api, _):
        body = {"email": "bob@example.com", "password": "bob-password-1", "name": "Bob"}
        bob = (await api.post("/api/admin/users", body)).json()["user"]
        assert (bob["admin"], bob["disabled"]) == (False, False)
        assert bob["created_at"].startswith("20")  # ISO date, for the Created column
        assert error(await api.post("/api/admin/users", body)) == "email_taken"
        assert error(
            await api.post("/api/admin/users", {**body, "email": "c@x.io", "password": "short"})
        ) == ("weak_password")

        r = await api.patch(f"/api/admin/users/{bob['id']}", {"admin": True, "disabled": True})
        assert (r.json()["user"]["admin"], r.json()["user"]["disabled"]) == (True, True)
        login = await api.client.post(
            "/auth/local/login", json={"email": body["email"], "password": body["password"]}
        )
        assert login.status_code == 401

        me = next(
            u
            for u in (await api.get("/api/admin/users")).json()["users"]
            if u["email"] == "admin@example.com"
        )
        r = await api.patch(f"/api/admin/users/{me['id']}", {"disabled": True})
        assert r.status_code == 409 and error(r) == "cannot_change_self"


async def test_mcp_urls_from_the_admin_are_checked(make_app, mcp_url, tmp_path):
    settings = Settings(
        data_dir=tmp_path / "data",
        default_model="fake",
        env="production",
        mcp_allowed_hosts="*.example.com",
        _env_file=None,
    )
    async with running(app(make_app, mcp_url, settings=settings)) as (api, _):
        for url, code in [
            ("http://mcp.example.com/mcp", "invalid_url"),
            ("https://mcp.other.org/mcp", "host_not_allowed"),
            ("ftp://mcp.example.com", "invalid_url"),
        ]:
            r = await api.post("/api/admin/mcp-servers", {"name": "x", "url": url})
            assert error(r) == code, (url, r.text)
        r = await api.post(
            "/api/admin/mcp-servers", {"name": "x", "transport": "stdio", "url": "https://a.example.com"}
        )
        assert r.status_code == 422


async def test_agent_context_is_versioned(make_app, mcp_url):
    async with running(app(make_app, mcp_url)) as (api, _):
        await api.post("/api/admin/mcp-servers", {"name": "tickets", "url": mcp_url})
        await api.post("/api/admin/agents", agent_body())
        r = await api.put("/api/admin/agents/helper", agent_body(context={"large_result_tokens": 500}))
        agent = r.json()["agent"]
        assert (agent["version"], agent["spec"]["context"]) == (2, {"large_result_tokens": 500})
        r = await api.put("/api/admin/agents/helper", agent_body(context={"large_result_tokens": -1}))
        assert r.status_code == 422


async def test_agent_subagents(make_app, mcp_url):
    async with running(app(make_app, mcp_url)) as (api, _):
        await api.post("/api/admin/mcp-servers", {"name": "tickets", "url": mcp_url})
        sub = {
            "name": "researcher",
            "description": "Looks things up",
            "tools": {"mcp": [{"server": "tickets"}]},
        }
        r = await api.post("/api/admin/agents", agent_body(subagents=[sub]))
        assert r.status_code == 201, r.text
        assert r.json()["agent"]["spec"]["subagents"][0]["name"] == "researcher"
        tools = [t["name"] for t in (await api.get("/api/v1/agents/helper/tools")).json()["tools"]]
        assert "task" in tools
        bad = {**sub, "tools": {"mcp": [{"server": "nope"}]}}
        r = await api.put("/api/admin/agents/helper", agent_body(subagents=[bad]))
        assert r.status_code == 400 and r.json()["error"]["code"] == "unknown_mcp_server"
