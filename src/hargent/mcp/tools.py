"""McpTool: a user-agnostic LangChain tool for one MCP tool."""

from __future__ import annotations

import re
from datetime import timedelta
from typing import Any

from langchain_core.tools import BaseTool
from langchain_mcp_adapters.tools import _convert_call_tool_result, _handle_mcp_tool_error
from langgraph.runtime import get_runtime
from langgraph.types import interrupt

from hargent.domain.mcp import ConnectionScope, McpServer, McpToolSchema
from hargent.interfaces.mcp_connection_pool import McpConnectionPool

_NAME_RE = re.compile(r"[^a-zA-Z0-9_-]")
CONNECTED = "connected"  # the answer to a connect request once the user has connected


def model_tool_name(server: str, tool: str) -> str:
    """Model-facing name `<server>__<tool>`, sanitized and length-limited."""
    return _NAME_RE.sub("_", f"{server}__{tool}")[:64]


class McpTool(BaseTool):
    server: McpServer
    tool: McpToolSchema
    pool: Any  # McpConnectionPool
    response_format: str = "content_and_artifact"

    def __init__(self, server: McpServer, tool: McpToolSchema, pool: McpConnectionPool) -> None:
        super().__init__(
            name=model_tool_name(server.name, tool.name),
            description=tool.description or f"{tool.name} ({server.name})",
            args_schema=tool.input_schema,
            server=server,
            tool=tool,
            pool=pool,
            handle_tool_error=_handle_mcp_tool_error,
            metadata={"server": server.name, "tool": tool.name, "tags": tool.tags},
        )

    def _run(self, *args: Any, **kwargs: Any) -> Any:
        raise NotImplementedError("MCP tools are async only")

    async def _arun(self, *args: Any, run_manager: Any = None, **kwargs: Any) -> Any:
        scope = self._scope()
        if scope.user_id is None:
            return _convert_call_tool_result(await self._call(scope, kwargs))
        connections = self.pool.connections
        if not await self._connected(scope.user_id):
            return self._not_connected()
        try:
            result = await self._call(scope, kwargs)
        except Exception:
            if await connections.headers(self.server, scope.user_id) is not None:
                raise
            # The server refused the user's token or key (now dropped): ask them to connect again.
            await self.pool.invalidate(self.server.id, scope.user_id)
            if not await self._connected(scope.user_id):
                return self._not_connected()
            result = await self._call(scope, kwargs)
        await connections.used(self.server, scope.user_id)
        return _convert_call_tool_result(result)

    async def _call(self, scope: ConnectionScope, args: dict[str, Any]) -> Any:
        session = await self.pool.session(self.server, scope)
        return await session.call_tool(
            self.tool.name, args, read_timeout_seconds=timedelta(seconds=self.server.timeout_s)
        )

    async def _connected(self, user_id: str) -> bool:
        """Whether the user has a connection; without one, the run waits for them to connect."""
        while await self.pool.connections.headers(self.server, user_id) is None:
            answer = interrupt(
                {
                    "kind": "mcp_auth",
                    "server": self.server.name,
                    "title": self.server.title or self.server.name,
                    "auth_type": self.server.auth_type,
                    "help_url": self.server.api_key.help_url if self.server.auth_type == "api_key" else "",
                }
            )
            if answer != CONNECTED:
                return False
        return True

    def _not_connected(self) -> tuple[str, None]:
        title = self.server.title or self.server.name
        return f"The user did not connect their {title} account, so {self.tool.name} did not run.", None

    def _scope(self) -> ConnectionScope:
        if self.server.scope_kind == "app":
            return ConnectionScope(kind="app")
        ctx = get_runtime().context  # RunContext of the current run
        return ConnectionScope(kind="user", user_id=ctx.principal.id)
