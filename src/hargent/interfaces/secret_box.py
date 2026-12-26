"""SecretBox: encrypts secrets stored in the database (API keys, MCP headers)."""

from __future__ import annotations

from typing import Protocol

MASK = "••••"


class SecretBox(Protocol):
    def seal(self, plaintext: str) -> str: ...
    def open(self, sealed: str) -> str: ...

    def mask(self, plaintext: str) -> str:
        """Preview for API responses; a masked value sent back on update keeps the stored secret."""
        ...
