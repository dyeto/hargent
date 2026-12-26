"""McpToolCatalog: tool schemas per server version."""

from __future__ import annotations

import asyncio

from hargent.domain.mcp import ConnectionScope, McpServer, McpToolSchema
from hargent.interfaces.mcp_connection_pool import McpConnectionPool

MAX_TOOLS = 500
MAX_PAGES = 20


class McpToolCatalog:
    def __init__(self, pool: McpConnectionPool) -> None:
        self.pool = pool
        self._cache: dict[tuple[str, int], list[McpToolSchema]] = {}
        self._locks: dict[tuple[str, int], asyncio.Lock] = {}

    async def tools(self, server: McpServer) -> list[McpToolSchema]:
        key = (server.id, server.version)
        async with self._locks.setdefault(key, asyncio.Lock()):
            if key not in self._cache:
                self._cache[key] = await self.discover(server)
            return self._cache[key]

    async def discover(self, server: McpServer) -> list[McpToolSchema]:
        session = await self.pool.session(server, ConnectionScope(kind="app"))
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

    def invalidate(self, server_id: str) -> None:
        for key in [k for k in self._cache if k[0] == server_id]:
            del self._cache[key]
