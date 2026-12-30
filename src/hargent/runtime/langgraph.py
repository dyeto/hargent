"""LangGraphRuntime: graphs written by the user (`LangGraphAgent`), with Hargent's tools, models,
approvals and checkpointer."""

from __future__ import annotations

import inspect
from dataclasses import dataclass, field
from typing import Any

from deepagents.middleware.filesystem import FilesystemMiddleware
from langchain.agents.middleware import AgentMiddleware, InterruptOnConfig
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import ToolMessage
from langchain_core.runnables import RunnableConfig
from langchain_core.tools import BaseTool
from langgraph.graph import StateGraph
from langgraph.pregel import Pregel
from langgraph.types import interrupt

from hargent.domain.agent import AgentSpec, AgentVersion
from hargent.domain.context import RunContext
from hargent.interfaces.agent_runtime import RuntimeDeps
from hargent.interfaces.model_provider import ModelProvider
from hargent.runtime.builtin import agent_skills, large_result_limit
from hargent.runtime.middleware import ModelSelectMiddleware
from hargent.skills.runtime import AgentSkillsMiddleware, skills_backend


@dataclass(frozen=True)
class LangGraphDeps:
    """What `LangGraphAgent.graph(deps)` receives.

    - `tools`: the agent's tools (from `tools=[...]`); the ones that need approval ask before running.
    - `model`: the agent's default chat model.
    - `middleware`: for graphs made with LangChain `create_agent`; uses the run's model, stores large
      tool results as files the model reads with `read_file`, and gives the model the agent's skills.
    - `skills`: the middleware giving the model the agent's skills (`LangGraphAgent(skills=[...])`): listed
      in the system prompt, read under `/skills/` with `read_file`; included in `middleware`. A hand-written
      graph adds it where it calls `create_agent` (`middleware=deps.skills`). Empty when the agent has no
      skills.
    - `chat_model(ctx)`: the run's chat model (the user's pick or the default), for hand-written nodes.
    """

    tools: list[BaseTool]
    model: BaseChatModel
    middleware: list[AgentMiddleware]
    models: ModelProvider
    default_model: str
    skills: list[AgentMiddleware]
    _used: set[str] = field(default_factory=set, repr=False, compare=False)  # what graph(deps) read

    def __getattribute__(self, name: str) -> Any:
        if name in _TRACKED:
            object.__getattribute__(self, "_used").add(name)
        return object.__getattribute__(self, name)

    async def chat_model(self, ctx: RunContext) -> BaseChatModel:
        return await self.models.chat_model(ctx.model or self.default_model, ctx)


_TRACKED = frozenset({"tools", "middleware", "skills"})


class LangGraphRuntime:
    def __init__(self) -> None:
        # Per agent, which of deps.tools, deps.middleware and deps.skills its graph used when last built.
        self.used: dict[str, set[str]] = {}

    async def build(self, agent: AgentVersion, deps: RuntimeDeps) -> Pregel:
        assert agent.graph is not None
        spec = agent.spec
        model_ref = spec.model or deps.default_model
        tools = await deps.tools.tools_for(spec, agent.code)
        catalog = await deps.tools.catalog_for(spec, agent.code)
        skills = await agent_skills(spec, deps)
        skills_middleware: list[AgentMiddleware] = []
        if skills:
            backend = skills_backend(skills)
            limit = large_result_limit(spec, deps)
            skills_middleware = [
                FilesystemMiddleware(
                    backend=backend, tools=["read_file"], tool_token_limit_before_evict=limit
                ),
                AgentSkillsMiddleware(backend, skills),
            ]
        middleware = (
            [ModelSelectMiddleware(deps.models, model_ref), *skills_middleware]
            if skills_middleware
            else langgraph_middleware(spec, deps, model_ref)
        )
        graph_deps = LangGraphDeps(
            tools=with_approvals(tools, deps.policy.interrupt_on(catalog)),
            model=await deps.models.chat_model(model_ref),
            middleware=middleware,
            models=deps.models,
            default_model=model_ref,
            skills=skills_middleware,
        )
        built = agent.graph(graph_deps)
        if inspect.isawaitable(built):
            built = await built
        self.used[agent.agent] = set(graph_deps._used)
        checkpointer, store = deps.checkpoints.checkpointer(), deps.checkpoints.store()
        if isinstance(built, StateGraph):
            return built.compile(checkpointer=checkpointer, store=store, name=agent.agent)
        if isinstance(built, Pregel):
            # Interrupts, history and regenerate need Hargent's checkpointer.
            return built.copy(update={"checkpointer": checkpointer, "store": built.store or store})
        raise TypeError(
            f"LangGraphAgent '{agent.agent}': graph(deps) must return a StateGraph or a compiled graph, "
            f"not {type(built).__name__}"
        )


