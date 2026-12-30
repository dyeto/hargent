"""MCP tools of an agent: references in the spec → catalog entries and `McpTool` objects."""

from __future__ import annotations

import logging
from fnmatch import fnmatchcase

from langchain_core.tools import BaseTool

from hargent.domain.agent import McpToolsRef
from hargent.domain.mcp import McpServer, McpToolSchema
from hargent.domain.tools import ToolInfo
from hargent.interfaces.mcp_connection_pool import McpConnectionPool
from hargent.mcp.catalog import McpToolCatalog
from hargent.mcp.errors import McpAuthRequired
from hargent.mcp.tools import McpTool, model_tool_name

log = logging.getLogger(__name__)


def matches(selector: str, name: str, tags: list[str]) -> bool:
    """A selector is a tag (`@write`) or a tool-name glob."""
    if selector.startswith("@"):
        return selector in tags
    return fnmatchcase(name, selector)


def selected(ref: McpToolsRef, tools: list[McpToolSchema]) -> list[McpToolSchema]:
    return [
        t
        for t in tools
        if any(matches(s, t.name, t.tags) for s in ref.include)
        and not any(matches(s, t.name, t.tags) for s in ref.exclude)
    ]


def approval_of(ref: McpToolsRef, server: McpServer, schema: McpToolSchema) -> bool | None:
    """Whether a tool asks: the agent's `approval` list, else the server's, else the policy default."""
    rules = ref.approval if ref.approval is not None else server.approval
    return None if rules is None else any(matches(s, schema.name, schema.tags) for s in rules)


class McpToolProvider:
    """MCP servers registered with Hargent, by name."""

    def __init__(self, servers: list[McpServer], pool: McpConnectionPool) -> None:
        self.servers = {s.name: s for s in servers}
        self.disabled: set[str] = set()  # servers agents get no tools from (a plugin's, until filled in)
        self.pool = pool
        self.catalog = McpToolCatalog(pool)

    def server(self, name: str) -> McpServer:
        if name not in self.servers:
            raise KeyError(f"Unknown MCP server '{name}'")
        return self.servers[name]

    async def put(self, server: McpServer) -> None:
        """Add or replace a server; connections and tool schemas of its previous version are dropped."""
        if (old := self.servers.get(server.name)) is not None:
            self.catalog.invalidate(old.id)
            await self.pool.invalidate(old.id)
        self.servers[server.name] = server

    async def remove(self, name: str) -> None:
        self.disabled.discard(name)
        if (old := self.servers.pop(name, None)) is not None:
            self.catalog.invalidate(old.id)
            await self.pool.invalidate(old.id)

    async def schemas(self, refs: list[McpToolsRef]) -> list[tuple[McpToolsRef, McpToolSchema]]:
        out: list[tuple[McpToolsRef, McpToolSchema]] = []
        for ref in refs:
            if ref.server in self.disabled:
                log.info("MCP server %s is disabled: its tools are left out", ref.server)
                continue
            try:
                tools = await self.catalog.tools(self.server(ref.server))
            except McpAuthRequired:
                # A per-user server nobody has connected to yet: its tools appear once someone does.
                log.info("MCP server %s has no tools until a user connects to it", ref.server)
                continue
            for schema in selected(ref, tools):
                out.append((ref, schema))
        return out

    async def infos(self, refs: list[McpToolsRef]) -> list[ToolInfo]:
        return [
            ToolInfo(
                name=model_tool_name(schema.server, schema.name),
                title=schema.title,
                description=schema.description,
                source="mcp",
                server=schema.server,
                tags=schema.tags,
                approval=approval_of(ref, self.server(ref.server), schema),
            )
            for ref, schema in await self.schemas(refs)
        ]

    async def tools(self, refs: list[McpToolsRef]) -> list[BaseTool]:
        return [McpTool(self.server(s.server), s, self.pool) for _, s in await self.schemas(refs)]
