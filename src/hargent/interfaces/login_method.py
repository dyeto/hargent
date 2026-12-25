"""LoginMethod: runs only at login; Hargent then issues its own session (ARCHITECTURE 13.1)."""

from __future__ import annotations

from typing import Literal, Protocol

from fastapi import APIRouter, Request

from hargent.domain.models import ExternalIdentity


class LoginMethod(Protocol):
    name: str
    kind: Literal["redirect", "credentials"]

    def routes(self) -> APIRouter:
        """Routes mounted under `/auth/{name}/` (e.g. start, callback, login)."""
        ...

    async def complete(self, request: Request) -> ExternalIdentity:
        """Validate the login request; raises `Unauthenticated` on failure."""
        ...
