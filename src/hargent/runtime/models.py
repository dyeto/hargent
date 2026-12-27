"""Default ModelProvider.

A model reference is `<provider>:<model id>`; the provider part is everything before the first
colon. Resolution order:

1. an alias passed in code (a reference or a ready chat model instance);
2. `fake`: development model, no API key needed (see `EchoChatModel`);
3. a configured provider (`ModelProviderConfig`), e.g. `openrouter:anthropic/claude-sonnet-5-6`;
4. any provider known to LangChain `init_chat_model`, e.g. `anthropic:claude-sonnet-5-6`
   (API key from the provider's usual environment variable).
"""

from __future__ import annotations

from langchain.chat_models import init_chat_model
from langchain_core.language_models import BaseChatModel
from langchain_core.outputs import ChatGenerationChunk
from langchain_openai import ChatOpenAI

from hargent.domain.context import RunContext
from hargent.domain.errors import HargentError
from hargent.domain.model_provider import ModelPrice, ModelProviderConfig
from hargent.interfaces.model_provider import ModelInfo
from hargent.testing.models import EchoChatModel

# OpenAI-compatible servers without authentication (e.g. Ollama) still need a non-empty key.
NO_KEY = "not-needed"


class DefaultModelProvider:
    def __init__(
        self,
        providers: list[ModelProviderConfig] | None = None,
        aliases: dict[str, str | BaseChatModel] | None = None,
    ) -> None:
        providers = providers or []
        names = [p.name for p in providers]
        if len(names) != len(set(names)):
            raise ValueError(f"Duplicate model provider names: {names}")
        self.providers = {p.name: p for p in providers}
        self.aliases = dict(aliases or {})
        self._cache: dict[str, BaseChatModel] = {}

    def put(self, provider: ModelProviderConfig) -> None:
        """Add or replace a provider; its cached clients are dropped."""
        self.remove(provider.name)
        self.providers[provider.name] = provider

    def remove(self, name: str) -> None:
        self.providers.pop(name, None)
        for ref in [r for r in self._cache if r.partition(":")[0] == name]:
            del self._cache[ref]

    async def chat_model(self, ref: str, ctx: RunContext | None = None) -> BaseChatModel:
        if ref not in self._cache:
            self._cache[ref] = self._build(ref)
        return self._cache[ref]

    def _build(self, ref: str) -> BaseChatModel:
        target = self.aliases.get(ref, ref)
        if isinstance(target, BaseChatModel):
            return target
        if target == "fake":
            return EchoChatModel()
        provider_name, sep, model = target.partition(":")
        if sep and provider_name in self.providers:
            provider = self.providers[provider_name]
            if not model:
                raise HargentError(f"Model reference '{ref}' has no model id", code="invalid_model_ref")
            keys = [m.key for m in provider.models]
            if keys and model not in keys:
                raise HargentError(
                    f"Model '{model}' is not in the models of provider '{provider_name}': {keys}",
                    code="model_not_listed",
                )
            return build_client(provider, model)
        return init_chat_model(target)

    def price(self, ref: str) -> ModelPrice | None:
        """The price of a listed model (`<provider>:<key>`), if it has one."""
        target = self.aliases.get(ref, ref)
        if not isinstance(target, str):
            return None
        provider_name, _, key = target.partition(":")
        provider = self.providers.get(provider_name)
        entry = next((m for m in provider.models if m.key == key), None) if provider else None
        return entry.price if entry else None

    async def list_models(self) -> list[ModelInfo]:
        infos = [ModelInfo(ref="fake", provider="fake", key="fake", title="fake")]
        infos += [ModelInfo(ref=a, provider="alias", key=a, title=a) for a in self.aliases]
        for p in self.providers.values():
            infos += [
                ModelInfo(ref=f"{p.name}:{m.key}", provider=p.name, key=m.key, title=m.label)
                for m in p.models
            ]
        return infos


def build_client(provider: ModelProviderConfig, model: str) -> BaseChatModel:
    key = provider.api_key.get_secret_value() if provider.api_key else None
    if provider.type == "openai_compatible":
        return OpenAICompatibleChat(
            model=model,
            base_url=provider.base_url,
            api_key=key or NO_KEY,
            default_headers=provider.headers or None,
            stream_usage=True,
        )
    if provider.type == "anthropic":
        from langchain_anthropic import ChatAnthropic

        kwargs = {"base_url": provider.base_url} if provider.base_url else {}
        return ChatAnthropic(model=model, api_key=key, default_headers=provider.headers or None, **kwargs)
    if provider.type == "google":
        from langchain_google_genai import ChatGoogleGenerativeAI

        return ChatGoogleGenerativeAI(model=model, google_api_key=key)
    raise ValueError(f"Unknown provider type {provider.type}")


class OpenAICompatibleChat(ChatOpenAI):
    """ChatOpenAI that also keeps the reasoning deltas OpenAI-compatible providers send
    (`reasoning` on OpenRouter, `reasoning_content` on vLLM and DeepSeek)."""

    def _convert_chunk_to_generation_chunk(
        self, chunk: dict, default_chunk_class: type, base_generation_info: dict | None
    ) -> ChatGenerationChunk | None:
        generation = super()._convert_chunk_to_generation_chunk(
            chunk, default_chunk_class, base_generation_info
        )
        choices = chunk.get("choices") or []
        if generation is not None and choices:
            delta = choices[0].get("delta") or {}
            reasoning = delta.get("reasoning") or delta.get("reasoning_content")
            if isinstance(reasoning, str) and reasoning:
                generation.message.additional_kwargs["reasoning_content"] = reasoning
        return generation
