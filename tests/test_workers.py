"""Workers on Postgres + Redis: runs shared between workers, a worker stopped in the middle of a run, cancel,
streams and admin changes across processes, setup and migrations with several processes, and the startup
rules for the backend settings."""

from __future__ import annotations

import asyncio
import os
import signal
import sys
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from datetime import timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest

from hargent import Agent, Hargent, McpServer
from hargent.config.settings import Settings
from hargent.domain.ids import utcnow
from hargent.testing.contracts import new_run
from hargent.testing.servers import serve
from tests.backends import Backends, _admin_sync, _with_database
from tests.conftest import running
from tests.helpers import Api, run_ended
from tests.test_inbox_expiry import agent as expiry_agent
from tests.test_inbox_expiry import interrupted
from tests.test_inbox_expiry import settings as expiry_settings
from tests.worker_app import LONG_MESSAGE, build

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture
def standard(backends: Backends | None) -> Backends:
    if backends is None:
        pytest.skip("needs HARGENT_TEST_DATABASE_URL and HARGENT_TEST_REDIS_URL (deploy/compose.test.yml)")
    return backends


def api_only(standard: Backends, tmp_path: Path, **fields: Any) -> Settings:
    """Settings of an API process that runs no runs (they go to the workers)."""
    base = Settings(data_dir=tmp_path / "data", default_model="slow", _env_file=None, **fields)
    return standard.settings(base).model_copy(update={"worker_in_api": False})


@asynccontextmanager
async def worker(settings: Settings) -> AsyncIterator[Hargent]:
    """A worker in this process (as `hargent worker` would run)."""
    h = build(settings)
    await h.start(serve=False, work=True)
    try:
        yield h
    finally:
        await h.stop()


async def until(check: Callable[[], Any], wait_s: float = 20) -> Any:
    """Poll `check` every 0.1 s until it returns something true."""
    for _ in range(int(wait_s * 10)):
        if result := await check():
            return result
        await asyncio.sleep(0.1)
    raise AssertionError(f"still false after {wait_s} s")


async def send(api: Api, text: str = LONG_MESSAGE) -> tuple[str, str]:
    r = await api.post("/api/v1/threads", {"agent": "assistant", "message": text})
    assert r.status_code in (200, 201), r.text
    thread_id = r.json()["thread"]["id"]
    created = await api.events(thread_id, lambda e: e["type"] == "run.created")
    return thread_id, created[-1]["data"]["run_id"]


async def answers(api: Api, thread_id: str) -> list[str]:
    history = (await api.get(f"/api/v1/threads/{thread_id}/messages")).json()["messages"]
    return [m["role"] for m in history]


def is_delta(event: dict[str, Any]) -> bool:
    return event["type"] == "message.delta"


# --- runs shared between workers ---------------------------------------------------------------------------


async def test_two_workers_share_runs_and_run_each_once(standard, tmp_path):
    settings = api_only(standard, tmp_path)
    async with running(build(settings)) as (api, h), worker(settings), worker(settings):
        threads = [await send(api, f"hello {i}") for i in range(6)]
        for thread_id, _ in threads:
            events = await api.events(thread_id, run_ended)
            assert events[-1]["type"] == "run.completed"
            assert [e["data"]["attempt"] for e in events if e["type"] == "run.started"] == [1]
        for _, run_id in threads:
            run = await h.services.repos.runs.get(run_id)
            assert run is not None and run.attempts == 1 and run.claimed_by


async def test_a_killed_worker_process_has_its_run_finished_by_another(standard, tmp_path):
    settings = api_only(standard, tmp_path)
    env = {
        **os.environ,
        "HARGENT_DATABASE_URL": settings.database_url or "",
        "HARGENT_REDIS_URL": settings.redis_url,
        "HARGENT_REDIS_PREFIX": settings.redis_prefix,
        "HARGENT_EXECUTOR": "worker",
        "HARGENT_SECRET_KEY": settings.secret_key or "",
        "HARGENT_DEFAULT_MODEL": "slow",
        "HARGENT_DATA_DIR": str(tmp_path / "worker"),
        "TEST_LEASE_S": "2",
    }
    async with running(build(settings)) as (api, h):
        process = await asyncio.create_subprocess_exec(
            sys.executable,
            *["-m", "hargent.cli", "worker", "--app", "tests.worker_app:harness"],
            cwd=ROOT,
            env=env,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL,
        )
        try:
            thread_id, run_id = await send(api)
            streamed = await api.events(thread_id, is_delta, wait_s=30)
            run = await h.services.repos.runs.get(run_id)
            assert run is not None and run.claimed_by and f":{process.pid}:" in run.claimed_by
            process.send_signal(signal.SIGKILL)
            await asyncio.wait_for(process.wait(), 10)
        finally:
            if process.returncode is None:
                process.kill()
        async with worker(settings):
            events = await api.events(thread_id, run_ended, since=str(streamed[-1]["seq"]), wait_s=30)
        assert events[-1]["type"] == "run.completed"
        assert [e["data"]["attempt"] for e in events if e["type"] == "run.started"] == [2]
        assert await answers(api, thread_id) == ["user", "assistant"]  # the message once, one answer
        run = await h.services.repos.runs.get(run_id)
        assert run is not None and run.attempts == 2


