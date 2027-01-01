"""OtlpTelemetry: the default telemetry. Traces over OTLP/HTTP, configured with the standard `OTEL_*`
variables, from the OpenInference instrumentors that are installed (`hargent[otel]` installs LangChain's).

`capture` and `continued` keep a turn in one trace: the root span of a turn's first part is stored as a W3C
`traceparent`, and the later parts (resumes, in any process) start under it."""

from __future__ import annotations

import logging
import os
from collections.abc import Iterator
from contextlib import contextmanager
from importlib.metadata import entry_points
from typing import Any
from uuid import UUID

log = logging.getLogger("hargent.telemetry")

ENDPOINT_VARIABLES = ("OTEL_EXPORTER_OTLP_ENDPOINT", "OTEL_EXPORTER_OTLP_TRACES_ENDPOINT")

_provider: Any = None  # the tracer provider set up in this process, once


class OtlpTelemetry:
    """With `OTEL_EXPORTER_OTLP_ENDPOINT` (or `OTEL_EXPORTER_OTLP_TRACES_ENDPOINT`) set: a tracer provider
    with a batch OTLP/HTTP exporter, made the global one, then the installed OpenInference instrumentors. A
    global tracer provider an app already set is kept: the instrumentors are turned on with it. Otherwise
    nothing. Sets up once per process."""

    def register(self) -> None:
        global _provider
        if _provider is not None:
            return
        endpoint = any(os.environ.get(name) for name in ENDPOINT_VARIABLES)
        try:
            from opentelemetry import trace
        except ImportError:
            trace = None
        own = trace is not None and not isinstance(trace.get_tracer_provider(), trace.ProxyTracerProvider)
        if not endpoint and not own:
            return
        try:
            provider = trace.get_tracer_provider() if own else _otlp_provider()  # type: ignore[union-attr]
        except ImportError:
            log.warning("%s is set, but traces need hargent[otel]: pip install 'hargent[otel]'", _variable())
            return
        if own:
            log.info("the app's tracer provider is kept")
        else:
            trace.set_tracer_provider(provider)  # type: ignore[union-attr]
        _instrument(provider)
        _provider = provider

    def flush(self) -> None:
        if _provider is not None and hasattr(_provider, "force_flush"):
            _provider.force_flush()


def _otlp_provider() -> Any:
    """A tracer provider exporting over OTLP/HTTP; resource and exporter read the `OTEL_*` variables."""
    from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import BatchSpanProcessor

    provider = TracerProvider()
    provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter()))
    return provider


def _instrument(provider: Any) -> None:
    """Turns on every installed OpenInference instrumentor; one that fails is logged and skipped."""
    for ep in entry_points(group="openinference_instrumentor"):
        try:
            instrumentor = ep.load()()
            if instrumentor.is_instrumented_by_opentelemetry:
                instrumentor.uninstrument()
            instrumentor.instrument(tracer_provider=provider)
            log.info("OpenInference instrumentor turned on: %s", ep.name)
        except Exception as e:  # a broken instrumentor must not stop Hargent
            log.warning("could not turn on the OpenInference instrumentor %s: %s", ep.name, e)


def _variable() -> str:
    return next(name for name in ENDPOINT_VARIABLES if os.environ.get(name))


def capture(run_id: UUID) -> str | None:
    """The `traceparent` of the span LangChain's OpenInference instrumentor has open for the LangChain run
    `run_id`, or None (no instrumentor turned on, no such span)."""
    try:
        from openinference.instrumentation.langchain import LangChainInstrumentor
        from opentelemetry import trace
        from opentelemetry.trace.propagation.tracecontext import TraceContextTextMapPropagator
    except ImportError:
        return None
    instrumentor = LangChainInstrumentor()
    if not instrumentor.is_instrumented_by_opentelemetry:
        return None
    span = instrumentor.get_span(run_id)
    if span is None or not span.get_span_context().is_valid:
        return None
    carrier: dict[str, str] = {}
    TraceContextTextMapPropagator().inject(carrier, trace.set_span_in_context(span))
    return carrier.get("traceparent")


@contextmanager
def continued(traceparent: str | None) -> Iterator[None]:
    """Makes the span `traceparent` names the current one: spans started inside are its children."""
    if not traceparent:
        yield
        return
    try:
        from opentelemetry import context
        from opentelemetry.trace.propagation.tracecontext import TraceContextTextMapPropagator
    except ImportError:
        yield
        return
    token = context.attach(TraceContextTextMapPropagator().extract({"traceparent": traceparent}))
    try:
        yield
    finally:
        context.detach(token)
