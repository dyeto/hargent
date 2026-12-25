"""Tool references for agents declared in code (ARCHITECTURE 17)."""

from __future__ import annotations

import re
from dataclasses import dataclass
from urllib.parse import urlparse

from hargent.domain.agent import McpToolsRef
from hargent.domain.mcp import McpServer


@dataclass(frozen=True)
class McpReference:
    server: McpServer
    ref: McpToolsRef


def mcp(
    url: str,
    *,
    name: str | None = None,
    include: list[str] | None = None,
    exclude: list[str] | None = None,
    approval: list[str] | None = None,
    headers: dict[str, str] | None = None,
    timeout_s: float = 30.0,
) -> McpReference:
    """Use the tools of an MCP server (streamable HTTP).

    `include` / `exclude` / `approval` take tool names, globs or tags (`@read_only`, `@write`,
    `@destructive`). Without `approval`, tools that are not read-only ask for approval.
    """
    server_name = name or _name_from(url)
    server = McpServer(name=server_name, url=url, headers=headers or {}, timeout_s=timeout_s)
    ref = McpToolsRef(server=server_name, include=include or ["*"], exclude=exclude or [], approval=approval)
    return McpReference(server=server, ref=ref)


def _name_from(url: str) -> str:
    parsed = urlparse(url)
    host = (parsed.hostname or "mcp").split(".")[0]
    base = f"{host}_{parsed.port}" if parsed.port else host
    return re.sub(r"[^a-zA-Z0-9_-]", "_", base)
