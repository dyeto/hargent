# Step 12: One trace per turn, across approvals, Connect cards and workers

Done when: a chat with an approval shows in Symod as one trace, with a gap where it waited.

A turn is a user message and everything it leads to. LangGraph runs it in several parts, each a call to
`graph.astream`:

- the first part, up to an interrupt;
- each resumed run, a new Run with `parent_run_id` (after an approval or a Connect card);
- each automatic resume inside a run (a call already allowed for the chat);
- the restart of a run taken over after a worker stopped.

All of them are one trace. The first part's root span (`assistant`) is the trace root; the later parts sit
under it, and the waits show as gaps.

## How

- The first time a run streams, Hargent passes a LangChain `run_id` of its own in the graph's config. While the
  stream runs, it reads that root span from the LangChain instrumentor (`LangChainInstrumentor().get_span`)
  and stores its context as a W3C `traceparent` in `Run.trace_context`.
- A resumed run takes `trace_context` from its parent run, so a chain of approvals stays one trace.
- Every later part makes the stored context the current one before `astream`. OpenInference takes the current
  context as the parent of its root span, so the part joins the trace.
- Works with the default telemetry and with a custom one that uses OpenInference's LangChain instrumentor (as
  `symod.register()` does). Without it, or without OpenTelemetry installed, `trace_context` stays empty.
- `hargent/telemetry.py`: `capture(run_id) -> str | None` and `continued(traceparent)`, a context manager;
  both import OpenTelemetry only when it is installed.

## Storage

`Run.trace_context: str | None`; migration 0021 adds `runs.trace_context`.

## Tests

- Approval (`demo__create_ticket`, approve): the spans of both runs have one trace id, the resumed root's
  parent is the first root, and both runs store the same `trace_context`. On Postgres + Redis, either worker
  may take the resumed run.
- A tool allowed for the chat, called again: the run's two parts are one trace.
- No instrumentor: `trace_context` stays empty, and runs and resumes work as before.
- Manual check in Symod: a chat with an approval shows as one trace, with a gap where it waited.

## Parts

One commit, tests and lint green.

## Changes to ARCHITECTURE.md

- 5: `trace_context` on Run.
- 19.1: *One trace per turn*, as above.

## Changes to PLAN.md

- Step 12 points to this plan; *Then* becomes step 13, and its item on the worker queue becomes "a run's trace
  under the request that started it, once request spans come".
- README, *Telemetry*: one sentence.
