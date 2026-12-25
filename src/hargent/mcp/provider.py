"""McpToolProvider: AgentSpec MCP references → McpTool list (ARCHITECTURE 6.2, 11.3)."""

from __future__ import annotations

from fnmatch import fnmatchcase

from langchain_core.tools import BaseTool

from hargent.domain.agent import AgentSpec, McpToolsRef
from hargent.domain.mcp import McpServer, McpToolSchema
from hargent.interfaces.mcp_connection_pool import McpConnectionPool
from hargent.mcp.catalog import McpToolCatalog
from hargent.mcp.tools import McpTool


def matches(selector: str, tool: McpToolSchema) -> bool:
    if selector.startswith("@"):
        return selector in tool.tags
    return fnmatchcase(tool.name, selector)


def selected(ref: McpToolsRef, tools: list[McpToolSchema]) -> list[McpToolSchema]:
    return [
        t
        for t in tools
        if any(matches(s, t) for s in ref.include) and not any(matches(s, t) for s in ref.exclude)
    ]


class McpToolProvider:
    """`ToolProvider` for MCP servers registered with Hargent."""

    def __init__(self, servers: list[McpServer], pool: McpConnectionPool) -> None:
        self.servers = {s.name: s for s in servers}
        self.pool = pool
        self.catalog = McpToolCatalog(pool)

    def server(self, name: str) -> McpServer:
        if name not in self.servers:
            raise KeyError(f"Unknown MCP server '{name}'")
        return self.servers[name]

    async def catalog_for(self, spec: AgentSpec) -> list[McpToolSchema]:
        out: list[McpToolSchema] = []
        for ref in spec.tools.mcp:
            out.extend(selected(ref, await self.catalog.tools(self.server(ref.server))))
        return out

    async def tools_for(self, spec: AgentSpec) -> list[BaseTool]:
        tools: list[BaseTool] = []
        for schema in await self.catalog_for(spec):
            tools.append(McpTool(self.server(schema.server), schema, self.pool))
        return tools
