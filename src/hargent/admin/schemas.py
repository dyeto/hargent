"""What the admin API accepts. Secret values sent back masked (`••••1234`) keep the stored value."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from hargent.domain.agent import (
    BuiltinTools,
    ContextSpec,
    HumanInTheLoop,
    LimitsSpec,
    McpToolsRef,
    SubagentSpec,
    check_subagent_names,
)
from hargent.domain.mcp import ApiKeySettings, OAuthSettings, OboSettings
from hargent.domain.model_provider import ModelEntry, ProviderType
from hargent.domain.skills import SkillRef, SyncInterval

NAME = r"^[a-z0-9][a-z0-9_-]*$"


class _Input(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ModelProviderInput(_Input):
    name: str = Field(pattern=NAME, max_length=64)
    type: ProviderType = "openai_compatible"
    base_url: str | None = None
    api_key: str | None = None
    headers: dict[str, str] = Field(default_factory=dict)
    models: list[ModelEntry] = Field(default_factory=list)


class McpServerInput(_Input):
    """Servers added in the admin console connect over the network only (no stdio)."""

    name: str = Field(pattern=NAME, max_length=64)
    title: str = ""
    description: str = ""
    transport: Literal["http", "sse"] = "http"
    url: str = Field(min_length=1)
    headers: dict[str, str] = Field(default_factory=dict)
    auth_type: Literal["none", "oauth", "api_key", "obo"] = "none"
    oauth: OAuthSettings = Field(default_factory=OAuthSettings)  # a masked client_secret keeps its value
    api_key: ApiKeySettings = Field(default_factory=ApiKeySettings)
    obo: OboSettings = Field(default_factory=OboSettings)
    approval: list[str] | None = None
    timeout_s: float = Field(default=30.0, gt=0, le=300)

    @field_validator("oauth", "api_key", "obo", mode="before")
    @classmethod
    def _unset(cls, value: object) -> object:
        """null: not set (the settings of a sign-in type not in use)."""
        return {} if value is None else value


class AgentTools(_Input):
    mcp: list[McpToolsRef] = Field(default_factory=list)


class AgentInput(_Input):
    name: str = Field(pattern=NAME, max_length=100)
    title: str = ""
    description: str = ""
    starters: list[str] = Field(default_factory=list)
    enabled: bool = True
    model: str | None = None
    allowed_models: list[str] = Field(default_factory=list)
    instructions: str = "You are a helpful assistant."
    tools: AgentTools = Field(default_factory=AgentTools)
    toolsets: Literal["auto", "on", "off"] = "auto"
    builtin_tools: BuiltinTools = Field(default_factory=BuiltinTools)
    context: ContextSpec = Field(default_factory=ContextSpec)
    limits: LimitsSpec = Field(default_factory=LimitsSpec)
    human_in_the_loop: HumanInTheLoop = Field(default_factory=HumanInTheLoop)
    subagents: list[SubagentSpec] = Field(default_factory=list)
    skills: list[SkillRef] = Field(default_factory=list)

    @field_validator("subagents")
    @classmethod
    def _check_subagents(cls, value: list[SubagentSpec]) -> list[SubagentSpec]:
        check_subagent_names(value)
        return value


class SkillInput(_Input):
    """A skill written in the editor: text files by path (`SKILL.md` included). When saving a skill, `files`
    are written, `remove` are deleted and every other file is kept."""

    files: dict[str, str]
    remove: list[str] = Field(default_factory=list)


class SkillGitSource(_Input):
    """A skill folder in a Git repository, or a folder whose sub-folders are skills."""

    repo: str
    ref: str = ""
    path: str = ""
    token: str | None = None


class SkillGitImport(SkillGitSource):
    """`skills`: the names to import (default: every valid one not here yet); `sha`: the commit a preview
    read."""

    skills: list[str] | None = None
    sha: str | None = None


class SkillEnabled(_Input):
    enabled: bool


class SkillSyncInterval(_Input):
    interval: SyncInterval | None  # None: only with Sync


class AgentAdditionsInput(_Input):
    """MCP servers and skills given to an agent declared in code or `hargent.yaml`, besides its own."""

    mcp: list[McpToolsRef] = Field(default_factory=list)
    skills: list[SkillRef] = Field(default_factory=list)


class AgentAccessInput(_Input):
    """Who may use an agent: every user, or only the chosen groups and users (admins use every agent)."""

    everyone: bool = True
    groups: list[str] = Field(default_factory=list)
    users: list[str] = Field(default_factory=list)


class GroupInput(_Input):
    name: str = Field(min_length=1, max_length=100)
    description: str = ""
    members: list[str] = Field(default_factory=list)  # user ids


class UserCreate(_Input):
    email: str = Field(min_length=3, max_length=320)
    name: str = ""
    password: str
    admin: bool = False


class UserUpdate(_Input):
    name: str | None = None
    admin: bool | None = None
    disabled: bool | None = None
    password: str | None = None
