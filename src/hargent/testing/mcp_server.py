"""Demo MCP server (streamable HTTP) used by tests and `hargent dev --demo-mcp`."""

from __future__ import annotations

from datetime import UTC, datetime

from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations


def build_demo_server() -> FastMCP:
    server = FastMCP("hargent-demo", stateless_http=False)
    tickets: list[dict[str, str]] = []

    @server.tool(title="Get the time", annotations=ToolAnnotations(readOnlyHint=True))
    def get_time() -> str:
        """Current UTC time (read-only)."""
        return datetime.now(UTC).isoformat(timespec="seconds")

    @server.tool(title="List tickets", annotations=ToolAnnotations(readOnlyHint=True))
    def list_tickets() -> list[dict[str, str]]:
        """List tickets (read-only)."""
        return tickets

    @server.tool(
        title="Create a ticket", annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False)
    )
    def create_ticket(title: str, priority: str = "normal") -> dict[str, str]:
        """Create a ticket (write: requires approval)."""
        ticket = {"id": f"T-{len(tickets) + 1}", "title": title, "priority": priority}
        tickets.append(ticket)
        return ticket

    @server.tool()
    def fail(message: str = "boom") -> str:
        """Always fails (to test tool errors)."""
        raise ValueError(message)

    return server


def demo_app():
    """ASGI app serving the demo server at `/mcp`."""
    return build_demo_server().streamable_http_app()
