"""Persistent MCP client sessions, keyed by server version and scope."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from collections.abc import AsyncGenerator, Callable
from dataclasses import dataclass, field
from datetime import timedelta
from typing import TYPE_CHECKING, Any

import httpx
from mcp import ClientSession
from mcp.client.sse import sse_client
from mcp.client.stdio import StdioServerParameters, stdio_client
from mcp.client.streamable_http import streamable_http_client
from mcp.types import CallToolResult, ServerNotification, ToolListChangedNotification

from hargent.domain.mcp import ConnectionScope, McpServer
from hargent.mcp.errors import McpAuthRequired, McpCallFailed, McpTemporarilyUnavailable

if TYPE_CHECKING:
    from hargent.mcp.connections import Connections

log = logging.getLogger(__name__)

PoolKey = tuple[str, int, str | None]
BACKOFF_S = (30.0, 300.0)  # wait after a failed connect: doubles from the first value up to the second


@dataclass
class _Breaker:
    """Failed connects to a server version: new attempts wait, so a down server fails fast."""

    failures: int = 0
    retry_at: float = 0.0

    def check(self, server: McpServer) -> None:
        wait = self.retry_at - time.monotonic()
        if wait > 0:
            raise McpTemporarilyUnavailable(f"{server.name} is unavailable; retrying in {int(wait) + 1} s")

    def failed(self) -> None:
        self.failures += 1
        first, last = BACKOFF_S
        self.retry_at = time.monotonic() + min(first * 2 ** (self.failures - 1), last)


@dataclass
class _Errors:
    """The last HTTP error a connection got from its server (status, reason, body start)."""

    last: str | None = None

    async def on_response(self, response: httpx.Response) -> None:
        if response.status_code < 400:
            return
        await response.aread()
        parts = [f"{response.status_code} {response.reason_phrase}".strip()]
        if challenge := response.headers.get("www-authenticate"):
            parts.append(challenge)
        if body := response.text.strip():
            parts.append(body[:500])
        self.last = ": ".join(parts)


@dataclass
class _Connection:
    session: ClientSession
    task: asyncio.Task[None]
    stop: asyncio.Event
    errors: _Errors = field(default_factory=_Errors)
    last_used: float = field(default_factory=time.monotonic)

    @property
    def alive(self) -> bool:
        return not self.task.done()


class UserAuth(httpx.Auth):
    """Signs each request of a user's connection with their token or key, read fresh (a token near its
    expiry is refreshed). A 401 answer drops the user's credentials, so they are asked to connect again."""

    def __init__(self, connections: Connections, server: McpServer, user_id: str) -> None:
        self.connections = connections
        self.server = server
        self.user_id = user_id

    async def async_auth_flow(self, request: httpx.Request) -> AsyncGenerator[httpx.Request, httpx.Response]:
        headers = await self.connections.headers(self.server, self.user_id)
        if headers is None:
            raise McpAuthRequired(self.server.name)
        request.headers.update(headers)
        response = yield request
        if response.status_code == 401:
            await self.connections.rejected(self.server, self.user_id)

    async def dropped(self) -> bool:
        """Whether the user no longer has credentials (none yet, or refused)."""
        return await self.connections.headers(self.server, self.user_id) is None


