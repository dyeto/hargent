""" "Allow for this thread": tools whose calls the user approved for the rest of a conversation."""

from __future__ import annotations

from collections.abc import Callable

from hargent.domain.mcp import McpServer
from hargent.domain.models import Thread


class ThreadApprovals:
    """An MCP tool stays allowed while its server keeps the same version (an admin edit asks again);
    any other tool, while the thread stays on the same agent version."""

    def __init__(self, server: Callable[[str], McpServer | None]) -> None:
        self.server = server  # MCP server by name, or None

    def version(self, thread: Thread, tool: str) -> str:
        prefix, sep, _ = tool.partition("__")
        server = self.server(prefix) if sep else None
        if server is not None:
            return f"mcp:{server.name}:{server.version}"
        return f"agent:{thread.agent_version}"

    def allowed(self, thread: Thread, tool: str) -> bool:
        return thread.allowed_tools.get(tool) == self.version(thread, tool)

    def allow(self, thread: Thread, tools: set[str]) -> dict[str, str]:
        """The thread's allowed tools with `tools` added (lapsed entries dropped)."""
        kept = {name: v for name, v in thread.allowed_tools.items() if self.allowed(thread, name)}
        return kept | {name: self.version(thread, name) for name in tools}
