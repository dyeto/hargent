# Hargent — Learnings from existing agent projects

Read-only code study of open-source projects (shallow clones, Dec 2026). Goal: understand their architecture and extract patterns for Hargent. File paths are relative to each repo root.

| Project | What it is | Lang / License | Version studied |
|---|---|---|---|
| **TrueForge** (`truefoundry/trueforge`) | Full agent harness: runtime + server + UI | TypeScript / MIT | main, Dec 2026 |
| **Aegra** (`aegra`) | Self-hosted LangGraph Agent Server (threads, runs, streaming) | Python / Apache-2.0 | aegra-api 0.14.0 (Beta) |
| **deepagents** (`langchain-ai/deepagents`) | Agent harness library on top of LangGraph | Python / MIT | 0.7.56 (Beta) |
| **assistant-ui** (`assistant-ui/assistant-ui`) | React chat UI primitives + runtimes | TypeScript / MIT | react 0.16.0 |
| **agent-chat-ui** (`langchain-ai/agent-chat-ui`) | Reference chat app for LangGraph servers | TypeScript / MIT | main, Nov 2026 |
| **AG-UI** (`ag-ui-protocol/ag-ui`) | Agent ↔ UI event protocol + SDKs | Multi / MIT | spec 1.0 |
| **langchain-mcp-adapters** | MCP client → LangChain tools | Python / MIT | 0.3.2 |
| **LibreChat** (`danny-avila/LibreChat`) — MCP, skills, auth, ACL parts only | Chat app | TypeScript / MIT | 0.8.9 |

How they relate to Hargent:

```
Hargent layer           Closest reference
─────────────────────   ──────────────────────────────────────────
Chat UI                 assistant-ui (ExternalStoreRuntime + copied components)
UI wire protocol        Hargent events (own) + AG-UI adapter
Admin: MCP/skills/ACL   LibreChat (data model, OAuth, ACL) + TrueForge (catalogs, AgentSpec)
API / server / runs     Aegra (executor, broker, leases, auth filters, v2 thread stream)
Turn & event model      TrueForge (pause-in-place, event inbox, fencing)
MCP client              langchain-mcp-adapters (+ own pooling, OAuth, filters)
Built-in agent loop     deepagents (dependency candidate)
Custom orchestration    LangGraph (Aegra shows how to host graphs)
```

---

## 1. TrueForge

### Architecture
- **`packages/trueforge-core`** — embeddable runtime, no HTTP: agent loop (`core/runtime`), capabilities (`core/capabilities`), tools/MCP (`core/mcp`), sandbox + skills + Code Mode (`core/sandbox`), LLM interface (`core/llm`), model routing, session/turn handles and store interface (`agent-session`).
- **`packages/trueforge`** — server: Hono + Zod OpenAPI, Kysely over Postgres or SQLite, Redis, OIDC, OpenTelemetry. Standalone mode = SQLite, no Redis; hosted = Postgres + Redis.
- **No job queue**: turns execute inside the HTTP server process. A separate controller process handles schedules, sandbox builds and memory ingestion.
- SDKs (TS, Python) are **generated from OpenAPI** (Fern).
- Admin presets (MCP, models, skills, sandbox) are shipped **YAML catalogs** used by the UI.

### Request flow
`POST /api/v1/sessions/{id}/turns` → `beginTurnExecution` (`apis/turns.ts`) resolves agent/model/MCP/sandbox → `SessionHandle.createTurn` rebuilds threads from the previous turn's snapshot → `AgentThreadOrchestrator.execute()` merges async generators of agent threads → `TurnHandle.persistExecutionEvent` persists → event written to a resumable stream (Redis Streams / memory) **before** SSE → client can resubscribe with `from_event_id`.

### Agent loop
- `AgentThread.execute()` is a **state machine derived from context**: next step (`llm-call-required`, `tool-response-required`, `user-input-required`) is computed from open tool calls and approval decisions — no stored status flag.
- Errors become events; the thread never throws.
- **Everything is a tool set** (`IToolSet`): remote MCP, local tools, sandbox, builtins.
- **Capabilities** (`capabilities/AgentCapability.ts`) are the extension model: tool sets + processors at `preSend`, `preLLM`, `preLLMEphemeral`, `preModelSwitch`, `postToolCall`, tool-response processors, instruction builders, and namespaced durable state. Processors emit events instead of mutating state.
- Built on capabilities:
  - **Compaction** at 80% of context window (also before switching to a smaller model).
  - **Large tool results**: >6k tokens replaced by head/tail preview + guidance (narrow params, use sandbox, delegate).
  - **Deferred tools**: non-preloaded tools hidden behind `list_tools` / `get_tool_info` / `call_tool` meta-tools.
  - **Code Mode**: agent writes Python in the sandbox that calls MCP tools through a host dispatcher, with approvals still enforced.
  - **Sub-agents**: child threads, up to 10 in parallel, result returned as a tool message.
  - **Auto model routing**: a decision model classifies the request, then the cheapest suitable model is picked.
- **Approval rules by tags** from MCP annotations: `@read_only`, `@write`, `@destructive` (default: approval for write + destructive).

### Persistence
- Turns form a chain; each stores a full **snapshot** of thread state (context, model, capability state).
- `ISessionStore` with fine-grained atomic mutations (append context, claim executor, freeze turn via CAS, transactions), implemented for **Postgres, SQLite and memory**, validated by **one shared contract test suite**.
- Writes are **fenced** by `active_executor_id` (ownership lost → error).
- Redis: event fan-out/resume, request/reply RPC to the replica owning a turn, heartbeats.
- Crash recovery of a *running* turn is documented as not yet done (`docs-internal/turn-steal.md`).

