"""Token usage of model calls, its cost, and what the chat shows of it."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, Literal

from langchain_core.messages import AIMessage
from pydantic import BaseModel, ConfigDict, Field

from hargent.domain.model_provider import ModelPrice

# Response metadata key where Hargent records the model ref a response came from.
MODEL_KEY = "hargent_model"
TOKEN_FIELDS = (
    "input_tokens",
    "output_tokens",
    "cache_read_tokens",
    "cache_write_tokens",
    "reasoning_tokens",
)

UsageItem = Literal["tokens", "cost"]


MERMAID_PROMPT = (
    "When a diagram would explain something better than text, write it in a ```mermaid code block; "
    "the chat draws it. This is a way of answering, not a service to offer."
)


class ChatSettings(BaseModel):
    """What users see in the chat. `show_usage`: what each answer shows on hover (`tokens`, `cost`).
    `mermaid`: agents are told the chat draws Mermaid diagrams."""

    model_config = ConfigDict(extra="forbid")

    show_usage: list[UsageItem] = Field(default_factory=list)
    mermaid: bool = True

    def prompt(self) -> str:
        """What agents are told about the chat, after their instructions."""
        return MERMAID_PROMPT if self.mermaid else ""


class Usage(BaseModel):
    """Token counts of one or more calls to one model. `input_tokens` includes the cached ones;
    `reasoning_tokens` are part of `output_tokens`."""

    model: str
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0
    reasoning_tokens: int = 0

    @classmethod
    def of(cls, message: AIMessage, default_model: str) -> Usage | None:
        """Usage reported with a model response; None when the provider reports none."""
        meta = message.usage_metadata
        if not meta:
            return None
        inputs = meta.get("input_token_details") or {}
        outputs = meta.get("output_token_details") or {}
        return cls(
            model=str(message.response_metadata.get(MODEL_KEY) or default_model),
            input_tokens=int(meta.get("input_tokens") or 0),
            output_tokens=int(meta.get("output_tokens") or 0),
            cache_read_tokens=int(inputs.get("cache_read") or 0),
            cache_write_tokens=int(inputs.get("cache_creation") or 0),
            reasoning_tokens=int(outputs.get("reasoning") or 0),
        )

    def add(self, other: Usage) -> None:
        for name in TOKEN_FIELDS:
            setattr(self, name, getattr(self, name) + getattr(other, name))

    def tokens(self) -> dict[str, int]:
        return {name: getattr(self, name) for name in TOKEN_FIELDS}

    def cost(self, price: ModelPrice | None) -> float | None:
        """USD, from a price per million tokens; None without a price."""
        if price is None:
            return None
        cache_read = price.input if price.cache_read is None else price.cache_read
        cache_write = price.input if price.cache_write is None else price.cache_write
        uncached = max(self.input_tokens - self.cache_read_tokens - self.cache_write_tokens, 0)
        total = (
            uncached * price.input
            + self.cache_read_tokens * cache_read
            + self.cache_write_tokens * cache_write
            + self.output_tokens * price.output
        )
        return round(total / 1_000_000, 8)


PriceOf = Callable[[str], ModelPrice | None]


class UsageView:
    """What a user sees of an answer's usage, per `ChatSettings.show_usage`."""

    def __init__(self, show: list[UsageItem], price_of: PriceOf) -> None:
        self.show = set(show)
        self.price_of = price_of

    def totals(self, totals: dict[str, Any] | None) -> dict[str, Any] | None:
        """Summed token counts and cost reduced to what users may see (None when nothing is shown)."""
        if not totals or not self.show:
            return None
        keep = (set(TOKEN_FIELDS) if "tokens" in self.show else set()) | (
            {"cost"} if "cost" in self.show else set()
        )
        return {k: v for k, v in totals.items() if k in keep}

    def apply(self, message: dict[str, Any]) -> dict[str, Any]:
        """A serialized message with its `usage` reduced to what users may see (or removed)."""
        raw = message.pop("usage", None)
        if not raw or not self.show:
            return message
        usage = Usage.model_validate(raw)
        shown: dict[str, Any] = {"model": usage.model}
        if "tokens" in self.show:
            shown.update(usage.tokens())
        if "cost" in self.show:
            shown["cost"] = usage.cost(self.price_of(usage.model))
        message["usage"] = shown
        return message
