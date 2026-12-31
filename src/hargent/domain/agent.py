"""Agents, agent versions and AgentSpec."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Literal

from langchain_core.tools import BaseTool
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from hargent.domain.skills import SkillRef
from hargent.domain.tools import BUILTIN_TOOLS, REQUIRED_BUILTIN


class McpToolsRef(BaseModel):
    """How an agent uses one MCP server. Selectors are tool names, globs or tags (`@read_only`,
    `@write`, `@destructive`)."""

    server: str
    include: list[str] = Field(default_factory=lambda: ["*"])
    exclude: list[str] = Field(default_factory=list)
    approval: list[str] | None = None  # None → policy default (`@write`, `@destructive`)
    always_load: list[str] = Field(default_factory=list)  # sent from the start, even in a deferred toolset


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
    schedules: bool | list[str] = False  # the user's schedules, from the chat (off unless turned on)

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


class ContextSpec(BaseModel):
    """How the agent keeps its context small."""

    model_config = ConfigDict(extra="forbid")

    # Tool results over this many tokens are stored as files; the model gets a preview and the path,
    # and reads the rest with `read_file`. None → HARGENT_LARGE_RESULT_TOKENS; 0 → never.
    large_result_tokens: int | None = Field(default=None, ge=0)


class LimitsSpec(BaseModel):
    """Caps on one run; None → the server default (HARGENT_MAX_STEPS, HARGENT_RUN_TIMEOUT_S)."""

    model_config = ConfigDict(extra="forbid")

    max_steps: int | None = Field(default=None, ge=1)  # graph steps (model calls, tool calls)
    timeout_s: float | None = Field(default=None, gt=0)  # wall-clock time of one run


class HumanInTheLoop(BaseModel):
    """How the agent involves the user. `ask_user`: the model can ask the user a question (optionally
    with answers to pick from) and waits for the answer."""

    model_config = ConfigDict(extra="forbid")

    ask_user: bool = False


class SubagentSpec(BaseModel):
    """A helper agent the main agent hands tasks to (the `task` tool): it works in its own context and
    returns one answer. `model`: None follows the run's model."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(pattern=r"^[a-z0-9][a-z0-9_-]*$", max_length=64)
    description: str  # tells the main agent when to use it
    instructions: str = ""
    model: str | None = None
    tools: ToolsSpec = Field(default_factory=ToolsSpec)
    builtin_tools: BuiltinTools = Field(default_factory=BuiltinTools)


def check_skill_names(skills: list[SkillRef]) -> list[SkillRef]:
    names = [s.name for s in skills]
    if duplicates := sorted({n for n in names if names.count(n) > 1}):
        raise ValueError(f"skills listed twice: {duplicates}")
    return skills


def check_subagent_names(subagents: list[Any]) -> None:
    names = [s.name for s in subagents]
    duplicates = sorted({n for n in names if names.count(n) > 1})
    if duplicates:
        raise ValueError(f"duplicate subagent names {duplicates}")
    if "general-purpose" in names:
        raise ValueError("'general-purpose' is the name of the subagent every agent with subagents has")


class AgentSpec(BaseModel):
    model: str | None = None  # default model; None → HARGENT_DEFAULT_MODEL
    allowed_models: list[str] = Field(default_factory=list)  # users may pick these per thread
    instructions: str = "You are a helpful assistant."
    tools: ToolsSpec = Field(default_factory=ToolsSpec)
    # MCP servers are toolsets: `on`, the agent loads their tools when needed (`load_toolset`); `off`, their
    # tools are always sent; `auto`, loaded when needed once their definitions take more than
    # HARGENT_TOOLSETS_THRESHOLD_TOKENS.
    toolsets: Literal["auto", "on", "off"] = "auto"
    builtin_tools: BuiltinTools | None = Field(default_factory=BuiltinTools)  # None: no built-in tools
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

    _check_skills = field_validator("skills")(lambda cls, value: check_skill_names(value))


@dataclass(frozen=True)
class McpTools:
    """Tools of one MCP server, as an item of `Agent.tools` (see `hargent.tools.mcp_tools`)."""

    ref: McpToolsRef


@dataclass(frozen=True)
class CodeTools:
    """Python and LangChain tools, as an item of `Agent.tools` (see `hargent.tools.code_tools`)."""

    tools: tuple[BaseTool, ...]
    approval: tuple[str, ...] | None = None  # tool names or globs that ask; None → no approval


