"""SkillProvider: the skills agents use, as files to serve under `/skills/`."""

from __future__ import annotations

from typing import Protocol

from hargent.domain.skills import AgentSkills, SkillRef


class SkillProvider(Protocol):
    async def files_for(self, skills: list[SkillRef]) -> AgentSkills:
        """The enabled skills among `skills`, with their files; missing and disabled ones are left out."""
        ...
