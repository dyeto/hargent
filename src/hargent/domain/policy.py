"""Authorization value types."""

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
    # Resources open to every user or to one of these principals (`user:<id>`, `group:<id>`).
    principals: list[str] | None = None

    def allows(self, access: list[str]) -> bool:
        """Whether a resource with this access list (empty: open to every user) passes the filter."""
        return self.principals is None or not access or any(p in access for p in self.principals)


class ToolRef(BaseModel):
    """Structural identity of a tool: `(server, name)` for MCP, `(None, name)` otherwise."""

    server: str | None
    name: str
    tags: list[str] = Field(default_factory=list)


class ToolDecision(BaseModel):
    action: Literal["allow", "ask", "deny"]
    reason: str = ""
