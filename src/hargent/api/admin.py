"""Admin API (`/api/admin`): models, MCP servers, agents and users. Admins only."""

from __future__ import annotations

from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Query, Request, Response

from hargent.admin.schemas import (
    AgentAccessInput,
    AgentAdditionsInput,
    AgentInput,
    GroupInput,
    McpServerInput,
    ModelProviderInput,
    UserCreate,
    UserUpdate,
)
from hargent.admin.service import AdminService
from hargent.api.deps import principal, services
from hargent.domain.errors import Forbidden
from hargent.domain.models import Principal


async def admin_principal(p: Annotated[Principal, Depends(principal)]) -> Principal:
    if not p.is_admin:
        raise Forbidden("Admins only", code="admin_required")
    return p


Admin = Annotated[Principal, Depends(admin_principal)]
router = APIRouter(prefix="/api/admin", tags=["admin"])


def admin(request: Request) -> AdminService:
    return services(request).admin


# --- sign-in -----------------------------------------------------------------------------------


@router.get("/login-methods")
async def login_methods(request: Request, _: Admin) -> dict[str, Any]:
    """The enabled login methods, as configured (read-only: hargent.yaml, env or code)."""
    methods = services(request).auth.methods.values()
    return {
        "methods": [
            {
                "name": m.name,
                "kind": m.kind,
                "title": getattr(m, "title", m.name),
                **(m.info() if hasattr(m, "info") else {}),
            }
            for m in methods
        ]
    }


# --- models ------------------------------------------------------------------------------------


@router.get("/models")
async def list_providers(request: Request, _: Admin) -> dict[str, Any]:
    return {"providers": await admin(request).list_providers()}


@router.get("/models/choices")
async def model_choices(request: Request, _: Admin) -> dict[str, Any]:
    """Model references agents can use, with their titles."""
    return {"models": await admin(request).model_choices()}


@router.post("/models", status_code=201)
async def create_provider(body: ModelProviderInput, request: Request, _: Admin) -> dict[str, Any]:
    return {"provider": await admin(request).create_provider(body)}


@router.post("/models/test")
async def test_provider(body: ModelProviderInput, request: Request, _: Admin) -> dict[str, Any]:
    """Models the provider lists, with the given settings (a masked API key uses the stored one)."""
    return await admin(request).test_provider(body)


@router.put("/models/{name}")
async def update_provider(name: str, body: ModelProviderInput, request: Request, _: Admin) -> dict[str, Any]:
    return {"provider": await admin(request).update_provider(name, body)}


@router.delete("/models/{name}", status_code=204)
async def delete_provider(name: str, request: Request, _: Admin) -> Response:
    await admin(request).delete_provider(name)
    return Response(status_code=204)


# --- MCP servers -------------------------------------------------------------------------------


@router.get("/mcp-servers")
async def list_servers(request: Request, _: Admin) -> dict[str, Any]:
    return {"servers": await admin(request).list_servers()}


@router.post("/mcp-servers", status_code=201)
async def create_server(body: McpServerInput, request: Request, _: Admin) -> dict[str, Any]:
    return {"server": await admin(request).create_server(body)}


@router.post("/mcp-servers/test")
async def test_server(body: McpServerInput, request: Request, _: Admin) -> dict[str, Any]:
    """Connect with the given settings and list the tools; nothing is saved."""
    return await admin(request).test_server(body)


@router.get("/mcp-servers/{name}/tools")
async def server_tools(name: str, request: Request, _: Admin) -> dict[str, Any]:
    return await admin(request).server_tools(name)


@router.put("/mcp-servers/{name}")
async def update_server(name: str, body: McpServerInput, request: Request, _: Admin) -> dict[str, Any]:
    return {"server": await admin(request).update_server(name, body)}


@router.delete("/mcp-servers/{name}", status_code=204)
async def delete_server(name: str, request: Request, _: Admin) -> Response:
    await admin(request).delete_server(name)
    return Response(status_code=204)


# --- agents ------------------------------------------------------------------------------------


