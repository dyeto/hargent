"""Admin API for skills (`/api/admin/skills`). Admins only."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Query, Request, Response

from hargent.admin.schemas import SkillEnabled, SkillGitImport, SkillGitSource, SkillInput, SkillSyncInterval
from hargent.api.admin import Admin
from hargent.api.deps import services
from hargent.skills.archive import MAX_ZIP_BYTES
from hargent.skills.format import InvalidSkill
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


async def _zip(request: Request) -> bytes:
    """The zip file is the request body."""
    data = bytearray()
    async for chunk in request.stream():
        data += chunk
        if len(data) > MAX_ZIP_BYTES:
            raise InvalidSkill(f"The zip file is larger than {MAX_ZIP_BYTES // 1_000_000} MB")
    return bytes(data)


@router.post("/import/zip/preview")
async def preview_zip(request: Request, _: Admin) -> dict[str, Any]:
    """The skills in the zip file (the request body), to choose which to import."""
    return await skills(request).preview_zip(await _zip(request))


@router.post("/import/zip", status_code=201)
async def import_zip(
    request: Request, _: Admin, skill: Annotated[list[str] | None, Query()] = None
) -> dict[str, Any]:
    """The zip file is the request body; `skill` (repeated): the skills to import, default every valid one."""
    return {"skills": await skills(request).import_zip(await _zip(request), skill)}


@router.post("/import/git/preview")
async def preview_git(data: SkillGitSource, request: Request, _: Admin) -> dict[str, Any]:
    """The skills found in the repository and the commit read, to choose which to import."""
    return await skills(request).preview_git(data.repo, data.ref, data.path, data.token)


@router.post("/import/git", status_code=201)
async def import_git(data: SkillGitImport, request: Request, _: Admin) -> dict[str, Any]:
    svc = skills(request)
    return {"skills": await svc.import_git(data.repo, data.ref, data.path, data.token, data.skills, data.sha)}


@router.post("/{name}/sync")
async def sync_skill(name: str, request: Request, _: Admin) -> dict[str, Any]:
    """Fetches the skill's Git ref again; `changed` tells whether its files changed."""
    result = await skills(request).sync(name)
    changed = result.pop("changed")
    return {"skill": result, "changed": changed}


@router.put("/{name}/sync-interval")
async def set_sync_interval(name: str, data: SkillSyncInterval, request: Request, _: Admin) -> dict[str, Any]:
    """*Sync automatically* for a Git skill: `hourly`, `daily` or null (only with Sync)."""
    return {"skill": await skills(request).set_sync_interval(name, data.interval)}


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
