"""AgentRegistry: agents declared in code and the compiled graph cache."""

from __future__ import annotations

import asyncio

from langgraph.graph.state import CompiledStateGraph

from hargent.domain.agent import AgentVersion, AnyAgent
from hargent.domain.errors import NotFound
from hargent.interfaces.agent_runtime import AgentRuntime, RuntimeDeps
from hargent.runtime.builtin import BuiltinRuntime
from hargent.runtime.langgraph import LangGraphRuntime


class AgentRegistry:
    def __init__(
        self, agents: list[AnyAgent], deps: RuntimeDeps, runtime: AgentRuntime | None = None
    ) -> None:
        names = [a.name for a in agents]
        if len(names) != len(set(names)):
            raise ValueError(f"Duplicate agent names: {names}")
        self.agents = {a.name: a for a in agents}
        self.deps = deps
        self.runtime = runtime or BuiltinRuntime()  # agents Hargent builds
        self.langgraph = LangGraphRuntime()  # graphs written by the user
        self._graphs: dict[tuple[str, int], CompiledStateGraph] = {}
        self._lock = asyncio.Lock()

    def get(self, name: str) -> AnyAgent:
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
                    agent = self.version(name, version)
                    runtime = self.langgraph if agent.graph is not None else self.runtime
                    self._graphs[key] = await runtime.build(agent, self.deps)
        return self._graphs[key]
