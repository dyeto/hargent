"""What an agent's tools look like to policies and UIs, whatever their source."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

ToolSource = Literal["mcp", "code", "builtin"]

# Built-in tools Hargent provides, per `builtin_tools` entry.
BUILTIN_TOOLS: dict[str, list[str]] = {
    "todos": ["write_todos"],
    "files": ["ls", "read_file", "write_file", "edit_file", "delete", "glob", "grep"],
    "schedules": ["create_schedule", "list_schedules", "update_schedule"],
}
# Built-in tools Hargent binds into the graph itself (the agent framework provides the others).
HARGENT_BUILTIN = {"schedules"}
# Required by the file tools: large tool results are stored as files and read back.
REQUIRED_BUILTIN = {"files": ["read_file"]}
# Tools the agent framework adds, hidden unless the feature is on: `task` (subagents), `execute` (sandbox).
UNSUPPORTED_BUILTIN = ["task", "execute"]


class ToolInfo(BaseModel):
    """One tool of an agent as the model sees it."""

    name: str  # model-facing name (MCP: `<server>__<tool>`)
    title: str = ""
    description: str = ""
    source: ToolSource
    server: str | None = None  # MCP server name
    tags: list[str] = Field(default_factory=list)  # @read_only, @write, @destructive (MCP annotations)
    approval: bool | None = None  # from the source's `approval` list; None → policy default

    @property
    def tool(self) -> str:
        """Name inside its source (the MCP tool name for MCP tools)."""
        if self.server and self.name.startswith(f"{self.server}__"):
            return self.name[len(self.server) + 2 :]
        return self.name
