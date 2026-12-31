"""Hargent middleware for built-in agents."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Iterator, Mapping
from contextvars import ContextVar
from typing import Any

from langchain.agents.middleware import (
    AgentMiddleware,
    HumanInTheLoopMiddleware,
    InterruptOnConfig,
    ModelRequest,
    ModelResponse,
)
from langchain.agents.middleware.types import ToolCallRequest
from langchain_core.messages import AIMessage, ToolMessage
from langgraph.types import Command

from hargent.domain.context import RunContext
from hargent.domain.usage import MODEL_KEY
from hargent.interfaces.model_provider import ModelProvider


class ModelSelectMiddleware(AgentMiddleware):
    """Uses the run's model (`thread.model_override` › agent default) for every model call, and
    records its ref on the response (usage is counted per model). `fixed`: always `build_ref` (a
    subagent with its own model)."""

    def __init__(self, models: ModelProvider, build_ref: str, fixed: bool = False) -> None:
        super().__init__()
        self.models = models
        self.build_ref = build_ref
        self.fixed = fixed

    async def awrap_model_call(
        self, request: ModelRequest, handler: Callable[[ModelRequest], Awaitable[ModelResponse]]
    ) -> ModelResponse:
        ctx = request.runtime.context if request.runtime else None
        ref = self.build_ref
        if not self.fixed and isinstance(ctx, RunContext) and ctx.model and ctx.model != self.build_ref:
            ref = ctx.model
            request = request.override(model=await self.models.chat_model(ctx.model, ctx))
        response = await handler(request)
        for message in response.result:
            if isinstance(message, AIMessage):
                message.response_metadata.setdefault(MODEL_KEY, ref)
        return response


class ToolFilterMiddleware(AgentMiddleware):
    """Hides tools the agent does not enable (built-in tools added by the agent framework) from the
    model, and refuses calls to them."""

    def __init__(self, hidden: set[str]) -> None:
        super().__init__()
        self.hidden = hidden

    def _name(self, tool: Any) -> str:
        return tool.get("name", "") if isinstance(tool, dict) else getattr(tool, "name", "")

    async def awrap_model_call(
        self, request: ModelRequest, handler: Callable[[ModelRequest], Awaitable[ModelResponse]]
    ) -> ModelResponse:
        if self.hidden and request.tools:
            request = request.override(tools=[t for t in request.tools if self._name(t) not in self.hidden])
        return await handler(request)

    async def awrap_tool_call(
        self,
        request: ToolCallRequest,
        handler: Callable[[ToolCallRequest], Awaitable[ToolMessage | Command[Any]]],
    ) -> ToolMessage | Command[Any]:
        name = request.tool_call["name"]
        if name in self.hidden:
            return ToolMessage(
                content=f"Tool '{name}' is not available to this agent.",
                tool_call_id=request.tool_call["id"],
                name=name,
                status="error",
            )
        return await handler(request)


_CALL_TIME: ContextVar[Mapping[str, InterruptOnConfig] | None] = ContextVar("call_time", default=None)


class _Approvals(Mapping[str, InterruptOnConfig]):
    """The build-time approval rules, plus those worked out for the current model response."""

    def __init__(self, fixed: Mapping[str, InterruptOnConfig]) -> None:
        self.fixed = fixed

    def __getitem__(self, name: str) -> InterruptOnConfig:
        if name in self.fixed:
            return self.fixed[name]
        return (_CALL_TIME.get() or {})[name]

    def __iter__(self) -> Iterator[str]:
        return iter({**(_CALL_TIME.get() or {}), **self.fixed})

    def __len__(self) -> int:
        return len({**(_CALL_TIME.get() or {}), **self.fixed})


class ApprovalMiddleware(HumanInTheLoopMiddleware):
    """Approvals as the agent framework's: the build-time rules, plus `at_call_time(state)` for tools that
    are not part of the compiled graph (MCP tools), worked out after each model response."""

    def __init__(
        self,
        interrupt_on: dict[str, InterruptOnConfig],
        at_call_time: Callable[[Any], Awaitable[Mapping[str, InterruptOnConfig]]],
    ) -> None:
        super().__init__(interrupt_on=interrupt_on)
        self.interrupt_on = _Approvals(self.interrupt_on)  # type: ignore[assignment]
        self.at_call_time = at_call_time

    async def aafter_model(self, state: Any, runtime: Any) -> dict[str, Any] | None:
        token = _CALL_TIME.set(await self.at_call_time(state))
        try:
            return self.after_model(state, runtime)
        finally:
            _CALL_TIME.reset(token)
