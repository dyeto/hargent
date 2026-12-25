"""AgentRuntime: builds the LangGraph graph for one agent version (ARCHITECTURE 6.3)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from langgraph.graph.state import CompiledStateGraph

from hargent.domain.agent import AgentVersion
from hargent.interfaces.checkpoint_store import CheckpointStore
from hargent.interfaces.model_provider import ModelProvider
from hargent.interfaces.policy_provider import PolicyProvider
from hargent.interfaces.tool_provider import ToolProvider


@dataclass(frozen=True)
class RuntimeDeps:
    models: ModelProvider
    tools: ToolProvider
    policy: PolicyProvider
    checkpoints: CheckpointStore
    default_model: str


class AgentRuntime(Protocol):
    async def build(self, agent: AgentVersion, deps: RuntimeDeps) -> CompiledStateGraph: ...
