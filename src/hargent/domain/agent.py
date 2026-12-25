"""Agents, agent versions and AgentSpec (ARCHITECTURE 5.1, 5.2)."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field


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
    mcp: list[McpToolsRef] = Field(default_factory=list)
    native: list[str] = Field(default_factory=list)
    client: list[ClientTool] = Field(default_factory=list)


class AgentSpec(BaseModel):
    model: str | None = None  # None → HARGENT_DEFAULT_MODEL
    instructions: str = "You are a helpful assistant."
    tools: ToolsSpec = Field(default_factory=ToolsSpec)


class Agent(BaseModel):
    """A built-in agent declared in code (ARCHITECTURE 17):

    `Agent(name="assistant", model="anthropic:...", instructions="...", tools=[mcp("http://...")])`
    """

    name: str
    title: str = ""
    description: str = ""
    version: int = 1
    model: str | None = None
    instructions: str = "You are a helpful assistant."
    tools: list[Any] = Field(default_factory=list)  # hargent.tools.mcp(...) references

    @property
    def kind(self) -> Literal["builtin", "graph"]:
        return "builtin"

    @property
    def spec(self) -> AgentSpec:
        refs = [t.ref for t in self.tools if hasattr(t, "ref")]
        return AgentSpec(model=self.model, instructions=self.instructions, tools=ToolsSpec(mcp=refs))

    def mcp_servers(self) -> list[Any]:
        return [t.server for t in self.tools if hasattr(t, "server")]

    def current(self) -> AgentVersion:
        return AgentVersion(agent=self.name, version=self.version, spec=self.spec)


class AgentVersion(BaseModel):
    agent: str
    version: int
    spec: AgentSpec