async def test_a_worker_shut_down_hands_its_run_to_another(standard, tmp_path):
    settings = api_only(standard, tmp_path).model_copy(update={"worker_drain_s": 0.2})
    async with running(build(settings)) as (api, h):
        first = build(settings)
        await first.start(serve=False, work=True)
        thread_id, run_id = await send(api)
        await api.events(thread_id, is_delta, wait_s=30)
        async with worker(settings) as second:
            await first.stop()  # the run goes back to the queue at once
            events = await api.events(thread_id, run_ended, wait_s=30)
            assert events[-1]["type"] == "run.completed"
            run = await h.services.repos.runs.get(run_id)
            assert run is not None and run.attempts == 1
            assert run.claimed_by == second.services.executor.id  # type: ignore[attr-defined]
        assert await answers(api, thread_id) == ["user", "assistant"]


async def test_a_run_whose_worker_keeps_dying_fails(standard, tmp_path):
    settings = api_only(standard, tmp_path).model_copy(update={"worker_in_api": True})
    h = build(settings)
    repos = h.services.repos
    run = await new_run(repos)
    for attempt in range(3):  # claimed three times by workers that died at once
        assert await repos.runs.claim(run.id, f"dead-{attempt}", utcnow() - timedelta(seconds=1))
        if attempt < 2:
            assert await repos.runs.requeue_expired(run.id, utcnow())
    async with running(h, setup=False):

        async def failed() -> bool:
            current = await repos.runs.get(run.id)
            return current is not None and current.status == "failed"

        await until(failed)
        thread = await repos.threads.get(run.thread_id)
        assert thread is not None and thread.status == "error"
        events = await repos.events.list_after(run.thread_id, 0)
        assert events[-1].type == "run.failed" and events[-1].data["code"] == "worker_stopped"


# --- cancel ------------------------------------------------------------------------------------------------


async def test_cancel_reaches_the_worker_running_the_run(standard, tmp_path):
    settings = api_only(standard, tmp_path)
    async with running(build(settings)) as (api, _), worker(settings):
        thread_id, run_id = await send(api)
        await api.events(thread_id, is_delta, wait_s=30)
        assert (await api.post(f"/api/v1/runs/{run_id}/cancel")).status_code == 200
        events = await api.events(thread_id, run_ended, wait_s=10)
        assert events[-1]["type"] == "run.cancelled"


async def test_a_lost_cancel_message_still_stops_the_run(standard, tmp_path):
    settings = api_only(standard, tmp_path)
    async with running(build(settings)) as (api, h), worker(settings):
        thread_id, run_id = await send(api)
        await api.events(thread_id, is_delta, wait_s=30)
        await h.services.repos.runs.update(run_id, cancel_requested_at=utcnow())  # no message sent
        events = await api.events(thread_id, run_ended, wait_s=10)
        assert events[-1]["type"] == "run.cancelled"


# --- streams and admin changes across processes ------------------------------------------------------------


async def test_a_stream_gets_a_workers_events_and_resumes_without_gap(standard, tmp_path):
    settings = api_only(standard, tmp_path)
    async with running(build(settings)) as (api, _), worker(settings):
        thread_id, _ = await send(api)
        first = await api.events(thread_id, lambda e: is_delta(e) and e["sub"] >= 3, wait_s=30)
        last = first[-1]
        rest = await api.events(thread_id, run_ended, since=f"{last['seq']}.{last['sub']}", wait_s=30)
        streamed = [e for e in first + rest if is_delta(e)]
        text = "".join(e["data"]["delta"] for e in streamed)
        completed = next(e for e in rest if e["type"] == "message.completed")["data"]["message"]
        assert text == completed["content"] == f"Echo: {LONG_MESSAGE}"


@asynccontextmanager
async def second_api(h: Hargent, api: Api) -> AsyncIterator[Api]:
    """Another API process on the same backends, with the same signed-in session."""
    async with serve(h.app) as base, httpx.AsyncClient(base_url=base, timeout=30) as client:
        client.cookies.update(api.client.cookies)
        yield Api(client)


