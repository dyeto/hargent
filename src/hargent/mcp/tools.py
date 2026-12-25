"""McpTool: a user-agnostic LangChain tool for one MCP tool (ARCHITECTURE 11.3)."""

from __future__ import annotations

import re
from datetime import timedelta
from typing import Any

from langchain_core.tools import BaseTool
from langchain_mcp_adapters.tools import _convert_call_tool_result, _handle_mcp_tool_error
from langgraph.runtime import get_runtime

from hargent.domain.mcp import ConnectionScope, McpServer, McpToolSchema
from hargent.interfaces.mcp_connection_pool import McpConnectionPool

_NAME_RE = re.compile(r"[^a-zA-Z0-9_-]")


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
        session = await self.pool.session(self.server, self._scope())
        result = await session.call_tool(
            self.tool.name, kwargs, read_timeout_seconds=timedelta(seconds=self.server.timeout_s)
        )
        return _convert_call_tool_result(result)

    def _scope(self) -> ConnectionScope:
        if self.server.scope_kind == "app":
            return ConnectionScope(kind="app")
        ctx = get_runtime().context  # RunContext of the current run
        return ConnectionScope(kind="user", user_id=ctx.principal.id)
