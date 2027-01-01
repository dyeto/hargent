"""CORS, rate limits, the safe HTTP client for URLs an admin typed, and `/readyz`."""

from __future__ import annotations

import asyncio
import socket

import httpx
import pytest
from starlette.applications import Starlette
from starlette.responses import RedirectResponse
from starlette.routing import Route

from hargent import Agent, McpServer
from hargent.config.settings import Settings
from hargent.net import AddressGuard
from hargent.ratelimit import RateLimited, RateLimits
from hargent.testing.servers import serve
from hargent.tools import mcp_tools
from tests.conftest import running
from tests.fake_openai import build_fake_openai
from tests.helpers import run_ended
from tests.test_admin_api import KEY

FRONT = "https://front.example.com"


def settings(tmp_path, **fields) -> Settings:
    return Settings(data_dir=tmp_path / "data", default_model="fake", _env_file=None, **fields)


def app(make_app, mcp_url, tmp_path, **fields):
    return make_app(
        [Agent(name="assistant", tools=[mcp_tools("demo")])],
        mcp_servers=[McpServer(name="demo", url=mcp_url)],
        settings=settings(tmp_path, **fields),
    )


def code(r: httpx.Response) -> str:
    return r.json()["error"]["code"]


# --- CORS ---------------------------------------------------------------------------------------


async def preflight(api, origin: str) -> httpx.Response:
    return await api.client.options(
        "/api/v1/threads",
        headers={"Origin": origin, "Access-Control-Request-Method": "POST"},
    )


async def test_a_listed_origin_may_call_the_api_with_cookies(make_app, mcp_url, tmp_path):
    async with running(app(make_app, mcp_url, tmp_path, cors_origins=f"{FRONT}/")) as (api, _):
        r = await preflight(api, FRONT)
        assert r.headers["access-control-allow-origin"] == FRONT
        assert r.headers["access-control-allow-credentials"] == "true"
        r = await api.get("/api/v1/me", headers={"Origin": FRONT})
        assert r.status_code == 200 and r.headers["access-control-allow-origin"] == FRONT

        other = "https://other.example.com"
        assert "access-control-allow-origin" not in (await preflight(api, other)).headers
        assert (
            "access-control-allow-origin"
            not in (await api.get("/api/v1/me", headers={"Origin": other})).headers
        )


async def test_no_origin_is_allowed_by_default(make_app, mcp_url, tmp_path):
    async with running(app(make_app, mcp_url, tmp_path)) as (api, _):
        assert "access-control-allow-origin" not in (await preflight(api, FRONT)).headers


# --- rate limits --------------------------------------------------------------------------------


async def test_message_sends_are_limited_per_user(make_app, mcp_url, tmp_path):
    async with running(app(make_app, mcp_url, tmp_path, rate_limit_messages=2)) as (api, _):
        threads = []
        for _ in range(2):
            r = await api.post("/api/v1/threads", {"agent": "assistant", "message": "hello"})
            assert r.status_code == 201, r.text
            threads.append(r.json()["thread"]["id"])
        r = await api.post(f"/api/v1/threads/{threads[0]}/runs", {"message": "again"})
        assert r.status_code == 429 and code(r) == "rate_limited"
        assert 1 <= int(r.headers["retry-after"]) <= 60
        assert "Too many messages" in r.json()["error"]["message"]
        # A chat without a message is not a send.
        r = await api.post("/api/v1/threads", {"agent": "assistant"})
        assert r.status_code == 201, r.text
        await api.events(threads[0], run_ended)


async def test_password_sign_ins_are_limited_per_email_and_address(make_app, mcp_url, tmp_path):
    async with running(app(make_app, mcp_url, tmp_path)) as (api, _):
        async with httpx.AsyncClient(base_url=str(api.client.base_url)) as client:
            wrong = {"email": "admin@example.com", "password": "wrong-password"}
            for _ in range(5):
                assert (await client.post("/auth/local/login", json=wrong)).status_code == 401
            r = await client.post("/auth/local/login", json=wrong)
            assert r.status_code == 429 and code(r) == "rate_limited" and r.headers["retry-after"]
            other = {"email": "bob@example.com", "password": "wrong-password"}
            assert (await client.post("/auth/local/login", json=other)).status_code == 401


async def test_setup_attempts_are_limited(make_app, mcp_url, tmp_path):
    h = app(make_app, mcp_url, tmp_path, rate_limit_logins=2)
    async with running(h, setup=False) as (api, _):
        body = {"token": "wrong", "email": "admin@example.com", "password": "correct-horse-battery"}
        assert [(await api.post("/setup", body)).status_code for _ in range(3)][-1] == 429


async def test_a_limit_counts_one_minute_and_zero_turns_it_off():
    now = [120.0]
    limits = RateLimits(messages=2, logins=0, clock=lambda: now[0])
    await limits.message_sent("u1")
    await limits.message_sent("u1")
    now[0] = 150.0
    with pytest.raises(RateLimited) as refused:
        await limits.message_sent("u1")
    assert refused.value.details == {"retry_after": 30}
    await limits.message_sent("u2")
    now[0] = 180.0  # the next minute
    await limits.message_sent("u1")
    for _ in range(10):
        await limits.sign_in_attempt("a@example.com", "1.2.3.4")


