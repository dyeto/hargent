"""Per-user MCP servers: each user connects with their own key or account; tools run as them."""

from __future__ import annotations

import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from urllib.parse import parse_qs, urlsplit

import httpx

from hargent import Agent, ApiKeySettings, McpServer
from hargent.testing.mcp_auth import secured_demo_app
from hargent.testing.servers import serve
from hargent.tools import mcp_tools
from tests.conftest import running
from tests.helpers import Api, run_ended

WHOAMI = "/tool tix__whoami {}"


def tix(url: str, auth_type: str) -> McpServer:
    return McpServer(
        name="tix",
        title="Tickets",
        url=url,
        auth_type=auth_type,  # type: ignore[arg-type]
        api_key=ApiKeySettings(help_url="https://tickets.example.com/keys"),
    )


@asynccontextmanager
async def second_user(api: Api, email: str = "bob@example.com") -> AsyncIterator[Api]:
    password = "bob-password-1"
    r = await api.post("/api/admin/users", {"email": email, "password": password, "name": "Bob"})
    assert r.status_code == 201, r.text
    async with httpx.AsyncClient(base_url=str(api.client.base_url), timeout=30) as client:
        bob = Api(client)
        await bob.post("/auth/local/login", {"email": email, "password": password})
        yield bob


async def ask(api: Api, text: str, thread_id: str | None = None, since: int = 0) -> tuple[str, list[dict]]:
    """Send a message (in a new thread, or after event `since` of `thread_id`); events up to the run's end."""
    if thread_id is None:
        r = await api.post("/api/v1/threads", {"agent": "a", "message": text})
        thread_id = r.json()["thread"]["id"]
        return thread_id, await api.events(thread_id, run_ended)
    await api.post(f"/api/v1/threads/{thread_id}/runs", {"message": text})
    return thread_id, await api.events(thread_id, run_ended, since=str(since))


def answer_of(events: list[dict]) -> str:
    return [e for e in events if e["type"] == "message.completed"][-1]["data"]["message"]["content"]


async def tools_of(api: Api) -> list[str]:
    return [t["name"] for t in (await api.get("/api/v1/agents/a/tools")).json()["tools"]]


async def test_personal_api_keys(make_app):
    async with serve(secured_demo_app("api_key")) as base:
        h = make_app([Agent(name="a", tools=[mcp_tools("tix")])], mcp_servers=[tix(f"{base}/mcp", "api_key")])
        async with running(h) as (api, _):
            # Nobody has connected yet: the server's tools are unknown.
            assert "tix__whoami" not in await tools_of(api)
            listed = (await api.get("/api/v1/me/connections")).json()["connections"]
            assert listed == [
                {
                    "server": "tix",
                    "title": "Tickets",
                    "description": "",
                    "auth_type": "api_key",
                    "help_url": "https://tickets.example.com/keys",
                    "connected": False,
                    "connected_at": None,
                    "last_used_at": None,
                }
            ]
            # The first connection lists the tools; they stay known when that user disconnects.
            assert (await api.put("/api/v1/me/mcp/tix/key", {"key": "demo-ada"})).status_code == 200
            await api.delete("/api/v1/me/mcp/tix")
            assert "tix__whoami" in await tools_of(api)
            await api.put("/api/v1/me/mcp/tix/key", {"key": "demo-ada"})
            _, events = await ask(api, WHOAMI)
            assert "returned: ada" in answer_of(events)
            assert (await api.get("/api/v1/me/connections")).json()["connections"][0]["last_used_at"]

            async with second_user(api) as bob:
                # Bob has no key: the run waits for him to connect, then goes on as him.
                thread_id, events = await ask(bob, WHOAMI)
                assert events[-1]["type"] == "run.interrupted"
                item = next(e for e in events if e["type"] == "inbox.created")["data"]
                assert (item["kind"], item["server"], item["auth_type"]) == ("mcp_auth", "tix", "api_key")
                assert item["help_url"] == "https://tickets.example.com/keys"
                await bob.put("/api/v1/me/mcp/tix/key", {"key": "demo-bob"})
                last = events[-1]["seq"]
                r = await bob.post(
                    f"/api/v1/threads/{thread_id}/inbox/{item['item_id']}",
                    {"type": "respond", "value": "connected"},
                )
                assert r.status_code == 200, r.text
                events = await bob.events(thread_id, run_ended, since=str(last))
                assert "returned: bob" in answer_of(events)

                # A key the server refuses is dropped, and Bob is asked to connect again.
                await bob.put("/api/v1/me/mcp/tix/key", {"key": "not-a-demo-key"})
                _, events = await ask(bob, WHOAMI, thread_id, events[-1]["seq"])
                assert events[-1]["type"] == "run.interrupted"
                item = next(e for e in events if e["type"] == "inbox.created")["data"]
                assert item["kind"] == "mcp_auth"
                assert not (await bob.get("/api/v1/me/connections")).json()["connections"][0]["connected"]

                # Declining: the tool reports that the user did not connect.
                last = events[-1]["seq"]
                await bob.post(
                    f"/api/v1/threads/{thread_id}/inbox/{item['item_id']}",
                    {"type": "respond", "value": "declined"},
                )
                events = await bob.events(thread_id, run_ended, since=str(last))
                assert "did not connect their Tickets account" in answer_of(events)

            assert (await api.delete("/api/v1/me/mcp/tix")).status_code == 204
            assert not (await api.get("/api/v1/me/connections")).json()["connections"][0]["connected"]


