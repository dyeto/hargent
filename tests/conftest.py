from __future__ import annotations

from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import httpx
import pytest

from hargent import Agent, Hargent, McpServer
from hargent.config.settings import Settings
from hargent.testing.mcp_server import demo_app
from hargent.testing.servers import serve
from hargent.tools import mcp_tools
from tests.helpers import Api

PASSWORD = "correct-horse-battery"


@pytest.fixture
async def mcp_url() -> AsyncIterator[str]:
    async with serve(demo_app()) as base:
        yield f"{base}/mcp"


@pytest.fixture
def make_app(tmp_path: Path) -> Callable[..., Hargent]:
    def factory(agents: list[Agent] | None = None, **kwargs: Any) -> Hargent:
        settings = kwargs.pop("settings", None) or Settings(
            data_dir=tmp_path / "data", default_model="fake", _env_file=None
        )
        return Hargent(agents=agents, settings=settings, **kwargs)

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