class SessionPool:
    """`McpConnectionPool`: one long-lived `ClientSession` per key, opened and closed by its own task
    (anyio contexts must exit in the task that entered them). A user-scope connection signs its requests
    with the user's own credentials (`connections`).

    At most `max_connects` connections open at once. After a failed connect to a server version, new
    attempts fail at once for a while (`BACKOFF_S`). `on_tools_changed` is called when a server says its
    tool list changed."""

    def __init__(
        self,
        idle_timeout_s: float = 900,
        connect_timeout_s: float = 20,
        connections: Connections | None = None,
        max_connects: int = 16,
    ) -> None:
        self.idle_timeout_s = idle_timeout_s
        self.connect_timeout_s = connect_timeout_s
        self.connections = connections
        self.on_tools_changed: Callable[[McpServer], None] | None = None
        self.instructions: dict[str, str] = {}  # by server name: what it said about itself on connecting
        self._conns: dict[PoolKey, _Connection] = {}
        self._locks: dict[PoolKey, asyncio.Lock] = {}
        self._connects = asyncio.Semaphore(max_connects)
        self._breakers: dict[tuple[str, int], _Breaker] = {}

    @staticmethod
    def key(server: McpServer, scope: ConnectionScope) -> PoolKey:
        return (server.id, server.version, scope.user_id if scope.kind == "user" else None)

    async def session(self, server: McpServer, scope: ConnectionScope) -> ClientSession:
        return (await self._connection(server, scope)).session

    async def call_tool(
        self, server: McpServer, scope: ConnectionScope, name: str, args: dict[str, Any]
    ) -> CallToolResult:
        """Call a tool. If the connection breaks meanwhile (an HTTP error from the server kills it),
        fail at once with the server's answer instead of waiting for the call's timeout."""
        conn = await self._connection(server, scope)
        call = asyncio.ensure_future(
            conn.session.call_tool(name, args, read_timeout_seconds=timedelta(seconds=server.timeout_s))
        )
        try:
            await asyncio.wait({call, conn.task}, return_when=asyncio.FIRST_COMPLETED)
        except asyncio.CancelledError:
            call.cancel()
            raise
        if call.done():
            return call.result()
        call.cancel()
        raise McpCallFailed(conn.errors.last or "the connection to the server closed")

    async def _connection(self, server: McpServer, scope: ConnectionScope) -> _Connection:
        await self._evict_idle()
        key = self.key(server, scope)
        async with self._locks.setdefault(key, asyncio.Lock()):
            conn = self._conns.get(key)
            if conn is None or not conn.alive:
                breaker = self._breakers.setdefault((server.id, server.version), _Breaker())
                breaker.check(server)
                auth = self._auth(server, scope)
                async with self._connects:
                    try:
                        conn = await self._open(server, auth)
                    except McpTemporarilyUnavailable as exc:
                        if isinstance(auth, UserAuth) and await auth.dropped():
                            raise McpAuthRequired(server.name) from exc  # only this user's token was refused
                        breaker.failed()
                        raise
                self._breakers.pop((server.id, server.version), None)
                self._conns[key] = conn
            conn.last_used = time.monotonic()
            return conn

    def _auth(self, server: McpServer, scope: ConnectionScope) -> httpx.Auth | None:
        if scope.kind != "user":
            return None
        if self.connections is None or scope.user_id is None:
            raise McpAuthRequired(server.name)
        return UserAuth(self.connections, server, scope.user_id)

    async def invalidate(self, server_id: str, user_id: str | None = None) -> None:
        if user_id is None:
            for breaker_key in [k for k in self._breakers if k[0] == server_id]:
                del self._breakers[breaker_key]
        for key in [k for k in self._conns if k[0] == server_id and (user_id is None or k[2] == user_id)]:
            await self._close(key)

    async def close(self) -> None:
        for key in list(self._conns):
            await self._close(key)

    async def _open(self, server: McpServer, auth: httpx.Auth | None = None) -> _Connection:
        loop = asyncio.get_running_loop()
        ready: asyncio.Future[ClientSession] = loop.create_future()
        stop = asyncio.Event()
        errors = _Errors()

        async def hold() -> None:
            try:
                async with contextlib.AsyncExitStack() as stack:
                    read, write = await stack.enter_async_context(_streams(server, auth, errors))
                    session = await stack.enter_async_context(
                        ClientSession(read, write, message_handler=self._notifications(server))
                    )
                    hello = await session.initialize()
                    self.instructions[server.name] = hello.instructions or ""
                    ready.set_result(session)
                    await stop.wait()
            except BaseException as exc:  # noqa: BLE001 - report connect failures to the caller
                if not ready.done():
                    ready.set_exception(exc)
                elif not isinstance(exc, asyncio.CancelledError):
                    log.warning("MCP connection to %s closed: %s", server.name, errors.last or exc)

        task = asyncio.create_task(hold(), name=f"mcp:{server.name}")
        try:
            session = await asyncio.wait_for(asyncio.shield(ready), self.connect_timeout_s)
        except Exception as exc:
            stop.set()
            task.cancel()
            if isinstance(exc, McpAuthRequired):
                raise
            raise McpTemporarilyUnavailable(f"{server.name}: {errors.last or exc}") from exc
        return _Connection(session=session, task=task, stop=stop, errors=errors)

    def _notifications(self, server: McpServer):
        async def handle(message: object) -> None:
            if (
                isinstance(message, ServerNotification)
                and isinstance(message.root, ToolListChangedNotification)
                and self.on_tools_changed is not None
            ):
                log.info("MCP server %s changed its tools", server.name)
                self.on_tools_changed(server)

        return handle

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
async def _streams(server: McpServer, auth: httpx.Auth | None = None, errors: _Errors | None = None):
    """Read and write streams for the server's transport; HTTP errors are kept in `errors`."""
    hooks = {"response": [errors.on_response]} if errors else {}
    guard = server.address_guard
    transport = guard.transport() if guard is not None else None
    if server.transport == "stdio":
        params = StdioServerParameters(
            command=server.command or "", args=server.args, env=server.env, cwd=server.cwd
        )
        async with stdio_client(params) as (read, write):
            yield read, write
    elif server.transport == "sse":

        def client(headers=None, timeout=None, auth=None) -> httpx.AsyncClient:
            return httpx.AsyncClient(
                headers=headers,
                timeout=timeout,
                auth=auth,
                follow_redirects=True,
                event_hooks=hooks,
                transport=transport,
            )

        async with sse_client(
            server.url or "",
            headers=server.headers,
            timeout=server.timeout_s,
            sse_read_timeout=server.sse_read_timeout_s,
            httpx_client_factory=client,
            auth=auth,
        ) as (read, write):
            yield read, write
    else:
        timeout = httpx.Timeout(server.timeout_s, read=server.sse_read_timeout_s)
        async with (
            httpx.AsyncClient(
                headers=server.headers,
                timeout=timeout,
                follow_redirects=True,
                auth=auth,
                event_hooks=hooks,
                transport=transport,
            ) as http,
            streamable_http_client(server.url or "", http_client=http) as (read, write, _),
        ):
            yield read, write