### Events & human-in-the-loop
- Wire events: `model.message(.delta)`, `tool.response`, `tool.approval_required`, `tool.response_required` (client-side tools), `mcp.auth_required`, `thread.*`, `turn.*`, compaction events.
- Input events: `user.message`, `user.tool_approval`, `user.tool_response`, `user.tool_approval_policy`, `user.mcp_auth_continue`.
- **Pause in place**: when a thread needs a human, it exits; if nothing else runs, the turn becomes `paused`. The client posts to **one inbox** `POST .../turns/{id}/events`; the turn wakes up — no separate resume API. Other threads keep running meanwhile.
- Core invariant: **yield event → consumer persists → only then mutate memory.**

### MCP, skills, sandbox, auth
- MCP: remote servers, static headers or **OAuth with Dynamic Client Registration**, per-user tokens in a token store. TrueForge also exposes itself as an MCP server.
- Skills: from Git (sparse clone) or a registry; name + description in prompt, SKILL.md read on demand — **requires a sandbox**.
- Sandbox: `SandboxProvider` interface (create, exec, secrets, paths); Daytona, TrueFoundry, Local.
- Auth: `Authenticator` (Standalone, OIDC, TrueFoundry) + `Authorizer` (agent access, permissions); resource grants; everything tenant-scoped.

### Extension points vs hardcoded
- Real interfaces: stores, tool sets, capabilities, LLM, sandbox, skill mounter, memory, web search, artifacts, channels, authenticator, authorizer, event subscription.
- Hardcoded: builtin capability list (mapped from agent config flags), provider kinds, roles and event types are closed enums, no plugin registry, single loop shape (no custom graphs).

### Settings data model (admin)
- **MCP server**: `{type: remote, name, url, description, auth?}` with `auth = {type:"header", headers}` (secrets redacted in responses; sending the redacted value back on update keeps the stored secret) or `{type:"dcr"}`. Responses add `auth_status: authenticated | auth_required | not_required` (+ authorization URL).
- **Skill**: `{type:"git", name, url, path?, ref, description}` or registry `{name, version, ...}`.
- **Model provider**: typed per provider: `{type, base_url, auth:{api_key}, models:[{name, properties:{context_length, max_output_tokens, reasoning_efforts}}]}`; `custom` = any OpenAI-compatible URL.
- **AgentSpec** (`agent-session/schemas/agentSpec.ts`): `{model, instructions, mcp_servers[], skills[{name, preload}], response_format, config}`.
  - `mcp_servers[]` references servers **by name** (no secrets in the spec): `enable_tools` (`@all`, `@read-only`, names), `disable_tools`, `preload_tools`, `require_approval_for_tools` (default `@write`, `@destructive`).
  - `config`: iteration limit, sandbox, sub-agents, compaction trigger, large tool response, generative UI, ask-user, web search, memory, artifacts.
- **Catalog YAML** (`packages/trueforge/catalog/*.yaml`) — discovery only, the UI copies an entry into the create request:
  ```yaml
  mcp_servers:
    - {type: remote, name: linear, url: https://mcp.linear.app/mcp, description: ..., auth: {type: dcr}}
  skills:
    - {type: git, name: skill-creator, url: https://github.com/anthropics/skills, path: skills/skill-creator, ref: main}
  ```

### MCP OAuth (DCR) flow
1. Discover the authorization server, register the client once per MCP server (cached), with fallbacks on auth methods.
2. Build the authorization URL with PKCE; store a pending row `{state, user, codeVerifier, returnTo}`.
3. Callback claims the pending row **atomically** (duplicate callbacks lose), exchanges the code; on `invalid_client` the registration is deleted so the next attempt re-registers.
4. At turn time: valid token → Bearer header; else refresh; else delete token and return auth URL → `mcp.auth_required` event → client continues with `user.mcp_auth_continue`. A 401 during a tool call also starts consent.
5. Tokens keyed `(oauth_server, user)` — a migration moved from shared to **per-user** tokens. No encryption at rest found.

### Schedules
- `Schedule {agent, task (first message), cron, timezone, status}`; `ScheduleRun {scheduled_for, status, session_id}` with a unique index allowing **one pending run per schedule**.
- A single controller process polls every 60 s; each run creates a session idempotently via `external_id = run.id`; the next pending row is inserted in the same transaction.

### Testing
- **Contract test suites** per store, run against SQLite and Postgres; event-subscription suite run in-memory and on Redis.
- LLM mocked with a simple jest mock + stub MCP servers and sandboxes.
- `benchmark/`: same tasks through TrueForge, Claude Managed Agents and deepagents, with **mock MCP servers** and a **blind LLM judge** (accuracy, cost, latency).

---

## 2. Aegra

### Architecture
- `libs/aegra-api` (~22k lines): FastAPI, SQLAlchemy async (asyncpg) for its own tables, psycopg pool for LangGraph `AsyncPostgresSaver` / `AsyncPostgresStore`, Alembic migrations, optional Redis, OpenTelemetry (Langfuse, Phoenix, OTLP), Prometheus.
- Layout: thin routers in `api/`, logic in `services/` (executor, broker, run preparation, graph loading, cron, TTL, webhooks), `core/` (auth, ORM, SSE, DB).
- `libs/aegra-cli`: `aegra init / dev / up / db`.

### Graph hosting
- Graphs declared in `aegra.json` (`langgraph.json`-compatible): `graphs: {id: "path.py:var"}`.
- Base graph compiled once and cached; **per request a copy is made with checkpointer and store injected**.
- **Factory graphs** rebuilt per request, receiving a runtime with the current user/access context.
- Default assistant auto-created per graph.

### Domain model
`assistant` (+ versions), `thread` (status, metadata, cached values/interrupts), `runs` (status, input, config, output, error, `claimed_by`, `lease_expires_at`), `crons`, `thread_ttl`. Graph state lives only in LangGraph checkpoint tables.

### Execution
- `_prepare_run` validates, resolves the assistant, merges config/context, runs authorization handlers, persists the run, submits a job.
- **Executor interface** (`services/base_executor.py`) with two implementations:
  - `LocalExecutor`: asyncio tasks in-process, no crash recovery.
  - `WorkerExecutor`: Redis list queue, N workers with concurrency limits, **DB lease + heartbeat**, drain-and-requeue on shutdown, **lease reaper** for expired runs (with retry cap).
