"""McpConnectionPool: persistent MCP client sessions (ARCHITECTURE 6.2, 11.2)."""

from __future__ import annotations

from typing import Protocol

from mcp import ClientSession

from hargent.domain.mcp import ConnectionScope, McpServer


class McpConnectionPool(Protocol):
    async def session(self, server: McpServer, scope: ConnectionScope) -> ClientSession: ...
    async def invalidate(self, server_id: str, user_id: str | None = None) -> None: ...
    async def close(self) -> None: ...
