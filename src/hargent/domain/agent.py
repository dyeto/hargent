"""Agents, agent versions and AgentSpec."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal

from langchain_core.tools import BaseTool
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from hargent.domain.tools import BUILTIN_TOOLS, REQUIRED_BUILTIN


class McpToolsRef(BaseModel):
    """How an agent uses one MCP server. Selectors are tool names, globs or tags (`@read_only`,
    `@write`, `@destructive`)."""

    server: str
    include: list[str] = Field(default_factory=lambda: ["*"])
    exclude: list[str] = Field(default_factory=list)
    approval: list[str] | None = None  # None → policy default (`@write`, `@destructive`)


class ClientTool(BaseModel):
    name: str
    description: str
    schema_: dict[str, Any] = Field(
        default_factory=lambda: {"type": "object", "properties": {}}, alias="schema"
    )


class ToolsSpec(BaseModel):
    """What the agent connects to."""

    mcp: list[McpToolsRef] = Field(default_factory=list)
    native: list[str] = Field(default_factory=list)
    client: list[ClientTool] = Field(default_factory=list)


class BuiltinTools(BaseModel):
    """What Hargent provides. Each entry: `True` (all its tools, including ones added later),
    `False` (none) or a list of tool names (exactly those)."""

    model_config = ConfigDict(extra="forbid")

    todos: bool | list[str] = True
    files: bool | list[str] = True

    @model_validator(mode="after")
    def _check(self) -> BuiltinTools:
        for entry, names in BUILTIN_TOOLS.items():
            value = getattr(self, entry)
            if isinstance(value, list):
                unknown = sorted(set(value) - set(names))
                if unknown:
                    raise ValueError(f"builtin_tools.{entry}: unknown tools {unknown}; available: {names}")
            enabled = self.enabled_in(entry)
            missing = [n for n in REQUIRED_BUILTIN.get(entry, []) if n not in enabled]
            if missing:
                raise ValueError(
                    f"builtin_tools.{entry} must include {missing}: large tool results are stored as files"
                )
        return self

    def enabled_in(self, entry: str) -> list[str]:
        value = getattr(self, entry)
        if value is True:
            return list(BUILTIN_TOOLS[entry])
        return list(value) if value else []

    def enabled(self) -> list[str]:
        return [name for entry in BUILTIN_TOOLS for name in self.enabled_in(entry)]


class AgentSpec(BaseModel):
    model: str | None = None  # default model; None → HARGENT_DEFAULT_MODEL
    allowed_models: list[str] = Field(default_factory=list)  # users may pick these per thread
    instructions: str = "You are a helpful assistant."
    tools: ToolsSpec = Field(default_factory=ToolsSpec)
    builtin_tools: BuiltinTools = Field(default_factory=BuiltinTools)


@dataclass(frozen=True)
class McpTools:
    """Tools of one MCP server, as an item of `Agent.tools` (see `hargent.tools.mcp_tools`)."""

    ref: McpToolsRef


@dataclass(frozen=True)
class CodeTools:
    """Python and LangChain tools, as an item of `Agent.tools` (see `hargent.tools.code_tools`)."""

    tools: tuple[BaseTool, ...]
    approval: tuple[str, ...] | None = None  # tool names or globs that ask; None → no approval


class Agent(BaseModel):
    """A built-in agent declared in code:

    `Agent(name="billing", tools=[mcp_tools("crm"), code_tools([get_rate])])`
    """

    model_config = ConfigDict(arbitrary_types_allowed=True)

    name: str
    title: str = ""
    description: str = ""
    version: int = 1
    model: str | None = None  # default model; None → HARGENT_DEFAULT_MODEL
    allowed_models: list[str] = Field(default_factory=list)  # users may pick these per thread
    instructions: str = "You are a helpful assistant."
    starters: list[str] = Field(default_factory=list)  # suggested first messages in the chat UI
    tools: list[McpTools | CodeTools] = Field(default_factory=list)
    builtin_tools: BuiltinTools = Field(default_factory=BuiltinTools)

    @field_validator("tools", mode="before")
    @classmethod
    def _known_sources(cls, items: Any) -> Any:
        for item in items or []:
            if not isinstance(item, McpTools | CodeTools):
                raise ValueError(
                    f"every item of `tools` must come from mcp_tools(...) or code_tools(...); got {item!r}"
                )
        return items

    @model_validator(mode="after")
    def _unique_names(self) -> Agent:
        names = [t.name for source in self.code_tools for t in source.tools] + self.builtin_tools.enabled()
        duplicates = sorted({n for n in names if names.count(n) > 1})
        if duplicates:
            raise ValueError(f"agent '{self.name}': duplicate tool names {duplicates}")
        return self

    @property
    def kind(self) -> Literal["builtin", "graph"]:
        return "builtin"

    @property
    def code_tools(self) -> list[CodeTools]:
        return [t for t in self.tools if isinstance(t, CodeTools)]

    @property
    def spec(self) -> AgentSpec:
        refs = [t.ref for t in self.tools if isinstance(t, McpTools)]
        return AgentSpec(
            model=self.model,
            allowed_models=self.allowed_models,
            instructions=self.instructions,
            tools=ToolsSpec(mcp=refs),
            builtin_tools=self.builtin_tools,
        )

    def current(self) -> AgentVersion:
        return AgentVersion(agent=self.name, version=self.version, spec=self.spec, code=self.code_tools)


class AgentVersion(BaseModel):
    model_config = ConfigDict(arbitrary_types_allowed=True)

    agent: str
    version: int
    spec: AgentSpec
    code: list[CodeTools] = Field(default_factory=list, exclude=True)  # code agents only, not serialized