- `run_executor.py` streams the graph, pushes events to the broker, finalizes as success / interrupted / error, distinguishes cancel vs timeout vs drain vs lease loss.
- Gap (verified): `multitask_strategy` (reject / interrupt / rollback / enqueue for concurrent runs on one thread) is accepted and validated but **never enforced** — `_prepare_run` sets the thread `busy` with no lock or active-run check, so two runs can execute on the same thread.

### Streaming
- **Broker interface** with in-memory and Redis implementations: replay buffer (Redis list, TTL, capped), live pub/sub, dedupe by event id.
- SSE with heartbeat; reconnect with `Last-Event-ID`.
- **v2 thread-scoped stream**: one long-lived SSE per thread + `POST /threads/{id}/commands` (`run.start`, `input.respond`) — a good fit for a chat UI.

### v2 thread-scoped stream (detail)
- `POST /threads/{id}/stream/events` (long-lived SSE, body: `channels`, `since`) + `POST /threads/{id}/commands`.
- Envelope: `{type:"event", seq, method:<channel>, params:{data, namespace:[subgraph path], timestamp, node?}}`; SSE `id: <seq>`.
- `seq` is per thread, monotonic, assigned **before** channel filtering → reconnect with `since` and a different channel set.
- Channels: values, updates, messages, lifecycle, input, checkpoints, tasks, custom, `custom:<name>`.
- Commands: `{id, method, params}` → `{type:"success", id, result, meta:{applied_through_seq}}` or typed error (`invalid_argument`, `no_such_interrupt`, `permission_denied`, …). Methods: `run.start`, `input.respond`.
- Interrupts emitted once per interrupt id as `input.requested`; `input.respond {interrupt_id, response}` (or batch) starts a new run on the same thread, events flow on the already-open stream.
- Lifecycle events derived per subgraph; feature-flag kill switch on the whole surface; broker must fan out to **every** subscriber (a shared-queue bug was found).

### Human-in-the-loop
Interrupt → run and thread marked `interrupted` → resume is a **new run** with `command: {resume: ...}`; validated against thread state, with a short re-read to survive the race between the interrupt reaching the client and the status commit.

