"""Default PolicyProvider: owners and admins only, default deny; approval for write and destructive
tools."""

from __future__ import annotations

from fnmatch import fnmatchcase
from typing import Any

from langchain.agents.middleware import InterruptOnConfig

from hargent.domain.models import Principal
from hargent.domain.policy import Decision, QueryFilter, ResourceRef, ToolDecision, ToolRef
from hargent.domain.tools import ToolInfo

DEFAULT_ASK = ["@write", "@destructive"]
DECISIONS = ["approve", "edit", "reject", "respond"]


class DefaultPolicy:
    """Owners have full rights on their resources; admins on everything; default deny.

    Agents declared in code are usable by every signed-in user.
    """

    def __init__(self, default_ask: list[str] | None = None) -> None:
        """`default_ask`: rules for tools whose source has no `approval` list (see `rule_matches`)."""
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

    def interrupt_on(self, catalog: list[ToolInfo]) -> dict[str, InterruptOnConfig]:
        out: dict[str, InterruptOnConfig] = {}
        for tool in catalog:
            ask = tool.approval
            if ask is None:
                ask = any(rule_matches(rule, tool) for rule in self.default_ask)
            if ask:
                label = f"{tool.server}: {tool.tool}" if tool.server else tool.name
                out[tool.name] = InterruptOnConfig(allowed_decisions=list(DECISIONS), description=label)
        return out


def rule_matches(rule: str, tool: ToolInfo) -> bool:
    """`@tag`, `mcp:<server>:<tool-glob>`, `code:<tool-glob>` or `builtin:<tool-glob>`."""
    if rule.startswith("@"):
        return rule in tool.tags
    source, _, rest = rule.partition(":")
    if source != tool.source:
        return False
    if source == "mcp":
        server, _, pattern = rest.partition(":")
        return fnmatchcase(tool.server or "", server) and fnmatchcase(tool.tool, pattern or "*")
    return fnmatchcase(tool.name, rest or "*")
