"""ToolProvider: the tools of an agent."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Protocol

from langchain_core.tools import BaseTool

from hargent.domain.agent import AgentSpec, CodeTools, SubagentSpec
from hargent.domain.tools import ToolInfo, Toolset


class ToolProvider(Protocol):
    async def tools_for(
        self, spec: AgentSpec | SubagentSpec, code: Sequence[CodeTools] = (), mcp: bool = True
    ) -> list[BaseTool]:
        """User-agnostic tools bound into the cached graph; the user is resolved at call time. `mcp`:
        with the MCP tools (built-in agents get theirs at each model call, `mcp_tools`)."""
        ...

    async def mcp_tools(self, spec: AgentSpec | SubagentSpec) -> list[tuple[ToolInfo, BaseTool]]:
        """The agent's MCP tools as their servers list them now, each with its info."""
        ...

    async def toolsets(self, spec: AgentSpec | SubagentSpec) -> list[Toolset]:
        """The agent's MCP servers, each with its tools as listed now (none when not known yet)."""
        ...

    async def catalog_for(
        self, spec: AgentSpec | SubagentSpec, code: Sequence[CodeTools] = (), mcp: bool = True
    ) -> list[ToolInfo]:
        """Every tool the model sees, from every source: approval rules and display info."""
        ...