async def test_processes_share_the_count_in_redis(backends):
    if backends is None:
        pytest.skip("needs HARGENT_TEST_DATABASE_URL and HARGENT_TEST_REDIS_URL")
    from hargent.events.redis import redis_client

    first, second = redis_client(backends.redis_url), redis_client(backends.redis_url)
    prefix = f"t-limits-{id(first)}"
    try:
        a = RateLimits(messages=3, logins=5, redis=first, prefix=prefix)
        b = RateLimits(messages=3, logins=5, redis=second, prefix=prefix)
        await a.message_sent("u1")
        await b.message_sent("u1")
        await a.message_sent("u1")
        with pytest.raises(RateLimited):
            await b.message_sent("u1")
    finally:
        await first.aclose()
        await second.aclose()


# --- safe HTTP client ---------------------------------------------------------------------------


def production(tmp_path, **fields) -> dict:
    return {"env": "production", "secret_key": "test-secret-key-hardening", **fields}


async def test_admin_servers_at_private_addresses_are_refused(make_app, mcp_url, tmp_path):
    h = app(make_app, mcp_url, tmp_path, **production(tmp_path))
    port = httpx.URL(mcp_url).port
    async with running(h) as (api, _):
        for url in [
            mcp_url,
            f"http://localhost:{port}/mcp",
            "https://10.0.0.5/mcp",
            "https://169.254.169.254/",
        ]:
            r = await api.post("/api/admin/mcp-servers/test", {"name": "tickets", "url": url})
            assert r.status_code == 400 and code(r) == "mcp_unreachable", (url, r.text)
        r = await api.post(
            "/api/admin/models/test", {"name": "local", "base_url": f"http://127.0.0.1:{port}/v1"}
        )
        assert r.status_code == 400 and code(r) == "provider_unreachable"

        # A server declared in code is trusted: its tools run.
        r = await api.post("/api/v1/threads", {"agent": "assistant", "message": "/tool demo__get_time"})
        events = await api.events(r.json()["thread"]["id"], run_ended)
        assert events[-1]["type"] == "run.completed"


async def test_listed_private_hosts_are_allowed(make_app, mcp_url, tmp_path):
    fake_app, _ = build_fake_openai()
    h = app(make_app, mcp_url, tmp_path, **production(tmp_path, private_hosts="localhost"))
    port = httpx.URL(mcp_url).port
    async with serve(fake_app) as base, running(h) as (api, _):
        server = {"name": "tickets", "url": f"http://localhost:{port}/mcp"}
        tools = (await api.post("/api/admin/mcp-servers/test", server)).json()["tools"]
        assert "get_time" in {t["name"] for t in tools}
        assert (await api.post("/api/admin/mcp-servers", server)).status_code == 201
        r = await api.post("/api/admin/agents", {"name": "helper", "tools": {"mcp": [{"server": "tickets"}]}})
        assert r.status_code == 201, r.text
        r = await api.post("/api/v1/threads", {"agent": "helper", "message": "/tool tickets__get_time"})
        events = await api.events(r.json()["thread"]["id"], run_ended)
        assert events[-1]["type"] == "run.completed"

        provider = {
            "name": "local",
            "base_url": base.replace("127.0.0.1", "localhost") + "/v1",
            "api_key": KEY,
        }
        assert (await api.post("/api/admin/models/test", provider)).json() == {"models": ["large", "small"]}


async def test_a_redirect_to_a_private_address_is_refused(mcp_url):
    port = httpx.URL(mcp_url).port
    redirects = Starlette(routes=[Route("/go", lambda _: RedirectResponse(f"http://127.0.0.1:{port}/mcp"))])
    async with serve(redirects) as base:
        guard = AddressGuard(["localhost"])
        async with guard.client(follow_redirects=True) as http:
            with pytest.raises(httpx.ConnectError):
                await http.get(base.replace("127.0.0.1", "localhost") + "/go")


async def test_development_allows_this_machine():
    guard = AddressGuard(allow_loopback=True)
    assert await guard.resolve("127.0.0.1", 80) == ["127.0.0.1"]
    with pytest.raises(httpx.ConnectError):
        await guard.resolve("10.1.2.3", 80)
    with pytest.raises(httpx.ConnectError):
        await AddressGuard().resolve("::ffff:127.0.0.1", 80)


async def test_each_checked_address_is_tried(mcp_url, monkeypatch):
    """`localhost` may resolve to `::1` first while the server listens on `127.0.0.1` only."""
    port = httpx.URL(mcp_url).port
    answers = [
        (socket.AF_INET6, socket.SOCK_STREAM, 6, "", ("::1", port, 0, 0)),
        (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", port)),
    ]

    async def getaddrinfo(host, port, **kwargs):
        return answers

    monkeypatch.setattr(asyncio.get_running_loop(), "getaddrinfo", getaddrinfo)
    guard = AddressGuard(allow_loopback=True)
    assert await guard.resolve("localhost", port) == ["::1", "127.0.0.1"]
    async with guard.client() as http:
        r = await http.post(f"http://localhost:{port}/mcp", json={})
    assert r.status_code < 500


# --- readiness ----------------------------------------------------------------------------------


async def test_readyz_reports_what_failed(make_app, mcp_url, tmp_path):
    async with running(app(make_app, mcp_url, tmp_path)) as (api, h):
        r = await api.get("/readyz")
        assert r.status_code == 200 and r.json() == {"status": "ok"}
        h.services.settings.__dict__["resolved_database_url"] = (
            "postgresql+psycopg://nobody:nothing@127.0.0.1:9/none?connect_timeout=1"
        )
        r = await api.get("/readyz")
        assert r.status_code == 503 and r.json()["problem"].startswith("database:")
        assert (await api.get("/healthz")).status_code == 200
