"""`/auth/*` routes (login methods, logout) and `/setup` (first-run admin creation)."""

from __future__ import annotations

from fastapi import APIRouter, Request, Response
from pydantic import BaseModel

from hargent.api.deps import CurrentPrincipal, services
from hargent.ratelimit import client_ip


class SetupRequest(BaseModel):
    token: str
    email: str
    name: str = ""
    password: str


def build_auth_router(app_services) -> APIRouter:
    router = APIRouter()

    @router.get("/auth/methods")
    async def methods(request: Request) -> dict:
        svc = services(request)
        return {
            "setup_required": await svc.auth.setup_required(),
            "methods": [
                {"name": m.name, "kind": m.kind, "title": getattr(m, "title", m.name)}
                for m in svc.auth.methods.values()
            ],
        }

    @router.post("/auth/logout")
    async def logout(request: Request, response: Response, _: CurrentPrincipal) -> dict:
        await services(request).sessions.revoke(request, response)
        return {"status": "ok"}

    for method in app_services.auth.methods.values():
        router.include_router(method.routes(), prefix=f"/auth/{method.name}")

    @router.get("/setup/status")
    async def setup_status(request: Request) -> dict:
        return {"setup_required": await services(request).auth.setup_required()}

    @router.post("/setup")
    async def setup(body: SetupRequest, request: Request, response: Response) -> dict:
        await services(request).limits.sign_in_attempt("setup", client_ip(request))
        user = await services(request).auth.complete_setup(
            body.token, body.email, body.name, body.password, response
        )
        return {"user": {"id": user.id, "email": user.email, "name": user.name, "roles": user.roles}}

    return router
