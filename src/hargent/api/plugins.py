"""Admin API for plugins (`/api/admin/plugins`). Admins only."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request, Response
from pydantic import BaseModel, ConfigDict

from hargent.api.admin import Admin
from hargent.api.deps import services
from hargent.plugins.service import PluginAdmin

router = APIRouter(prefix="/api/admin/plugins", tags=["admin"])


class _Input(BaseModel):
    model_config = ConfigDict(extra="forbid")


class InstallInput(_Input):
    name: str


class EnabledInput(_Input):
    enabled: bool


class ValuesInput(_Input):
    """Values for the plugin's `${VAR}`s, by name; an empty value keeps the stored one."""

    values: dict[str, str]


def plugins(request: Request) -> PluginAdmin:
    return services(request).plugins


@router.get("")
async def list_plugins(request: Request, _: Admin) -> dict[str, Any]:
    """Installed plugins, each with `update` when its catalog has another version."""
    return {"plugins": await plugins(request).list()}


@router.get("/catalog")
async def catalog(request: Request, _: Admin) -> dict[str, Any]:
    """The plugins the catalogs offer, and `errors` for what could not be read."""
    return await plugins(request).catalog()


@router.post("/install", status_code=201)
async def install(data: InstallInput, request: Request, _: Admin) -> dict[str, Any]:
    return {"plugin": await plugins(request).install(data.name)}


@router.get("/{name}")
async def get_plugin(name: str, request: Request, _: Admin) -> dict[str, Any]:
    return {"plugin": await plugins(request).get(name)}


@router.post("/{name}/update")
async def update(name: str, request: Request, _: Admin) -> dict[str, Any]:
    return {"plugin": await plugins(request).update(name)}


@router.put("/{name}/enabled")
async def set_enabled(name: str, data: EnabledInput, request: Request, _: Admin) -> dict[str, Any]:
    return {"plugin": await plugins(request).set_enabled(name, data.enabled)}


@router.put("/{name}/values")
async def set_values(name: str, data: ValuesInput, request: Request, _: Admin) -> dict[str, Any]:
    return {"plugin": await plugins(request).set_values(name, data.values)}


@router.delete("/{name}", status_code=204)
async def uninstall(name: str, request: Request, _: Admin) -> Response:
    await plugins(request).uninstall(name)
    return Response(status_code=204)
