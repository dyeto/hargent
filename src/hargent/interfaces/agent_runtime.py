"""AgentRuntime: builds the LangGraph graph for one agent version."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from langgraph.graph.state import CompiledStateGraph

from hargent.domain.agent import AgentVersion
from hargent.interfaces.checkpoint_store import CheckpointStore
from hargent.interfaces.model_provider import ModelProvider
from hargent.interfaces.policy_provider import PolicyProvider
from hargent.interfaces.skill_provider import SkillProvider
from hargent.interfaces.tool_provider import ToolProvider


@dataclass(frozen=True)
class RuntimeDeps:
    models: ModelProvider
    tools: ToolProvider
    policy: PolicyProvider
    checkpoints: CheckpointStore
    default_model: str
    large_result_tokens: int = 20000  # for agents whose `context` sets none; 0: never
    toolsets_threshold_tokens: int = 10000  # `toolsets: auto`: MCP tools are loaded when needed above it
    chat_prompt: str = ""  # what agents are told about the chat, after their instructions
    skills: SkillProvider | None = None  # the skills agents list in `skills`


class AgentRuntime(Protocol):
    async def build(self, agent: AgentVersion, deps: RuntimeDeps) -> CompiledStateGraph: ...