async def test_admin_changes_reach_the_other_processes(standard, tmp_path, make_app, mcp_url):
    async with running(make_app()) as (api, h):
        other = make_app(settings=h.settings)
        async with second_api(other, api) as api2:

            def has(agents: set[str], server: bool) -> Callable[[], Any]:
                async def check() -> bool:
                    listed = {a["name"] for a in (await api2.get("/api/v1/agents")).json()["agents"]}
                    servers = other.services.admin.mcp.servers
                    return listed & {"helper", "spare"} == agents and ("tickets" in servers) == server

                return check

            for name in ("helper", "spare"):
                r = await api.post("/api/admin/agents", {"name": name, "instructions": "Help."})
                assert r.status_code == 201, r.text
            r = await api.post("/api/admin/mcp-servers", {"name": "tickets", "url": mcp_url})
            assert r.status_code == 201, r.text
            await until(has({"helper", "spare"}, server=True), 5)

            thread = (await api2.post("/api/v1/threads", {"agent": "helper", "message": "hi"})).json()
            events = await api2.events(thread["thread"]["id"], run_ended)  # run by a worker
            assert events[-1]["type"] == "run.completed"

            # Changes made while a process is cut from Redis reach it once it reconnects.
            await other._redis.client_kill_filter(_type="pubsub")
            assert (await api.delete("/api/admin/agents/spare")).status_code == 204
            assert (await api.delete("/api/admin/mcp-servers/tickets")).status_code == 204
            await until(has({"helper"}, server=False), 10)


async def test_setup_works_on_any_api_process(standard, tmp_path, make_app):
    first = make_app()
    async with running(first, setup=False) as (api, _):
        second = make_app(settings=first.settings)
        async with second_api(second, api) as api2:
            token = first.services.auth.setup_token
            assert token and second.services.auth.setup_token == token
            body = {
                "token": token,
                "email": "admin@example.com",
                "name": "Admin",
                "password": "correct-horse-battery",
            }
            assert (await api2.post("/setup", body)).status_code == 200
            r = await api.post("/setup", body)
            assert r.status_code == 409 and r.json()["error"]["code"] == "setup_complete"


async def test_processes_starting_together_migrate_once(standard, tmp_path):
    name = f"t_empty_{os.getpid()}_{id(tmp_path)}"
    _admin_sync(f'CREATE DATABASE "{name}"')
    try:
        url = _with_database(os.environ["HARGENT_TEST_DATABASE_URL"], name)
        settings = standard.settings(Settings(data_dir=tmp_path / "x", default_model="fake", _env_file=None))
        settings = settings.model_copy(update={"database_url": url, "worker_in_api": False})
        apps = [Hargent(agents=[Agent(name="a")], settings=settings) for _ in range(3)]
        await asyncio.gather(*(h.start(serve=True) for h in apps))
        assert not await apps[0].services.repos.pending_migrations()
        for h in apps:
            await h.stop()
    finally:
        _admin_sync(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')


# --- startup rules -----------------------------------------------------------------------------------------


def rules(tmp_path: Path, **fields: Any) -> Settings:
    return Settings(data_dir=tmp_path / "d", default_model="fake", _env_file=None, **fields)


PG = "postgresql://hargent:secret@127.0.0.1:1/hargent"  # never connected: the checks come first


@pytest.mark.parametrize(
    ("fields", "error"),
    [
        ({"executor": "worker", "secret_key": "k"}, "needs Postgres"),
        ({"executor": "worker", "database_url": PG, "secret_key": "k"}, "needs Redis"),
        ({"database_url": PG}, "HARGENT_SECRET_KEY is required"),
        ({"worker_in_api": True}, "HARGENT_WORKER_IN_API needs HARGENT_EXECUTOR=worker"),
        ({"database_url": "postgresql+asyncpg://u:secret@h/db"}, "uses psycopg"),
    ],
)
def test_startup_refuses_settings_that_do_not_work_together(tmp_path, fields, error):
    with pytest.raises((RuntimeError, ValueError), match=error) as caught:
        Hargent(settings=rules(tmp_path, **fields))
    assert "secret@" not in str(caught.value)


async def test_a_worker_needs_the_worker_executor(tmp_path):
    h = Hargent(settings=rules(tmp_path))
    with pytest.raises(RuntimeError, match="HARGENT_EXECUTOR=worker"):
        await h.start(serve=False, work=True)


def test_local_with_redis_warns_that_redis_is_not_used(tmp_path, caplog):
    with caplog.at_level("WARNING", logger="hargent"):
        Hargent(settings=rules(tmp_path, redis_url="redis://127.0.0.1:1/0"))
    assert "HARGENT_REDIS_URL is set but not used" in caplog.text


async def test_inbox_expiry_with_two_workers_resumes_each_run_once(standard, tmp_path, make_app, mcp_url):
    h = make_app(
        [expiry_agent(mcp_url)],
        mcp_servers=[McpServer(name="demo", url=mcp_url)],
        settings=expiry_settings(tmp_path, 0.4),
    )
    async with running(h) as (api, _):  # both workers expire items
        thread_id, events = await interrupted(api, '/tool demo__create_ticket {"title": "VPN down"}')
        held = events[-1]["run_id"]
        events = await api.events(thread_id, run_ended, since=str(events[-1]["seq"]))
        assert events[-1]["type"] == "run.completed"
        await asyncio.sleep(1)  # both expiry loops have looked again
        runs = await h.services.repos.runs.list_for_thread(thread_id)
        assert [r.parent_run_id for r in runs].count(held) == 1
        assert [e["type"] for e in events].count("inbox.expired") == 1
