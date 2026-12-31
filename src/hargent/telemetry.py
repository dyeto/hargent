"""OtlpTelemetry: the default telemetry. Traces over OTLP/HTTP, configured with the standard `OTEL_*`
variables, from the OpenInference instrumentors that are installed (`hargent[otel]` installs LangChain's)."""

from __future__ import annotations

import logging
import os
from importlib.metadata import entry_points
from typing import Any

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
