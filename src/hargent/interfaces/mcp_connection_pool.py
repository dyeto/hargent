"""McpConnectionPool: persistent MCP client sessions."""

from __future__ import annotations

from typing import Any, Protocol

from mcp import ClientSession
from mcp.types import CallToolResult

from hargent.domain.mcp import ConnectionScope, McpServer


class McpConnectionPool(Protocol):
    """A user-scope session is signed with the user's own credentials, from `connections`
    (`hargent.mcp.connections.Connections`; None: per-user servers cannot connect)."""

    connections: Any
    instructions: dict[str, str]  # by server name: the `instructions` it sent on connecting

    async def session(self, server: McpServer, scope: ConnectionScope) -> ClientSession: ...
    async def call_tool(
        self, server: McpServer, scope: ConnectionScope, name: str, args: dict[str, Any]
    ) -> CallToolResult:
        """Raises `McpCallFailed` with the server's answer when the connection breaks during the call."""
        ...

    async def invalidate(self, server_id: str, user_id: str | None = None) -> None: ...
    async def close(self) -> None: ...
