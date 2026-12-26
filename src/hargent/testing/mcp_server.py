"""Demo MCP server used by tests and `hargent dev --demo-mcp` (streamable HTTP, SSE or stdio)."""

from __future__ import annotations

from datetime import UTC, datetime

from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations


def build_demo_server(host: str = "127.0.0.1") -> FastMCP:
    """`host` is where it listens: on a local address the SDK only accepts local Host headers."""
    server = FastMCP("hargent-demo", host=host, stateless_http=False)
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


def demo_app(host: str = "127.0.0.1"):
    """ASGI app serving the demo server at `/mcp`."""
    return build_demo_server(host).streamable_http_app()


def demo_sse_app(host: str = "127.0.0.1"):
    """ASGI app serving the demo server over SSE at `/sse`."""
    return build_demo_server(host).sse_app()


if __name__ == "__main__":  # stdio: `python -m hargent.testing.mcp_server`
    build_demo_server().run("stdio")
