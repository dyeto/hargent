"""SkillLibrary: skills from `skill_folders` (read-only) and from the database, by name."""

from __future__ import annotations

import logging
from collections.abc import Callable
from pathlib import Path
from typing import Any

from hargent.domain.errors import NotFound
from hargent.domain.ids import new_id
from hargent.domain.skills import AgentSkills, Skill, SkillFolder, SkillRef, SkillSource
from hargent.interfaces.repositories import Repositories
from hargent.skills.format import find_skills, instructions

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

    async def reload(self) -> None:
        """Make the stored skills match the database again (another process changed them)."""
        stored = {s.name: s for s in await self.repos.skills.list() if s.name not in self.folders}
        changed = False
        for name in [n for n in self.skills if n not in self.folders and n not in stored]:
            del self.skills[name]
            changed = True
        for name, skill in stored.items():
            if self.skills.get(name) != skill:
                self.skills[name] = skill
                changed = True
        if changed:
            self.on_change()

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

    def choosable(self, refs: list[SkillRef]) -> list[Skill]:
        """The skills among `refs` users can choose with `/`: enabled, user-invocable, not always applied."""
        return [
            skill
            for ref in refs
            if not ref.always_apply
            and (skill := self.skills.get(ref.name)) is not None
            and skill.enabled
            and skill.user_invocable
        ]

    async def chosen_message(self, skill: Skill) -> dict[str, Any]:
        """The message that adds a skill the user chose: its `SKILL.md`, and where its files are."""
        folder = f"/skills/{skill.name}/"
        body = instructions((await self.files(skill.name))["SKILL.md"])
        return {
            "id": f"msg_{new_id()}",
            "role": "user",
            "content": (
                f'<skill name="{skill.name}" folder="{folder}">\n'
                f"The user chose the skill {skill.name}: follow it. Its other files are in {folder}.\n\n"
                f"{body}\n</skill>"
            ),
            "skill": {"name": skill.name, "description": skill.description},
        }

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