def langgraph_middleware(spec: AgentSpec, deps: RuntimeDeps, model_ref: str) -> list[AgentMiddleware]:
    """The run's model; `read_file` when large results are stored as files."""
    middleware: list[AgentMiddleware] = [ModelSelectMiddleware(deps.models, model_ref)]
    if limit := large_result_limit(spec, deps):
        middleware.append(FilesystemMiddleware(tools=["read_file"], tool_token_limit_before_evict=limit))
    return middleware


def with_approvals(tools: list[BaseTool], interrupt_on: dict[str, InterruptOnConfig]) -> list[BaseTool]:
    """Tools that need approval ask before they run (one interrupt per call), the others as they are."""
    return [
        ApprovalTool.wrap(tool, interrupt_on[tool.name]) if tool.name in interrupt_on else tool
        for tool in tools
    ]


class ApprovalTool(BaseTool):
    """A tool that asks for approval before running. The interrupt value and the decisions are
    those of LangChain's `HumanInTheLoopMiddleware` in `per_call` mode, so the inbox handles both."""

    inner: BaseTool
    approval: dict[str, Any]

    @classmethod
    def wrap(cls, tool: BaseTool, approval: InterruptOnConfig) -> ApprovalTool:
        return cls(
            name=tool.name,
            description=tool.description,
            args_schema=tool.args_schema,
            metadata=tool.metadata,
            tags=tool.tags,
            inner=tool,
            approval=dict(approval),
        )

    def _decide(self, input: Any) -> tuple[dict[str, Any] | None, ToolMessage | None]:
        """The call to run (possibly edited), or the message to return in place of the result."""
        if not (isinstance(input, dict) and input.get("type") == "tool_call"):
            raise ValueError(f"Tool '{self.name}' needs approval: run it from a tool call (e.g. ToolNode)")
        decision = interrupt(
            {
                "type": "tool_approval",
                "tool_call_id": input["id"],
                "name": input["name"],
                "args": input["args"],
                "description": self.approval.get("description", ""),
            }
        )
        kind = decision.get("type")
        if kind == "approve":
            return input, None
        if kind == "edit":
            return {**input, "args": decision["edited_action"]["args"]}, None
        if kind == "respond":
            content, status = decision.get("message", ""), "success"
        elif reason := decision.get("message"):
            content, status = f"User rejected the tool call for `{self.name}` with reason: {reason}", "error"
        else:
            content = (
                f"User rejected the tool call for `{self.name}`. The tool was not executed. "
                "Do not retry this tool call unless the user explicitly requests it."
            )
            status = "error"
        return None, ToolMessage(content=content, name=self.name, tool_call_id=input["id"], status=status)

    def invoke(self, input: Any, config: RunnableConfig | None = None, **kwargs: Any) -> Any:
        call, answer = self._decide(input)
        return answer if call is None else self.inner.invoke(call, config, **kwargs)

    async def ainvoke(self, input: Any, config: RunnableConfig | None = None, **kwargs: Any) -> Any:
        call, answer = self._decide(input)
        return answer if call is None else await self.inner.ainvoke(call, config, **kwargs)

    def _run(self, *args: Any, **kwargs: Any) -> Any:  # calls go through invoke / ainvoke
        raise NotImplementedError
