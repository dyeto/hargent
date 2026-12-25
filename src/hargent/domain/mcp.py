"""MCP server definitions (ARCHITECTURE 5.3, 11)."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field


class ConnectionScope(BaseModel):
    """Pool key part: shared app connection, or one connection per user."""

    kind: Literal["app", "user"] = "app"
    user_id: str | None = None


class McpServer(BaseModel):
    name: str
    url: str
    transport: Literal["http"] = "http"
    title: str = ""
    description: str = ""
    headers: dict[str, str] = Field(default_factory=dict)
    timeout_s: float = 30.0
    version: int = 1

    @property
    def id(self) -> str:
        return self.name

    @property
    def scope_kind(self) -> Literal["app", "user"]:
        return "app"


class McpToolSchema(BaseModel):
    """One entry of the McpToolCatalog."""

    server: str
    name: str
    description: str = ""
    input_schema: dict[str, Any] = Field(default_factory=lambda: {"type": "object", "properties": {}})
    annotations: dict[str, Any] = Field(default_factory=dict)

    @property
    def tags(self) -> list[str]:
        """Tags from MCP annotations; MCP defaults: readOnlyHint=false, destructiveHint=true."""
        if self.annotations.get("readOnlyHint", False):
            return ["@read_only"]
        tags = ["@write"]
        if self.annotations.get("destructiveHint", True):
            tags.append("@destructive")
        return tags
