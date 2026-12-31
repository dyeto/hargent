"""ToolsetMiddleware: a built-in agent's MCP tools, worked out at each model call from the current catalog."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

from langchain.agents.middleware import AgentMiddleware, ModelRequest, ModelResponse
from langchain.agents.middleware.types import ToolCallRequest
from langchain_core.messages import ToolMessage
from langchain_core.tools import BaseTool
from langgraph.types import Command

from hargent.domain.agent import AgentSpec
from hargent.domain.tools import ToolInfo
from hargent.interfaces.tool_provider import ToolProvider


class ToolsetMiddleware(AgentMiddleware):
    """Adds the agent's MCP tools to each model request, as their servers list them now (a user who just
    connected, a server listing new tools), and runs them: they are not part of the compiled graph."""

    def __init__(self, tools: ToolProvider, spec: AgentSpec) -> None:
        super().__init__()
        self.provider = tools
        self.spec = spec

    async def current(self) -> list[tuple[ToolInfo, BaseTool]]:
        return await self.provider.mcp_tools(self.spec)

    async def awrap_model_call(
        self, request: ModelRequest, handler: Callable[[ModelRequest], Awaitable[ModelResponse]]
    ) -> ModelResponse:
        tools = [tool for _, tool in await self.current()]
        if tools:
            request = request.override(tools=[*request.tools, *tools])
        return await handler(request)

    async def awrap_tool_call(
        self,
        request: ToolCallRequest,
        handler: Callable[[ToolCallRequest], Awaitable[ToolMessage | Command[Any]]],
    ) -> ToolMessage | Command[Any]:
        if request.tool is None:
            name = request.tool_call["name"]
            tool = next((t for _, t in await self.current() if t.name == name), None)
            if tool is not None:
                request = request.override(tool=tool)
        return await handler(request)
