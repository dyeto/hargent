"""Hargent middleware for built-in agents (ARCHITECTURE 7.3)."""

from __future__ import annotations

from collections.abc import Awaitable, Callable

from langchain.agents.middleware import AgentMiddleware, ModelRequest, ModelResponse

from hargent.domain.context import RunContext
from hargent.interfaces.model_provider import ModelProvider


class ModelSelectMiddleware(AgentMiddleware):
    """Uses the run's model (`thread.model_override` › agent default) for every model call."""

    def __init__(self, models: ModelProvider, build_ref: str) -> None:
        super().__init__()
        self.models = models
        self.build_ref = build_ref

    async def awrap_model_call(
        self, request: ModelRequest, handler: Callable[[ModelRequest], Awaitable[ModelResponse]]
    ) -> ModelResponse:
        ctx = request.runtime.context if request.runtime else None
        if isinstance(ctx, RunContext) and ctx.model and ctx.model != self.build_ref:
            request = request.override(model=await self.models.chat_model(ctx.model, ctx))
        return await handler(request)
