# Step 11: Telemetry: traces of runs over OpenTelemetry

Done when: with `OTEL_EXPORTER_OTLP_ENDPOINT` pointing at Symod (or any OTLP backend), every run of a built-in or
LangGraph agent shows up as a trace of its graph steps, model calls and tool calls, and the runs of a chat are
grouped as one session; without the variable, nothing changes. An app can pass its own telemetry instead, for
example one calling `symod.register()`.

Builds on the existing instrumentation: OpenTelemetry's SDK and OTLP exporter, and OpenInference's
instrumentors. Hargent only turns them on.

## What is traced

- **LangChain and LangGraph**, through `openinference-instrumentation-langchain`: one trace per run, with a span
  per graph step, model call (model, messages, tokens) and tool call (name, arguments, result), MCP tools
  included. Runs on workers are traced in the worker that runs them.
- **Sessions**: LangGraph gives tracers the run's `thread_id` (Hargent's chat id) as metadata, and the
  instrumentor records it as `session.id`, so a chat's runs are one session in Symod, Phoenix or Langfuse.
- **Other OpenInference instrumentors** that are installed are turned on too (found by their
  `openinference_instrumentor` entry points, as `symod.register()` does). Installing
  `openinference-instrumentation-openai` (or `-anthropic`) adds the provider's own span under each model call,
  with what the provider received and returned. Symod handles the two spans of one call; other backends may
  count such a call twice.
- **Content**: messages, arguments and results are in the spans, as OpenInference records them. Its
  `OPENINFERENCE_HIDE_INPUTS`, `OPENINFERENCE_HIDE_OUTPUTS` and related variables leave them out.
- **No request spans**: FastAPI traces requests by itself once a global tracer provider is set; Hargent turns
  that off (`FastAPI(telemetry={"tracing": False})`), so a trace is a run, the same with the local executor and
  workers.

## Setup

- Optional extra `hargent[otel]`: `opentelemetry-sdk`, `opentelemetry-exporter-otlp-proto-http`,
  `openinference-instrumentation-langchain`. The Docker image installs it.
- The default telemetry is configured with the standard OpenTelemetry variables, no Hargent setting:

  ```sh
  OTEL_EXPORTER_OTLP_ENDPOINT=http://localhost:8338              # Symod; the exporter adds /v1/traces
  OTEL_EXPORTER_OTLP_HEADERS="Authorization=Bearer <api key>"    # when the backend asks for a key
  OTEL_SERVICE_NAME=hargent                                      # the project in Symod
  ```

- `Hargent.start` (API, `hargent worker`, `hargent scheduler`, an app's own `start()`) calls the telemetry's
  `register()`; `Hargent.stop` calls its `flush()`.

## Telemetry interface

`hargent/interfaces/telemetry.py`:

```python
class Telemetry(Protocol):
    def register(self) -> None: ...   # once per process, in Hargent.start()
    def flush(self) -> None: ...      # in Hargent.stop(): sends the spans still buffered
```

`Hargent(telemetry=...)` takes an implementation, as `repositories=` or `event_bus=` do; Hargent only calls it.
An app can pass its own, for example one using the Symod SDK:

```python
class SymodTelemetry:
    def register(self) -> None:
        symod.register(project="hargent")
    def flush(self) -> None:
        symod.flush()

app = Hargent(agents=[...], telemetry=SymodTelemetry())
```

## Default: `OtlpTelemetry`

`hargent/telemetry.py`, used when no telemetry is passed:

- `register()`, when `OTEL_EXPORTER_OTLP_ENDPOINT` or `OTEL_EXPORTER_OTLP_TRACES_ENDPOINT` is set: a tracer
  provider with a batch OTLP/HTTP exporter, made the global one, then the installed OpenInference
  instrumentors. An app that already set its own global tracer provider keeps it: only the instrumentors are
  turned on, on that provider, with or without the variables. Otherwise, it does nothing. It sets up once per process: a
  second `register()` (another `Hargent` started in the same process) changes nothing.
- `flush()` sends the spans still buffered.
- The variable set without the extra installed: it logs that `hargent[otel]` is needed, and Hargent goes on
  without traces.
- The OpenTelemetry packages are imported only when the variable is set.

Based on Symod's `register()`, in the local Symod sources:
`/Users/dinyad/Documents/IA/symod/sdk/python/src/symod/_register.py`. Taken from it: the tracer provider with
a batch OTLP/HTTP exporter made the global one, and
`_instrument` (each `openinference_instrumentor` entry point loaded and turned on, a failing one logged and
skipped). Left out: the `SYMOD_*` variables and URL handling (the `OTEL_*` variables cover them), calling
`register()` again with another project, and replacing a global provider already set (it is kept).

## Tests

- A run with a tool call, with an in-memory span exporter on the tracer provider: a trace with the graph's
  span, an LLM span (model name, token counts) and a TOOL span (name, arguments, result), all with the chat's id
  as `session.id`; a follow-up run in the same chat has the same `session.id`, in another trace.
- An MCP tool call shows as a TOOL span with its model-facing name.
- No endpoint variable and no tracer provider set: `OtlpTelemetry.register()` turns nothing on.
- An app's own tracer provider is kept, and gets the spans; no FastAPI request spans.
- The endpoint variable set without the packages: the warning, and the app starts.
- A telemetry passed to `Hargent(telemetry=...)`: `register()` called at `start()`, `flush()` at `stop()`, and
  `OtlpTelemetry` not used.
- `OtlpTelemetry.register()` called twice: one provider, instrumentors turned on once.
- Manual check: Symod (`docker run -p 127.0.0.1:8338:8338 ghcr.io/dyeto/symod`) and the scratch app with the
  variables above; a chat with a tool call shows as a trace, and two messages of the chat as one session.

## Parts

One commit, tests and lint green.

## Changes to ARCHITECTURE.md

- 6: the `Telemetry` protocol, also in the *Interfaces* box of the overview.
- 19.1 Observability, as the design above: the `Telemetry` interface and `Hargent(telemetry=...)`, the default
  `OtlpTelemetry` with OpenInference instrumentors on the standard OpenTelemetry SDK, traces over OTLP/HTTP
  configured with the `OTEL_*` variables, sessions from the chat's id, content hidden with the
  `OPENINFERENCE_HIDE_*` variables, FastAPI's request spans off. Metrics, infrastructure spans and trace
  context through the worker queue are listed in PLAN.md.

## Changes to PLAN.md

- Step 11 *Telemetry* points to this plan; *Then* becomes step 12, without its OTLP item.
- *Then* gains: infrastructure spans (FastAPI's own request spans, httpx, SQLAlchemy, Redis instrumentors) and
  metrics; trace
  context passed through the worker queue, so a run started by a request continues the request's trace.
- README: a *Telemetry* section with Symod as the example backend.
