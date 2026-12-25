"""AgentRegistry: agents declared in code and the compiled graph cache."""

from __future__ import annotations

import asyncio

from langgraph.graph.state import CompiledStateGraph

from hargent.domain.agent import Agent, AgentVersion
from hargent.domain.errors import NotFound
from hargent.interfaces.agent_runtime import AgentRuntime, RuntimeDeps
from hargent.runtime.builtin import BuiltinRuntime


class AgentRegistry:
    def __init__(self, agents: list[Agent], deps: RuntimeDeps, runtime: AgentRuntime | None = None) -> None:
        names = [a.name for a in agents]
        if len(names) != len(set(names)):
            raise ValueError(f"Duplicate agent names: {names}")
        self.agents = {a.name: a for a in agents}
        self.deps = deps
        self.runtime = runtime or BuiltinRuntime()
        self._graphs: dict[tuple[str, int], CompiledStateGraph] = {}
        self._lock = asyncio.Lock()

    def get(self, name: str) -> Agent:
        if name not in self.agents:
            raise NotFound(f"Agent '{name}' not found", code="agent_not_found")
        return self.agents[name]

    def version(self, name: str, version: int) -> AgentVersion:
        agent = self.get(name)
        if version != agent.version:
            # Agents declared in code keep only their current version.
            raise NotFound(
                f"Agent '{name}' version {version} is not available", code="agent_version_not_found"
            )
        return agent.current()

    async def graph(self, name: str, version: int) -> CompiledStateGraph:
        key = (name, version)
        if key not in self._graphs:
            async with self._lock:
                if key not in self._graphs:
                    self._graphs[key] = await self.runtime.build(self.version(name, version), self.deps)
        return self._graphs[key]
