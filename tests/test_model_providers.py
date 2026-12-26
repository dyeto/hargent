"""Named model providers: `<provider>:<model>` resolved against ModelProviderConfig."""

from __future__ import annotations

import pytest
from langchain_anthropic import ChatAnthropic
from langchain_openai import ChatOpenAI
from pydantic import ValidationError

from hargent import Agent, McpServer, ModelProviderConfig
from hargent.runtime.models import DefaultModelProvider
from hargent.testing.models import EchoChatModel
from hargent.testing.servers import serve
from hargent.tools import mcp_tools
from tests.conftest import running
from tests.fake_openai import build_fake_openai
from tests.helpers import run_ended


async def test_resolution_order_and_client_settings():
    provider = DefaultModelProvider(
        [
            ModelProviderConfig(
                name="openrouter",
                base_url="https://openrouter.ai/api/v1",
                api_key="sk-or",
                headers={"X-Title": "Hargent"},
                models=["openai/gpt-5"],
            ),
            ModelProviderConfig(name="ollama", base_url="http://localhost:11434/v1"),
            ModelProviderConfig(name="claude", type="anthropic", api_key="sk-ant"),
        ],
        aliases={"fast": "ollama:llama3.3"},
    )
    router = await provider.chat_model("openrouter:anthropic/claude-sonnet-5-6")
    assert isinstance(router, ChatOpenAI)
    assert router.model_name == "anthropic/claude-sonnet-5-6"  # only the first colon splits
    assert router.openai_api_base == "https://openrouter.ai/api/v1"
    assert router.openai_api_key.get_secret_value() == "sk-or"
    assert router.default_headers == {"X-Title": "Hargent"}

    fast = await provider.chat_model("fast")
    assert isinstance(fast, ChatOpenAI) and fast.model_name == "llama3.3"
    assert fast.openai_api_key.get_secret_value() == "not-needed"

    assert isinstance(await provider.chat_model("claude:claude-sonnet-5-6"), ChatAnthropic)
    assert isinstance(await provider.chat_model("fake"), EchoChatModel)
    assert await provider.chat_model("fast") is fast  # cached per reference

    refs = [m.ref for m in await provider.list_models()]
    assert refs == ["fake", "fast", "openrouter:openai/gpt-5"]


def test_invalid_provider_config():
    with pytest.raises(ValidationError):
        ModelProviderConfig(name="has:colon", base_url="http://x")
    with pytest.raises(ValueError, match="Duplicate"):
        DefaultModelProvider([ModelProviderConfig(name="a"), ModelProviderConfig(name="a")])


async def test_agent_runs_through_an_openai_compatible_endpoint(make_app, mcp_url):
    fake_app, requests = build_fake_openai()
    async with serve(fake_app) as base:
        h = make_app(
            [Agent(name="assistant", model="gateway:some/model-x", tools=[mcp_tools("demo")])],
            mcp_servers=[McpServer(name="demo", url=mcp_url)],
            model_providers=[ModelProviderConfig(name="gateway", base_url=f"{base}/v1", api_key="sk-test")],
        )
        async with running(h) as (api, _):
            r = await api.post("/api/v1/threads", {"agent": "assistant", "message": "hello"})
            thread_id = r.json()["thread"]["id"]
            events = await api.events(thread_id, run_ended)
            assert events[-1]["type"] == "run.completed", events[-1]
            text = "".join(e["data"]["delta"] for e in events if e["type"] == "message.delta")
            assert text.strip() == "Hi from some/model-x"
            reasoning = "".join(e["data"]["delta"] for e in events if e["type"] == "reasoning.delta")
            assert reasoning == "Thinking briefly."
            history = (await api.get(f"/api/v1/threads/{thread_id}/messages")).json()["messages"]
            assert history[-1]["reasoning"] == "Thinking briefly."
            assert requests[-1]["authorization"] == "Bearer sk-test"
            assert requests[-1]["body"]["stream"] is True
            assert any(t["function"]["name"] == "demo__create_ticket" for t in requests[-1]["body"]["tools"])
            usage = next(e for e in events if e["type"] == "usage.updated")["data"]
            assert usage["total_tokens"] == 8

            # Tool call through the same endpoint, with approval.
            last = events[-1]["seq"]
            await api.post(
                f"/api/v1/threads/{thread_id}/runs",
                {"message": 'call demo__create_ticket {"title": "From gateway"}'},
            )
            events = await api.events(thread_id, run_ended, since=str(last))
            item = next(e for e in events if e["type"] == "inbox.created")["data"]
            assert item["action"]["args"] == {"title": "From gateway"}
            last = events[-1]["seq"]
            await api.post(f"/api/v1/threads/{thread_id}/inbox/{item['item_id']}", {"type": "approve"})
            events = await api.events(thread_id, run_ended, since=str(last))
            final = [e for e in events if e["type"] == "message.completed"][-1]["data"]["message"]["content"]
            assert final.startswith("Got:") and "From gateway" in final
