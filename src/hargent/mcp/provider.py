"""MCP tools of an agent: references in the spec → catalog entries and `McpTool` objects."""

from __future__ import annotations

import json
import logging
from fnmatch import fnmatchcase
from functools import partial

from langchain_core.tools import BaseTool

from hargent.domain.agent import McpToolsRef
from hargent.domain.mcp import McpServer, McpToolSchema
from hargent.domain.tools import ToolInfo, Toolset, first_sentence
from hargent.interfaces.mcp_connection_pool import McpConnectionPool
from hargent.interfaces.repositories import ToolListRepo
from hargent.mcp.catalog import McpToolCatalog
from hargent.mcp.errors import McpAuthRequired
from hargent.mcp.tools import McpTool, model_tool_name, wait_for_connection

SUMMARY_CHARS = 150  # a server's `instructions` in the *Toolsets* list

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

    def __init__(
        self, servers: list[McpServer], pool: McpConnectionPool, store: ToolListRepo | None = None
    ) -> None:
        self.servers = {s.name: s for s in servers}
        self.disabled: set[str] = set()  # servers agents get no tools from (a plugin's, until filled in)
        self.pool = pool
        self.catalog = McpToolCatalog(pool, store)
        self._tools: dict[tuple[str, str], McpTool] = {}  # by (server, model-facing name), reused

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
        return [info for info, _ in await self.current(refs)]

    async def tools(self, refs: list[McpToolsRef]) -> list[BaseTool]:
        return [tool for _, tool in await self.current(refs)]

    async def current(self, refs: list[McpToolsRef]) -> list[tuple[ToolInfo, BaseTool]]:
        """The tools of `refs` as the catalog lists them now, each with its info (approval rules)."""
        return [pair for toolset in await self.toolsets(refs) for pair in toolset.tools or []]

    async def toolsets(self, refs: list[McpToolsRef]) -> list[Toolset]:
        """The servers of `refs` with their tools as the catalog lists them now. A server whose tools
        cannot be listed (nobody has connected to it, or it is unreachable and none are stored) has none."""
        out: list[Toolset] = []
        for ref in refs:
            if ref.server in self.disabled:
                continue
            server = self.server(ref.server)
            schemas: list[McpToolSchema] | None
            try:
                schemas = selected(ref, await self.catalog.tools(server))
            except McpAuthRequired:
                schemas = None
            except Exception as exc:  # noqa: BLE001 - an unreachable server leaves the others usable
                log.warning("Cannot list the tools of MCP server %s: %s", server.name, exc)
                schemas = None
            tools = None if schemas is None else [self._tool(ref, server, s) for s in schemas]
            instructions = first_sentence(self.catalog.instructions(server), SUMMARY_CHARS)
            per_user = server.auth_type in ("oauth", "api_key")
            out.append(
                Toolset(
                    name=server.name,
                    title=server.title or server.name,
                    summary=server.description or instructions or server.title or server.name,
                    tools=tools,
                    pinned={
                        info.name
                        for info, _ in tools or []
                        if any(matches(s, info.tool, info.tags) for s in ref.always_load)
                    },
                    tokens=sum(len(json.dumps(_definition(s))) for s in schemas or []) // 4,
                    connect=partial(wait_for_connection, server, self.pool) if per_user else None,
                )
            )
        return out

    def _tool(self, ref: McpToolsRef, server: McpServer, schema: McpToolSchema) -> tuple[ToolInfo, BaseTool]:
        info = ToolInfo(
            name=model_tool_name(schema.server, schema.name),
            title=schema.title,
            description=schema.description,
            source="mcp",
            server=schema.server,
            tags=schema.tags,
            approval=approval_of(ref, server, schema),
        )
        key = (server.name, info.name)
        tool = self._tools.get(key)
        if tool is None or tool.server is not server or tool.tool != schema:
            tool = self._tools[key] = McpTool(server, schema, self.pool)
        return info, tool


def _definition(schema: McpToolSchema) -> dict[str, object]:
    """What the model is sent for a tool."""
    return {"name": schema.name, "description": schema.description, "parameters": schema.input_schema}
