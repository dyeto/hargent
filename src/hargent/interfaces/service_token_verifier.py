"""ServiceTokenVerifier: accept tokens issued by an external IdP (ARCHITECTURE 13.1)."""

from __future__ import annotations

from typing import Protocol

from hargent.domain.models import Principal


class ServiceTokenVerifier(Protocol):
    name: str
    issuer: str  # unique per verifier; dispatch key

    async def verify(self, token: str) -> Principal:
        """Raises `Unauthenticated` on an invalid token."""
        ...
