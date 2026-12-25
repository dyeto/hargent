"""PolicyProvider: authorization decisions (ARCHITECTURE 6.2, 13.3)."""

from __future__ import annotations

from typing import Any, Protocol

from langchain.agents.middleware import InterruptOnConfig

from hargent.domain.agent import AgentSpec
from hargent.domain.mcp import McpToolSchema
from hargent.domain.models import Principal
from hargent.domain.policy import Decision, QueryFilter, ResourceRef, ToolDecision, ToolRef


class PolicyProvider(Protocol):
    async def check(self, p: Principal, action: str, resource: ResourceRef) -> Decision: ...
    async def filter(self, p: Principal, resource_type: str, action: str) -> QueryFilter: ...
    async def tool_decision(self, p: Principal, tool: ToolRef, args: dict[str, Any]) -> ToolDecision: ...

    def interrupt_on(self, spec: AgentSpec, catalog: list[McpToolSchema]) -> dict[str, InterruptOnConfig]:
        """ "ask" rules → deepagents `interrupt_on` (model-facing tool name → config)."""
        ...
