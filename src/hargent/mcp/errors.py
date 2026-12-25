"""MCP errors (ARCHITECTURE 11.4)."""

from __future__ import annotations


class McpTemporarilyUnavailable(Exception):
    """The server could not be reached; retry later."""


class McpAuthRequired(Exception):
    """The user has no valid connection to a user-scope server."""

    def __init__(self, server: str, authorization_url: str | None = None) -> None:
        super().__init__(f"Connection to {server} required")
        self.server = server
        self.authorization_url = authorization_url