async def oauth_sign_in(api: Api, demo: httpx.AsyncClient, user: str) -> httpx.Response:
    """What the browser does: open the authorization URL, allow, follow the redirect to the callback."""
    url = (await api.post("/api/v1/me/mcp/tix/connect")).json()["authorization_url"]
    page = await demo.get(url)
    assert "Sign in to the demo MCP server" in page.text
    params = {k: v[0] for k, v in parse_qs(urlsplit(url).query).items()}
    allowed = await demo.post("/authorize", data={**params, "user": user, "decision": "allow"})
    assert allowed.status_code == 302
    location = urlsplit(allowed.headers["location"])
    return await api.get(f"{location.path}?{location.query}")


async def test_oauth_sign_in_refresh_and_reuse_of_the_registration(make_app):
    # Tokens last 30 s, less than the refresh margin: every use refreshes them.
    app = secured_demo_app("oauth", token_ttl_s=30)
    async with serve(app) as base, httpx.AsyncClient(base_url=base) as demo:
        h = make_app([Agent(name="a", tools=[mcp_tools("tix")])], mcp_servers=[tix(f"{base}/mcp", "oauth")])
        async with running(h) as (api, _):
            done = await oauth_sign_in(api, demo, "ada")
            assert done.status_code == 200 and "Connected to Tickets" in done.text
            assert "hargent:mcp-connected" in done.text
            _, events = await ask(api, WHOAMI)
            assert "returned: ada" in answer_of(events)
            _, events = await ask(api, WHOAMI)  # refreshed again
            assert "returned: ada" in answer_of(events)

            # A callback is used once.
            again = await api.get(f"/auth/mcp/callback?{urlsplit(str(done.request.url)).query}")
            assert again.status_code == 400 and "expired or was already used" in again.text

            async with second_user(api) as bob:
                assert "Connected to Tickets" in (await oauth_sign_in(bob, demo, "bob")).text
                _, events = await ask(bob, WHOAMI)
                assert "returned: bob" in answer_of(events)
            assert len(app.state.accounts.clients) == 1  # Hargent registered once for both users


