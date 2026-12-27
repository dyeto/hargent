"""MCP server definitions."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field, model_validator


class ConnectionScope(BaseModel):
    """Pool key part: shared app connection, or one connection per user."""

    kind: Literal["app", "user"] = "app"
    user_id: str | None = None


class McpServer(BaseModel):
    """An MCP server. `http` (streamable HTTP) and `sse` connect to `url`; `stdio` starts `command`
    as a child process of the server and talks over its standard input and output."""

    name: str = Field(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9_-]*$", max_length=64)
    transport: Literal["http", "sse", "stdio"] = "http"
    url: str | None = None
    command: str | None = None
    args: list[str] = Field(default_factory=list)
    env: dict[str, str] | None = None  # stdio: variables for the child process (default: inherit)
    cwd: str | None = None
    title: str = ""
    description: str = ""
    headers: dict[str, str] = Field(default_factory=dict)
    # Tools that ask for approval when an agent's `mcp_tools(...)` sets no `approval`: tool names,
    # globs or tags; None → the policy default (`@write`, `@destructive`).
    approval: list[str] | None = None
    timeout_s: float = 30.0
    sse_read_timeout_s: float = 300.0
    version: int = 1

    @model_validator(mode="after")
    def _endpoint(self) -> McpServer:
        if self.transport == "stdio":
            if not self.command:
                raise ValueError(f"MCP server '{self.name}': transport stdio needs `command`")
        elif not self.url:
            raise ValueError(f"MCP server '{self.name}': transport {self.transport} needs `url`")
        return self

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
    title: str = ""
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
