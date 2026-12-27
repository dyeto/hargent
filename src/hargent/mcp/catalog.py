"""McpToolCatalog: tool schemas per server version."""

from __future__ import annotations

import asyncio

from hargent.domain.mcp import ConnectionScope, McpServer, McpToolSchema
from hargent.interfaces.mcp_connection_pool import McpConnectionPool
from hargent.mcp.errors import McpAuthRequired

MAX_TOOLS = 500
MAX_PAGES = 20


class McpToolCatalog:
    def __init__(self, pool: McpConnectionPool) -> None:
        self.pool = pool
        self._cache: dict[tuple[str, int], list[McpToolSchema]] = {}
        self._locks: dict[tuple[str, int], asyncio.Lock] = {}

    def has(self, server: McpServer) -> bool:
        """Whether the server's tools are known (listed once for its current version)."""
        return (server.id, server.version) in self._cache

    async def tools(self, server: McpServer) -> list[McpToolSchema]:
        key = (server.id, server.version)
        async with self._locks.setdefault(key, asyncio.Lock()):
            if key not in self._cache:
                self._cache[key] = await self.discover(server)
            return self._cache[key]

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
        for key in [k for k in self._cache if k[0] == server_id]:
            del self._cache[key]
