"""A named model provider: endpoint, credentials and client type, referenced as `<provider>:<model id>`."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field, SecretStr, field_validator

ProviderType = Literal["openai_compatible", "anthropic", "google"]


class ModelPrice(BaseModel):
    """USD per million tokens. Cache prices default to the input price."""

    input: float = Field(ge=0)
    output: float = Field(ge=0)
    cache_read: float | None = Field(default=None, ge=0)
    cache_write: float | None = Field(default=None, ge=0)


class ModelEntry(BaseModel):
    """A model a provider offers: `key` is its id at the provider, `title` what users see, `price`
    what its tokens cost (usage reports show a cost only for models with a price)."""

    key: str = Field(min_length=1)
    title: str = ""
    price: ModelPrice | None = None

    @property
    def label(self) -> str:
        return self.title or self.key


class ModelProviderConfig(BaseModel):
    """A named model endpoint. Models are referenced as `<name>:<model id>`.

    `openai_compatible` (default) covers every endpoint speaking the OpenAI API: OpenRouter,
    LiteLLM, vLLM, Ollama, Groq, Together, Azure OpenAI, ... Use `anthropic` or `google` for the
    native APIs (prompt caching, extended thinking).
    """

    name: str = Field(pattern=r"^[a-z0-9][a-z0-9_-]*$", max_length=64)
    type: ProviderType = "openai_compatible"
    base_url: str | None = None
    api_key: SecretStr | None = None
    headers: dict[str, str] = Field(default_factory=dict)
    # When set, only these models can be referenced (`<name>:<key>`); empty: any model id.
    models: list[ModelEntry] = Field(default_factory=list)

    @field_validator("models")
    @classmethod
    def _unique_keys(cls, models: list[ModelEntry]) -> list[ModelEntry]:
        keys = [m.key for m in models]
        duplicates = sorted({k for k in keys if keys.count(k) > 1})
        if duplicates:
            raise ValueError(f"duplicate model keys {duplicates}")
        return models
