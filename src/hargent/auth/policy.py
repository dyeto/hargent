"""Default PolicyProvider: owners and admins only, default deny; approval for write and destructive tools."""

from __future__ import annotations

from typing import Any

from langchain.agents.middleware import InterruptOnConfig

from hargent.domain.agent import AgentSpec
from hargent.domain.mcp import McpToolSchema
from hargent.domain.models import Principal
from hargent.domain.policy import Decision, QueryFilter, ResourceRef, ToolDecision, ToolRef
from hargent.mcp.provider import matches
from hargent.mcp.tools import model_tool_name

DEFAULT_ASK = ["@write", "@destructive"]
DECISIONS = ["approve", "edit", "reject", "respond"]


class DefaultPolicy:
    """Owners have full rights on their resources; admins on everything; default deny.

    Agents declared in code are usable by every signed-in user.
    """

    def __init__(self, default_ask: list[str] | None = None) -> None:
        self.default_ask = default_ask if default_ask is not None else DEFAULT_ASK

    async def check(self, p: Principal, action: str, resource: ResourceRef) -> Decision:
        if p.is_admin:
            return Decision(allowed=True, reason="admin")
        if resource.owner_id is not None and resource.owner_id == p.id:
            return Decision(allowed=True, reason="owner")
        if resource.type == "agent" and action == "use":
            return Decision(allowed=True, reason="code agent")
        return Decision(allowed=False, reason="default deny")

    async def filter(self, p: Principal, resource_type: str, action: str) -> QueryFilter:
        # Chat lists show the user's own resources, admins included.
        return QueryFilter(owner_id=p.id)

    async def tool_decision(self, p: Principal, tool: ToolRef, args: dict[str, Any]) -> ToolDecision:
        if any(tag in tool.tags for tag in self.default_ask if tag.startswith("@")):
            return ToolDecision(action="ask", reason="write tool")
        return ToolDecision(action="allow")

    def interrupt_on(self, spec: AgentSpec, catalog: list[McpToolSchema]) -> dict[str, InterruptOnConfig]:
        refs = {ref.server: ref for ref in spec.tools.mcp}
        out: dict[str, InterruptOnConfig] = {}
        for tool in catalog:
            selectors = refs[tool.server].approval
            if selectors is None:
                selectors = self.default_ask
            if any(matches(s, tool) for s in selectors):
                out[model_tool_name(tool.server, tool.name)] = InterruptOnConfig(
                    allowed_decisions=list(DECISIONS), description=f"{tool.server}: {tool.name}"
                )
        return out
