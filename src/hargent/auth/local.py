"""`local` login: email and password stored in Hargent."""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Request, Response
from pydantic import BaseModel

from hargent.auth.passwords import verify_password
from hargent.domain.errors import Unauthenticated
from hargent.domain.models import ExternalIdentity
from hargent.interfaces.repositories import Repositories
from hargent.ratelimit import client_ip


class LocalCredentials(BaseModel):
    email: str
    password: str


class LocalLogin:
    """Accounts with a password stored in Hargent (created at setup or by an admin)."""

    name = "local"
    title = "Email and password"
    kind: Literal["redirect", "credentials"] = "credentials"

    def routes(self) -> APIRouter:
        router = APIRouter()

        @router.post("/login")
        async def login(request: Request, response: Response) -> dict[str, str]:
            identity = await self.complete(request)
            await request.app.state.hargent.auth.sign_in(identity, response)
            return {"status": "ok"}

        return router

    async def complete(self, request: Request) -> ExternalIdentity:
        creds = LocalCredentials.model_validate(await request.json())
        await request.app.state.hargent.limits.sign_in_attempt(creds.email, client_ip(request))
        repos: Repositories = request.app.state.hargent.repos
        user = await repos.users.get_by_email(creds.email)
        if user is None or user.disabled or not verify_password(creds.password, user.password_hash):
            raise Unauthenticated("Invalid email or password", code="invalid_credentials")
        return ExternalIdentity(method=self.name, subject=user.id, email=user.email, name=user.name)
