"""McpToolCatalog: the tool schemas of each MCP server, kept in memory and stored (`ToolListRepo`)."""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta

from hargent.domain.ids import utcnow
from hargent.domain.mcp import ConnectionScope, McpServer, McpToolSchema, StoredToolList
from hargent.interfaces.mcp_connection_pool import McpConnectionPool
from hargent.interfaces.repositories import ToolListRepo
from hargent.mcp.errors import McpAuthRequired

MAX_TOOLS = 500
MAX_PAGES = 20
READ_AGAIN_S = 300  # a list in memory is read from the store again after this, for other processes' lists
LIST_AGAIN = timedelta(hours=1)  # a stored list is fetched from the server again after this
RETRY_S = 300  # after a failed fetch, the stored list is used without trying again for this long
log = logging.getLogger(__name__)


def fingerprint(server: McpServer) -> str:
    """Changes with any setting of the server: its list is fetched again."""
    return hashlib.sha256(json.dumps(server.model_dump(mode="json"), sort_keys=True).encode()).hexdigest()


@dataclass
class _Entry:
    fingerprint: str
    tools: list[McpToolSchema]
    instructions: str
    listed_at: datetime
    read_at: float  # time.monotonic() when it came from the store or the server
    failed_at: float | None = None


class McpToolCatalog:
    def __init__(
        self,
        pool: McpConnectionPool,
        store: ToolListRepo | None = None,
        clock: Callable[[], datetime] = utcnow,
    ) -> None:
        self.pool = pool
        self.store = store
        self.clock = clock
        self._cache: dict[str, _Entry] = {}
        self._stale: set[str] = set()  # servers whose stored list is fetched again at once
        self._locks: dict[str, asyncio.Lock] = {}

    def has(self, server: McpServer) -> bool:
        """Whether this process holds the server's tools for its current settings."""
        entry = self._cache.get(server.id)
        return entry is not None and entry.fingerprint == fingerprint(server)

    async def known(self, server: McpServer) -> bool:
        """Whether the server's tools are known, here or in the store."""
        if self.has(server):
            return True
        stored = await self.store.get(server.name) if self.store is not None else None
        return stored is not None and stored.fingerprint == fingerprint(server)

    async def tools(self, server: McpServer) -> list[McpToolSchema]:
        """The server's tools: from memory, else the store, else the server (a stored list older than
        `LIST_AGAIN` is fetched again; when that fails, the stored one is used). Raises `McpAuthRequired`
        for a per-user server nobody has connected to and whose tools are not stored."""
        key = fingerprint(server)
        async with self._locks.setdefault(server.id, asyncio.Lock()):
            entry = self._cache.get(server.id)
            if entry is not None and entry.fingerprint != key:
                entry = None
            if entry is None or time.monotonic() - entry.read_at > READ_AGAIN_S:
                entry = await self._stored(server, key) or entry
            if entry is not None and not self._due(server, entry):
                return entry.tools
            try:
                tools = await self.discover(server)
                instructions = self.pool.instructions.get(server.name, "")
            except Exception as exc:
                if entry is None:
                    raise
                if not isinstance(exc, McpAuthRequired):
                    log.warning("Cannot list the tools of MCP server %s again: %s", server.name, exc)
                entry.failed_at = time.monotonic()
                return entry.tools
            entry = _Entry(key, tools, instructions, self.clock(), time.monotonic())
            self._cache[server.id] = entry
            self._stale.discard(server.id)
            if self.store is not None:
                stored = StoredToolList(
                    server=server.name,
                    fingerprint=key,
                    tools=tools,
                    instructions=instructions,
                    listed_at=entry.listed_at,
                )
                await self.store.put(stored)
            return tools

    async def _stored(self, server: McpServer, key: str) -> _Entry | None:
        stored = await self.store.get(server.name) if self.store is not None else None
        if stored is None or stored.fingerprint != key:
            return None
        entry = _Entry(key, stored.tools, stored.instructions, stored.listed_at, time.monotonic())
        self._cache[server.id] = entry
        return entry

    def instructions(self, server: McpServer) -> str:
        """What the server said about itself when its tools were last listed (after `tools`)."""
        entry = self._cache.get(server.id)
        return entry.instructions if entry is not None else ""

    def _due(self, server: McpServer, entry: _Entry) -> bool:
        """Whether to fetch the list from the server again."""
        if entry.failed_at is not None and time.monotonic() - entry.failed_at < RETRY_S:
            return False
        return server.id in self._stale or self.clock() - entry.listed_at > LIST_AGAIN

    async def discover(self, server: McpServer) -> list[McpToolSchema]:
        session = await self.pool.session(server, await self._scope(server))
        schemas: list[McpToolSchema] = []
        cursor: str | None = None
        for _ in range(MAX_PAGES):
            page = await session.list_tools(cursor=cursor) if cursor else await session.list_tools()
            for tool in page.tools:
                annotations = tool.annotations.model_dump(exclude_none=True) if tool.annotations else {}
                schemas.append(
                    McpToolSchema(
                        server=server.name,
                        name=tool.name,
                        title=tool.title or annotations.get("title", ""),
                        description=tool.description or "",
                        input_schema=tool.inputSchema or {"type": "object", "properties": {}},
                        annotations=annotations,
                    )
                )
            cursor = page.nextCursor
            if not cursor or len(schemas) >= MAX_TOOLS:
                break
        return schemas[:MAX_TOOLS]

    async def _scope(self, server: McpServer) -> ConnectionScope:
        """A per-user server lists its tools with a connected user's credentials (tool lists are the same
        for everyone); until someone connects, it has none."""
        if server.scope_kind == "app":
            return ConnectionScope(kind="app")
        connections = self.pool.connections
        users = await connections.users(server) if connections is not None else []
        if not users:
            raise McpAuthRequired(server.name)
        return ConnectionScope(kind="user", user_id=users[0])

    def invalidate(self, server_id: str) -> None:
        """The server's tools changed: its list is fetched again at its next use."""
        self._cache.pop(server_id, None)
        self._stale.add(server_id)
