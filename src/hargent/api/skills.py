"""Admin API for skills (`/api/admin/skills`). Admins only."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request, Response

from hargent.admin.schemas import SkillEnabled, SkillInput
from hargent.api.admin import Admin
from hargent.api.deps import services
from hargent.skills.service import SkillAdmin

router = APIRouter(prefix="/api/admin/skills", tags=["admin"])


def skills(request: Request) -> SkillAdmin:
    return services(request).skill_admin


@router.get("")
async def list_skills(request: Request, _: Admin) -> dict[str, Any]:
    return {"skills": await skills(request).list()}


@router.post("", status_code=201)
async def create_skill(data: SkillInput, request: Request, _: Admin) -> dict[str, Any]:
    """A skill written in the editor; its name comes from the `SKILL.md` frontmatter."""
    return {"skill": await skills(request).create(data.files)}


@router.get("/{name}")
async def get_skill(name: str, request: Request, _: Admin) -> dict[str, Any]:
    return {"skill": await skills(request).get(name)}


@router.put("/{name}")
async def update_skill(name: str, data: SkillInput, request: Request, _: Admin) -> dict[str, Any]:
    return {"skill": await skills(request).update(name, data.files, data.remove)}


@router.put("/{name}/enabled")
async def set_skill_enabled(name: str, data: SkillEnabled, request: Request, _: Admin) -> dict[str, Any]:
    return {"skill": await skills(request).set_enabled(name, data.enabled)}


@router.delete("/{name}", status_code=204)
async def delete_skill(name: str, request: Request, _: Admin) -> Response:
    await skills(request).delete(name)
    return Response(status_code=204)


@router.get("/{name}/files/{path:path}")
async def skill_file(name: str, path: str, request: Request, _: Admin) -> Response:
    content, mime_type = await skills(request).file(name, path)
    return Response(content, media_type=mime_type, headers={"X-Content-Type-Options": "nosniff"})
