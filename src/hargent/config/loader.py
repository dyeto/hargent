"""`hargent.yaml`: models, MCP servers, agents, login and approval defaults, without code.

String values may reference environment variables as `${NAME}` or `${NAME:-default}`; variables
come from the process environment, then from `.env`. Unknown keys and unset variables fail at
startup with the path of the value.
"""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any, Literal

import yaml
from dotenv import dotenv_values
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from hargent.domain.agent import Agent, AgentSpec, McpTools, Subagent
from hargent.domain.mcp import McpServer
from hargent.domain.model_provider import ModelProviderConfig
from hargent.domain.usage import ChatSettings

_VAR = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)(?::-([^}]*))?\}")

LOGIN_PROVIDERS = ["local", "oidc"]


class ConfigError(ValueError):
    """`hargent.yaml` cannot be used; the message names the file and the value."""


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class LoginEntry(_Strict):
    provider: str
    options: dict[str, Any] = Field(default_factory=dict)


class OidcOptions(_Strict):
    """`options` of an `oidc` login entry (the arguments of `OidcLogin`)."""

    issuer: str
    client_id: str
    client_secret: str = ""
    name: str = "oidc"
    title: str = ""
    scopes: list[str] | None = None


class AgentEntry(AgentSpec):
    """An agent in `hargent.yaml`: the AgentSpec keys plus what the chat shows."""

    model_config = ConfigDict(extra="forbid")

    name: str
    title: str = ""
    description: str = ""
    starters: list[str] = Field(default_factory=list)
    version: int = 1

    def to_agent(self) -> Agent:
        if any(t.native or t.client for t in [self.tools, *(s.tools for s in self.subagents)]):
            raise ValueError(f"agent '{self.name}': tools.native and tools.client are not supported yet")
        return Agent(
            name=self.name,
            title=self.title,
            description=self.description,
            starters=self.starters,
            version=self.version,
            model=self.model,
            allowed_models=self.allowed_models,
            instructions=self.instructions,
            tools=[McpTools(ref) for ref in self.tools.mcp],
            toolsets=self.toolsets,
            builtin_tools=self.builtin_tools,
            context=self.context,
            limits=self.limits,
            human_in_the_loop=self.human_in_the_loop,
            skills=self.skills,
            subagents=[
                Subagent(
                    name=s.name,
                    description=s.description,
                    instructions=s.instructions,
                    model=s.model,
                    tools=[McpTools(ref) for ref in s.tools.mcp],
                    builtin_tools=s.builtin_tools,
                )
                for s in self.subagents
            ],
        )


class PluginsConfig(_Strict):
    catalogs: list[str] = Field(default_factory=list)  # folders (relative to this file) or Git URLs


class ExecutorConfig(_Strict):
    provider: Literal["local", "worker"] = "local"
    concurrency: int = Field(default=10, ge=1)  # runs one worker executes at once
    in_api: bool = False  # with `worker`: the API process also runs a worker


class SchedulesConfig(_Strict):
    enabled: bool = True  # users' schedules; off: none run and the chat hides them


class HargentConfig(_Strict):
    default_model: str | None = None
    models: list[ModelProviderConfig] = Field(default_factory=list)
    mcp_servers: list[McpServer] = Field(default_factory=list)
    agents: list[AgentEntry] = Field(default_factory=list)
    login: list[LoginEntry] | None = Field(default=None, min_length=1)
    default_approval: list[str] | None = None  # rules for tools whose source has no `approval` list
    chat: ChatSettings | None = None
    skill_folders: list[str] = Field(default_factory=list)  # folders of skills, relative to this file
    plugins: PluginsConfig = Field(default_factory=PluginsConfig)
    executor: ExecutorConfig = Field(default_factory=ExecutorConfig)
    schedules: SchedulesConfig = Field(default_factory=SchedulesConfig)
    cors_origins: list[str] = Field(default_factory=list)  # front ends on another domain

    def build_agents(self) -> list[Agent]:
        return [a.to_agent() for a in self.agents]


def load_config(path: str | Path, env_file: str | Path | None = ".env") -> HargentConfig:
    path = Path(path)
    try:
        raw = yaml.safe_load(path.read_text()) or {}
    except FileNotFoundError:
        raise ConfigError(f"{path}: file not found") from None
    except yaml.YAMLError as exc:
        raise ConfigError(f"{path}: invalid YAML: {exc}") from None
    if not isinstance(raw, dict):
        raise ConfigError(f"{path}: expected a mapping at the top level")
    env = {**_dotenv(env_file), **os.environ}
    data = _expand(raw, env, path, "")
    try:
        config = HargentConfig.model_validate(data)
        config.build_agents()
    except ValidationError as exc:
        raise ConfigError(f"{path}: {_describe(exc)}") from None
    except ValueError as exc:
        raise ConfigError(f"{path}: {exc}") from None
    for i, entry in enumerate(config.login or []):
        if entry.provider not in LOGIN_PROVIDERS:
            raise ConfigError(
                f"{path}: unknown login provider '{entry.provider}'; available: {LOGIN_PROVIDERS}"
            )
        if entry.provider == "oidc":
            try:
                OidcOptions.model_validate(entry.options)
            except ValidationError as exc:
                raise ConfigError(f"{path}: login[{i}].options: {_describe(exc)}") from None
    base = path.resolve().parent
    config.skill_folders = [str(base / folder) for folder in config.skill_folders]
    config.plugins.catalogs = [c if "://" in c else str(base / c) for c in config.plugins.catalogs]
    return config


def _dotenv(env_file: str | Path | None) -> dict[str, str]:
    if env_file is None or not Path(env_file).exists():
        return {}
    return {k: v for k, v in dotenv_values(env_file).items() if v is not None}


def _expand(value: Any, env: dict[str, str], path: Path, where: str) -> Any:
    if isinstance(value, dict):
        return {k: _expand(v, env, path, f"{where}.{k}" if where else str(k)) for k, v in value.items()}
    if isinstance(value, list):
        return [_expand(v, env, path, f"{where}[{i}]") for i, v in enumerate(value)]
    if not isinstance(value, str):
        return value

    def replace(match: re.Match[str]) -> str:
        name, default = match.group(1), match.group(2)
        if name in env:
            return env[name]
        if default is not None:
            return default
        raise ConfigError(f"{path}: {where} uses ${{{name}}}, which is not set")

    return _VAR.sub(replace, value)


def _describe(exc: ValidationError) -> str:
    parts = []
    for err in exc.errors():
        loc = ".".join(str(p) for p in err["loc"])
        msg = "unknown key" if err["type"] == "extra_forbidden" else err["msg"]
        parts.append(f"{loc}: {msg}" if loc else msg)
    return "; ".join(parts)
