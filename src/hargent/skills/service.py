"""SkillAdmin: skills managed from the admin console (Settings → Skills)."""

from __future__ import annotations

import logging
from datetime import datetime, timedelta
from pathlib import PurePosixPath
from typing import Any

from hargent.domain.errors import Conflict, HargentError, NotFound
from hargent.domain.ids import utcnow
from hargent.domain.skills import SYNC_SECONDS, Skill, SkillFolder, SkillOrigin, SkillSource, SyncInterval
from hargent.interfaces.repositories import Repositories
from hargent.interfaces.secret_box import SecretBox
from hargent.runtime.registry import AgentRegistry
from hargent.skills import git
from hargent.skills.archive import scan_zip
from hargent.skills.files import describe
from hargent.skills.format import FoundSkill, InvalidSkill, check, locate_skills, normalize_path, scan_skills
from hargent.skills.library import SkillLibrary

EDITABLE: set[str] = {"editor", "upload"}  # the others follow their source (Git, plugin, files)
log = logging.getLogger(__name__)


class SkillAdmin:
    def __init__(
        self,
        repos: Repositories,
        library: SkillLibrary,
        agents: AgentRegistry,
        box: SecretBox,
        allow_local_git: bool = False,
    ) -> None:
        self.repos = repos
        self.library = library
        self.agents = agents
        self.box = box
        self.allow_local_git = allow_local_git  # local repositories, outside production

    async def list(self) -> list[dict[str, Any]]:
        return [self._view(s) for s in sorted(self.library.skills.values(), key=lambda s: s.name)]

    async def get(self, name: str) -> dict[str, Any]:
        skill = self.library.get(name)
        files = await self.library.files(name)
        return {
            **self._view(skill),
            "files": [
                {"path": path, "size": len(content), "is_binary": describe(path, content)[1]}
                for path, content in sorted(files.items(), key=lambda f: (f[0] != "SKILL.md", f[0]))
            ],
        }

    async def file(self, name: str, path: str) -> tuple[bytes, str]:
        self.library.get(name)
        files = await self.library.files(name)
        path = normalize_path(path)
        if path not in files:
            raise NotFound(f"Skill '{name}' has no file '{path}'", code="skill_file_not_found")
        return files[path], describe(path, files[path])[0]

    async def create(self, files: dict[str, str]) -> dict[str, Any]:
        folder = check({path: text.encode() for path, text in files.items()})
        self._check_free(folder.name)
        skill = await self.save(folder, "editor")
        return await self.get(skill.name)

    async def update(
        self, name: str, files: dict[str, str], remove: list[str] | None = None
    ) -> dict[str, Any]:
        """Writes `files`, deletes `remove`, keeps the other files."""
        current = self._editable(name)
        merged = await self.library.files(name)
        for path in remove or []:
            merged.pop(normalize_path(path), None)
        merged.update({normalize_path(path): text.encode() for path, text in files.items()})
        folder = check(merged)
        if folder.name != name:
            raise HargentError("The name cannot change", code="name_immutable")
        await self.save(folder, current.source)
        return await self.get(name)

    async def preview_zip(self, data: bytes) -> dict[str, Any]:
        """The skills in the zip file, to choose which to import."""
        return {"skills": [self._found(f) for f in scan_zip(data)]}

    async def import_zip(self, data: bytes, names: list[str] | None = None) -> list[dict[str, Any]]:
        """The skills `names` in the zip file (None: every valid one not here yet)."""
        chosen = self._choose(scan_zip(data), names)
        for found in chosen:
            assert found.folder is not None
            await self.save(found.folder, "upload")
        return [await self.get(f.name) for f in chosen]

    async def preview_git(
        self, repo: str, ref: str = "", path: str = "", token: str | None = None
    ) -> dict[str, Any]:
        """The skills at `path` in the repository and the commit read, to choose which to import."""
        path = normalize_path(path) if path.strip("/ ") else ""
        async with git.checkout(repo, ref, token or None, allow_local=self.allow_local_git) as co:
            found = self._scan(co.root, path)
            return {"sha": co.sha, "skills": [self._found(f, path) for f in found]}

    async def import_git(
        self,
        repo: str,
        ref: str = "",
        path: str = "",
        token: str | None = None,
        names: list[str] | None = None,
        sha: str | None = None,
    ) -> list[dict[str, Any]]:
        """The skills `names` at `path` in the repository (None: every valid one not here yet). `sha`: the
        commit a preview read, imported even when `ref` has moved since."""
        path = normalize_path(path) if path.strip("/ ") else ""
        async with git.checkout(repo, sha or ref, token or None, allow_local=self.allow_local_git) as co:
            chosen = self._choose(self._scan(co.root, path), names)
            sha = co.sha
        sealed = self.box.seal(token) if token else None
        for found in chosen:
            assert found.folder is not None
            where = "/".join(p for p in (path, found.path) if p)
            origin = SkillOrigin(repo=repo.strip(), ref=ref, path=where, sha=sha)
            await self.save(found.folder, "git", origin, git_token=sealed, last_synced_at=utcnow())
        return [await self.get(f.name) for f in chosen]

    @staticmethod
    def _scan(root: Any, path: str) -> list[FoundSkill]:
        found = scan_skills(root.joinpath(path) if path else root, PurePosixPath(path).name or None)
        if not found:
            raise InvalidSkill(f"No SKILL.md in '{path or '/'}'")
        return found

    def _found(self, found: FoundSkill, path: str = "") -> dict[str, Any]:
        return {
            "name": found.name,
            "description": found.description,
            "path": "/".join(p for p in (path, found.path) if p),
            "exists": found.name in self.library.skills,
            "error": found.error,
        }

    def _choose(self, found: list[FoundSkill], names: list[str] | None) -> list[FoundSkill]:
        """The skills to import among those found; refused when one chosen cannot be imported."""
        if names is None:
            chosen = [f for f in found if f.folder and f.name not in self.library.skills]
            if not chosen:  # say why
                for f in found:
                    if f.error:
                        raise InvalidSkill(f.error)
                    self._check_free(f.name)
            return chosen
        if not names:
            raise InvalidSkill("Choose at least one skill to import")
        by_name = {f.name: f for f in found}
        for name in dict.fromkeys(names):
            if name not in by_name:
                raise InvalidSkill(f"No skill '{name}' was found")
            if by_name[name].error:
                raise InvalidSkill(f"'{name}': {by_name[name].error}")
            self._check_free(name)
        return [by_name[n] for n in dict.fromkeys(names)]

    async def sync(self, name: str) -> dict[str, Any]:
        """Fetches the skill's ref again; its files are replaced when they changed (a new version)."""
        skill = self._stored(name)
        origin = skill.source_ref
        if skill.source != "git" or origin is None:
            raise HargentError(f"Skill '{name}' was not imported from Git", code="not_git")
        sealed = await self.repos.skills.git_token(name)
        token = self.box.open(sealed) if sealed else None
        async with git.checkout(origin.repo, origin.ref, token, allow_local=self.allow_local_git) as co:
            folder = co.root.joinpath(origin.path) if origin.path else co.root
            if not (folder / "SKILL.md").is_file():
                raise InvalidSkill(f"The repository no longer has a skill in '{origin.path or '/'}'")
            [(_, found)] = locate_skills(folder, PurePosixPath(origin.path).name or None)
            sha = co.sha
        if found.name != name:
            raise InvalidSkill(f"The skill in '{origin.path or '/'}' is now named '{found.name}'")
        origin = origin.model_copy(update={"sha": sha})
        synced = {"last_synced_at": utcnow(), "last_sync_error": None}
        if found.files == await self.library.files(name):
            self.library.put(await self.repos.skills.update(name, source_ref=origin.model_dump(), **synced))
            return {**await self.get(name), "changed": False}
        await self.save(found, "git", origin, **synced)
        return {**await self.get(name), "changed": True}

    async def set_sync_interval(self, name: str, interval: SyncInterval | None) -> dict[str, Any]:
        """*Sync automatically*: every hour or every day (None: only with Sync). Git skills only."""
        skill = self._stored(name)
        if skill.source != "git":
            raise HargentError(f"Skill '{name}' was not imported from Git", code="not_git")
        self.library.put(await self.repos.skills.update(name, sync_interval=interval))
        return await self.get(name)

    async def sync_due(self, now: datetime) -> list[str]:
        """Sync the Git skills whose interval has passed since their last attempt (the scheduler, 8.4). A
        failure keeps the skill as it was and records the error; the next attempt is at the next interval.
        Returns the skills attempted."""
        attempted = []
        for skill in list(self.library.skills.values()):
            if skill.source != "git" or not skill.sync_interval or skill.name in self.library.declared:
                continue
            last = skill.last_synced_at
            if last is not None and now - last < timedelta(seconds=SYNC_SECONDS[skill.sync_interval]):
                continue
            attempted.append(skill.name)
            try:
                await self.sync(skill.name)
            except Exception as exc:
                log.warning("Automatic sync of skill %s failed: %s", skill.name, exc)
                error = getattr(exc, "message", None) or str(exc) or type(exc).__name__
                self.library.put(
                    await self.repos.skills.update(skill.name, last_synced_at=now, last_sync_error=error)
                )
        return attempted

    async def set_enabled(self, name: str, enabled: bool) -> dict[str, Any]:
        self._stored(name)
        self.library.put(await self.repos.skills.update(name, enabled=enabled))
        return await self.get(name)

    async def delete(self, name: str) -> None:
        skill = self._stored(name)
        if skill.source == "plugin":
            raise Conflict(f"Skill '{name}' comes from a plugin: uninstall the plugin", code="read_only")
        if users := self.used_by(name):
            raise Conflict(f"Skill '{name}' is used by agents {users}", code="in_use")
        await self.repos.skills.delete(name)
        self.library.remove(name)

    async def save(
        self,
        folder: SkillFolder,
        source: SkillSource,
        origin: SkillOrigin | None = None,
        plugin_id: str | None = None,
        **extra: Any,
    ) -> Skill:
        """Create the skill, or replace its files (its version goes up)."""
        fields: dict[str, Any] = {
            **extra,
            "description": folder.description,
            "source": source,
            "source_ref": origin.model_dump() if origin else None,
            "plugin_id": plugin_id,
            "model_invocable": folder.model_invocable,
            "user_invocable": folder.user_invocable,
        }
        if await self.repos.skills.get(folder.name) is None:
            skill = await self.repos.skills.create(folder.files, name=folder.name, **fields)
        else:
            skill = await self.repos.skills.update(folder.name, files=folder.files, **fields)
        self.library.put(skill)
        return skill

    def used_by(self, name: str) -> list[str]:
        return sorted(
            a.name for a in self.agents.agents.values() if any(s.name == name for s in a.spec.skills)
        )

    def _check_free(self, name: str) -> None:
        if name in self.library.declared:
            raise Conflict(f"'{name}' is in skill_folders", code="name_taken")
        if name in self.library.skills:
            raise Conflict(f"Skill '{name}' exists", code="name_taken")

    def _stored(self, name: str) -> Skill:
        skill = self.library.get(name)
        if name in self.library.declared:
            raise Conflict(f"Skill '{name}' is in skill_folders (read-only)", code="read_only")
        return skill

    def _editable(self, name: str) -> Skill:
        skill = self._stored(name)
        if skill.source not in EDITABLE:
            where = {"git": "its Git repository: use Sync", "plugin": "its plugin"}[skill.source]
            raise Conflict(f"Skill '{name}' follows {where}", code="read_only")
        return skill

    def _view(self, s: Skill) -> dict[str, Any]:
        return {
            "name": s.name,
            "description": s.description,
            "source": s.source,
            "source_ref": s.source_ref.model_dump() if s.source_ref else None,
            "plugin_id": s.plugin_id,
            "model_invocable": s.model_invocable,
            "user_invocable": s.user_invocable,
            "enabled": s.enabled,
            "editable": s.source in EDITABLE and s.name not in self.library.declared,
            "stored": s.name not in self.library.declared,
            "version": s.version,
            "updated_at": s.updated_at.isoformat() if s.updated_at else None,
            "used_by": self.used_by(s.name),
            "sync_interval": s.sync_interval,
            "last_synced_at": s.last_synced_at.isoformat() if s.last_synced_at else None,
            "last_sync_error": s.last_sync_error,
        }
