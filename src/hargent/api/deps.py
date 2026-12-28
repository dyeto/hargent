"""FastAPI dependencies."""

from __future__ import annotations

from typing import TYPE_CHECKING, Annotated

from fastapi import Depends, Request

from hargent.domain.errors import Forbidden, SetupRequired, Unauthenticated
from hargent.domain.models import Principal

if TYPE_CHECKING:
    from hargent.app import Services

DEV_USER = "dev@localhost"  # the user of every request with HARGENT_NO_LOGIN
# What a user whose password was set by an admin may do before choosing their own.
BEFORE_PASSWORD_CHANGE = {"/api/v1/me", "/api/v1/me/password"}


def services(request: Request) -> Services:
    return request.app.state.hargent


async def principal(request: Request) -> Principal:
    svc = services(request)
    if svc.settings.no_login:  # development only (checked at startup)
        user = await svc.repos.users.get_by_email(DEV_USER)
        if user is not None:
            return user.to_principal()
    if await svc.auth.setup_required():
        raise SetupRequired("Complete the first-run setup at /setup")
    p = await svc.sessions.principal(request)
    if p is None:
        raise Unauthenticated("Sign in required")
    if p.claims.get("must_change_password") and request.url.path not in BEFORE_PASSWORD_CHANGE:
        raise Forbidden("Choose a new password first", code="password_change_required")
    return p


CurrentPrincipal = Annotated[Principal, Depends(principal)]
Svc = Annotated["Services", Depends(services)]