@router.get("/agents")
async def list_agents(request: Request, _: Admin) -> dict[str, Any]:
    return {"agents": await admin(request).list_agents()}


@router.post("/agents", status_code=201)
async def create_agent(body: AgentInput, request: Request, p: Admin) -> dict[str, Any]:
    return {"agent": await admin(request).create_agent(body, p)}


@router.get("/agents/{name}")
async def get_agent(name: str, request: Request, _: Admin) -> dict[str, Any]:
    return {"agent": await admin(request).get_agent(name)}


@router.put("/agents/{name}")
async def update_agent(name: str, body: AgentInput, request: Request, p: Admin) -> dict[str, Any]:
    return {"agent": await admin(request).update_agent(name, body, p)}


@router.delete("/agents/{name}", status_code=204)
async def delete_agent(name: str, request: Request, _: Admin) -> Response:
    await admin(request).delete_agent(name)
    return Response(status_code=204)


@router.put("/agents/{name}/additions")
async def set_agent_additions(
    name: str, body: AgentAdditionsInput, request: Request, _: Admin
) -> dict[str, Any]:
    """MCP servers and skills given to an agent declared in code or `hargent.yaml`, besides its own."""
    return {"agent": await admin(request).set_additions(name, body.mcp, body.skills)}


@router.get("/agents/{name}/access")
async def get_agent_access(name: str, request: Request, _: Admin) -> dict[str, Any]:
    return {"access": await admin(request).get_agent_access(name)}


@router.put("/agents/{name}/access")
async def set_agent_access(name: str, body: AgentAccessInput, request: Request, _: Admin) -> dict[str, Any]:
    return {"agent": await admin(request).set_agent_access(name, body)}


# --- groups ------------------------------------------------------------------------------------


@router.get("/groups")
async def list_groups(
    request: Request, _: Admin, q: str | None = None, limit: int = Query(default=20, ge=1, le=200)
) -> dict[str, Any]:
    """Every group, or with `q` those whose name or description contains it (at most `limit`)."""
    return {"groups": await admin(request).list_groups(q, limit)}


@router.get("/groups/{group_id}")
async def get_group(group_id: str, request: Request, _: Admin) -> dict[str, Any]:
    return {"group": await admin(request).get_group(group_id)}


@router.post("/groups", status_code=201)
async def create_group(body: GroupInput, request: Request, _: Admin) -> dict[str, Any]:
    return {"group": await admin(request).create_group(body)}


@router.put("/groups/{group_id}")
async def update_group(group_id: str, body: GroupInput, request: Request, _: Admin) -> dict[str, Any]:
    return {"group": await admin(request).update_group(group_id, body)}


@router.delete("/groups/{group_id}", status_code=204)
async def delete_group(group_id: str, request: Request, _: Admin) -> Response:
    await admin(request).delete_group(group_id)
    return Response(status_code=204)


# --- usage -------------------------------------------------------------------------------------


@router.get("/usage")
async def usage(
    request: Request,
    _: Admin,
    group_by: Literal["user", "agent", "model"] = "user",
    days: int = Query(default=30, ge=0),  # 0: all time
) -> dict[str, Any]:
    return await admin(request).usage(group_by, days or None)


# --- users -------------------------------------------------------------------------------------


@router.get("/users")
async def list_users(
    request: Request, _: Admin, q: str | None = None, limit: int = Query(default=20, ge=1, le=200)
) -> dict[str, Any]:
    """Every user, or with `q` those whose email or name contains it (at most `limit`)."""
    return {"users": await admin(request).list_users(q, limit)}


@router.post("/users", status_code=201)
async def create_user(body: UserCreate, request: Request, _: Admin) -> dict[str, Any]:
    return {"user": await admin(request).create_user(body)}


@router.patch("/users/{user_id}")
async def update_user(user_id: str, body: UserUpdate, request: Request, p: Admin) -> dict[str, Any]:
    user = await admin(request).update_user(p, user_id, body)
    if body.password is not None:  # a new password ends the user's sessions (the admin's own stays)
        await services(request).sessions.end_others(request, user_id)
    return {"user": user}
