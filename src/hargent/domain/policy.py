"""Authorization value types (ARCHITECTURE 6.2, 13.3)."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field


class ResourceRef(BaseModel):
    type: str  # "thread", "agent", "inbox_item", ...
    id: str
    owner_id: str | None = None
    attrs: dict[str, Any] = Field(default_factory=dict)


class Decision(BaseModel):
    allowed: bool
    reason: str = ""


class QueryFilter(BaseModel):
    """Restriction applied by repositories to list queries; `None` fields mean unrestricted."""

    owner_id: str | None = None


class ToolRef(BaseModel):
    """Structural identity of a tool: `(server, name)` for MCP, `(None, name)` otherwise."""

    server: str | None
    name: str
    tags: list[str] = Field(default_factory=list)


class ToolDecision(BaseModel):
    action: Literal["allow", "ask", "deny"]
    reason: str = ""
