"""BuiltinRuntime: AgentSpec → deepagents graph + Hargent middleware."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

from deepagents import create_deep_agent
from deepagents.middleware.filesystem import FilesystemMiddleware
from langchain.agents.middleware import InterruptOnConfig, TodoListMiddleware
from langgraph.graph.state import CompiledStateGraph

from hargent.domain.agent import AgentSpec, AgentVersion, CodeTools, SubagentSpec
from hargent.domain.context import RunContext
from hargent.domain.skills import AgentSkills
from hargent.domain.tools import BUILTIN_TOOLS, UNSUPPORTED_BUILTIN
from hargent.interfaces.agent_runtime import RuntimeDeps
from hargent.runtime.middleware import ApprovalMiddleware, ModelSelectMiddleware, ToolFilterMiddleware
from hargent.runtime.toolsets import ToolsetMiddleware
from hargent.skills.runtime import AgentSkillsMiddleware, skills_backend


class BuiltinRuntime:
    async def build(self, agent: AgentVersion, deps: RuntimeDeps) -> CompiledStateGraph:
        spec = agent.spec
        model_ref = spec.model or deps.default_model
        # MCP tools are added at each model call (ToolsetMiddleware), as their servers list them then.
        tools = await deps.tools.tools_for(spec, agent.code, mcp=False)
        catalog = await deps.tools.catalog_for(spec, agent.code, mcp=False)
        large_results = large_result_limit(spec, deps)
        subagents = [
            await self._subagent(sub, agent.subagent_code.get(sub.name, []), model_ref, large_results, deps)
            for sub in spec.subagents
        ]
        skills = await agent_skills(spec, deps)
        backend = skills_backend(skills) if skills else None
        return create_deep_agent(
            model=await deps.models.chat_model(model_ref),
            tools=tools,
            system_prompt="\n\n".join(p for p in (spec.instructions, deps.chat_prompt) if p),
            subagents=subagents,
            backend=backend,
            middleware=[
                *builtin_middleware(spec, large_results, task=bool(subagents), backend=backend),
                ModelSelectMiddleware(deps.models, model_ref),
                *([AgentSkillsMiddleware(backend, skills)] if skills and backend else []),
                ToolsetMiddleware(deps.tools, spec, deps.toolsets_threshold_tokens),
                ApprovalMiddleware(deps.policy.interrupt_on(catalog), mcp_approvals(spec, deps)),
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


def mcp_approvals(
    spec: AgentSpec, deps: RuntimeDeps
) -> Callable[[], Awaitable[dict[str, InterruptOnConfig]]]:
    """The approval rules of the agent's MCP tools, as their servers list them now."""

    async def rules() -> dict[str, InterruptOnConfig]:
        return deps.policy.interrupt_on([info for info, _ in await deps.tools.mcp_tools(spec)])

    return rules


async def agent_skills(spec: AgentSpec, deps: RuntimeDeps) -> AgentSkills | None:
    """The agent's enabled skills; None when it has none."""
    if not spec.skills or deps.skills is None:
        return None
    skills = await deps.skills.files_for(spec.skills)
    return skills if skills.skills else None


def large_result_limit(spec: AgentSpec, deps: RuntimeDeps) -> int | None:
    """Token count above which a tool result is stored as a file; None: never."""
    limit = spec.context.large_result_tokens
    limit = deps.large_result_tokens if limit is None else limit
    return limit or None


def builtin_middleware(
    spec: AgentSpec | SubagentSpec, large_results: int | None, task: bool = False, backend: Any = None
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
        FilesystemMiddleware(
            backend=backend, tools=builtin.enabled_in("files"), tool_token_limit_before_evict=large_results
        )
    )
    known = {name for names in BUILTIN_TOOLS.values() for name in names} | set(UNSUPPORTED_BUILTIN)
    middleware.append(ToolFilterMiddleware(known - enabled))
    return middleware