class _AgentBase(BaseModel):
    """What every agent has: identity, chat UI details, models and tool sources."""

    model_config = ConfigDict(arbitrary_types_allowed=True)

    name: str
    title: str = ""
    description: str = ""
    version: int = 1
    model: str | None = None  # default model; None → HARGENT_DEFAULT_MODEL
    allowed_models: list[str] = Field(default_factory=list)  # users may pick these per thread
    starters: list[str] = Field(default_factory=list)  # suggested first messages in the chat UI
    tools: list[McpTools | CodeTools] = Field(default_factory=list)
    context: ContextSpec = Field(default_factory=ContextSpec)
    limits: LimitsSpec = Field(default_factory=LimitsSpec)
    human_in_the_loop: HumanInTheLoop = Field(default_factory=HumanInTheLoop)
    skills: list[SkillRef] = Field(default_factory=list)  # e.g. [{"name": "release-notes"}]

    _check_skills = field_validator("skills")(lambda cls, value: check_skill_names(value))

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
    def _unique_names(self) -> _AgentBase:
        names = [t.name for source in self.code_tools for t in source.tools] + self._builtin_names()
        duplicates = sorted({n for n in names if names.count(n) > 1})
        if duplicates:
            raise ValueError(f"agent '{self.name}': duplicate tool names {duplicates}")
        return self

    def _builtin_names(self) -> list[str]:
        return []

    @property
    def code_tools(self) -> list[CodeTools]:
        return [t for t in self.tools if isinstance(t, CodeTools)]

    @property
    def mcp_refs(self) -> list[McpToolsRef]:
        return [t.ref for t in self.tools if isinstance(t, McpTools)]


class Subagent(BaseModel):
    """A subagent declared in code: `Subagent(name="researcher", description="...", tools=[...])`.
    Takes the same `tools` items and `builtin_tools` as `Agent`."""

    model_config = ConfigDict(arbitrary_types_allowed=True)

    name: str
    description: str
    instructions: str = ""
    model: str | None = None  # None: the run's model
    tools: list[McpTools | CodeTools] = Field(default_factory=list)
    builtin_tools: BuiltinTools = Field(default_factory=BuiltinTools)

    _known_sources = field_validator("tools", mode="before")(_AgentBase._known_sources.__func__)

    @property
    def code_tools(self) -> list[CodeTools]:
        return [t for t in self.tools if isinstance(t, CodeTools)]

    @property
    def spec(self) -> SubagentSpec:
        return SubagentSpec(
            name=self.name,
            description=self.description,
            instructions=self.instructions,
            model=self.model,
            tools=ToolsSpec(mcp=[t.ref for t in self.tools if isinstance(t, McpTools)]),
            builtin_tools=self.builtin_tools,
        )


class Agent(_AgentBase):
    """An agent Hargent builds from its settings:

    `Agent(name="billing", tools=[mcp_tools("crm"), code_tools([get_rate])])`
    """

    instructions: str = "You are a helpful assistant."
    toolsets: Literal["auto", "on", "off"] = "auto"  # MCP tools loaded when needed (AgentSpec.toolsets)
    builtin_tools: BuiltinTools = Field(default_factory=BuiltinTools)
    subagents: list[Subagent] = Field(default_factory=list)

    @field_validator("subagents")
    @classmethod
    def _check_subagents(cls, value: list[Subagent]) -> list[Subagent]:
        check_subagent_names(value)
        return value

    def _builtin_names(self) -> list[str]:
        return self.builtin_tools.enabled()

    @property
    def kind(self) -> Literal["builtin", "langgraph"]:
        return "builtin"

    @property
    def spec(self) -> AgentSpec:
        return AgentSpec(
            model=self.model,
            allowed_models=self.allowed_models,
            instructions=self.instructions,
            tools=ToolsSpec(mcp=self.mcp_refs),
            toolsets=self.toolsets,
            builtin_tools=self.builtin_tools,
            context=self.context,
            limits=self.limits,
            human_in_the_loop=self.human_in_the_loop,
            subagents=[s.spec for s in self.subagents],
            skills=self.skills,
        )

    def current(self) -> AgentVersion:
        return AgentVersion(
            agent=self.name,
            version=self.version,
            spec=self.spec,
            code=self.code_tools,
            subagent_code={s.name: s.code_tools for s in self.subagents if s.code_tools},
        )


class LangGraphAgent(_AgentBase):
    """An agent whose LangGraph graph you write:

    `LangGraphAgent(name="claims", graph=build, tools=[mcp_tools("crm")])`

    `graph(deps)` is called once per agent version, with the agent's tools and models
    (`hargent.agents.LangGraphDeps`), and returns a `StateGraph` or a compiled graph; it may be async.
    Nodes get the run's user, thread and model from the runtime context (`RunContext`).
    """

    graph: Callable[..., Any]

    @property
    def kind(self) -> Literal["builtin", "langgraph"]:
        return "langgraph"

    @property
    def spec(self) -> AgentSpec:
        return AgentSpec(
            model=self.model,
            allowed_models=self.allowed_models,
            tools=ToolsSpec(mcp=self.mcp_refs),
            builtin_tools=None,
            context=self.context,
            limits=self.limits,
            human_in_the_loop=self.human_in_the_loop,
            skills=self.skills,
        )

    def current(self) -> AgentVersion:
        return AgentVersion(
            agent=self.name, version=self.version, spec=self.spec, code=self.code_tools, graph=self.graph
        )


AnyAgent = Agent | LangGraphAgent


class AgentVersion(BaseModel):
    model_config = ConfigDict(arbitrary_types_allowed=True)

    agent: str
    version: int
    spec: AgentSpec
    code: list[CodeTools] = Field(default_factory=list, exclude=True)  # code agents only, not serialized
    subagent_code: dict[str, list[CodeTools]] = Field(default_factory=dict, exclude=True)  # per subagent
    graph: Callable[..., Any] | None = Field(default=None, exclude=True)  # LangGraph agents only
