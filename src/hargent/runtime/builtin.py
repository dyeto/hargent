"""BuiltinRuntime: AgentSpec → deepagents graph + Hargent middleware (ARCHITECTURE 6.3, 7.2)."""

from __future__ import annotations

from deepagents import create_deep_agent
from langgraph.graph.state import CompiledStateGraph

from hargent.domain.agent import AgentVersion
from hargent.domain.context import RunContext
from hargent.interfaces.agent_runtime import RuntimeDeps
from hargent.runtime.middleware import ModelSelectMiddleware


class BuiltinRuntime:
    async def build(self, agent: AgentVersion, deps: RuntimeDeps) -> CompiledStateGraph:
        spec = agent.spec
        model_ref = spec.model or deps.default_model
        tools = await deps.tools.tools_for(spec)
        catalog = await deps.tools.catalog_for(spec)
        return create_deep_agent(
            model=await deps.models.chat_model(model_ref),
            tools=tools,
            system_prompt=spec.instructions,
            interrupt_on=deps.policy.interrupt_on(spec, catalog),
            middleware=[ModelSelectMiddleware(deps.models, model_ref)],
            context_schema=RunContext,
            checkpointer=deps.checkpoints.checkpointer(),
            store=deps.checkpoints.store(),
            name=agent.agent,
        )
