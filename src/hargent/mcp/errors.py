"""Errors raised while connecting to or calling MCP servers."""

from __future__ import annotations


class McpTemporarilyUnavailable(Exception):
    """The server could not be reached; retry later."""


class McpCallFailed(Exception):
    """The connection broke during a call; the message says why (e.g. the server's HTTP error)."""


class McpAuthRequired(Exception):
    """The user has no valid connection to a user-scope server."""

    def __init__(self, server: str, authorization_url: str | None = None) -> None:
        super().__init__(f"Connection to {server} required")
        self.server = server
        self.authorization_url = authorization_url
