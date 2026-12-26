"""A named model provider: endpoint, credentials and client type, referenced as `<provider>:<model id>`."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field, SecretStr

ProviderType = Literal["openai_compatible", "anthropic", "google"]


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
    models: list[str] = Field(default_factory=list)  # optional: model ids offered in model pickers