### Auth
- Reuses the LangGraph SDK `Auth` model: `@auth.authenticate` returns an identity; `@auth.on.<resource>.<action>` handlers can deny, enrich metadata, or **return a filter** that is compiled into a Postgres JSONB predicate.
- **Fail closed**: a configured auth module that fails to load aborts startup.
- Example handler: `@auth.authenticate` returns `{"identity": uid, "team_id": t}`; `@auth.on.threads.create` stamps `team_id` in metadata; `@auth.on.threads.search` returns `{"metadata": {"team_id": t}}` → compiled to `metadata @> {...}`. Supports `$eq`, `$contains`, `$or`/`$and` (depth ≤ 2).
- Caveat: when no handler matches, access is **allowed** by default — the v2 routes add a hard `user_id == identity` SQL filter on top.
- The server always overwrites `configurable.thread_id` / `run_id` after the ownership check (prevents smuggling another user's thread id).
- Every row carries `user_id`. No RBAC store or org model.

### API
Assistants, threads (state, history, checkpoints), runs (create, stream, wait, join, cancel, reconnect), stateless runs, crons, store, v2 stream/commands, and `POST /mcp` exposing assistants as MCP tools. Targets drop-in compatibility with the LangGraph SDK / Agent Protocol.

### Extension points vs hardcoded
- Present: custom FastAPI app merged with core routes (user routes can override core ones), executor and broker interfaces, observability targets, serializers, webhooks with URL policy, TTL sweeper.
- Hardcoded: Postgres everywhere (no repository layer), LangGraph only, auth tied to LangGraph SDK types, no tool/skill/model/sandbox abstraction, static file config.

### Maturity
142 test files (unit, integration, e2e incl. HITL, streaming, multi-instance), ~20 migrations, very few TODOs, careful edge-case handling. Beta, small maintainer pool (inferred).

---

## 3. deepagents

### Architecture
- `libs/deepagents` — the core library (~33k lines). Depends on `langchain` 1.x, `langgraph` 1.x, and **hard-requires `langchain-anthropic` and `langchain-google-genai`**.
- `libs/code` — terminal coding agent (MCP, OAuth, hooks, sessions live here, not in core).
- `libs/partners/*` — sandbox backends (Daytona, Modal, Runloop, Vercel, QuickJS).
- Others: ACP adapter, experimental long-running host (`talon`), evals.

### Public API
`create_deep_agent(model, tools, *, system_prompt, middleware, subagents, skills, memory, permissions, backend, interrupt_on, response_format, state_schema, context_schema, checkpointer, store, ...)` → a **standard compiled LangGraph graph** (built on `langchain.agents.create_agent`). Streaming, interrupts and checkpointing are plain LangGraph.

### Middleware stack (composable, replaceable by name)
- Hooks: `before_agent`, `before_model`, `wrap_model_call`, `wrap_tool_call`, `after_model`, per-middleware state schema.
- Default stack: **Filesystem** (`ls`, `read_file`, `write_file`, `edit_file`, `glob`, `grep`, `execute`; large-result offload; path permissions) → **SubAgents** (`task` tool) → **Summarization** (auto-compaction at a token threshold, full history saved to backend) → tool-call repair → *custom middleware* → **Skills** → **prompt caching** → **Memory** (`AGENTS.md`) → **Human-in-the-loop**.
- Todo planning is **no longer default** since 0.7 (add `TodoListMiddleware` explicitly).
- Per-model **profiles** tune prompts/tools per provider.

### Backends (file + exec abstraction)
- `BackendProtocol` (ls, read, grep, glob, write, edit, delete, upload, download) and `SandboxBackendProtocol` (+ `execute`).
- Implementations: `StateBackend` (per thread, default), `StoreBackend` (cross-thread, **namespace factory for per-user scoping**), `FilesystemBackend` (jailed), `LocalShellBackend` (no isolation), `CompositeBackend` (route by path prefix), sandbox backends.
- Implementing a new sandbox = `execute`, `upload_files`, `download_files`, `id`.

### Subagents, skills, memory
- Subagents: declarative (`name`, `description`, `system_prompt`, tools, model, middleware, skills, permissions) or **any compiled graph** (`CompiledSubAgent`). Fresh context; only the final message returns. Async remote subagents via Agent Protocol (beta).
- **Skills in core**: Anthropic SKILL.md format, progressive disclosure, loaded from backend paths (later sources override), a skill can reveal tools by name/pattern.
- **Memory in core**: `AGENTS.md` files loaded into the system prompt.

### Changing tools without rebuilding the graph
- Pattern: `wrap_model_call` → `request.override(tools=filtered)` (see `middleware/_tool_exclusion.py`, which also rejects calls to excluded tools in `wrap_tool_call`) → one superset graph, filtered per tenant/agent/user at runtime.
- `_tool_disclosure.py`: tools added mid-conversation are inserted as provider-native inline blocks so `request.tools` stays stable and the **prompt cache survives**; `extras={"defer_loading": True}` marks deferred tools.
- `ToolSearchMiddleware` (from `langchain.agents.middleware`) placed after `SkillsMiddleware` → reading a skill discloses the tools it names.
- CLI MCP: `/reload` = full rebuild; cached tool schemas act as stand-ins for servers not yet loaded; tool changes replayed as system messages instead of editing history.

### Streaming subagents
- The `task` tool streams the subagent and tags it with `lc_agent_name`.
- Consumers use `astream(stream_mode=["messages","updates","custom"], subgraphs=True)` and route by namespace (`()` = main agent). No UI-agnostic event helper — Hargent must write its own translator.

### Permissions
- `FilesystemPermission(operations=["read"|"write"], paths=[globs], mode="allow"|"deny"|"interrupt")`; first match wins, default allow; `interrupt` installs HITL automatically; subagents inherit unless overridden.
- Enforced at the tool level only; not available for `execute` on sandbox backends.

### Test utilities
- `GenericFakeChatModel` (scripted `AIMessage`s incl. tool calls); `FixedGenericFakeChatModel` excludes the iterator from serialization so tracing doesn't consume it. Upstream: `langchain_core.language_models.fake_chat_models`.

### Not in core
- **MCP**: only in the CLI (`libs/code/deepagents_code/mcp_tools.py`, `mcp_middleware.py`, `mcp_auth.py`) via `langchain` MCP adapters.
- Server, auth, sessions, multi-tenancy, UI.
- Policy beyond built-in filesystem tools; audit; real isolation (threat model states no OS-level isolation).

### Maturity
0.x with real breaking changes (0.7.0 changed defaults), very frequent releases, 94 test files, release-please changelog with planned deprecations. Backed by LangChain.

---

## 4. assistant-ui and agent-chat-ui (UI layer)

### assistant-ui
- **Layout**: `@assistant-ui/core` (framework-agnostic runtimes), `@assistant-ui/react` (**unstyled primitives**: thread, message, composer, action bar, branch picker, attachments, thread list, modal, reasoning, chain of thought…). Ports for Vue, Svelte, Solid, React Native.
- **Styled components are copied into your project** (shadcn registry, `npx assistant-ui add thread`): Tailwind v4 + CSS variables, you own the source → ideal for white-label.
- ~200 ready elements, many directly useful: thread, thread-list sidebar, assistant modal + launcher bubble (embed), `approval-card`, `elicitation-form`, `question-flow`, `permission-grant`, `mcp-server-panel`, `todo-list`, `agent-plan`, `subagent-list`, `background-inbox`, `checkpoint-history`, `trace-waterfall`, `cost-meter`, markdown + shiki.
- **Runtimes** (how a backend is connected):

  | Runtime | Model | Fit |
  |---|---|---|
  | LocalRuntime | `ChatModelAdapter.run()` per user send; assistant-ui owns state | Weak for server-pushed events |
  | **ExternalStoreRuntime** | You own the message store; handlers `onNew`, `onEdit`, `onReload`, `onCancel`, `onResume`, `onAddToolResult`, **`onRespondToToolApproval`**, attachments, feedback, thread list… | **Best fit for Hargent** |
  | AssistantTransport / DataStream | Their own wire protocol | Avoid as primary (locks the protocol) |
  | RemoteThreadListRuntime | Adapter: list / rename / archive / delete / initialize | Use for the thread sidebar |

- **Approvals are first-class**: `ToolCallMessagePart.approval` with `prompt`, `allowFreeform`, `dismissible` — covers yes/no and ask-user questions.
- Integrations: `react-langgraph` (built on ExternalStore + RemoteThreadList; handles interrupts by id, subgraphs, partial tool-arg streaming, cancellation), `react-langchain` (`useStream`; maps deepagents HITL middleware to approve/reject), `react-ag-ui`, `react-ai-sdk`, `react-mcp`, MCP-apps rendering.
- Embedding: modal/launcher + **shadow-DOM** guide (`PortalContainerContext`).
- Gaps: **no i18n** framework (strings hard-coded in copied components); HITL "edit" not covered by the approval gate; many `unstable_` / 0.x APIs → pin versions.
- 1,682 test files; company-backed (AgentbaseAI).

### agent-chat-ui
- Single-page reference app (v0.0.0, no tests) using `useStream` from the LangGraph SDK.
- Thread id in the URL; history via `threads.search` by metadata; branching by resubmitting from a parent checkpoint.
- **Agent inbox HITL schema**: interrupt `{action_requests, review_configs}` → decisions approve / **edit** (`edited_action`) / reject (message) → `submit(command:{resume:{decisions}})`; unknown interrupts rendered as JSON.
- Anti-patterns: API key in localStorage; fabricating tool responses to keep history valid.

### Takeaways for Hargent UI
1. `@hargent/react`: one hook `useHargentRuntime()` = SSE client on the thread stream (resume by seq) → reducer → per-thread store → `useExternalStoreRuntime` + `useRemoteThreadListRuntime`.
2. Event mapping: text/reasoning deltas → message parts; tool start/args/result → tool-call parts; approvals & questions → `approval` (answered via `onRespondToToolApproval` → inbox POST); MCP OAuth and other non-tool inbox items → data parts or custom banner; deepagents todos/subagents → `todo-list`, `subagent-list`, `agent-plan`.
3. Support approve / **edit** / reject (agent inbox schema); always carry `tool_call_id` in approval events.
4. Keep `react-langgraph` working against Hargent's LangGraph-compatible API — doubles as a conformance test.
5. Build ourselves: SSE client and reducer, inbox UI for non-tool events, i18n wrapper, theme tokens per tenant, embed loader (script tag + shadow root), and the **entire admin console** (shadcn + TanStack).
6. One SSE connection **per thread**, not per run, so background interrupts still reach the UI.

---

## 5. AG-UI protocol

- **What**: an open, transport-agnostic agent ↔ UI event protocol; spec **1.0 frozen Sept 2026** (JSON Schema, generated SDKs for TS / Python / .NET, conformance fixtures, community SDKs). Steward: CopilotKit. Built-in support claimed by many frameworks (LangGraph, ADK, Mastra, Pydantic AI, Agno, MS Agent Framework, Claude Agent SDK…).
- **Model**: `POST RunAgentInput {threadId, runId, messages[], state, tools[], context[], forwardedProps, resume[]}` → SSE stream. One request = one run = one stream; the client sends the full message history.
- **Events**: lifecycle (`RUN_STARTED/FINISHED/ERROR`, `STEP_*`), text (`TEXT_MESSAGE_*`), tool calls (`TOOL_CALL_*`, `TOOL_CALL_RESULT`), state (`STATE_SNAPSHOT`, `STATE_DELTA` JSON Patch), `MESSAGES_SNAPSHOT`, `ACTIVITY_*` (progress/plan cards), `REASONING_*`, `SUBAGENT_STARTED/FINISHED/ERROR`, `RAW`, `CUSTOM`. Token usage in `RUN_FINISHED`.
- **Interrupts (stable in 1.0)**: run ends with `RUN_FINISHED{outcome:{type:"interrupt", interrupts:[{id, reason, message, toolCallId, responseSchema, expiresAt, metadata}]}}`; resume = new POST with `resume[]` covering **all** open interrupts (no partial resume, no new input while pending); emit state + messages snapshots before the interrupt.
- **Frontend tools**: declared by the client in `tools[]`; run ends with `pendingToolCallIds`; client sends the result in the next run.
- **Missing**: no event ids / sequence numbers, no `Last-Event-ID`, reconnect (`connect()`) not implemented in the reference client; nothing for MCP auth.
- **Python**: `ag-ui-protocol` (pydantic models + SSE encoder, MIT). `ag-ui-langgraph` maps LangGraph streams and interrupts, detects deepagents `task` subagents; set `emit_interrupt_outcome=True` and **`emit_raw_events=False`** (raw events can reach ~1.5 MB).
- **assistant-ui** supports AG-UI through its own `react-ag-ui` package.

### Takeaways
- Hargent's own event log + API stays the source of truth (needs seq/replay, server-side sessions, inbox, MCP auth). **AG-UI ships as an adapter endpoint** (`POST /agui/{agent}`) so CopilotKit and other AG-UI clients work out of the box.
- Adopt AG-UI shapes in Hargent's own API at no cost: **Interrupt** (`id, reason, toolCallId, responseSchema, expiresAt`), resume entries, outcome union (success / interrupt / cancelled), subagent attribution (`subagentRunId`, `parentToolCallId`), token usage.
- MCP auth on AG-UI = interrupt with `reason:"mcp_auth_required"` + auth URL in metadata. Carry Hargent `seq` in event metadata.
- Mapping:

  | Hargent event | AG-UI |
  |---|---|
  | turn started / completed / failed / cancelled | `RUN_STARTED` / `RUN_FINISHED{success}` / `RUN_ERROR` / `RUN_FINISHED{cancelled}` |
  | model message / reasoning deltas | `TEXT_MESSAGE_*` / `REASONING_*` |
  | tool call / result | `TOOL_CALL_*` / `TOOL_CALL_RESULT` |
  | tool approval required | interrupt `reason:"tool_call"` with `responseSchema {approved, editedArgs}` |
  | client-side tool required | `TOOL_CALL_*` + `RUN_FINISHED{pendingToolCallIds}` |
  | MCP auth required | interrupt `reason:"mcp_auth_required"` |
  | subagent started / finished | `SUBAGENT_*` + `subagentRunId` on inner events |
  | todos / plan / state | `STATE_*` or `ACTIVITY_*` |
  | anything else | `CUSTOM name="hargent.<type>"` |

- Reuse its conformance fixtures as Hargent adapter tests.

---

## 6. langchain-mcp-adapters (MCP client)

- Small (~2k lines): connection types stdio / SSE / streamable HTTP / websocket (headers, timeouts, `httpx.Auth`); `MultiServerMCPClient`; tool conversion to `StructuredTool` (structured content as artifact, `isError` → error ToolMessage, pagination, name prefix); **interceptors** around each call (can change name/args/headers, read `server_name` and LangGraph runtime) — the hook for per-user tokens and allow/deny checks; callbacks (logging, progress, elicitation); resources and prompts.
- **Default opens a new session per tool call** (stdio = new process per call).
- Missing: per-user tokens, connection pooling, hot reload / `list_changed`, per-call timeout, retries, circuit breaker, OAuth, allow/deny lists.
- ⚠️ `${VAR}` in configs is expanded from the server environment → never pass user-entered URLs/headers through it.
- **For Hargent**: use `load_mcp_tools(session=<pooled session>)` + interceptors on top of **Hargent's own connection pool**; OAuth via the MCP SDK `OAuthClientProvider` (an `httpx.Auth`) with a DB-backed token storage.

---

## 7. LibreChat (MCP, skills, auth, ACL)

### MCP management
- Two config sources: **admin YAML** and **servers added from the UI** (stored in DB). The UI schema **forbids stdio** (no arbitrary commands), **rejects `${VAR}` in URLs** (env leak), allows only http(s)/ws(s), strips server-managed fields; optional **domain allow-list**; SSRF-hardened fetch for OAuth discovery.
- Server fields: title, description, icon, transport, url, timeouts, server instructions, `requiresOAuth`, `oauth{client_id, secret, scope, audience…}`, `apiKey{source: admin|user, scheme, header}`, **`customUserVars`** (per-user values with title/description/sensitive), **`toolFilter{include, exclude}`** (string or regex), `obo` (on-behalf-of token exchange), headers, chat-menu visibility.
- **Connection scope derived from config**: shared app connection unless the server needs OAuth / OBO / user vars / user placeholders → per-user connection, closed after 15 min idle. Lifecycle serialized per server, max 3 concurrent connects.
- Resilience: circuit breaker with exponential backoff (30 s → 300 s); caps on `tools/list` (50 pages, 1000 tools, 5 MiB, 30 s); `list_changed` handling; reconnect of servers with stored tokens.
- **OAuth**: discovery, DCR or pre-configured client, PKCE, flow state with TTL, callback; tokens per `(user, server)` as access / refresh / client-registration rows, **encrypted**, TTL-indexed; **one refresh in flight per (user, server)** with leases across replicas (providers rotate refresh tokens); typed errors "reauthorize" vs "retry later". In chat, the tool call emits an OAuth-start step with the auth URL.
- Tools to agents: per call, permission re-check + resolve the user's connection.
- **Approval rules**: globs `mcp:<server>:<tool>` with allow / ask / deny (deny wins); agent modes always-ask / always-approve / once-per-chat; **approvals invalidated when the server config changes**.

### Skills
- `Skill {name, title, description, body (SKILL.md), frontmatter, allowedTools, category, version, source: inline|github|marketplace, alwaysApply, userInvocable, modelInvocable, tenant}` + `SkillFile {relativePath, storage key or inline content, mime, binary, executable}` + `SkillRevision` history.
- Ingest: inline editor, zip upload, GitHub import, **scheduled GitHub sync** (synced skills public by default or admin-only then shared via ACL).
- Runtime: catalog of name + description injected (cap 100), `skill` tool loads the body, `read_file` for skill files, `alwaysApply` preloaded (cap 20), user can invoke manually; per-user on/off state.

### Permissions (two layers)
- **Role capabilities** per resource type: `USE`, `CREATE`, `SHARE`, `SHARE_PUBLIC` (agents, MCP servers, skills…).
- **Resource ACL entries**: `{principal: user|group|role|public, resource type + id, permBits VIEW|EDIT|DELETE|SHARE, role (viewer/editor/owner), grantedBy, expiresAt, tenant}`; groups local or synced from the IdP; IdP claims → roles.
- Sensitive changes (e.g. OBO config) need a separate permission.

### Auth
- Passport strategies, one file each (local, JWT, OIDC, SAML, LDAP, social), enabled by env vars; logic split across two code trees (moderately modular). OIDC tokens kept on the user → enables MCP on-behalf-of.

### Takeaways for Hargent
- **Tables**:
  - `mcp_server`: id, name (unique per tenant), title, description, icon, transport, url, stdio fields (admin only), headers (encrypted), auth_type (none | header | oauth | obo), api_key {source admin|user}, oauth {client_id, secret_enc, scopes, audience}, user_vars schema, tool_filter, approval_rules, timeouts, scope (derived), owner, source (yaml | ui), enabled, tenant, version.
  - `mcp_credential`: (user, server, kind: access | refresh | client_reg | user_var, key, value_enc, expires_at).
  - `skill`, `skill_file`, `skill_revision` (+ git source ref and sha).
  - `acl_entry` + role capabilities — one generic model for agents, MCP servers, skills, plugins.
- **Connection pool** keyed by scope (app or user+server), idle timeout, circuit breaker, list caps, cache invalidated on config `version` or `list_changed`.
- Copy the **UI input hardening** (no stdio, no env expansion, URL/domain allow-list, SSRF-safe fetch) and **masked secret previews**.
- Avoid: untyped config blobs without versioning; tool keys built from string delimiters (store `(server_id, tool_name)`); auth split across code trees; LibreChat-scale complexity at the start.

---

## 8. Synthesis — what Hargent should take

### 8.1 Architecture decisions

| Topic | Decision for Hargent | Inspired by |
|---|---|---|
| Built-in agent loop | **deepagents** behind Hargent's own `AgentRuntime` interface, pinned version | deepagents |
| Custom orchestration | Host LangGraph graphs like Aegra: declared in config, per-request copy with checkpointer/store injected, **factory graphs** receiving user context | Aegra |
| One engine | Built-in agents are deepagents graphs → built-in and custom agents share the same LangGraph runtime, checkpoints and events | deepagents + Aegra |
| API compatibility | Keep **LangGraph SDK / Agent Protocol compatibility** for threads/runs, plus a Hargent chat-oriented API | Aegra |
| Execution | **Executor interface**: local (asyncio) for dev, worker queue for prod, with **DB leases, heartbeat, reaper, requeue on drain** | Aegra |
| Thread concurrency | **Enforce** one active run per thread (DB lock / unique partial index) with explicit reject or enqueue behaviour | gap in Aegra |
| Streaming | **Event written to a resumable stream before SSE**, monotonic per-thread `seq`, replay with `since`, channel filtering, one **thread-scoped stream** + a **commands** endpoint for the UI | TrueForge + Aegra v2 |
| Human-in-the-loop | Single **event inbox** per thread (approvals, edits, client tool results, MCP auth-continue, answers), responses keyed by interrupt id; internally `Command(resume={id: value})`; decisions approve / edit / reject | TrueForge + Aegra + agent inbox |
| Event & interrupt shapes | Reuse AG-UI shapes: Interrupt `{id, reason, toolCallId, responseSchema, expiresAt}`, outcome union, subagent attribution, token usage | AG-UI |
| UI protocol | Hargent events = source of truth; **AG-UI adapter endpoint** for third-party clients; LangGraph-SDK-compatible API as a second compatibility path | AG-UI + Aegra |
| Chat UI | assistant-ui **ExternalStoreRuntime** + RemoteThreadList fed by Hargent's SSE store; copied shadcn components (white-label); shadow-DOM embed; own i18n layer | assistant-ui |
| Admin console | Own app (shadcn + TanStack); data model for MCP servers, credentials, skills, ACL from LibreChat; catalog YAML + AgentSpec referencing servers by name from TrueForge | LibreChat + TrueForge |
| MCP client | langchain-mcp-adapters `load_mcp_tools(session=pooled)` + interceptors; Hargent connection pool (app vs user scope derived from config, idle timeout, circuit breaker, list caps) | langchain-mcp-adapters + LibreChat |
| MCP OAuth | MCP SDK `OAuthClientProvider` + DB token storage per (user, server), encrypted; PKCE flow state with TTL; atomic callback; single in-flight refresh; typed "reauthorize" vs "retry" errors; surfaced as an inbox event | LibreChat + TrueForge |
| MCP from UI hardening | No stdio from UI, no env expansion in user input, URL/domain allow-list, SSRF-safe fetch, masked secrets, redacted-value-keeps-secret on update | LibreChat + TrueForge |
| Dynamic tools | One superset graph per agent; filter tools per request in `wrap_model_call`; disclose new tools without changing `request.tools` (keeps prompt cache) | deepagents |
| Permissions / ACL | Role capabilities (USE / CREATE / SHARE / SHARE_PUBLIC) + resource ACL entries (user / group / role / public, bitmask, expiry) for agents, MCP servers, skills, plugins | LibreChat |
| Approval rules | Glob rules `mcp:<server>:<tool>` allow / ask / deny (deny wins) + MCP annotation tags; approvals invalidated when server config changes | LibreChat + TrueForge |
| Schedules | Single dispatcher, one pending run per schedule (unique index), idempotent session creation via `external_id` | TrueForge |
| Persistence | `SessionStore` (sessions, turns, events, admin config) behind a repository interface + LangGraph checkpointers behind `CheckpointStore`; **shared contract tests** for every implementation | TrueForge |
| Write safety | Yield → persist → mutate; **owner/lease fencing** on writes | TrueForge + Aegra |
| Auth | `AuthProvider` = authenticate → identity; `PolicyProvider` = per resource/action handlers returning **filters** applied by the store; **fail closed** at startup | Aegra + TrueForge |
| Tools | One `ToolProvider` abstraction for MCP, native tools and sandbox; MCP OAuth (DCR) with per-user tokens; **deferred tools** for large catalogs | TrueForge |
| Approvals | **Tag-based rules** from MCP annotations (`@read_only`, `@write`, `@destructive`), editable in the admin UI | TrueForge |
| Skills | SKILL.md with progressive disclosure via deepagents `SkillsMiddleware`; sources: inline editor, zip upload, Git import + scheduled sync; revisions; always-apply and user-invocable flags — **no sandbox required** | deepagents + LibreChat |
| Sandbox | `SandboxProvider` = deepagents `SandboxBackendProtocol` (execute, upload, download, id) → Docker default, others as adapters | deepagents |
| Files / workspace | deepagents `CompositeBackend` + `StoreBackend` with per-user/tenant namespace | deepagents |
| Context management | Compaction and large-result offload from deepagents; add TrueForge-style preview + guidance for oversized results | deepagents + TrueForge |
| Extensibility | **Registry + Python entry points** for providers, tools, middleware and plugins (both TrueForge and Aegra hardcode these) | gap in both |
| Plugins | Plugin = MCP server + skills + approval rules + catalog entry (YAML presets for the admin UI) | TrueForge catalogs |
| Audit | Dedicated `AuditSink` fed by a middleware on every model/tool call and admin action | gap in all three |
| API & SDKs | FastAPI + Pydantic → OpenAPI → generated TS/Python clients | TrueForge |
| MCP server | Expose Hargent agents as MCP tools | Aegra + TrueForge |
| Observability | OpenTelemetry with pluggable targets (Langfuse, OTLP) | Aegra |
| Testing | Contract suites per interface run on every implementation (SQLite / Postgres, memory / Redis); fake chat models with scripted tool calls; AG-UI conformance fixtures; benchmark with mock MCP servers + blind LLM judge | TrueForge + deepagents + AG-UI |
| Operations | Feature-flag kill switch per new protocol surface; server overwrites thread/run ids after ownership checks | Aegra |

### 8.2 Mapping to Hargent interfaces

| Hargent interface | TrueForge | Aegra | deepagents |
|---|---|---|---|
| `AuthProvider` | Authenticator | `@auth.authenticate` | — |
| `PolicyProvider` | Authorizer + tool selector approvals + capabilities | `@auth.on.*` filters | `permissions`, `interrupt_on`, `wrap_tool_call` |
| `SessionStore` | ISessionStore (pg/sqlite/memory) | ORM (Postgres only) | — |
| `CheckpointStore` | Turn snapshots | LangGraph Postgres saver/store | `checkpointer=`, `store=` |
| `ToolProvider` | IToolSet / RemoteMCP | — | `tools=` (MCP in CLI only) |
| `SkillProvider` | ISkillMounter | — | SkillsMiddleware over a backend |
| `SandboxProvider` | SandboxProvider | — | SandboxBackendProtocol |
| `ModelProvider` | ILLM + routing | — | `init_chat_model`, provider profiles |
| `EventBus` / stream | EventSubscription (Redis Streams) | Broker (memory/Redis) | LangGraph streaming |
| Executor / run queue | in-process only | Executor (local / Redis workers + leases) | — |
| `AuditSink` | — | — (webhooks, OTel) | custom middleware |

### 8.3 Things to avoid
- **Running turns only inside the HTTP process** without leases (TrueForge's documented gap) → use Aegra's executor model from the start.
- **ORM calls spread across services** (Aegra) → repository interfaces from day one.
- **Closed enums for providers/capabilities** (TrueForge) → registries and entry points.
- **Skills tied to a sandbox** (TrueForge).
- **Two streaming protocols** (Aegra v1 + v2) → one primary protocol, compatibility layer only if needed.
- **Unenforced concurrency rules** on a thread (Aegra `multitask_strategy`) → define behaviour for concurrent runs early.
- **Default-allow authorization** when no handler matches (Aegra) → default deny.
- **One MCP session per tool call** (langchain-mcp-adapters default) → pooled sessions.
- **Mutating `request.tools` mid-thread** → breaks prompt caching.
- **Untyped config blobs and string-delimited tool keys** (LibreChat) → typed, versioned records and structured `(server_id, tool_name)`.
- **Secrets in browser storage / fabricated tool responses** (agent-chat-ui).
- **Raw event passthrough** in protocol adapters (ag-ui-langgraph `emit_raw_events`) → huge payloads.

### 8.4 Risks of building on deepagents
- 0.x with breaking changes and very frequent releases → **pin exact version**, wrap behind `AgentRuntime`.
- Heavy required dependencies (Anthropic and Google LangChain packages).
- Graph compiled per `create_deep_agent` call → **cache per agent configuration**; rebuild when admin changes tools/skills (factory pattern).
- Middleware order is fixed in places (e.g. skills prompt after custom middleware).
- Optional pull toward LangSmith services (async subagents, hosted backends) — keep them out of defaults.
- No process isolation for code → real isolation must come from the `SandboxProvider`.

### 8.5 Reuse strategy
- **deepagents**: use as a dependency (MIT).
- **langchain-mcp-adapters**: dependency for tool conversion + interceptors (MIT); own pooling and OAuth on top.
- **assistant-ui**: dependency for primitives + copied components (MIT); pin versions, wrap behind `useHargentRuntime`.
- **ag-ui-protocol** (Python): dependency for models + encoder of the AG-UI adapter (MIT).
- **LibreChat**: ideas only — MCP/skills data model, OAuth handling, ACL model, UI input hardening.
- **Aegra**: re-implement the server behind Hargent interfaces, closely following its designs; selectively reuse modules with Apache-2.0 attribution — broker (`services/broker.py`, `services/redis_broker.py`), executor and leases (`services/worker_executor.py`, `services/lease_reaper.py`), auth filters (`core/auth_filters.py`), SSE (`core/sse.py`), graph factory (`services/graph_factory.py`), route merger (`core/route_merger.py`).
- **TrueForge**: ideas only (TypeScript) — turn/event model, pause-in-place inbox, capability hooks, tool tags, deferred tools, Code Mode, store contract tests, admin API surface.

### Key files to reread
- TrueForge: `packages/trueforge-core/src/core/runtime/AgentThread.ts`, `AgentThreadOrchestrator.ts`, `agent-session/TurnHandle.ts`, `agent-session/store/ISessionStore.ts`, `core/capabilities/AgentCapability.ts`, `packages/trueforge/src/apis/turns.ts`, `docs-internal/turn-runtime-redesign.md`.
- Aegra: `libs/aegra-api/src/aegra_api/services/{run_preparation,run_executor,worker_executor,lease_reaper,broker,redis_broker,langgraph_service,graph_factory}.py`, `core/{orm,database,auth_middleware,auth_handlers,auth_filters}.py`, `dev-docs/v2-streaming-architecture.md`, `docs/feature-support.mdx`.
- deepagents: `libs/deepagents/deepagents/graph.py`, `middleware/{filesystem,subagents,summarization,skills,memory,_tool_exclusion,_tool_disclosure}.py`, `backends/protocol.py`, `libs/ARCHITECTURE.md`, `libs/deepagents/THREAT_MODEL.md`, `libs/code/deepagents_code/{mcp_tools,mcp_middleware,mcp_auth,mcp_tool_changes}.py`, `tests/unit_tests/chat_model.py`.
- TrueForge (extra): `packages/trueforge/src/schemas/{mcpServer,skill,modelProvider,schedule}.ts`, `packages/trueforge-core/src/agent-session/schemas/agentSpec.ts`, `src/mcp/auth/mcpDcr.ts`, `packages/trueforge/catalog/*.yaml`, `benchmark/`.
- Aegra (extra): `services/event_streaming/{protocol,session,commands}.py`, `examples/jwt_mock_auth_example.py`.
- assistant-ui: `packages/core/src/runtimes/external-store/external-store-adapter.ts`, `packages/core/src/runtimes/remote-thread-list/types.ts`, `packages/core/src/types/message.ts`, `packages/react-langgraph/src/`, `packages/react-langchain/src/hitlToolApprovals.ts`, `apps/docs/content/docs/runtimes/pick-a-runtime.mdx`.
- agent-chat-ui: `src/providers/Stream.tsx`, `src/lib/agent-inbox-interrupt.ts`, `src/components/thread/agent-inbox/`.
- AG-UI: `spec/1.0/schema.json`, `docs/concepts/{events,interrupts,tools,subagents}.mdx`, `sdks/python/ag_ui/`, `integrations/langgraph/python/ag_ui_langgraph/{agent,endpoint,interrupts}.py`.
- langchain-mcp-adapters: `langchain_mcp_adapters/{client,sessions,tools,interceptors}.py`.
- LibreChat: `packages/api/src/mcp/{MCPManager,UserConnectionManager,MCPConnectionFactory,approval}.ts`, `packages/api/src/mcp/oauth/`, `packages/data-provider/src/mcp.ts`, `packages/data-schemas/src/schema/{mcpServer,token,skill,skillFile,aclEntry}.ts`, `packages/api/src/agents/skills.ts`, `packages/api/src/acl/accessControlService.ts`.
