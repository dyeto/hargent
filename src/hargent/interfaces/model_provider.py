"""ModelProvider: model reference → chat model client (ARCHITECTURE 6.2)."""

from __future__ import annotations

from typing import Protocol

from langchain_core.language_models import BaseChatModel
from pydantic import BaseModel

from hargent.domain.context import RunContext


class ModelInfo(BaseModel):
    ref: str
    provider: str
    name: str


class ModelProvider(Protocol):
    async def chat_model(self, ref: str, ctx: RunContext | None = None) -> BaseChatModel:
        """`ctx` is None when building a graph (agent default model)."""
        ...

    async def list_models(self) -> list[ModelInfo]: ...
