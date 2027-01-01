"""Telemetry: the Telemetry interface, the default OtlpTelemetry and the traces of runs."""

from __future__ import annotations

import logging
import sys
from collections.abc import Iterator

import pytest
from openinference.instrumentation.langchain import LangChainInstrumentor
from opentelemetry import trace
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from hargent import Agent, McpServer
from hargent import telemetry as otlp
from hargent.telemetry import OtlpTelemetry
from hargent.tools import mcp_tools
from tests.conftest import running
from tests.test_chat_flow import send, start


class MemoryTelemetry:
    """Spans kept in memory, from the LangChain instrumentor."""

    def __init__(self) -> None:
        self.exporter = InMemorySpanExporter()
        self.provider = TracerProvider()
        self.provider.add_span_processor(SimpleSpanProcessor(self.exporter))
        self.registered = self.flushed = 0

    def register(self) -> None:
        self.registered += 1
        if not LangChainInstrumentor().is_instrumented_by_opentelemetry:
            LangChainInstrumentor().instrument(tracer_provider=self.provider)

    def flush(self) -> None:
        self.flushed += 1
        self.provider.force_flush()


@pytest.fixture
def clean(monkeypatch) -> Iterator[None]:
    """No OTLP variables, no provider set up by OtlpTelemetry; instrumentors turned off afterwards."""
    for name in otlp.ENDPOINT_VARIABLES:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(otlp, "_provider", None)
    yield
    if LangChainInstrumentor().is_instrumented_by_opentelemetry:
        LangChainInstrumentor().uninstrument()


def demo_app(make_app, mcp_url, **kwargs):
    return make_app(
        [Agent(name="assistant", tools=[mcp_tools("demo")])],
        mcp_servers=[McpServer(name="demo", url=mcp_url)],
        **kwargs,
    )


async def test_a_run_is_a_trace_and_a_chat_is_a_session(make_app, mcp_url, clean):
    telemetry = MemoryTelemetry()
    h = demo_app(make_app, mcp_url, telemetry=telemetry)
    async with running(h) as (api, _):
        thread_id, events = await start(api, "/tool demo__get_time")
        assert events[-1]["type"] == "run.completed"
        first = telemetry.exporter.get_finished_spans()

        await send(api, thread_id, "hello again", since=events[-1]["seq"])
        second = telemetry.exporter.get_finished_spans()[len(first) :]
    assert telemetry.registered >= 1 and telemetry.flushed == telemetry.registered
    assert h.telemetry is telemetry

    kinds = {s.name: s.attributes["openinference.span.kind"] for s in first}
    assert kinds["assistant"] == "CHAIN"  # the run: the agent's graph
    llm = [s for s in first if s.attributes["openinference.span.kind"] == "LLM"]
    assert len(llm) == 2 and all(s.attributes["llm.token_count.total"] > 0 for s in llm)
    tool = next(s for s in first if s.attributes["openinference.span.kind"] == "TOOL")
    assert tool.name == tool.attributes["tool.name"] == "demo__get_time"  # the MCP tool, model-facing name
    assert tool.attributes["output.value"]

    assert {s.context.trace_id for s in first} != {s.context.trace_id for s in second}
    assert len({s.context.trace_id for s in first}) == len({s.context.trace_id for s in second}) == 1
    assert {s.attributes["session.id"] for s in first + second} == {thread_id}


async def test_the_default_does_nothing_without_an_endpoint(clean):
    OtlpTelemetry().register()
    assert otlp._provider is None
    assert isinstance(trace.get_tracer_provider(), trace.ProxyTracerProvider)
    assert not LangChainInstrumentor().is_instrumented_by_opentelemetry


async def test_the_default_keeps_the_apps_tracer_provider(make_app, mcp_url, clean, monkeypatch):
    exporter = InMemorySpanExporter()
    own = TracerProvider()
    own.add_span_processor(SimpleSpanProcessor(exporter))
    monkeypatch.setattr(trace, "get_tracer_provider", lambda: own)  # as if the app had set it

    h = demo_app(make_app, mcp_url)
    assert isinstance(h.telemetry, OtlpTelemetry)
    async with running(h) as (api, _):
        thread_id, _ = await start(api, "/tool demo__get_time")
    assert otlp._provider is own
    spans = exporter.get_finished_spans()
    assert "demo__get_time" in {s.name for s in spans}
    assert all("openinference.span.kind" in s.attributes for s in spans)  # no request spans from FastAPI
    assert {s.attributes["session.id"] for s in spans} == {thread_id}


