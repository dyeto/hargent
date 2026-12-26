"""ToolProvider: the tools of an agent."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Protocol

from langchain_core.tools import BaseTool

from hargent.domain.agent import AgentSpec, CodeTools
from hargent.domain.tools import ToolInfo


class ToolProvider(Protocol):
    async def tools_for(self, spec: AgentSpec, code: Sequence[CodeTools] = ()) -> list[BaseTool]:
        """User-agnostic tools bound into the cached graph; the user is resolved at call time."""
        ...

    async def catalog_for(self, spec: AgentSpec, code: Sequence[CodeTools] = ()) -> list[ToolInfo]:
        """Every tool the model sees, from every source: approval rules and display info."""
        ...
