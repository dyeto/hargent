"""McpTool: a user-agnostic LangChain tool for one MCP tool."""

from __future__ import annotations

import re
from typing import Any

import httpx
from langchain_core.tools import BaseTool, ToolException
from langchain_mcp_adapters.tools import (
    _convert_call_tool_result,
    _handle_mcp_tool_error,
    _MCPToolExecutionError,
)
from langgraph.runtime import get_runtime
from langgraph.types import interrupt
from mcp.shared.exceptions import McpError

from hargent.domain.mcp import ConnectionScope, McpServer, McpToolSchema
from hargent.interfaces.mcp_connection_pool import McpConnectionPool
from hargent.mcp.errors import McpAuthRequired, McpCallFailed, McpTemporarilyUnavailable

_NAME_RE = re.compile(r"[^a-zA-Z0-9_-]")
CONNECTED = "connected"  # the answer to a connect request once the user has connected


def model_tool_name(server: str, tool: str) -> str:
    """Model-facing name `<server>__<tool>`, sanitized and length-limited."""
    return _NAME_RE.sub("_", f"{server}__{tool}")[:64]


async def wait_for_connection(server: McpServer, pool: McpConnectionPool, user_id: str) -> bool:
    """Whether the user has a connection to a per-user server; without one, the run waits for them to
    connect (the chat's Connect card). False when they decline."""
    while await pool.connections.headers(server, user_id) is None:
        answer = interrupt(
            {
                "kind": "mcp_auth",
                "server": server.name,
                "title": server.title or server.name,
                "auth_type": server.auth_type,
                "help_url": server.api_key.help_url if server.auth_type == "api_key" else "",
            }
        )
        if answer != CONNECTED:
            return False
    return True


def _tool_error(error: ToolException) -> Any:
    """A failed call is the tool's error result: the server's own error content, or why the call
    could not run."""
    if isinstance(error, _MCPToolExecutionError):
        return _handle_mcp_tool_error(error)
    return str(error)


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
            handle_tool_error=_tool_error,
            metadata={"server": server.name, "tool": tool.name, "tags": tool.tags},
        )

    def _run(self, *args: Any, **kwargs: Any) -> Any:
        raise NotImplementedError("MCP tools are async only")

    async def _arun(self, *args: Any, run_manager: Any = None, **kwargs: Any) -> Any:
        scope = self._scope()
        if scope.user_id is None:
            return _convert_call_tool_result(await self._call(scope, kwargs))
        if self.server.auth_type == "obo":
            return await self._on_behalf_of(scope.user_id, scope, kwargs)
        connections = self.pool.connections
        if not await self._connected(scope.user_id):
            return self._not_connected()
        try:
            result = await self._call(scope, kwargs)
        except (ToolException, McpAuthRequired):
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
        """The call's result; a failure (server error, timeout, unreachable server) becomes the tool's
        error result, so the agent sees why and the run goes on."""
        try:
            return await self.pool.call_tool(self.server, scope, self.tool.name, args)
        except McpAuthRequired:
            raise
        except (McpCallFailed, McpTemporarilyUnavailable, McpError, OSError, httpx.HTTPError) as exc:
            title = self.server.title or self.server.name
            raise ToolException(f"{title} could not run {self.tool.name}: {exc}") from exc

    async def _on_behalf_of(self, user_id: str, scope: ConnectionScope, args: dict[str, Any]) -> Any:
        """A server used with the account the user signed in to Hargent with: no Connect card; without
        tokens from single sign-on, the tool says so."""
        title = self.server.title or self.server.name
        try:
            if await self.pool.connections.headers(self.server, user_id) is None:
                return (
                    f"{title} works with the account you sign in to Hargent with through single sign-on. "
                    f"Sign out and sign in with single sign-on to use it; {self.tool.name} did not run.",
                    None,
                )
            try:
                result = await self._call(scope, args)
            except (ToolException, McpAuthRequired):
                # The server refused the exchanged token (now forgotten): exchange again, once.
                await self.pool.invalidate(self.server.id, user_id)
                result = await self._call(scope, args)
        except McpCallFailed as exc:
            raise ToolException(f"{title} could not run {self.tool.name}: {exc}") from exc
        except McpAuthRequired as exc:
            raise ToolException(f"{title} refused the account you signed in with") from exc
        return _convert_call_tool_result(result)

    async def _connected(self, user_id: str) -> bool:
        return await wait_for_connection(self.server, self.pool, user_id)

    def _not_connected(self) -> tuple[str, None]:
        title = self.server.title or self.server.name
        return f"The user did not connect their {title} account, so {self.tool.name} did not run.", None

    def _scope(self) -> ConnectionScope:
        if self.server.scope_kind == "app":
            return ConnectionScope(kind="app")
        ctx = get_runtime().context  # RunContext of the current run
        return ConnectionScope(kind="user", user_id=ctx.principal.id)
