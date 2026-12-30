"""Skills: folders in the Agent Skills format (`SKILL.md` and supporting files) agents read when they need."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

SKILL_NAME = r"^[a-z0-9][a-z0-9-]{0,63}$"
SkillSource = Literal["editor", "upload", "git", "yaml", "code", "plugin"]


class SkillRef(BaseModel):
    """A skill an agent uses. `always_apply`: its instructions are part of the agent's instructions, instead
    of being read when needed."""

    model_config = ConfigDict(extra="forbid")

    name: str
    always_apply: bool = False


class SkillOrigin(BaseModel):
    """Where a skill imported from Git comes from (`sha`: the commit it was read at)."""

    repo: str = ""
    ref: str = ""
    path: str = ""
    sha: str = ""


class Skill(BaseModel):
    """A skill in the library. `model_invocable`: the model is offered it (frontmatter
    `disable-model-invocation`); `user_invocable`: users can choose it with `/` (frontmatter
    `user-invocable`)."""

    model_config = ConfigDict(from_attributes=True)

    name: str = Field(pattern=SKILL_NAME)
    description: str
    source: SkillSource
    source_ref: SkillOrigin | None = None
    plugin_id: str | None = None
    model_invocable: bool = True
    user_invocable: bool = True
    enabled: bool = True
    version: int = 1
    updated_at: datetime | None = None


@dataclass(frozen=True)
class SkillFolder:
    """A skill read from files: its `SKILL.md` details and every file (`SKILL.md` included), by path."""

    name: str
    description: str
    model_invocable: bool
    user_invocable: bool
    files: dict[str, bytes] = field(repr=False)

    @property
    def instructions(self) -> str:
        """`SKILL.md` without its frontmatter."""
        from hargent.skills.format import instructions

        return instructions(self.files["SKILL.md"])


@dataclass(frozen=True)
class AgentSkills:
    """An agent's enabled skills, ready to serve: files by path under `/skills/` (`/<name>/<path>`)."""

    skills: list[Skill]
    always: list[str]  # names of the skills put in the instructions
    files: dict[str, bytes] = field(repr=False)

    def instructions(self, name: str) -> str:
        from hargent.skills.format import instructions

        return instructions(self.files[f"/{name}/SKILL.md"])
