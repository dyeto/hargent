from __future__ import annotations

from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import httpx
import pytest

from hargent import Agent, Hargent, McpServer
from hargent.config.settings import Settings
from hargent.execution.worker import WorkerTimings
from hargent.testing.mcp_server import demo_app
from hargent.testing.servers import serve
from hargent.tools import mcp_tools
from tests.backends import Backends, fresh_backends, standard_backends_configured
from tests.helpers import Api

PASSWORD = "correct-horse-battery"
TEST_TIMINGS = WorkerTimings(lease_s=2, renew_s=0.5, reap_s=0.5, unclaimed_s=3)


@pytest.fixture
async def backends(request: pytest.FixtureRequest) -> AsyncIterator[Backends | None]:
    """Postgres + Redis for this test (a fresh database and Redis prefix), or None to run on SQLite."""
    if not standard_backends_configured() or request.node.get_closest_marker("sqlite_only"):
        yield None
        return
    async with fresh_backends() as b:
        yield b


@pytest.fixture
async def mcp_url() -> AsyncIterator[str]:
    async with serve(demo_app()) as base:
        yield f"{base}/mcp"


@pytest.fixture
def make_app(tmp_path: Path, backends: Backends | None) -> Callable[..., Hargent]:
    """Builds the app under test. With HARGENT_TEST_DATABASE_URL and HARGENT_TEST_REDIS_URL set, it runs on
    Postgres + Redis with the worker executor: a worker inside the API process and a second worker (another
    `Hargent` with the same arguments, as another process would be)."""

    def factory(agents: list[Agent] | None = None, **kwargs: Any) -> Hargent:
        settings = kwargs.pop("settings", None) or Settings(
            data_dir=tmp_path / "data", default_model="fake", _env_file=None
        )
        if backends is None:
            return Hargent(agents=agents, settings=settings, **kwargs)
        settings = backends.settings(settings)
        kwargs.setdefault("worker_timings", TEST_TIMINGS)
        h = Hargent(agents=agents, settings=settings, **kwargs)
        second = Hargent(agents=agents, settings=settings, **kwargs)
        start, stop = h.start, h.stop

        async def start_both(**options: Any) -> None:
            await start(**options)
            await second.start(serve=False, work=True)

        async def stop_both() -> None:
            await second.stop()
            await stop()

        h.start, h.stop = start_both, stop_both  # type: ignore[method-assign]
        h.second_worker = second  # type: ignore[attr-defined]
        return h

    return factory


@asynccontextmanager
async def running(h: Hargent, *, setup: bool = True) -> AsyncIterator[tuple[Api, Hargent]]:
    async with serve(h.app) as base, httpx.AsyncClient(base_url=base, timeout=30) as client:
        api = Api(client)
        if setup:
            r = await api.post(
                "/setup",
                {
                    "token": h.services.auth.setup_token,
                    "email": "admin@example.com",
                    "name": "Admin",
                    "password": PASSWORD,
                },
            )
            assert r.status_code == 200, r.text
        yield api, h


@pytest.fixture
async def demo(make_app, mcp_url) -> AsyncIterator[tuple[Api, Hargent]]:
    """Signed-in admin, agent `assistant` with the demo MCP server as `demo`."""
    h = make_app(
        [Agent(name="assistant", tools=[mcp_tools("demo")])],
        mcp_servers=[McpServer(name="demo", url=mcp_url)],
    )
    async with running(h) as pair:
        yield pair
