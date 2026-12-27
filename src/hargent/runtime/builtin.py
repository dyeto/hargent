"""BuiltinRuntime: AgentSpec → deepagents graph + Hargent middleware."""

from __future__ import annotations

from typing import Any

from deepagents import create_deep_agent
from deepagents.middleware.filesystem import FilesystemMiddleware
from langchain.agents.middleware import TodoListMiddleware
from langgraph.graph.state import CompiledStateGraph

from hargent.domain.agent import AgentSpec, AgentVersion, CodeTools, SubagentSpec
from hargent.domain.context import RunContext
from hargent.domain.tools import BUILTIN_TOOLS, UNSUPPORTED_BUILTIN
from hargent.interfaces.agent_runtime import RuntimeDeps
from hargent.runtime.middleware import ModelSelectMiddleware, ToolFilterMiddleware


class BuiltinRuntime:
    async def build(self, agent: AgentVersion, deps: RuntimeDeps) -> CompiledStateGraph:
        spec = agent.spec
        model_ref = spec.model or deps.default_model
        tools = await deps.tools.tools_for(spec, agent.code)
        catalog = await deps.tools.catalog_for(spec, agent.code)
        large_results = large_result_limit(spec, deps)
        subagents = [
            await self._subagent(sub, agent.subagent_code.get(sub.name, []), model_ref, large_results, deps)
            for sub in spec.subagents
        ]
        return create_deep_agent(
            model=await deps.models.chat_model(model_ref),
            tools=tools,
            system_prompt="\n\n".join(p for p in (spec.instructions, deps.chat_prompt) if p),
            interrupt_on=deps.policy.interrupt_on(catalog),
            subagents=subagents,
            middleware=[
                *builtin_middleware(spec, large_results, task=bool(subagents)),
                ModelSelectMiddleware(deps.models, model_ref),
            ],
            context_schema=RunContext,
            checkpointer=deps.checkpoints.checkpointer(),
            store=deps.checkpoints.store(),
            name=agent.agent,
        )

    async def _subagent(
        self,
        sub: SubagentSpec,
        code: list[CodeTools],
        model_ref: str,
        large_results: int | None,
        deps: RuntimeDeps,
    ) -> dict[str, Any]:
        """A subagent for the agent framework: its own tools, approvals, built-in tools and model."""
        catalog = await deps.tools.catalog_for(sub, code)
        ref = sub.model or model_ref
        return {
            "name": sub.name,
            "description": sub.description,
            "system_prompt": sub.instructions,
            "model": await deps.models.chat_model(ref),
            "tools": await deps.tools.tools_for(sub, code),
            "interrupt_on": deps.policy.interrupt_on(catalog),
            "middleware": [
                *builtin_middleware(sub, large_results),
                ModelSelectMiddleware(deps.models, ref, fixed=sub.model is not None),
            ],
        }


def large_result_limit(spec: AgentSpec, deps: RuntimeDeps) -> int | None:
    """Token count above which a tool result is stored as a file; None: never."""
    limit = spec.context.large_result_tokens
    limit = deps.large_result_tokens if limit is None else limit
    return limit or None


def builtin_middleware(
    spec: AgentSpec | SubagentSpec, large_results: int | None, task: bool = False
) -> list[Any]:
    """Built-in tools per `spec.builtin_tools`: the todo list, the file tools (the agent framework's
    own file middleware, narrowed to the enabled tools; it also stores large tool results as files)
    and a filter for everything else. `task`: the agent has subagents."""
    builtin = spec.builtin_tools
    assert builtin is not None
    enabled = set(builtin.enabled()) | ({"task"} if task else set())
    middleware: list[Any] = []
    if builtin.enabled_in("todos"):
        middleware.append(TodoListMiddleware())
    middleware.append(
        FilesystemMiddleware(tools=builtin.enabled_in("files"), tool_token_limit_before_evict=large_results)
    )
    known = {name for names in BUILTIN_TOOLS.values() for name in names} | set(UNSUPPORTED_BUILTIN)
    middleware.append(ToolFilterMiddleware(known - enabled))
    return middleware
