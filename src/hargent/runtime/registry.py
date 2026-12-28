"""AgentRegistry: agents declared in code or created in the admin console, and the compiled graph cache."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from typing import Any

from langgraph.graph.state import CompiledStateGraph

from hargent.domain.agent import AgentSpec, AgentVersion, AnyAgent
from hargent.domain.errors import NotFound
from hargent.domain.policy import QueryFilter
from hargent.interfaces.agent_runtime import AgentRuntime, RuntimeDeps
from hargent.runtime.builtin import BuiltinRuntime
from hargent.runtime.langgraph import LangGraphRuntime

# Older versions of an agent created in the admin console: (name, version) → stored spec.
SpecLoader = Callable[[str, int], Awaitable[dict[str, Any] | None]]


class AgentRegistry:
    def __init__(
        self, agents: list[AnyAgent], deps: RuntimeDeps, runtime: AgentRuntime | None = None
    ) -> None:
        names = [a.name for a in agents]
        if len(names) != len(set(names)):
            raise ValueError(f"Duplicate agent names: {names}")
        self.agents = {a.name: a for a in agents}
        self.declared = set(names)  # from code or hargent.yaml
        self.disabled: set[str] = set()  # admin agents hidden from new conversations
        self.access: dict[str, list[str]] = {}  # name → users and groups who may use it (none: everyone)
        self.load_spec: SpecLoader | None = None
        self.deps = deps
        self.runtime = runtime or BuiltinRuntime()  # agents Hargent builds
        self.langgraph = LangGraphRuntime()  # graphs written by the user
        self._graphs: dict[tuple[str, int], CompiledStateGraph] = {}
        self._lock = asyncio.Lock()

    def get(self, name: str) -> AnyAgent:
        if name not in self.agents:
            raise NotFound(f"Agent '{name}' not found", code="agent_not_found")
        return self.agents[name]

    def visible(self, where: QueryFilter | None = None) -> list[AnyAgent]:
        """Agents offered for new conversations (to the users `where` lets in)."""
        where = where or QueryFilter()
        return [
            a
            for a in self.agents.values()
            if a.name not in self.disabled and where.allows(self.access.get(a.name, []))
        ]

    def put(self, agent: AnyAgent, *, enabled: bool = True) -> None:
        """Add or replace an agent created in the admin console (threads keep their pinned version)."""
        self.agents[agent.name] = agent
        if enabled:
            self.disabled.discard(agent.name)
        else:
            self.disabled.add(agent.name)

    def remove(self, name: str) -> None:
        self.agents.pop(name, None)
        self.disabled.discard(name)
        for key in [k for k in self._graphs if k[0] == name]:
            del self._graphs[key]

    def invalidate(self) -> None:
        """Drop every compiled graph (an MCP server or model provider changed); they rebuild on use."""
        self._graphs.clear()

    async def version(self, name: str, version: int) -> AgentVersion:
        agent = self.get(name)
        if version == agent.version:
            return agent.current()
        spec = None
        if name not in self.declared and self.load_spec is not None:
            spec = await self.load_spec(name, version)
        if spec is None:
            # Agents declared in code keep only their current version.
            raise NotFound(
                f"Agent '{name}' version {version} is not available", code="agent_version_not_found"
            )
        return AgentVersion(agent=name, version=version, spec=AgentSpec.model_validate(spec))

    async def graph(self, name: str, version: int) -> CompiledStateGraph:
        key = (name, version)
        if key not in self._graphs:
            async with self._lock:
                if key not in self._graphs:
                    agent = await self.version(name, version)
                    runtime = self.langgraph if agent.graph is not None else self.runtime
                    self._graphs[key] = await runtime.build(agent, self.deps)
        return self._graphs[key]
