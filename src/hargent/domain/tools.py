"""What an agent's tools look like to policies and UIs, whatever their source."""

from __future__ import annotations

import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Literal

from pydantic import BaseModel, Field

if TYPE_CHECKING:
    from langchain_core.tools import BaseTool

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


@dataclass
class Toolset:
    """One MCP server of an agent: a group of tools the model is sent directly or loads when needed."""

    name: str
    title: str
    summary: str  # its line under *Toolsets* in the prompt
    tools: list[tuple[ToolInfo, BaseTool]] | None  # None: not known yet (nobody has connected to it)
    pinned: set[str] = field(default_factory=set)  # model-facing names of its `always_load` tools
    tokens: int = 0  # estimated size of its tool definitions
    # Per-user servers: waits until the user (id) has connected; False when they decline.
    connect: Callable[[str], Awaitable[bool]] | None = None


_SENTENCE = re.compile(r"(.+?[.!?])(?:\s|$)")


def first_sentence(text: str, limit: int) -> str:
    """The first sentence (or line) of `text`, cut to `limit` characters."""
    line = text.strip().split("\n", 1)[0].strip()
    match = _SENTENCE.match(line)
    sentence = match.group(1) if match else line
    if len(sentence) <= limit:
        return sentence
    cut = sentence[: limit - 1]
    if sentence[limit - 1] != " " and " " in cut:
        cut = cut.rsplit(" ", 1)[0]  # no half word
    return cut.rstrip(" ,;:") + "…"