async def test_the_default_exports_over_otlp_once_per_process(clean, monkeypatch):
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_ENDPOINT", "http://127.0.0.1:9/symod")
    set_up: list[TracerProvider] = []
    monkeypatch.setattr(trace, "set_tracer_provider", set_up.append)
    OtlpTelemetry().register()
    OtlpTelemetry().register()  # another Hargent in the same process

    assert len(set_up) == 1 and otlp._provider is set_up[0]
    (processor,) = set_up[0]._active_span_processor._span_processors
    exporter = processor._batch_processor._exporter
    assert isinstance(exporter, OTLPSpanExporter)
    assert exporter._endpoint == "http://127.0.0.1:9/symod/v1/traces"
    assert LangChainInstrumentor().is_instrumented_by_opentelemetry
    set_up[0].shutdown()


async def test_an_endpoint_without_the_packages_warns_and_starts(make_app, clean, monkeypatch, caplog):
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_ENDPOINT", "http://127.0.0.1:9")
    monkeypatch.setitem(sys.modules, "opentelemetry.exporter.otlp.proto.http.trace_exporter", None)
    h = make_app()
    with caplog.at_level(logging.WARNING, logger="hargent.telemetry"):
        async with running(h) as (api, _):
            assert (await api.get("/api/v1/me")).status_code == 200
    assert "OTEL_EXPORTER_OTLP_ENDPOINT is set, but traces need hargent[otel]" in caplog.text
    assert otlp._provider is None
    assert not LangChainInstrumentor().is_instrumented_by_opentelemetry


TICKET = '/tool demo__create_ticket {"title": "VPN down"}'


def roots(spans) -> list:
    """The root spans of the graph's parts: the agent's spans, first first."""
    return sorted((s for s in spans if s.name == "assistant"), key=lambda s: s.start_time)


async def test_a_turn_resumed_after_an_approval_is_one_trace(make_app, mcp_url, clean):
    telemetry = MemoryTelemetry()
    h = demo_app(make_app, mcp_url, telemetry=telemetry)
    async with running(h) as (api, _):
        thread_id, events = await start(api, TICKET)
        assert events[-1]["type"] == "run.interrupted"
        item = next(e for e in events if e["type"] == "inbox.created")["data"]
        r = await api.post(f"/api/v1/threads/{thread_id}/inbox/{item['item_id']}", {"type": "approve"})
        resumed = r.json()["resumed_run"]
        done = await api.events(
            thread_id, lambda e: e["type"] == "run.completed", since=str(events[-1]["seq"])
        )
        assert done[-1]["type"] == "run.completed"
        first, second = (
            await h.services.repos.runs.get(events[0]["run_id"]),
            await h.services.repos.runs.get(resumed["id"]),
        )
    spans = telemetry.exporter.get_finished_spans()
    assert "demo__create_ticket" in {s.name for s in spans}
    assert len({s.context.trace_id for s in spans}) == 1  # both runs, one trace
    root, later = roots(spans)
    assert root.parent is None and later.parent.span_id == root.context.span_id
    assert first.trace_context and first.trace_context == second.trace_context
    assert f"{root.context.span_id:016x}" in first.trace_context


async def test_a_tool_allowed_for_the_chat_keeps_the_run_in_one_trace(make_app, mcp_url, clean):
    telemetry = MemoryTelemetry()
    h = demo_app(make_app, mcp_url, telemetry=telemetry)
    async with running(h) as (api, _):
        thread_id, events = await start(api, TICKET)
        item = next(e for e in events if e["type"] == "inbox.created")["data"]
        await api.post(
            f"/api/v1/threads/{thread_id}/inbox/{item['item_id']}", {"type": "approve", "allow_thread": True}
        )
        events = await api.events(
            thread_id, lambda e: e["type"] == "run.completed", since=str(events[-1]["seq"])
        )
        before = len(telemetry.exporter.get_finished_spans())

        events = await send(api, thread_id, TICKET, since=events[-1]["seq"])  # asks, allowed, goes on
        assert events[-1]["type"] == "run.completed"
    spans = telemetry.exporter.get_finished_spans()[before:]
    assert len(roots(spans)) == 2  # the run's graph ran twice
    assert len({s.context.trace_id for s in spans}) == 1


async def test_without_an_instrumentor_runs_keep_no_trace(demo, clean):
    api, h = demo
    thread_id, events = await start(api, TICKET)
    item = next(e for e in events if e["type"] == "inbox.created")["data"]
    r = await api.post(f"/api/v1/threads/{thread_id}/inbox/{item['item_id']}", {"type": "approve"})
    done = await api.events(thread_id, lambda e: e["type"] == "run.completed", since=str(events[-1]["seq"]))
    assert done[-1]["type"] == "run.completed"
    runs = [await h.services.repos.runs.get(i) for i in (events[0]["run_id"], r.json()["resumed_run"]["id"])]
    assert [run.trace_context for run in runs] == [None, None]
