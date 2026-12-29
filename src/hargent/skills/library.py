"""SkillLibrary: skills from `skill_folders` (read-only) and from the database, by name."""

from __future__ import annotations

import logging
from collections.abc import Callable
from pathlib import Path

from hargent.domain.errors import NotFound
from hargent.domain.skills import AgentSkills, Skill, SkillFolder, SkillRef, SkillSource
from hargent.interfaces.repositories import Repositories
from hargent.skills.format import find_skills

log = logging.getLogger(__name__)


def load_folders(folders: list[tuple[Path, SkillSource]]) -> list[tuple[SkillFolder, SkillSource]]:
    """The skills in each folder of `skill_folders`; a name found twice fails."""
    found: list[tuple[SkillFolder, SkillSource]] = []
    for folder, source in folders:
        for skill in find_skills(folder):
            found.append((skill, source))
    names = [s.name for s, _ in found]
    if duplicates := sorted({n for n in names if names.count(n) > 1}):
        raise ValueError(f"skill_folders: skills {duplicates} are found twice")
    return found


class SkillLibrary:
    """Implements `SkillProvider`. Skills from `skill_folders` keep their files in memory; the others are read
    from the database when an agent is built."""

    def __init__(
        self, repos: Repositories, folders: list[tuple[SkillFolder, SkillSource]] | None = None
    ) -> None:
        self.repos = repos
        self.folders: dict[str, SkillFolder] = {}
        self.skills: dict[str, Skill] = {}
        self.on_change: Callable[[], None] = lambda: None  # agents using skills rebuild
        for folder, source in folders or []:
            self.folders[folder.name] = folder
            self.skills[folder.name] = Skill(
                name=folder.name,
                description=folder.description,
                source=source,
                model_invocable=folder.model_invocable,
                user_invocable=folder.user_invocable,
            )

    @property
    def declared(self) -> set[str]:
        return set(self.folders)

    async def load(self) -> None:
        """Put the stored skills next to the declared ones."""
        for skill in await self.repos.skills.list():
            if skill.name in self.folders:
                log.warning("Skill '%s' is in skill_folders; the stored skill is ignored", skill.name)
                continue
            self.skills[skill.name] = skill

    def get(self, name: str) -> Skill:
        if name not in self.skills:
            raise NotFound(f"Skill '{name}' not found", code="skill_not_found")
        return self.skills[name]

    def put(self, skill: Skill) -> None:
        self.skills[skill.name] = skill
        self.on_change()

    def remove(self, name: str) -> None:
        self.skills.pop(name, None)
        self.on_change()

    async def files(self, name: str) -> dict[str, bytes]:
        if name in self.folders:
            return dict(self.folders[name].files)
        return await self.repos.skills.files(name)

    def unavailable(self, refs: list[SkillRef]) -> list[str]:
        """Names among `refs` that are missing or disabled."""
        return [r.name for r in refs if r.name not in self.skills or not self.skills[r.name].enabled]

    async def files_for(self, skills: list[SkillRef]) -> AgentSkills:
        found: list[Skill] = []
        always: list[str] = []
        files: dict[str, bytes] = {}
        for ref in skills:
            skill = self.skills.get(ref.name)
            if skill is None or not skill.enabled:
                continue
            for path, content in (await self.files(skill.name)).items():
                files[f"/{skill.name}/{path}"] = content
            found.append(skill)
            if ref.always_apply:
                always.append(skill.name)
        return AgentSkills(skills=found, always=always, files=files)