async def test_a_denied_sign_in(make_app):
    async with serve(secured_demo_app("oauth")) as base, httpx.AsyncClient(base_url=base) as demo:
        h = make_app([Agent(name="a", tools=[mcp_tools("tix")])], mcp_servers=[tix(f"{base}/mcp", "oauth")])
        async with running(h) as (api, _):
            url = (await api.post("/api/v1/me/mcp/tix/connect")).json()["authorization_url"]
            params = {k: v[0] for k, v in parse_qs(urlsplit(url).query).items()}
            denied = await demo.post("/authorize", data={**params, "decision": "deny"})
            location = urlsplit(denied.headers["location"])
            page = await api.get(f"{location.path}?{location.query}")
            assert page.status_code == 400 and "access_denied" in page.text
            assert not (await api.get("/api/v1/me/connections")).json()["connections"][0]["connected"]


async def test_admin_sets_up_a_per_user_server(make_app):
    async with serve(secured_demo_app("oauth")) as base:
        h = make_app([Agent(name="a")])
        async with running(h) as (api, _):
            body = {
                "name": "tix",
                "url": f"{base}/mcp",
                "auth_type": "oauth",
                "oauth": {"client_id": "hargent", "client_secret": "s3cret-value", "scopes": ["tickets"]},
            }
            tested = (await api.post("/api/admin/mcp-servers/test", body)).json()
            assert tested["tools"] == [] and f"sign in with {base}" in tested["note"]
            r = await api.post("/api/admin/mcp-servers", body)
            assert r.status_code == 201, r.text
            view = r.json()["server"]
            assert view["auth_type"] == "oauth" and view["oauth"]["client_secret"].endswith("alue")
            assert view["oauth"]["client_secret"] != "s3cret-value"
            r = await api.get("/api/admin/mcp-servers/tix/tools")
            assert r.json()["error"]["code"] == "mcp_not_connected"

            # A masked secret sent back keeps its value; changing the sign-in disconnects everyone.
            await h.services.repos.credentials.put(
                (await api.get("/api/v1/me")).json()["id"], "tix", kind="api_key", secret="x", expires_at=None
            )
            r = await api.put("/api/admin/mcp-servers/tix", {**body, "oauth": view["oauth"]})
            assert r.status_code == 200, r.text
            assert len(await h.services.repos.credentials.users_of("tix")) == 1
            stored = h.services.mcp.server("tix")
            assert stored.oauth.client_secret == "s3cret-value"
            r = await api.put("/api/admin/mcp-servers/tix", {**body, "auth_type": "api_key"})
            assert r.status_code == 200, r.text
            assert await h.services.repos.credentials.users_of("tix") == []

            # The settings of a sign-in type not in use may come as null.
            r = await api.post("/api/admin/mcp-servers/test", {**body, "name": "other", "api_key": None})
            assert r.status_code == 200, r.text
            r = await api.put("/api/admin/mcp-servers/tix", {**body, "auth_type": "api_key", "oauth": None})
            assert r.status_code == 200 and r.json()["server"]["auth_type"] == "api_key", r.text


async def test_a_refused_call_reports_the_servers_answer_at_once(make_app):
    async with serve(secured_demo_app("api_key")) as base:
        h = make_app([Agent(name="a", tools=[mcp_tools("tix")])], mcp_servers=[tix(f"{base}/mcp", "api_key")])
        async with running(h) as (api, _):
            await api.put("/api/v1/me/mcp/tix/key", {"key": "demo-ada"})
            started = time.monotonic()
            thread_id, events = await ask(api, "/tool tix__admin_report {}")
            assert time.monotonic() - started < 10  # not the 30 s call timeout
            assert events[-1]["type"] == "run.completed"
            done = next(e for e in events if e["type"] == "tool.failed")["data"]["message"]
            assert "Tickets could not run admin_report: 403 Forbidden" in str(done["content"])
            assert 'error="insufficient_scope", scope="admin"' in str(done["content"])
            # The next call opens a new connection.
            _, events = await ask(api, WHOAMI, thread_id, events[-1]["seq"])
            assert "returned: ada" in answer_of(events)
