"""ToolProvider: the tools of an agent (ARCHITECTURE 6.2, 11.3)."""

from __future__ import annotations

from typing import Protocol

from langchain_core.tools import BaseTool

from hargent.domain.agent import AgentSpec
from hargent.domain.mcp import McpToolSchema


class ToolProvider(Protocol):
    async def tools_for(self, spec: AgentSpec) -> list[BaseTool]:
        """User-agnostic tools bound into the cached graph; the user is resolved at call time."""
        ...

    async def catalog_for(self, spec: AgentSpec) -> list[McpToolSchema]:
        """MCP tool schemas selected by the spec (used for approval rules)."""
        ...
