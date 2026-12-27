"""Usage: token counts per run and model, cost from model prices, what the chat shows, admin totals."""

from __future__ import annotations

from langchain_core.messages import AIMessage

from hargent import Agent, ChatSettings, ModelEntry, ModelPrice, ModelProviderConfig
from hargent.config.settings import Settings
from hargent.domain.usage import Usage, UsageView
from hargent.testing.servers import serve
from tests.conftest import running
from tests.fake_openai import build_fake_openai
from tests.helpers import run_ended

PRICE = ModelPrice(input=2, output=10)  # USD per million tokens


def test_usage_from_a_response_and_its_cost():
    message = AIMessage(
        content="hi",
        usage_metadata={
            "input_tokens": 1000,
            "output_tokens": 200,
            "total_tokens": 1200,
            "input_token_details": {"cache_read": 600, "cache_creation": 100},
            "output_token_details": {"reasoning": 50},
        },
        response_metadata={"hargent_model": "p:big"},
    )
    usage = Usage.of(message, "p:default")
    assert usage is not None and usage.model == "p:big"
    assert usage.tokens() == {
        "input_tokens": 1000,
        "output_tokens": 200,
        "cache_read_tokens": 600,
        "cache_write_tokens": 100,
        "reasoning_tokens": 50,
    }
    price = ModelPrice(input=2, output=10, cache_read=0.5, cache_write=4)
    # 300 uncached x 2 + 600 x 0.5 + 100 x 4 + 200 x 10 = 3300 per million
    assert usage.cost(price) == 0.0033
    assert usage.cost(ModelPrice(input=2, output=10)) == 0.004  # cached tokens at the input price
    assert usage.cost(None) is None
    assert Usage.of(AIMessage(content="x"), "m") is None


def test_view_shows_only_what_the_setting_allows():
    raw = {"usage": {"model": "p:m", "input_tokens": 1000, "output_tokens": 100}}
    assert "usage" not in UsageView([], lambda _: PRICE).apply(dict(raw))
    tokens = UsageView(["tokens"], lambda _: PRICE).apply(dict(raw))["usage"]
    assert tokens["input_tokens"] == 1000 and "cost" not in tokens
    cost = UsageView(["cost"], lambda _: PRICE).apply(dict(raw))["usage"]
    assert cost == {"model": "p:m", "cost": 0.003}


async def test_usage_recorded_per_run_and_shown_in_the_chat(make_app, tmp_path):
    fake_app, _ = build_fake_openai()
    async with serve(fake_app) as base:
        provider = ModelProviderConfig(
            name="gw",
            base_url=f"{base}/v1",
            api_key="sk-test",
            models=[ModelEntry(key="small", price=PRICE), ModelEntry(key="free")],
        )
        agents = [Agent(name="a", model="gw:small", allowed_models=["gw:free"])]
        h = make_app(agents, model_providers=[provider], chat=ChatSettings(show_usage=["tokens", "cost"]))
        async with running(h) as (api, _):
            config = (await api.get("/api/v1/config")).json()
            assert config == {"chat": {"show_usage": ["tokens", "cost"], "mermaid": True}}
            r = await api.post("/api/v1/threads", {"agent": "a", "message": "hello"})
            thread_id = r.json()["thread"]["id"]
            events = await api.events(thread_id, run_ended)
            answer = [e for e in events if e["type"] == "message.completed"][-1]["data"]["message"]
            # The fake endpoint reports 5 input and 3 output tokens.
            assert answer["usage"]["model"] == "gw:small"
            assert (answer["usage"]["input_tokens"], answer["usage"]["output_tokens"]) == (5, 3)
            assert answer["usage"]["cost"] == (5 * 2 + 3 * 10) / 1e6
            assert next(e for e in events if e["type"] == "usage.updated")["data"]["total_tokens"] == 8

            history = (await api.get(f"/api/v1/threads/{thread_id}/messages")).json()["messages"]
            assert history[-1]["usage"] == answer["usage"]
            run = (await api.get(f"/api/v1/threads/{thread_id}/runs")).json()["runs"][0]
            assert run["usage"]["input_tokens"] == 5 and run["usage"]["cost"] == answer["usage"]["cost"]

            # A model without a price: tokens are counted, the cost is unknown.
            await api.patch(f"/api/v1/threads/{thread_id}", {"model": "gw:free"})
            last = events[-1]["seq"]
            await api.post(f"/api/v1/threads/{thread_id}/runs", {"message": "again"})
            events = await api.events(thread_id, run_ended, since=str(last))
            answer = [e for e in events if e["type"] == "message.completed"][-1]["data"]["message"]
            assert answer["usage"]["model"] == "gw:free" and answer["usage"]["cost"] is None

            by_model = (await api.get("/api/admin/usage?group_by=model")).json()["rows"]
            assert {r["key"]: (r["runs"], r["input_tokens"], r["cost"]) for r in by_model} == {
                "gw:small": (1, 5, 40 / 1e6),
                "gw:free": (1, 5, None),
            }
            r = await api.get("/api/admin/usage?group_by=user&days=30")
            assert r.headers["cache-control"] == "no-store"  # never a stale copy in the browser
            assert r.json()["rows"][0]["runs"] == 2
            by_user = (await api.get("/api/admin/usage?group_by=user&days=0")).json()["rows"]
            assert by_user[0]["label"] == "Admin" and by_user[0]["runs"] == 2
            assert by_user[0]["cost"] is None  # one run has no price
            by_agent = (await api.get("/api/admin/usage?group_by=agent")).json()["rows"]
            assert by_agent[0]["key"] == "a" and by_agent[0]["output_tokens"] == 6


async def test_usage_hidden_by_default_and_from_the_environment(make_app, tmp_path):
    async with running(make_app([Agent(name="a")])) as (api, _):
        assert (await api.get("/api/v1/config")).json() == {"chat": {"show_usage": [], "mermaid": True}}
        r = await api.post("/api/v1/threads", {"agent": "a", "message": "hello"})
        events = await api.events(r.json()["thread"]["id"], run_ended)
        answer = [e for e in events if e["type"] == "message.completed"][-1]["data"]["message"]
        assert "usage" not in answer
        rows = (await api.get("/api/admin/usage?group_by=model")).json()["rows"]
        assert rows[0]["key"] == "fake" and rows[0]["output_tokens"] > 0  # admins see it anyway

    settings = Settings(
        data_dir=tmp_path / "d2", default_model="fake", chat_show_usage="tokens", _env_file=None
    )
    async with running(make_app([Agent(name="a")], settings=settings)) as (api, _):
        config = (await api.get("/api/v1/config")).json()
        assert config == {"chat": {"show_usage": ["tokens"], "mermaid": True}}
