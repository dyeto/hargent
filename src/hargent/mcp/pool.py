"""Persistent MCP client sessions, keyed by server version and scope."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from dataclasses import dataclass, field

import httpx
from mcp import ClientSession
from mcp.client.sse import sse_client
from mcp.client.stdio import StdioServerParameters, stdio_client
from mcp.client.streamable_http import streamable_http_client

from hargent.domain.mcp import ConnectionScope, McpServer
from hargent.mcp.errors import McpTemporarilyUnavailable

log = logging.getLogger(__name__)

PoolKey = tuple[str, int, str | None]


@dataclass
class _Connection:
    session: ClientSession
    task: asyncio.Task[None]
    stop: asyncio.Event
    last_used: float = field(default_factory=time.monotonic)

    @property
    def alive(self) -> bool:
        return not self.task.done()


class SessionPool:
    """`McpConnectionPool`: one long-lived `ClientSession` per key, opened and closed by its own task
    (anyio contexts must exit in the task that entered them)."""

    def __init__(self, idle_timeout_s: float = 900, connect_timeout_s: float = 20) -> None:
        self.idle_timeout_s = idle_timeout_s
        self.connect_timeout_s = connect_timeout_s
        self._conns: dict[PoolKey, _Connection] = {}
        self._locks: dict[PoolKey, asyncio.Lock] = {}

    @staticmethod
    def key(server: McpServer, scope: ConnectionScope) -> PoolKey:
        return (server.id, server.version, scope.user_id if scope.kind == "user" else None)

    async def session(self, server: McpServer, scope: ConnectionScope) -> ClientSession:
        await self._evict_idle()
        key = self.key(server, scope)
        async with self._locks.setdefault(key, asyncio.Lock()):
            conn = self._conns.get(key)
            if conn is None or not conn.alive:
                conn = await self._open(server)
                self._conns[key] = conn
            conn.last_used = time.monotonic()
            return conn.session

    async def invalidate(self, server_id: str, user_id: str | None = None) -> None:
        for key in [k for k in self._conns if k[0] == server_id and (user_id is None or k[2] == user_id)]:
            await self._close(key)

    async def close(self) -> None:
        for key in list(self._conns):
            await self._close(key)

    async def _open(self, server: McpServer) -> _Connection:
        loop = asyncio.get_running_loop()
        ready: asyncio.Future[ClientSession] = loop.create_future()
        stop = asyncio.Event()

        async def hold() -> None:
            try:
                async with contextlib.AsyncExitStack() as stack:
                    read, write = await stack.enter_async_context(_streams(server))
                    session = await stack.enter_async_context(ClientSession(read, write))
                    await session.initialize()
                    ready.set_result(session)
                    await stop.wait()
            except BaseException as exc:  # noqa: BLE001 - report connect failures to the caller
                if not ready.done():
                    ready.set_exception(exc)
                elif not isinstance(exc, asyncio.CancelledError):
                    log.warning("MCP connection to %s closed: %s", server.name, exc)

        task = asyncio.create_task(hold(), name=f"mcp:{server.name}")
        try:
            session = await asyncio.wait_for(asyncio.shield(ready), self.connect_timeout_s)
        except Exception as exc:
            stop.set()
            task.cancel()
            raise McpTemporarilyUnavailable(f"{server.name}: {exc}") from exc
        return _Connection(session=session, task=task, stop=stop)

    async def _close(self, key: PoolKey) -> None:
        conn = self._conns.pop(key, None)
        if conn is None:
            return
        conn.stop.set()
        with contextlib.suppress(Exception, asyncio.CancelledError):
            await asyncio.wait_for(conn.task, 5)

    async def _evict_idle(self) -> None:
        now = time.monotonic()
        for key, conn in list(self._conns.items()):
            if not conn.alive or now - conn.last_used > self.idle_timeout_s:
                await self._close(key)


@contextlib.asynccontextmanager
async def _streams(server: McpServer):
    """Read and write streams for the server's transport."""
    if server.transport == "stdio":
        params = StdioServerParameters(
            command=server.command or "", args=server.args, env=server.env, cwd=server.cwd
        )
        async with stdio_client(params) as (read, write):
            yield read, write
    elif server.transport == "sse":
        async with sse_client(
            server.url or "",
            headers=server.headers,
            timeout=server.timeout_s,
            sse_read_timeout=server.sse_read_timeout_s,
        ) as (read, write):
            yield read, write
    else:
        timeout = httpx.Timeout(server.timeout_s, read=server.sse_read_timeout_s)
        async with (
            httpx.AsyncClient(headers=server.headers, timeout=timeout, follow_redirects=True) as http,
            streamable_http_client(server.url or "", http_client=http) as (read, write, _),
        ):
            yield read, write
