# Hargent — Architecture

Status: draft v0.2 (Dec 2026). Builds on [IDEA.md](IDEA.md) and [LEARNINGS.md](LEARNINGS.md).

This document fixes the decisions code depends on: stack, layout, domain model, interfaces, runtime, API and event contract, subsystems (MCP, skills, auth), UI, configuration and deployment.

---

## 1. Goals

1. **Run** — `docker compose up` gives a working chat + admin console; everything configurable from the UI.
2. **Configure** — environment variables (`.env`) for deployment and secrets; optional `hargent.yaml` to select built-in providers and their options.
3. **Code** — `pip install hargent`; implement an interface, register a LangGraph graph, mount routes, build your own image.

Design rules:
- Every layer sits behind a Python `Protocol`; built-in implementations are selected by name in `hargent.yaml`; custom implementations are passed to `Hargent(...)` in code.
- One engine: built-in agents and custom agents are both LangGraph graphs.
- Events are persisted before they are published; the event log is the source of truth for the UI.
- Default deny for authorization; secrets encrypted at rest; fail closed at startup.

---

## 2. Tech stack

| Concern | Choice |
|---|---|
| License | Apache-2.0 |
| Language / runtime | Python 3.12+, `asyncio` |
| Packaging | `uv`, single repo |
| Web | FastAPI, Pydantic v2, `sse-starlette` |
| Agent engine | LangGraph 1.x; **deepagents** for built-in agents, pinned to an exact version and upgraded after the contract tests pass |
| Models | LangChain `init_chat_model` (any provider) + LiteLLM / OpenAI-compatible endpoints |
| MCP | `mcp` SDK + `langchain-mcp-adapters` (tool conversion, interceptors) |
| Database | PostgreSQL (prod) / SQLite (local) via SQLAlchemy 2 async + Alembic; Postgres through **psycopg 3** |
| Checkpoints | LangGraph `AsyncPostgresSaver` / `AsyncSqliteSaver`, LangGraph Store, in the same database (psycopg 3 on Postgres) |
| Queue / pub-sub | Redis with the worker executor; in-process with the local executor |
| Sandbox | Docker (default) behind `SandboxProvider`; stronger isolation (gVisor, Firecracker) as built-ins with optional extras |
| File storage | Local disk (default) or S3-compatible, for attachments and skill files |
| Observability | OpenTelemetry traces of runs (OpenInference instrumentors) exported over OTLP to any compatible backend |
| UI | React 19, TypeScript, **assistant-ui**, Tailwind v4, shadcn/ui, TanStack Query/Router |
| UI ↔ server | Hargent event stream (SSE) + REST; AG-UI adapter endpoint |

---

## 3. Repository layout

```
hargent/
├── pyproject.toml
├── src/hargent/
│   ├── app.py                 # Hargent(...) entry point → FastAPI app
│   ├── agents.py              # Agent, LangGraphAgent, LangGraphDeps
│   ├── config/                # env settings, hargent.yaml loader, built-in provider names
│   ├── domain/                # Pydantic models: Agent, Thread, Run, Event, InboxItem, ...
│   ├── interfaces/            # Protocols (one file per interface)
│   ├── runtime/               # AgentRuntime, agent factory, Hargent middleware
│   ├── execution/             # Executor (local, worker), leases, reaper
│   ├── schedules/             # schedules: cron times, rules, the scheduler loop
│   ├── events/                # EventLog, EventBus, envelope, translators (AG-UI, LangGraph)
│   ├── inbox/                 # interrupts → inbox items → resume
│   ├── mcp/                   # registry, connection pool, OAuth, hardening, tool provider
│   ├── skills/                # storage, git sync, zip import, skill provider
│   ├── auth/                  # login methods, sessions, API keys, policy engine, ACL
│   ├── audit/                 # audit sinks
│   ├── storage/               # SQLAlchemy repositories (postgres, sqlite), migrations
│   ├── sandbox/               # docker provider
│   ├── api/                   # routers: v1 (chat), admin, compat (langgraph), agui, mcp-server
│   └── testing/               # fake models, contract suites, fixtures (shipped for authors of custom implementations)
├── ui/                        # pnpm workspace
│   ├── packages/react/        # hargent-react: runtime hook, SSE client, store, components
│   ├── packages/embed/        # hargent-embed: script-tag widget (shadow DOM)
│   └── apps/chat/             # ChatGPT-like app, with settings at /settings
├── deploy/                    # Dockerfile, compose/ (one folder per setup), Helm chart
├── examples/                  # custom LangGraph agent, skills and plugins (with an example catalog), …
└── docs/
```

The chat app (admin console included) is built into static assets served by the FastAPI app (single container), and are also published as packages for custom front ends.

---

## 4. System overview

```
           Chat app / Admin / Embed widget / AG-UI clients / LangGraph SDK / MCP clients
                                         │
┌────────────────────────────────────────▼─────────────────────────────────────────────┐
│ API (FastAPI)                                                                         │
│  /v1 chat API · /admin API · /compat/langgraph · /agui · /mcp · /auth                 │
├───────────────────────────────────────────────────────────────────────────────────────┤
│ Services                                                                              │
│  RunService · InboxService · AgentService · McpService · SkillService · AclService    │
├──────────────────────┬──────────────────────────┬─────────────────────────────────────┤
│ Execution            │ Runtime                  │ Events                              │
│  Executor (local /   │  AgentFactory            │  EventLog (persist, seq)            │
│  worker) + leases    │  AgentRuntime            │  EventBus (fan-out, replay)         │
│  Scheduler           │  Hargent middleware      │  Translators (Hargent, AG-UI, LG)   │
├──────────────────────┴──────────────────────────┴─────────────────────────────────────┤
│ Interfaces: LoginMethod · PolicyProvider · Repositories · CheckpointStore ·          │
│ ToolProvider · McpConnectionPool · SkillProvider · SandboxProvider ·                  │
│ ModelProvider · SecretBox · AuditSink · Executor · EventBus · Telemetry               │
├───────────────────────────────────────────────────────────────────────────────────────┤
│ Defaults: Postgres/SQLite · Redis/in-process · Docker sandbox · OIDC/JWT/API keys ·   │
│ LiteLLM/OpenAI-compatible · Git/DB skills · OpenTelemetry (OTLP)                      │
└───────────────────────────────────────────────────────────────────────────────────────┘
```

### Main flow: user message → streamed answer

1. `POST /api/v1/threads/{thread_id}/runs` with the user message (or `POST /api/v1/threads` to create + run).
2. **Auth**: the request's credential (session cookie, Hargent JWT or API key) resolves the `Principal` (13.1); `PolicyProvider` checks `thread:write` and `agent:use`.
3. **RunService** takes the thread lock, rejects or enqueues if a run is active (section 8), persists `Run(status=pending)`, emits `run.created`, submits a `RunJob` to the **Executor**.
4. **Executor** claims the run (lease), asks **AgentFactory** for the graph of `(agent, version)`, injects checkpointer, store and per-run context (principal, tenant, allowed tools).
5. Graph runs via `astream(stream_mode=["messages","updates","custom"], subgraphs=True)`.
6. **Translator** turns LangGraph chunks into Hargent events → **EventLog** persists (assigns `seq`) → **EventBus** publishes.
7. Clients subscribed to `GET /api/v1/threads/{id}/stream` receive events; reconnect with `Last-Event-ID` / `since`.
8. On LangGraph interrupt → **InboxService** creates inbox items, run becomes `interrupted`. On completion → `run.completed`, usage recorded, lease released.

---

## 5. Domain model

All records carry `id` (UUIDv7), `tenant_id`, `created_at`, `updated_at`. Secrets are stored through `SecretBox` (encrypted) and returned masked.

**Tenancy**: an installation serves one tenant (one organization). Every record and every query is scoped by `tenant_id`, set from the principal, so several tenants per installation can be enabled later without data migration.

### 5.1 Conversation

| Entity | Fields |
|---|---|
| **Agent** | `name` (slug, unique per tenant), `title`, `description`, `icon`, `starters` (suggested first messages on the new-conversation screen), `kind` (`builtin` \| `langgraph`), `spec` (AgentSpec, versioned, `builtin` kind), `owner_id`, `enabled`. `langgraph` agents are registered from code at startup (`LangGraphAgent(name=..., graph=...)`); their row stores name, title and permissions, and is read-only in the admin UI except for the MCP servers and skills admins add |
| **AgentVersion** | `agent_id`, `version` (int), `spec` (frozen), `created_by` |
| **Thread** | `agent_id`, `agent_version` (pinned), `owner_id`, `title` (generated from the first user message by the thread's model when the run starts; first line of the message as fallback; editable), `model_override` (optional, one of the agent's `allowed_models`), `status` (`idle` \| `busy` \| `interrupted` \| `error`), `metadata`, `last_seq`, `archived`, `allowed_tools` ("allow for this thread": tool → version of its source) |
| **Run** | `thread_id`, `agent_version`, `model` (resolved model ref), `status` (`pending` \| `running` \| `interrupted` \| `completed` \| `failed` \| `cancelled`), `input`, `resume` (map interrupt_id → value), `parent_run_id`, `claimed_by`, `lease_expires_at`, `attempts`, `cancel_requested_at`, `trace_context` (19.1), `error`, `source` (`user` \| `schedule` \| `api`), `started_at`, `ended_at` |
| **RunUsage** | `run_id`, `thread_id`, `user_id`, `agent_id`, `model` (model ref), `input_tokens`, `output_tokens`, `cache_read_tokens`, `cache_write_tokens`, `reasoning_tokens`, `cost` (USD, from the model's `price`; null without one), `created_at`; one row per run and model, so totals per user, agent or model are plain sums |
| **Event** | `thread_id`, `run_id`, `seq` (per thread, monotonic), `type`, `data` (JSON), `namespace` (subgraph path), `created_at` |
| **InboxItem** | `thread_id`, `run_id`, `interrupt_id`, `action_index`, `kind` (`tool_approval` \| `question` \| `client_tool` \| `mcp_auth` \| `custom`), `payload`, `allowed_decisions`, `status` (`pending` \| `resolved` \| `cancelled` \| `expired`), `response`, `responded_by`, `expires_at` |
| **File** | `owner_id`, `thread_id`, `name`, `mime_type`, `size`, `sha256`, `storage_key`, `scan_status` |
| **ShareLink** | `thread_id`, `owner_id`, `token` (random, unique; the link), `snapshot` (the messages up to when it was created or updated), `created_at`, `updated_at`; one per thread |
| **Feedback** | `thread_id`, `run_id`, `message_id`, `user_id`, `rating` (`up` \| `down`), `comment` |

**Agent version pinning**: a thread runs on the agent version it started with, so its checkpoints always match the graph that wrote them. When a newer version is published, the chat UI offers "Use latest version" on the thread; from then on new runs use the new version.

Messages and graph state live in LangGraph checkpoints. The **Event** log is the UI's source of truth for streaming and replay; thread history for the UI is read from checkpoints (`GET /api/v1/threads/{id}/messages`).

### 5.2 AgentSpec (for `builtin` agents)

```yaml
model: openai:gpt-4.1            # default model (ref or alias); a thread may override it
allowed_models: [openai:gpt-4.1-mini, anthropic:claude-sonnet]   # models users may pick per thread; empty = no picker
instructions: "You are ..."
tools:                           # what the agent connects to
  mcp:
    - server: jira               # references McpServer by name — never secrets
      include: ["@read_only", "create_issue"]
      exclude: []
      approval: ["@write", "@destructive"]
      always_load: [search_issues]   # sent from the start when the server's tools are loaded when needed
  native: [web_search]
  client:                        # executed by the UI or host app (embed widget)
    - {name: open_record, description: "Open a record in the host app", schema: {...}}
toolsets: auto                   # MCP tools loaded when needed: auto | on | off
builtin_tools:                   # what Hargent provides; each entry: true | false | [tool names]
  todos: true                    # write_todos
  files: [ls, read_file, glob, grep]   # all: ls, read_file, write_file, edit_file, delete, glob, grep
  schedules: true                # create_schedule, list_schedules, update_schedule (default false)
skills: [{name: release-notes, always_apply: false}]
subagents: [{name: researcher, description: "...", instructions: "...", tools: {...}, builtin_tools: {...}}]
sandbox: {enabled: true, environment: default}
context: {compaction_trigger: 0.85, large_result_tokens: 6000}
human_in_the_loop: {ask_user: true}
limits: {max_steps: 200, timeout_s: 1800}
```

Agents declared in code use the same keys; each item of `tools` comes from a helper:

```python
Agent(
    name="billing",
    tools=[
        mcp_tools("crm", include=["@read_only", "create_customer"], approval=["@write"]),  # server by name (11.1)
        code_tools([get_rate, create_invoice], approval=["create_invoice"]),
    ],
    builtin_tools={"files": ["ls", "read_file", "glob", "grep"]},
)
```

- `mcp_tools`, `native_tools`, `client_tools` mirror the spec keys `mcp`, `native`, `client`. Any other item in `tools` fails at startup.
- `code_tools(tools, approval=None)` returns a `CodeTools` declaration. It takes plain functions and LangChain tools (`@tool`, `BaseTool`, toolkits). For a function, the name comes from the function, the description and argument descriptions from a Google-style docstring (`Args:`) or `Annotated[...]` hints, the schema from type hints; a malformed docstring fails at startup. A tool can take `runtime: ToolRuntime[RunContext]` (hidden from the model) to read the user and thread. Code tools need no approval unless listed in `approval`.
- Code tools exist only in code: they belong to the agent (or subagent) that lists them and are not part of the serializable spec. Agents from yaml or the admin console reach custom code through an MCP server.
- `builtin_tools`: an omitted entry takes its default — `todos` and `files` on; built-ins added in later Hargent versions off, so an upgrade never gives agents new tools silently. `true` includes tools added later to that entry; a list stays as written. Today `files` comes from deepagents and `todos` from LangChain's todo middleware.
- `schedules`: the user makes, lists and changes their own schedules by asking the agent (8.4), with the checks of the form (agent access, per-user limit, minimum interval). `create_schedule(name, task, cron, timezone?, agent?)`: the time zone defaults to the user's (the chat sends the browser's with each message and the run keeps it), the agent to the current one, the model to the chat's when that agent offers it (else its default); it returns the next three times. `update_schedule(name, cron?, task?, timezone?, agent?, model?, active?, new_name?)` changes what is given; `model` is one of the agent's models (its default model: back to the default), `active` pauses or resumes it, `new_name` renames it. `create_schedule` and `update_schedule` ask for approval themselves, so the card shows the schedule in words ("Weekly summary · Mondays at 09:00, Europe/Paris · next: Mon 4 Jan 09:00", "Change 'Weekly summary' · Mondays at 09:00, Europe/Paris → Weekdays at 08:30, Europe/Paris · next: Tue 5 Jan 08:30"); an invalid schedule returns an error the agent explains. Main agents only; while schedules are off no agent gets them.
- `toolsets`: each MCP server of the agent is a **toolset**, direct (its tools sent with every model call) or deferred (listed by name and description in the prompt; the agent loads its tools with `load_toolset`, 7.3). `off`: all direct. `on`: all deferred. `auto` (default): all direct while the definitions of the agent's MCP tools take at most `HARGENT_TOOLSETS_THRESHOLD_TOKENS` (characters / 4), all deferred above it. With `auto` and `on`, a server whose tools are not known yet (a per-user server nobody has connected to) is deferred. `always_load` tools are sent from the start whatever the mode. Main agents only: subagents get their MCP tools directly.
- The `task` tool exists when `subagents` is not empty. Subagents take the same `tools` and `builtin_tools` keys; in code, the same helpers.
- Startup checks: `files` always includes `read_file` (large tool results are stored as files and read back; skills are read the same way); two tools with the same name (code, MCP `<server>__<tool>`, built-in, native, client) fail.
- Tools the agent framework adds for features not enabled (the `task` tool without subagents, `execute` without a sandbox) are hidden by `ToolFilterMiddleware`.

### 5.3 Tools, skills, plugins

| Entity | Fields |
|---|---|
| **McpServer** | `name` (unique per tenant), `title`, `description`, `icon`, `transport` (`http` \| `sse` \| `stdio`), `url`, `command`/`args`/`env`/`cwd` (stdio, admin + YAML only), `headers` (secret), `auth_type` (`none`: one shared connection, with `headers` \| `oauth` \| `api_key`: each user's own key \| `obo`), `api_key` (`{header, scheme, help_url}`), `oauth` (`client_id`, `client_secret` secret, `scopes`, `audience`, optional endpoints), `tool_filter` (`include`, `exclude`; glob or regex), `approval_rules`, `timeouts` (`connect`, `call`, `sse_read`), `scope` (derived: `app` \| `user`), `source` (`yaml` \| `ui` \| `plugin`), `enabled`, `version`, `owner_id` |
| **McpCredential** | `user_id`, `server_id`, `kind` (`oauth` \| `api_key`), `secret` (encrypted: the OAuth access and refresh tokens, or the key), `expires_at`, `last_used_at`; unique `(user, server)`, so a refresh rewrites one row |
| **McpToolList** | `server`, `fingerprint` (of the server's settings it was listed with), `tools` (the schemas), `instructions` (what the server sent when it connected), `listed_at`; unique per server; the last tool list, kept across restarts and when nobody is connected (11.3) |
| **McpOAuthClient** | `server`, `secret` (the client registration Hargent made with the server's authorization server, shared by all users); unique per server |
| **OAuthFlow** | `state`, `user_id`, `server_id`, `code_verifier` (secret), `return_to`, `inbox_item_id`, `expires_at` (TTL 15 min) |
| **Skill** | `name` (unique per tenant), `description` (both from the `SKILL.md` frontmatter), `source` (`editor` \| `upload` \| `git` \| `yaml` \| `code` \| `plugin`), `source_ref` (`repo`, `ref`, `path`, `sha`), `plugin_id`, `model_invocable` (frontmatter `disable-model-invocation`), `user_invocable` (frontmatter `user-invocable`), `enabled`, `version` |
| **SkillFile** | `skill_id`, `path`, `content` (bytes, in the database), `mime_type`, `is_binary`; every file of the skill, `SKILL.md` included |
| **Plugin** | `name`, `version`, `title`, `description`, `catalog`, `source` (folder or Git reference in the catalog), `mcp_servers[]`, `skills[]`, `approval_rules`, `unused` (parts of the plugin Hargent does not use), `installed_by`, `enabled`, `available_version` (newer version in the catalog) |
| **ModelProviderConfig** | `name`, `type` (`openai_compatible` by default, covering OpenRouter, LiteLLM, vLLM, Ollama, ...; `anthropic` \| `google` \| `bedrock` for native APIs), `base_url`, `api_key` (secret), `headers`, `models[]` (`key`, `title`, `context_window`, `max_output`, `capabilities`, `price`: USD per million tokens for `input`, `output`, `cache_read`, `cache_write`). Models are referenced as `<provider name>:<key>` (split at the first colon); when `models` is set, only its keys can be referenced, and model pickers show their `title` |

### 5.4 Identity and access

| Entity | Fields |
|---|---|
| **User** | `subject` (IdP), `email`, `name`, `roles[]` (`admin` or none), `groups[]`, `last_login_at` |
| **Group** | `name`, `description`, members (users); created by admins in Settings → Groups |
| **ApiKey** | `name`, `prefix`, `hash`, `principal_id`, `scopes[]`, `expires_at` |
| **Session** | `user_id`, `login_method`, `refresh_token_hash` (rotated), `user_agent`, `ip`, `expires_at`, `revoked_at` |
| **IdentityToken** | `user_id`, `login_method`, `access_token` (secret), `refresh_token` (secret), `expires_at` — kept only when MCP on-behalf-of is used |
| **AclEntry** | `principal_type` (`user` \| `group`), `principal_id`, `resource_type` (`agent`), `resource_id`, `permission` (`use`), `granted_by` |

### 5.5 Operations

| Entity | Fields |
|---|---|
| **Schedule** | `agent`, `model` (one of the agent's `allowed_models`; none: its default model; a model the agent no longer offers runs with the default, and changing the agent to one that does not offer it resets it), `owner_id`, `name` (unique per owner, ignoring case), `task` (first message), `cron` (5 fields), `timezone` (IANA), `status` (`active` \| `paused`), `paused_reason`, `last_run_at`, `next_run_at` |
| **ScheduleRun** | `schedule_id`, `scheduled_for`, `status` (`pending` \| `triggered` \| `skipped` \| `failed`), `thread_id`, `error`; one pending row per schedule (its next time) |

A thread started by a schedule keeps `schedule_id` (the chat shows a clock icon); deleting the schedule keeps its chats.
| **AuditRecord** | `actor` (principal), `action` (`tool.call`, `model.call`, `admin.mcp_server.update`, ...), `resource`, `thread_id`, `run_id`, `outcome`, `details` (redacted), `at` |

---

## 6. Interfaces

All interfaces are `typing.Protocol` classes in `hargent.interfaces`. Each ships a default implementation and a **contract test suite** in `hargent.testing.contracts`.

### 6.1 Choosing implementations

1. **Built-ins, by name in `hargent.yaml`** — no code. Hargent ships named implementations for each layer; the YAML picks one and gives its options. Layers left out use the default.

   | Layer | Built-in names (default first) |
   |---|---|
   | login | `local`, `oidc`, `saml`, `ldap` |
   | storage | `sqlite`, `postgres` |
   | event bus | `memory`, `redis` |
   | executor | `local`, `worker` |
   | sandbox | `docker` (via sandbox runner), `kubernetes` |
   | secrets | `local` |
   | audit | `database`, `stdout`, `otlp` |

   ```yaml
   login:
     - provider: oidc
       options: {issuer: https://login.example.com, client_id: hargent}
   sandbox: {provider: docker}
   ```

   Storage and executor follow the deployment: the database URL (`HARGENT_DATABASE_URL`) picks SQLite or
   Postgres, and the LangGraph checkpoints and store live in the same database. `HARGENT_EXECUTOR` or
   `executor: {provider, concurrency, in_api}` in `hargent.yaml` picks the executor (18, *Combinations*). The
   event bus comes with the executor: memory with `local`, Redis with `worker`.

2. **Your own implementation, in code** — write a class implementing the interface and pass the instance to `Hargent(...)` (explicit, typed, testable). Build your image with your package installed.
   ```python
   app = Hargent(config="hargent.yaml", login=[CorpSSO()], sandbox=MySandbox(), audit=[SiemSink()]).app
   ```

Rules:
- Every implementation has a `name` (logs, audit, admin UI). A value passed in code overrides the same setting in `hargent.yaml`. Unknown names or duplicate names fail at startup.
- General-purpose implementations are contributed to Hargent (pull request) and shipped in the next release as built-ins; heavy dependencies go into optional extras (`pip install hargent[vault]`, `hargent[e2b]`).

### 6.2 Signatures

```python
class Principal(BaseModel):
    id: str; tenant_id: str; kind: Literal["user", "service", "api_key"]
    roles: list[str]; groups: list[str]; claims: dict[str, Any]

class LoginMethod(Protocol):
    """Runs only at login; Hargent then issues its own session (13.1)."""
    name: str
    kind: Literal["redirect", "credentials"]          # OIDC/SAML vs username+password/LDAP
    def routes(self) -> APIRouter: ...                # e.g. /auth/{name}/start, /auth/{name}/callback
    async def complete(self, request: Request) -> ExternalIdentity: ...
        # returns subject, email, name, claims (+ IdP tokens if kept for MCP on-behalf-of)

class ServiceTokenVerifier(Protocol):
    """Optional: accept tokens issued by an external IdP for service-to-service calls."""
    name: str
    issuer: str                                       # unique per verifier; dispatch key
    async def verify(self, token: str) -> Principal: ...   # raises on invalid token

class PolicyProvider(Protocol):
    async def check(self, p: Principal, action: str, resource: ResourceRef) -> Decision: ...
    async def filter(self, p: Principal, resource_type: str, action: str) -> QueryFilter: ...
    async def tool_decision(self, p: Principal, tool: ToolRef, args: dict) -> ToolDecision:
        ...  # allow | ask | deny (+ reason) — used by ToolFilter (deny) and LangGraph agents' tools
    def interrupt_on(self, catalog: list[ToolInfo]) -> dict[str, InterruptOnConfig]:
        ...  # "ask" rules (names, globs, annotation tags) → deepagents interrupt_on

class Repositories(Protocol):                       # one repo per aggregate
    agents: AgentRepo; threads: ThreadRepo; runs: RunRepo; events: EventRepo
    inbox: InboxRepo; mcp_servers: McpServerRepo; credentials: CredentialRepo
    skills: SkillRepo; plugins: PluginRepo; acl: AclRepo; users: UserRepo
    schedules: ScheduleRepo; audit: AuditRepo; sessions: SessionRepo
    def transaction(self) -> AsyncContextManager[None]: ...   # calls inside share one unit of work
    async def migrate(self) -> None: ...
    # RunRepo.transition(run_id, from_statuses, to_status) changes status atomically (claim, cancel, finish)

class CheckpointStore(Protocol):
    async def open(self) -> None: ...
    async def close(self) -> None: ...
    def checkpointer(self) -> BaseCheckpointSaver: ...
    def store(self) -> BaseStore: ...

class EventBus(Protocol):                           # cursor = (seq, sub), see 9.3
    async def publish(self, thread_id: str, event: Event) -> None: ...
    async def recent(self, thread_id: str, since: Cursor | None) -> list[Event]: ...   # replay buffer
    def subscribe(self, thread_id: str, since: Cursor | None,
                  channels: set[str] | None) -> AsyncIterator[Event]: ...   # buffer after `since`, then live
    async def publish_user(self, user_id: str, event: dict) -> None: ...      # a user's list events (9.3)
    def subscribe_user(self, user_id: str) -> AsyncIterator[dict]: ...      # `ready` once subscribed, then live

class Executor(Protocol):
    async def submit(self, job: RunJob) -> None: ...
    async def cancel(self, run_id: str, reason: str) -> None: ...
    async def start(self) -> None: ...
    async def stop(self, drain: bool = True) -> None: ...

@dataclass
class ToolInfo:                                    # one tool of an agent, from any source
    name: str; title: str; description: str
    source: Literal["mcp", "code", "builtin", "native", "client"]
    server: str | None                             # MCP server name
    tags: set[str]                                 # @read_only, @write, @destructive (MCP annotations)
    approval: bool | None                          # from the source's `approval` list; None → policy default

@dataclass
class CodeTools:                                   # returned by code_tools(...)
    tools: list[BaseTool]                          # plain functions converted at declaration
    approval: list[str] | None                     # tool names or globs that ask

class ToolProvider(Protocol):                       # tools are user-agnostic (11.3)
    async def tools_for(self, spec: AgentSpec, code: Sequence[CodeTools] = ()) -> list[BaseTool]: ...
    async def catalog_for(self, spec: AgentSpec, code: Sequence[CodeTools] = ()) -> list[ToolInfo]: ...
    # catalog: approval rules (PolicyProvider.interrupt_on) and tool display info for the UI

class McpConnectionPool(Protocol):
    async def session(self, server: McpServer, scope: ConnectionScope) -> ClientSession: ...
    async def invalidate(self, server_id: str, user_id: str | None = None) -> None: ...
    async def close(self) -> None: ...

# A user-scope session signs its requests with the user's own token or key, read fresh from
# `Connections` (hargent.mcp.connections), which keeps them sealed through `Repositories.credentials`.

class SkillProvider(Protocol):
    async def files_for(self, skills: list[SkillRef]) -> SkillFiles: ...  # the enabled ones, by path under /skills/

class SandboxProvider(Protocol):
    async def acquire(self, ctx: RunContext, env: str) -> SandboxBackendProtocol: ...
    async def release(self, sandbox_id: str) -> None: ...

class ModelProvider(Protocol):
    async def chat_model(self, ref: str, ctx: RunContext | None = None) -> BaseChatModel: ...
        # ref = "<provider>:<model id>"; ctx is None when a graph is built (agent default model)
    async def list_models(self) -> list[ModelInfo]: ...

class SecretBox(Protocol):
    def seal(self, plaintext: str) -> str: ...
    def open(self, sealed: str) -> str: ...
    def mask(self, plaintext: str) -> str: ...

class AuditSink(Protocol):
    async def record(self, entry: AuditRecord) -> None: ...

class Telemetry(Protocol):                          # Hargent(telemetry=...); default OtlpTelemetry (19.1)
    def register(self) -> None: ...                 # in Hargent.start(), in every process
    def flush(self) -> None: ...                    # in Hargent.stop(): sends the spans still buffered
```

### 6.3 Agent runtime

```python
class AgentRuntime(Protocol):
    """Builds the LangGraph graph for one agent version."""
    async def build(self, agent: AgentVersion, deps: RuntimeDeps) -> CompiledStateGraph: ...

class BuiltinRuntime:     # AgentSpec → deepagents.create_deep_agent(...) + Hargent middleware
class LangGraphRuntime:   # LangGraphAgent: graph(deps) → StateGraph (compiled by Hargent) or compiled graph
```

---

## 7. Runtime

### 7.1 Agent factory and caching

- Graphs are compiled once per `(agent_id, version, deps_fingerprint)` and cached (LRU).
- Per run, the compiled graph is used with `config={"configurable": {thread_id, run_id}, "context": RunContext}`; checkpointer and store are injected at build time.
- **A cached graph holds nothing user-specific.** Every object bound at build time (tools, backend, model) resolves the current user, thread and connection **at call time** from the run config / `RunContext` (`get_config()`, `ToolRuntime`). This is what makes one compiled graph safe to share across users.
- **Per-run variation without recompiling**: the graph is built with the agent's built-in, code and `schedules` tools; `ToolFilterMiddleware` narrows them per run in `wrap_model_call`, and rejects calls to filtered tools in `wrap_tool_call`. A built-in agent's **MCP tools are worked out at each model call** by `ToolsetMiddleware` (7.3) from the current catalog, so a new tool list (a user connecting, a server listing new tools) reaches agents without rebuilding them; LangGraph agents get MCP tools when built and are rebuilt when a tool list changes.
- Admin changes bump `AgentVersion` / `McpServer.version` → cache key changes → next run rebuilds.
- LangGraph agents: `graph(deps)` is called once per agent version and cached the same way; nodes read the run's principal, thread and model from the runtime context (`Runtime[RunContext]`). Hargent compiles a returned `StateGraph` with its checkpointer and store, and gives them to a compiled graph that has none (interrupts, history and regenerate need them).

### 7.2 Built-in agent (deepagents)

deepagents is used as a **graph factory**: `create_deep_agent(...)` returns a standard compiled LangGraph graph whose middleware (compaction, file tools, subagents, skills, approvals, prompt caching) runs inside the graph. Hargent's executor runs it.

`BuiltinRuntime.build` calls `create_deep_agent` with:
- `model` from `ModelProvider` (the agent's default; `ModelSelectMiddleware` resolves the model per run)
- `tools` from `ToolProvider`: the agent's code tools, native and client tools from the spec; built-in tools are limited to the spec's `builtin_tools` by `ToolFilterMiddleware`; MCP wrappers (11.3) are added at each model call by `ToolsetMiddleware`, so subagents, including the framework's general-purpose one, get their own tools only
- `backend` = `CompositeBackend`:
  - default → `ThreadSandboxBackend` (if sandbox enabled) or `StateBackend`
  - `/skills/` → `SkillsBackend`: read-only, the agent's skills from `SkillProvider.files_for`
  - `/memories/` → `StoreBackend` with a namespace factory `(tenant, user)`
- `AgentSkillsMiddleware` (deepagents' `SkillsMiddleware` on the agent's skills) lists the skills the model may choose and puts the *Always apply* ones in the system prompt; the model reads skills with `read_file`. Subagents get no skills.
- `subagents` from the spec
- approvals from the policy's rules (`PolicyProvider.interrupt_on(catalog)`) in `ApprovalMiddleware`, see 7.3 and 10
- `checkpointer`, `store` from `CheckpointStore`
- `middleware` = Hargent middleware stack (7.3)

**`ThreadSandboxBackend`** implements deepagents' `SandboxBackendProtocol` as a router: on each call it reads `thread_id` from `get_config()`, asks `SandboxProvider` for that thread's sandbox (started lazily on first use, reused afterwards, released after idle timeout) and delegates `execute` / file operations to it. deepagents receives one backend object at build time; the per-thread choice happens at call time.

### 7.3 Hargent middleware (applied to built-in agents; available to custom graphs)

| Middleware | Hook | Role |
|---|---|---|
| `ToolFilterMiddleware` | `wrap_model_call`, `wrap_tool_call` | Per-run tool allow-list (permissions, spec include/exclude); removes built-in tools not enabled in `builtin_tools`; policy **deny** rules remove the tool here |
| `ToolsetMiddleware` | `wrap_model_call`, `wrap_tool_call` | Adds the agent's MCP tools to each model request as the catalog lists them then, and runs them (they are not part of the compiled graph: the tool call is given the `McpTool`). A call to an MCP tool the model was not sent (listed, not loaded: the model had no schema) does not run: the tool is loaded and the result asks the model to call it again; approvals only apply to tools that were sent. Deferred toolsets (5.2) are listed in the system prompt (*Toolsets*: the server's `description`, else the first sentence of the `instructions` it sent, at most 150 characters, else its title) and their tools are sent once loaded; pinned (`always_load`), loaded and already called tools are always sent. Provides `load_toolset(toolset, tools?, page?)` while toolsets are deferred: a toolset of at most 15 tools loads whole, a larger one is listed by pages of 25 (name and first sentence of the description, at most 100 characters) and the named `tools` load; a per-user server the user has not connected to asks them to connect first (`mcp_auth`). Loaded tools are kept in the graph state (`loaded_tools`: toolset → tool names), so follow-up runs keep them and an edited message starts from what was loaded at its checkpoint |
| `ApprovalMiddleware` | `after_model` | LangChain's `HumanInTheLoopMiddleware` with the build-time rules, plus the rules of the MCP tools worked out after each model response (`PolicyProvider.interrupt_on` on their infos) |
| `ModelSelectMiddleware` | `wrap_model_call` | Resolves the model per run (`thread.model_override` › agent `model` › `HARGENT_DEFAULT_MODEL`) through `ModelProvider` and calls `request.override(model=...)`; clients are cached per model ref |
| `ClientToolMiddleware` | `wrap_tool_call` | Spec `client` tools → `interrupt()` with `kind=client_tool`; the UI executes the tool and answers through the inbox; the answer becomes the tool result |
| `FilesystemMiddleware` (deepagents) | `wrap_tool_call` | Large results: over `context.large_result_tokens` (default `HARGENT_LARGE_RESULT_TOKENS`) a result is stored as a file under `/large_tool_results/`; the model gets a head/tail preview and the path, and reads the rest with `read_file` |
| `AuditMiddleware` | `wrap_model_call`, `wrap_tool_call` | `AuditSink.record` for every model and tool call (args redacted by policy) |

Policy **ask** rules become `interrupt_on` entries of `ApprovalMiddleware` (LangChain's `HumanInTheLoopMiddleware`); those of MCP tools are worked out at call time, with the same interrupt, inbox item and card.

Usage is read from each model response's `usage_metadata` in the run's stream, for built-in and LangGraph agents alike: `ModelSelectMiddleware` tags the response with the model ref it used (otherwise the run's model). The run writes one `RunUsage` row per model when it ends and emits `usage.updated` after each response.

For LangGraph agents, `graph(deps)` receives `LangGraphDeps` (`hargent.agents`):
- `tools`: the agent's tools; the ones approval rules gate ask before they run, one interrupt per call (`tool_approval`, the shape of `HumanInTheLoopMiddleware` in `per_call` mode, see 10). The same tool wrapper applies MCP auth and audit.
- `model`: the agent's default chat model; `middleware`: the Hargent middleware for graphs built with LangChain `create_agent` (model per run, large results stored as files with `read_file`, the agent's skills); `chat_model(ctx)`: the run's model, for hand-written nodes.
- `skills`: `SkillsMiddleware` on the agent's skills (`LangGraphAgent(skills=[...])`), served under `/skills/`; included in `middleware`, added by hand in hand-written graphs.

### 7.4 Context

`RunContext` (LangGraph runtime context): `principal`, `tenant_id`, `thread_id`, `run_id`, `agent`, `allowed_tools`, `model`, `locale`, `client_capabilities` (client tools the connected UI can execute).

---

## 8. Runs, concurrency and execution

### 8.1 Run state machine

```
pending ──claim──► running ──► completed
   │                  │  ├───► failed
   │                  │  ├───► cancelled
   │                  │  └───► interrupted ──(all inbox items answered)──► new run (resume)
   └──cancel──► cancelled
```

A resume is a **new run** on the same thread (`parent_run_id` = interrupted run, `resume` = map of interrupt id → response), executed with `Command(resume={interrupt_id: value, ...})`.

### 8.2 One active run per thread

- Enforced by a partial unique index: one row in `runs` with status in (`pending`, `running`) per thread, plus `SELECT ... FOR UPDATE` on the thread in Postgres (SQLite: single writer).
- `multitask` option on run creation: `reject` (default, HTTP 409) or `enqueue` (queued run starts when the active one ends). A new user message while the thread is `interrupted` is rejected until the inbox is resolved or the pending items are cancelled (`POST .../inbox/cancel`).
- The server always sets `thread_id` / `run_id` in the graph config after ownership checks.

### 8.3 Executors

| Executor | Use | Behaviour |
|---|---|---|
| `LocalExecutor` | one API process, SQLite or Postgres | asyncio tasks, semaphore, in-memory cancel registry; runs left `pending` or `running` are marked failed at start |
| `WorkerExecutor` | several processes, Postgres + Redis | Redis queue; workers claim runs in the database with a lease; **lease reaper**; drain and hand-back on shutdown |

Workers run in the same image (`hargent worker`) or inside the API process (`HARGENT_WORKER_IN_API=true`); 18 lists the combinations.

One rule between processes: **Redis wakes processes up; the database holds the truth.** Queue entries, cancel and admin changes travel through Redis for speed. Each process also checks the database (at start, after reconnecting to Redis, and in workers before each run and at each lease renewal), so a lost message only delays things.

Worker executor:
- **Claim**: `submit` pushes the run id on the Redis list `{prefix}:runs`. A worker with a free slot takes it and claims the run in a conditional update: `pending → running` with `claimed_by` (worker id `host:pid:random`), `lease_expires_at`, `attempts + 1`. A run already claimed or cancelled is skipped, so a duplicate queue entry is harmless. The worker renews the lease (30 s) every 10 s.
- **Cancel**: `POST /api/v1/runs/{id}/cancel` sets `cancel_requested_at` and publishes the run id on `{prefix}:cancel`; the worker running it cancels the task → `run.cancelled`. A missed message is caught at the next lease renewal. A run still `pending` is cancelled in the database.
- **Lease reaper** (every worker, every 15 s; conditional updates, so workers never act twice): a `running` run whose lease expired (its worker died) goes back to `pending` and is pushed again while `attempts` is below 3, then ends `failed` ("The worker running this run stopped"). A `pending` run unclaimed for 60 s (its queue entry was lost) is pushed again.
- **Shutdown** (`SIGTERM`): the worker stops taking runs and waits up to `HARGENT_WORKER_DRAIN_S` for its runs to end; runs still going are cancelled inside the worker, set back to `pending` without counting the attempt, and pushed again.
- **Running again**: a run continues from its last checkpoint when that checkpoint belongs to it, without adding the user message a second time. Work done after that checkpoint is done again: **tool calls are at least once across worker failures**. `run.started` carries `attempt`; the chat drops the answer the earlier worker left unfinished. The time limit counts from the first start.
- The lease, renewal, reaper and unclaimed times are settings of the executor (`WorkerTimings`), so tests use short ones.
- Inbox expiry runs wherever runs run; expiring an item is a conditional update, and a run is resumed once.

Cancellation with the local executor: `POST /api/v1/runs/{id}/cancel` → in-memory registry → task cancelled → `run.cancelled`.

### 8.4 Scheduler

A schedule runs a task with an agent at the times of its cron, read in its time zone (daylight saving included). Each time starts a **new chat** titled `<name> · <date> <time>` (in the schedule's time zone, e.g. `Morning brief · 1 Jun 08:00`), with the task as first message, run with the owner's access, connections and approvals (runs have `source: schedule`). Follow-ups the owner writes in that chat are normal runs.

One loop checks for due times every 30 s (`SchedulerTimings`, so tests use a short interval and a fake clock), in the one process holding the **leader lock**: a Postgres advisory lock held on its own connection, always held on SQLite. When that process stops, another takes over at its next check. Before each check the loop applies admin changes (`config_version`), so agent access is current.

Each check also runs the **timed jobs**, schedules turned on or off: the Git skills due for *Sync automatically* (12), and once a day event retention (9.3).

Each due `ScheduleRun` is handled with conditional updates (`pending → …`), so two processes never act twice on it:
- **Triggered**: in one transaction, the thread and its pending run are created, the time is marked `triggered` with its `thread_id`, and the next pending time is planned; the run is submitted after the commit. A lost submission is recovered like any run (the worker reaper pushes unclaimed runs again; with `local`, runs left behind fail at the next start).
- **Skipped** ("previous run still in progress"): the run the schedule last started, with the runs resuming it after approvals, is still pending, running or waiting for an answer. It ends when the approval is answered or the run is stopped (or when the inbox item expires, `HARGENT_INBOX_EXPIRY_S`). *Run now* is refused meanwhile.
- **Failed, and the schedule paused with the reason**: the owner is disabled, the agent is gone or disabled, or the owner can no longer use the agent.
- **Missed times** (the scheduler was down): the latest one runs once, and the next time is planned from now. Resuming a schedule, or changing its cron or time zone, also plans from now.

**Where it runs** (`HARGENT_SCHEDULER_IN_API`): with `local`, always in the API process (`false` is refused); with `worker`, in `hargent scheduler` (default), or in each API process with `true`, the lock choosing one. `hargent scheduler --app main:app` builds the same `Hargent(...)` and serves no HTTP; with `local` it is refused.

`HARGENT_SCHEDULES_ENABLED=false` (or `schedules: {enabled: false}` in `hargent.yaml`) turns schedules off: the chat hides them, their endpoints answer `schedules_disabled`, and stored schedules do not run.

---

## 9. Events and streaming

### 9.1 Envelope

```json
{
  "id": "01JH...",            // ULID
  "seq": 42,                  // per thread, monotonic, assigned by EventLog
  "sub": 0,                   // 0 for durable events; 1, 2, ... for token deltas after seq
  "thread_id": "...", "run_id": "...",
  "type": "message.delta",
  "ns": ["call_abc"],         // subgraph path; in a subagent, its `task` tool call id first; [] = main agent
  "data": { ... },
  "ts": "2026-12-25T10:00:00.123Z"
}
```

### 9.2 Event types

| Channel | Types |
|---|---|
| `lifecycle` | `run.created`, `run.started`, `run.completed`, `run.failed`, `run.cancelled`, `run.interrupted`, `thread.updated` |
| `messages` | `message.started`, `message.delta`, `message.completed`, `reasoning.delta` |
| `tools` | `tool.started`, `tool.args.delta`, `tool.completed`, `tool.failed` |
| `inbox` | `inbox.created`, `inbox.resolved`, `inbox.expired` |
| `agents` | `subagent.started`, `subagent.completed`, `subagent.failed` |
| `state` | `state.todos`, `state.files`, `state.updated` (JSON Patch) |
| `usage` | `usage.updated` |
| `custom` | `custom.<name>` (from graphs via `get_stream_writer()`) |

Inbox item payload in `inbox.created` (one event per item; field names aligned with AG-UI 1.0 interrupts):

```json
{ "item_id": "ibx_...", "interrupt_id": "int_...", "action_index": 0,
  "kind": "tool_approval", "reason": "tool_call",
  "message": "Create Jira issue PROJ-12?", "tool_call_id": "call_...",
  "action": { "name": "jira__create_issue", "args": { ... } },
  "allowed_decisions": ["approve", "edit", "reject", "respond"],
  "expires_at": null, "metadata": { "server": "jira", "tool": "create_issue" } }
```

Approval interrupts come from LangChain's `HumanInTheLoopMiddleware`: **one interrupt per model turn**, value `{action_requests: [...], review_configs: [...]}` (one action per tool call needing review, each with its `allowed_decisions`). Hargent splits it into one inbox item per action (`action_index`).

### 9.3 Persistence and delivery

1. Translator produces an event → **EventLog** writes it → **EventBus** publishes.
2. `seq` is assigned atomically by the database for every writer (executor, API for inbox and cancel events): `UPDATE threads SET last_seq = last_seq + 1 ... RETURNING last_seq` in the same transaction as the event insert.
3. **Durable events** (lifecycle, tools, inbox, completed messages, state, usage) are stored in the database. **Token deltas** (`message.delta`, `reasoning.delta`, `tool.args.delta`) are batched (e.g. every 50 ms) and kept only in the EventBus replay buffer (Redis Streams with TTL, or memory); they carry the `seq` of the last durable event plus a `sub` index (cursor `seq.sub`), and `message.completed` carries the full text. A client reconnecting after the buffer expired rebuilds the message from `message.completed`.
4. `GET /api/v1/threads/{id}/stream?since=<cursor>&channels=...` (SSE, `id: <cursor>` where the cursor is `seq` or `seq.sub`, event type inside the JSON data, heartbeat comments every 15 s). Reconnect with `Last-Event-ID`; the server merges stored events with the replay buffer in cursor order, then streams live events.
5. Retention: the durable events of each thread's last `HARGENT_EVENT_RETENTION_RUNS` runs (20) are kept; once a day the scheduler deletes the older ones. The history is read from checkpoints, so it stays complete. A stream asked from an older cursor goes on from what is kept (and from what the replay buffer still holds); the chat loads the messages on connect.
6. EventBus implementations: in-process (fan-out to every subscriber) and Redis. Both pass the same contract suite.
7. Redis: one stream per thread (`{prefix}:events:{thread_id}`) is the replay buffer and holds every event, token deltas included: at most 5,000 entries, kept one hour after the thread's last event. One reading connection per process does a blocking read over the threads it watches and fans the entries out to its subscribers, whatever the number of open SSE connections. A slow subscriber is dropped as in memory; the client reconnects and replays.
8. **The user's stream** (`GET /api/v1/me/stream`, SSE) keeps the thread list and the inbox current when runs happen elsewhere (schedules, another tab, another device). `EventLog` turns the thread events that change the list (`thread.updated`, `run.*` lifecycle) into `thread.updated` with the thread as it is now, and forwards `inbox.created`, `inbox.resolved`, `inbox.expired` (with the thread and the item); creating and deleting a thread send `thread.created` and `thread.deleted`. They go to the owner only, through `publish_user`: in memory a fan-out; on Redis a pub/sub channel per user (`{prefix}:user:{user_id}`), which each process with user streams receives through one pattern subscription. There is no replay: the stream says `ready` once subscribed and the chat loads its lists then, on every (re)connection. A slow reader's stream ends, and when a process loses its Redis subscription it ends its user streams: the browsers connect again and reload, so a missed event is never silently lost.

---

## 10. Human-in-the-loop (inbox)

1. A graph pauses with LangGraph `interrupt(value)`. Sources and value shapes:

   | Source | Interrupt value | Inbox items |
   |---|---|---|
   | Tool approval (`HumanInTheLoopMiddleware` via `interrupt_on`) | `{action_requests: [{name, args, description}], review_configs: [{action_name, allowed_decisions}]}` | one per action request |
   | MCP connection (`McpTool` of a per-user server) | `{kind: "mcp_auth", server, title, auth_type, help_url}` | one |
   | Question to the user (`ask_user` tool) | `{kind: "question", question, options?, response_schema?}` | one |
   | Client tool | `{kind: "client_tool", tool_call_id, name, args}` | one |
   | Per-call tool approval (`LangGraphDeps.tools`, `HumanInTheLoopMiddleware` `per_call`) | `{type: "tool_approval", tool_call_id, name, args, description}` | one |
   | Question from a graph (`interrupt(value)`) | any other value; a string is the question shown | one |

2. Translator detects `__interrupt__` → **InboxService** creates the inbox items (`interrupt_id` + `action_index`) → `inbox.created` events → run `interrupted`, thread `interrupted`.
3. Client answers: `POST /api/v1/threads/{id}/inbox/{item_id}`; batch: `POST /api/v1/threads/{id}/inbox`. Responses per kind:
   - tool approval: `{type: "approve"}` · `{type: "edit", edited_action: {name, args}}` · `{type: "reject", message}` · `{type: "respond", message}` — only decisions listed in `allowed_decisions` are accepted;
   - question: `{answer}`; client tool: `{result}` or `{error}`; MCP auth: resolved by the OAuth callback.
4. When **all** pending items of the run are resolved → RunService rebuilds the resume value per interrupt and creates the resume run with `Command(resume={interrupt_id: value, ...})`:
   - approval interrupt → `{"decisions": [d0, d1, ...]}` ordered by `action_index`;
   - other kinds → the item's response.
5. **MCP auth items** resolve themselves: the OAuth callback marks the item resolved → resume → the tool call is retried with the new token.
6. Items can expire (`expires_at`) → `inbox.expired` → resume with a timeout response defined by the item kind.
7. `GET /api/v1/inbox` lists pending items across threads for the current user (background/scheduled runs).

---

## 11. MCP subsystem

### 11.1 Sources

- Code — `Hargent(mcp_servers=[McpServer(name="crm", url=...)])`; servers with secrets from env or custom auth that code agents and admin-built agents use.
- `hargent.yaml` (`mcp_servers:`) — admin-defined, may use stdio and `${ENV}` expansion.
- Admin console / API — stored in DB; **user-input schema**: `http`/`sse` only, URL scheme `https` (http allowed for localhost in dev), domain allow-list, no `${...}` expansion, server-managed fields stripped.
- Plugins — install MCP servers + skills + approval rules from the catalog.

All sources fill one server registry keyed by `name`. The name is required (tool names are `<server>__<tool>`) and unique across sources: a duplicate fails at startup. Agents reference servers by name only; an unknown name fails at startup (code, yaml) or on save (admin).

### 11.2 Connection scope and pool

- `scope = user` when `auth_type` is `oauth`, `api_key` or `obo`; otherwise `app`. Only admins add servers.
- A user-scope server lists its tools with a connected user's credentials (the list is the same for everyone); until someone connects, it has no tools.
- Pool key: `(server_id, server.version)` for app scope, `(server_id, server.version, user_id)` for user scope.
- Persistent `ClientSession`s with idle timeout (default 15 min), serialized lifecycle per key, max concurrent connects, circuit breaker with exponential backoff (30 s → 5 min).
- `tools/list` capped (pages, count, bytes, time) and cached per key; invalidated on version change or `notifications/tools/list_changed`.

### 11.3 MCP tools in shared graphs

Tools bound into a cached graph must not hold a session. Hargent therefore creates its own LangChain tools per `(server, tool)`:

- **Schema source** — `McpToolCatalog` keeps each server's tool schemas (name, description, input schema, annotations) in memory and stores them (`McpToolList`), for the server's settings (a fingerprint of them: any change lists again):
  - app-scope servers: listed with the shared connection;
  - user-scope servers: listed with a connected user's connection, first when a user connects and no list is stored;
  - a list in memory is read from the store again after 5 minutes (lists made by other processes); a stored list older than 1 hour is listed again at the server's next use, and kept when that fails (tried again after 5 minutes) or when nobody is connected;
  - a user-scope server nobody has connected to and with no stored list has no tools yet: it is a deferred toolset (5.2), and `load_toolset` asks the user to connect, which lists them;
  - the `instructions` a server sends when it connects are kept with its list (the *Toolsets* line, 7.3).
- **`McpTool`** (a `BaseTool`) — built from the catalog; at call time it reads the principal from `ToolRuntime` / `RunContext`, gets the right `ClientSession` from `McpConnectionPool` (app or user scope), calls `tools/call` with a per-call timeout, and converts the result like `langchain_mcp_adapters` does (text / structured content / errors).
- A call that fails (an HTTP error from the server, which ends the connection; a timeout; an unreachable server) ends at once and becomes the tool's error result, with the server's answer (status, `WWW-Authenticate`, start of the body); the run goes on and the next call reconnects.
- `langchain-mcp-adapters` provides result conversion and transport helpers.
- A user without a valid connection to a user-scope server: the `McpTool` calls `interrupt()` with `kind=mcp_auth` → inbox item (the connect card) → resumed once the user has connected; then the call runs.
- A server's changed settings list its tools again; built-in agents get the new list at their next model call (`ToolsetMiddleware`), LangGraph agents are rebuilt.
- Tools are identified structurally as `(server_id, tool_name)`; the model-facing name is `<server>__<tool>` (sanitized, length-limited).

### 11.4 OAuth

- `Connections` runs the flow with the MCP SDK discovery helpers; tokens and keys are sealed in `McpCredential`.
- Discovery → dynamic client registration (made once per server, kept in `McpOAuthClient`) or pre-configured client → PKCE → `OAuthFlow` row → `GET /auth/mcp/callback` (claims the flow atomically) → tokens stored per `(user, server)`.
- A token is refreshed shortly before it expires, under a lock per (user, server): in-process with one instance, a DB or Redis lease with several.
- Errors: `McpAuthRequired` (→ `mcp_auth` inbox item: the chat's connect card) vs `McpTemporarilyUnavailable` (→ retry/backoff); a 401 during a call triggers `McpAuthRequired`.
- Personal API keys (`auth_type: api_key`): the connect card asks for the key (with `help_url`); it is stored in `McpCredential` and sent in `api_key.header` with `scheme`; a 401 drops it and asks again.
- `obo`: exchange the user's IdP token for a downstream token (token exchange), using the IdP tokens kept at login (`IdentityToken`).

### 11.5 Approval rules

- Rule format: `mcp:<server>:<tool-glob>`, `code:<tool-glob>`, `builtin:<tool-glob>` → `allow` | `ask` | `deny`; plus tag rules from MCP tool annotations: `@read_only`, `@write`, `@destructive`.
- The `approval` lists in the spec and in `code_tools` are shorthand for `ask` rules on that source.
- Evaluation order: deny → ask → allow; default from settings (`ask` for `@write` and `@destructive`).
- MCP tools' rules are applied at call time (`ApprovalMiddleware`), from the tool list the model was given.
- "Allow for this thread" decisions are stored on the thread and **invalidated when the server version changes** (other tools: when the thread moves to a new agent version). An approval of an allowed tool is recorded as approved without asking, and the run resumes at once.

---

## 12. Skills and plugins

A skill is a folder in the Agent Skills format: `SKILL.md` (frontmatter `name` and `description`, then instructions) and supporting files.

- Sources: editor in the admin console, zip upload, Git import (`repo`, `ref`, `path`, optional token; *Sync* fetches the ref again; *Sync automatically*: off, every hour or every day, run by the scheduler with the same code, the skill keeping `last_synced_at` and the `last_sync_error` of a failed attempt, which leaves it as it was until the next time), `skill_folders` in `hargent.yaml` or code (read-only), plugins.
- Validation: `name` (lowercase letters, digits, `-`; at most 64; the folder name) and `description` (at most 1,024) required; frontmatter `disable-model-invocation: true` (only the user chooses it) and `user-invocable: false` (not in the `/` list) are used, other fields are kept and ignored; normalized paths (no absolute paths, `..` or links); at most 200 files, 1 MB per file, 10 MB per skill.
- Git: `git clone --depth 1` on the server into a temporary folder, deleted after the import; `https://` only in production, other Git protocols off; no submodules, no LFS, links refused; 60 s and 50 MB per clone; no password prompt; the token is passed outside the URL and never logged. Repository content is only read.
- Storage: `Skill` + `SkillFile` (every file, in the database). A change bumps `version` and rebuilds the agents using the skill.
- Agents: `AgentSpec.skills: [{name, always_apply}]`. `always_apply` puts the skill in the agent's instructions; the others are read on demand. Subagents do not get skills. Agent access decides who uses an agent's skills.
- Runtime: `SkillProvider.files_for` → `SkillsBackend` on `/skills/` of the agent's composite backend (7.2) → deepagents `SkillsMiddleware` lists name and description of the skills the model may choose; the model reads `SKILL.md` and other files with `read_file`. Writing under `/skills/` is refused. Scripts in skills run only when the agent has a sandbox.
- Chosen in the chat: `/` in the message box lists the agent's skills the user can choose; a chosen skill's `SKILL.md` is added to the run input as a skill message before the user's message, unless the conversation the model sees (after the last summary) already holds it, and stays in the conversation. The user message lists its chosen skills, shown as chips above it.
- Imports (zip and Git) list the skills found first (`exists`, `error`); the chosen ones are imported, from the listed commit for Git.
- Agents declared in code or `hargent.yaml` keep their own skills and MCP servers; admins add others (`agent_additions`, by agent name), which the next message uses. A hand-written LangGraph graph gets them through `deps.skills` and `deps.tools`.

### Plugins

- A plugin bundles MCP servers, skills and approval rules. Format: `.hargent-plugin/plugin.json` (or `.claude-plugin/plugin.json`; `.hargent-plugin/` wins when both exist), `skills/<name>/SKILL.md`, `.mcp.json` (`mcpServers`; `${VAR}` marks a value to fill in), optional `.hargent-plugin/settings.json` (`approval_rules` by server, and `servers` with per-server `auth_type`, `oauth`, `api_key`, `obo`). HTTP and SSE servers are installed; stdio servers (they would run a command on the server), `tool_filter`, commands, agents and hooks are listed as not used. A plugin without `version` is versioned by its Git commit (by its files in a catalog folder). The values of `${VAR}`s are filled in on the plugin's page and stored encrypted with the plugin; a server is enabled once its values are filled in.
- Catalogs: folders or Git repositories with `.hargent-plugin/marketplace.json` (or `.claude-plugin/marketplace.json`): `name`, `plugins` (`name`, `source`). Set by `HARGENT_PLUGIN_CATALOGS`, `plugins.catalogs` or `Hargent(plugin_catalogs=[...])`.
- **Install**: creates the plugin's MCP servers and skills (`source = plugin`, the plugin id) under their names; a name already used refuses the install. Servers needing a value to fill in are created disabled.
- **Update**: a newer catalog version shows `update_available` with the added, changed and removed servers and skills; applying it updates them and bumps their versions.
- **Disable**: the plugin's resources stay but are unavailable to agents.
- **Uninstall**: removes the plugin's resources and the users' credentials for its servers.
- Plugin resources are read-only in the admin console, except enabling them and filling in secrets. Agents do not use a plugin as such: admins give its servers and skills to agents like any other, and an update gives new ones to no agent. Agents using a missing or disabled server or skill show a warning in the agent form.

---

## 13. Authentication and authorization

### 13.1 Authentication

**Principle: many ways to log in, one token afterwards.** Login methods run only at login. Hargent then issues its **own** session; every later request is checked the same way.

```
Login (OIDC · SAML · LDAP · local · custom)  ──►  ExternalIdentity  ──►  User upsert (email, name)
                                                                          ──►  Hargent session
Every request  ──►  credential type selects one check
```

**Login methods** (`LoginMethod`, several can be enabled; the login page lists them):

| Method | Notes |
|---|---|
| `oidc` | Authorization code + PKCE; IdP tokens optionally kept (encrypted) for MCP on-behalf-of |
| `saml` | SP-initiated SSO; email and name from attributes |
| `ldap` | Username/password bind |
| `local` | Username/password stored in Hargent (hashed); default on first run |
| custom | Any `LoginMethod` passed to `Hargent(login=[...])` |

**Hargent session** (issued after any login):
- Browser: `HttpOnly`, `Secure`, `SameSite=Lax` session cookie + CSRF token.
- SDK / embed widget: short-lived access JWT (15 min, signed by Hargent) + rotating refresh token, both bound to a `Session` record (revocable: logout, user disabled, admin "sign out everywhere").
- A new password ends the user's other sessions (`SessionRepo.revoke_user`): changing one's own keeps the session it was changed from; a reset by an admin ends all of them (an admin resetting their own keeps their current one).

**Request verification — dispatch by credential type, decided once:**

| Credential | Checked by |
|---|---|
| Session cookie | Hargent session store |
| `Authorization: Bearer hk_...` | API key (prefix lookup, hash compare, scopes) |
| `Authorization: Bearer <JWT>` with `iss` = Hargent | Hargent token verification |
| `Authorization: Bearer <JWT>` with another `iss` | The `ServiceTokenVerifier` registered for that issuer (optional, service-to-service) |
| none | Anonymous → denied wherever login is required |

- A credential that matches a type but fails verification → **401**.
- Two verifiers with the same issuer, or an unknown configured method → **startup error**.
- `none` mode (no login at all): dev only (`hargent dev` on the host); refuses to start when `HARGENT_ENV=production` or when the public URL is not localhost.

### 13.2 First-run setup (zero-config start)

`docker compose up` with no configuration must be safe and usable:

1. **Secret key**: if `HARGENT_SECRET_KEY` is not set, a random key is generated on first start and written to the data volume (`/data/secret.key`, file mode 600); later starts reuse it. A warning recommends moving it to a secret manager. With Postgres or workers the key is required: every process seals secrets and signs sessions with the same key, so startup stops without it.
2. **Auth**: with no login method configured, `local` login is enabled automatically.
3. **Setup mode**: while no admin exists, every UI route redirects to `/setup` and the API only serves `/setup`. The setup page asks for the first admin account, protected by a one-time **setup token** printed in the container logs (prevents someone else on the network claiming the instance first). The token is stored sealed in the database (`system_values`): the first process to start creates it and the others use it, so `/setup` works whichever API process answers, and only one setup succeeds.
4. After setup: the admin can add OIDC, models, MCP servers and agents from the admin console; setup mode never reopens.

### 13.3 Authorization

- **Roles**: `admin` (the admin sections of Settings, every agent) or none. Roles and groups are set in Hargent, not taken from the identity provider.
- **Groups**: created by hand by admins; members are users. A group in an agent's access cannot be deleted (the agent could open to everyone): the refusal names the agents.
- **Agent access**: an agent is usable by everyone (default), or only by chosen groups and users (`AclEntry` with `use`).
- **Threads**: private to their owner, who can share one by link: a read-only snapshot (`ShareLink`), opened by anyone signed in (by anyone with the link when `HARGENT_PUBLIC_SHARE` is on); deleting the link stops access.
- Owners have full rights on their resources.
- `PolicyProvider.filter` returns a `QueryFilter` the repositories apply (list endpoints never post-filter in Python).
- Default decision: **deny**.
- The default `PolicyProvider` implements the above; custom providers (OPA, internal IAM) implement the same protocol.

---

## 14. API

Base path `/api`. OpenAPI generated by FastAPI; TypeScript and Python clients generated from it.

### 14.1 Chat API (`/api/v1`)

| Method & path | Purpose |
|---|---|
| `GET /agents` | Agents visible to the user, with their default `model`, `allowed_models` and `schedules` (it has the schedule tools: *Describe it* on the *Scheduled* page opens a new chat with the first such agent, "Create a schedule: " in its message box) |
| `POST /threads` | Create thread (optionally with first message → starts run; optional `model` from the agent's `allowed_models`) |
| `GET /threads` · `GET/PATCH/DELETE /threads/{id}` | List (search, archived), get, rename/archive/change `model` (one of the agent's `allowed_models`; `null` → its default; other models are refused), delete |
| `GET /threads/{id}/messages` | Message history (from checkpoints); answers carry `usage` (token counts and/or cost, per `chat.show_usage`) |
| `GET /agents/{name}/skills` | The agent's skills the user can choose with `/` (name, description) |
| `POST /threads/{id}/runs` | Send a message / start a run (`multitask`: reject \| enqueue; `attachments`; `client_capabilities`; `skills`: skills chosen with `/`, added to the conversation before the message when the model does not see them yet; `timezone`: the browser's IANA time zone, kept by the run for the tools; also on `POST /threads`) |
| `POST /threads/{id}/regenerate` | Replace the last answer: new run from the checkpoint before it (same message, optional `model_override`) |
| `POST /threads/{id}/messages/{message_id}/edit` | Edit a user message (`content`): new run from the checkpoint before it; the message and later ones leave the conversation |
| `POST /threads/{id}/upgrade` | Move the thread to the agent's latest published version |
| `GET /threads/{id}/share` · `PUT /threads/{id}/share` · `DELETE /threads/{id}/share` | The thread's share link; create or update it (snapshot of the messages now); delete it |
| `GET /shares` · `GET /shares/{token}` | The user's share links; a shared chat (read-only snapshot) |
| `GET /threads/{id}/stream` | SSE event stream (`since`, `channels`, `Last-Event-ID`) |
| `GET /threads/{id}/runs` · `GET /runs/{id}` | Run list / detail |
| `POST /runs/{id}/cancel` | Cancel |
| `POST /threads/{id}/inbox` · `POST /threads/{id}/inbox/{item}` | Answer inbox items (batch / single) |
| `POST /threads/{id}/inbox/cancel` | Cancel pending items |
| `GET /inbox` | Pending items for the current user |
| `POST /threads/{id}/messages/{msg}/feedback` | Thumbs up/down + comment |
| `POST /files` · `GET /files/{id}` | Attachments |
| `GET /config` | Settings for the UI: `chat`, `schedules` (`enabled`) |
| `GET /schedules` · `POST /schedules` | The user's schedules; create one (`name`, `agent`, `task`, `cron`, `timezone`, `active`); a user has at most `HARGENT_SCHEDULES_PER_USER`, firing at most once every `HARGENT_SCHEDULES_MIN_INTERVAL_S` |
| `GET/PATCH/DELETE /schedules/{id}` | Get (with `when`, the cron in words), change (`active` pauses or resumes), delete (its chats stay) |
| `POST /schedules/{id}/run` · `GET /schedules/{id}/runs` | *Run now* (refused while a run of the schedule is in progress); recent times with their chat or reason |
| `POST /schedules/preview` | A cron and time zone in words with the next three times (the form) |
| `GET /me` · `GET /me/connections` | Profile; MCP connection status per server (connect / disconnect) |
| `GET /me/stream` | The user's list events (SSE, 9.3): `ready`, `thread.created` / `thread.updated` / `thread.deleted`, `inbox.created` / `inbox.resolved` / `inbox.expired` |
| `PUT /me/mcp/{server}/key` · `DELETE /me/mcp/{server}` | Set or replace the user's API key for a server; disconnect (deletes the user's credential) |

### 14.2 Admin API (`/api/admin`)

CRUD + test endpoints for: `agents` (+ versions, publish, `additions` for agents declared in code), `mcp-servers` (+ `test`, `tools`), `skills` (+ `import/git`, `import/zip`, each with `preview`; `sync`, `sync-interval`, `files`), `plugins` (+ `catalog`, `install`, `update`, `enabled`), `models` (+ `test`), `users`, `groups`, `acl` (agent access), `api-keys`, `schedules` (everyone's; `PATCH` pauses or resumes), `audit` (query), `settings`, `usage` (per user/agent/model).

### 14.3 Other surfaces

| Path | Purpose |
|---|---|
| `/auth/*` | Login page data, per-method routes (`/auth/{method}/start`, `/auth/{method}/callback`), token refresh, logout, and `/auth/mcp/callback` |
| `/compat/langgraph/*` | LangGraph SDK / Agent Protocol subset: assistants, threads, runs (stream, wait), state, history |
| `/agui/{agent}` | AG-UI endpoint (`RunAgentInput` → SSE), using `ag-ui-protocol` models. `threadId` maps to a Hargent thread (created on first use); the server-side history is authoritative and only the new user message from `messages` is used; `resume[]` maps to inbox answers; frontend `tools[]` map to client tools; interrupts as `RUN_FINISHED{interrupt}`; `seq` in event metadata |
| `/mcp` | Hargent agents exposed as MCP tools (streamable HTTP) |
| `/healthz`, `/readyz`, `/metrics` | Operations: `/healthz` answers while the process runs; `/readyz` answers `200` when the database and, with `worker`, Redis answer (the checks of `hargent health`), else `503` with what failed |

Errors use one envelope: `{"error": {"code": "thread_busy", "message": "...", "details": {...}}}`.

---

## 15. UI

### 15.1 `hargent-react`

The client the chat app is built on, published to npm (built to `dist/`, types included).

- `HargentClient(baseUrl = "")`: the API (sign-in and setup, agents, threads, messages, runs, inbox answers,
  connections to per-user MCP servers, schedules, shared chats) over the session cookie, with the
  `x-csrf-token` header from the `hargent_csrf` cookie; failures are `HargentApiError` (`status`, `code`,
  `message`, `details`).
- `subscribeThread(url, onEvent, onStatus)`: the thread's SSE stream from a `seq`; the browser reconnects with
  `Last-Event-ID`, so the stream resumes after the last event received.
- Store: `fromHistory` builds a `ThreadState` from the history, the pending inbox items, the feedback and the
  todos; `reduce(state, event)` applies each event (messages and reasoning, tool calls and results, inbox
  items, todos, subagents, usage, run status); `pendingFor(state, toolCallId)` is the inbox item waiting on a
  tool call.
- `useHargentThread(client, threadId)`: loads the thread and follows its stream; returns `state`, the stream's
  `connection` and `send`, `cancel`, `answer`, `cancelInbox`, `regenerate`, `edit`, `rate`.
- `useHargentRuntime(state, { onSend, onCancel, onRegenerate })`: an assistant-ui `useExternalStoreRuntime`
  over the state. Answers carry text, reasoning and tool-call parts; each turn's todos and usage are in
  `message.metadata.custom` (`TurnInfo`).
- The chat app renders on top of it: tool calls grouped per turn with their approvals (approve, edit, reject,
  allow for the thread), subagents with their own tool calls, the todo list, questions answered from the
  message box, MCP connect cards, markdown with code highlighting.

### 15.2 Apps

- **Chat app**: agent picker, threads, chat, inbox page, share button (top right of a chat), shared chat page (read-only), *Scheduled* (in the sidebar: list, form with presets or a custom cron and the next times, a schedule's page with its recent runs; scheduled chats have a clock icon), settings: connections (MCP sign-ins and API keys) and shared links for every user, admin sections for admins.
- **Admin console**: agents (spec editor + test chat), MCP servers (add, test, tools, approval rules), skills (editor, upload, Git sync), plugins catalog, models, users/groups/roles/ACL, API keys, schedules, audit log, usage.
- **Embed widget** (`hargent-embed`): `<script src=".../embed.js" data-agent="..." data-mode="bubble|dock">` → shadow-DOM mount, token from host page callback.

---

## 16. Configuration

Three places, each with one purpose:

| Where | What | Changes |
|---|---|---|
| **Environment variables** (`.env` in development, Docker/Kubernetes secrets in production) | Where Hargent runs and secrets | Per environment |
| **`hargent.yaml`** (optional, can be versioned in git) | How Hargent behaves: built-in providers and their options, models, MCP servers, approval defaults | Rarely; same across environments |
| **Admin UI** (database) | Agents, MCP servers, skills, plugins, users, ACL, models added at run time | Any time |
| **Code** (`Hargent(...)`) | Custom implementations and custom LangGraph agents (17) | With your releases |

Precedence for the same setting: code > environment variables > `hargent.yaml` > defaults. Resources defined in `hargent.yaml` appear read-only in the admin UI ("managed by file"). A basic deployment needs only a `.env`.

```bash
# .env
HARGENT_ENV=production
HARGENT_PUBLIC_URL=https://agents.example.com
HARGENT_DATABASE_URL=postgresql://hargent:***@postgres:5432/hargent
HARGENT_REDIS_URL=redis://redis:6379/0
HARGENT_EXECUTOR=worker                    # runs in `hargent worker` processes (18)
HARGENT_SECRET_KEY=***                     # required with Postgres or workers (13.2)
HARGENT_LOG_LEVEL=info
OTEL_EXPORTER_OTLP_ENDPOINT=http://symod:8338    # traces of runs, to any OTLP backend (19.1)
OIDC_CLIENT_SECRET=***
LITELLM_API_KEY=***
```

```yaml
# hargent.yaml — secrets referenced by name
login:
  - provider: oidc
    options: {issuer: https://login.example.com, client_id: hargent, client_secret: ${OIDC_CLIENT_SECRET},
              role_claim: roles, admin_role: hargent-admin}
session: {access_ttl: 15m, refresh_ttl: 30d}
api_keys: {enabled: true}
service_tokens:                           # optional, service-to-service
  - {provider: jwt, options: {issuer: https://login.example.com, audience: hargent-api}}
executor: {provider: worker, concurrency: 10, in_api: false}
sandbox: {provider: docker, image: hargent/sandbox:latest}
models:
  - {name: default, type: openai_compatible, base_url: http://litellm:4000, api_key: ${LITELLM_API_KEY},
     models: [{key: gpt-4.1, title: GPT-4.1}, {key: claude-sonnet, title: Claude Sonnet}]}
mcp_servers:
  - {name: gitlab, transport: http, url: https://gitlab.example.com/mcp, auth_type: oauth}
skill_folders: [./skills]                 # folders of skills loaded at start (read-only in the admin console)
plugins: {catalogs: [https://github.com/example/hargent-plugins]}
chat: {show_usage: [tokens, cost], mermaid: true}   # usage shown on hover (default []); agents told about diagrams
```

`chat` sets what users see in the chat: `show_usage` lists what each answer shows on hover (`tokens`, `cost`;
default `[]`, nothing); `HARGENT_CHAT_SHOW_USAGE=tokens,cost` or `Hargent(chat=ChatSettings(...))` set the same.
`mermaid` (default `true`) adds a line to the system prompt of `Agent` agents saying the chat draws Mermaid
diagrams.
Admins see usage totals in the admin console whatever the setting.

LangGraph agents are declared in code (`Hargent(agents=[LangGraphAgent(...)])`, see 17).

Storage and execution settings:

| Setting | Values | Default |
|---|---|---|
| `HARGENT_DATABASE_URL` | `postgresql://user:pass@host/db` (Postgres, through psycopg) or `sqlite+aiosqlite:///…` | SQLite file in the data folder |
| `HARGENT_REDIS_URL` | `redis://host:6379/0` (`rediss://` for TLS); used with `worker` | none |
| `HARGENT_REDIS_PREFIX` | prefix of every Redis key and channel (several Hargents can share a Redis) | `hargent` |
| `HARGENT_EXECUTOR` | `local` (runs inside the API process) or `worker` (runs in `hargent worker` processes) | `local` |
| `HARGENT_WORKER_CONCURRENCY` | runs one worker process executes at once | `10` |
| `HARGENT_WORKER_IN_API` | with `worker`: the API process also runs a worker | `false` |
| `HARGENT_WORKER_DRAIN_S` | on shutdown, how long a worker waits for its runs to end before handing them back | `30` |
| `HARGENT_SCHEDULER_IN_API` | with `worker`: the API processes run the scheduler (one at a time) instead of `hargent scheduler`; with `local` it always runs in the API process | unset |
| `HARGENT_SCHEDULES_ENABLED` | users' schedules (`schedules.enabled` in `hargent.yaml`) | `true` |
| `HARGENT_SCHEDULES_PER_USER` | schedules one user can have | `20` |
| `HARGENT_SCHEDULES_MIN_INTERVAL_S` | a cron firing more often is refused | `300` |
| `HARGENT_EVENT_RETENTION_RUNS` | each thread keeps the events of its last runs (older ones are deleted daily; the history stays) | `20` |

Tool settings:

| Setting | Values | Default |
|---|---|---|
| `HARGENT_TOOLSETS_THRESHOLD_TOKENS` | with an agent's `toolsets: auto`, its MCP tools are loaded when needed once their definitions take more (estimated as characters / 4) | `5000` |

Security settings (see 19.3):

| Setting | Values | Default |
|---|---|---|
| `HARGENT_CORS_ORIGINS` | origins of front ends on another domain that may call the API with cookies (comma-separated) | none |
| `HARGENT_RATE_LIMIT_MESSAGES` | message sends per user per minute (`0`: no limit) | `30` |
| `HARGENT_RATE_LIMIT_LOGINS` | password sign-in attempts per email and client IP per minute, and `/setup` attempts per client IP (`0`: no limit) | `5` |
| `HARGENT_PRIVATE_HOSTS` | host names that MCP servers and model providers added in the admin console may use at private addresses (comma-separated, globs allowed) | none |
| `HARGENT_MCP_ALLOWED_HOSTS` | hosts MCP servers added in the admin console may use (comma-separated, globs allowed) | any |

`postgresql://`, `postgres://` and `postgresql+psycopg://` are accepted; another driver (`postgresql+asyncpg://`)
stops startup with the URL to use. Optional extras: `hargent[postgres]` (psycopg, psycopg-pool,
`langgraph-checkpoint-postgres`) and `hargent[redis]`; the Docker image installs both.

---

## 17. Developer experience

```python
# main.py — minimal
from hargent import Hargent, Agent, McpServer
from hargent.tools import mcp_tools

app = Hargent(
    mcp_servers=[McpServer(name="tickets", url="http://localhost:9000/mcp")],
    agents=[Agent(name="assistant", model="openai:gpt-4.1",
                  instructions="Help the team.", tools=[mcp_tools("tickets")],
                  skills=[{"name": "release-notes"}])],
    skill_folders=["./skills"],
).app
```

```python
# custom layers
from hargent import Hargent, LangGraphAgent
from hargent.interfaces import LoginMethod, ExternalIdentity

class CorpSSO(LoginMethod):
    name = "corp-sso"
    kind = "redirect"
    def routes(self): ...
    async def complete(self, request) -> ExternalIdentity: ...

def build_claims(deps):                    # called once per agent version: tools, models, middleware
    return make_claims_graph(tools=deps.tools)

app = Hargent(
    config="hargent.yaml",
    login=[CorpSSO()],
    agents=[LangGraphAgent(name="claims", graph=build_claims)],
).app

@app.get("/api/custom/health-report")      # custom routes live next to Hargent's
async def report(): ...
```

CLI: `hargent init`, `hargent dev` (SQLite, in-process executor, UI with hot reload), `hargent serve`, `hargent worker`, `hargent scheduler`, `hargent db upgrade`, `hargent admin create-user`, `hargent catalog sync`.

Custom image:

```dockerfile
FROM hargent/hargent:0.1
COPY pyproject.toml uv.lock ./
RUN uv pip install --system .          # your package: graphs, custom implementations, tools
COPY main.py hargent.yaml /app/        # main.py builds Hargent(...) with your code
CMD ["hargent", "serve", "--app", "main:app"]
```

Deployment values and secrets come from environment variables at run time.

---

## 18. Deployment

| Mode | Components |
|---|---|
| **Local** (`hargent dev` or `deploy/compose/sqlite`) | 1 container: API + UI + in-process executor + SQLite; optional Docker sandbox |
| **Standard** (`deploy/compose/workers-scheduler`) | `api` (API + UI), `worker` (2 replicas), `scheduler`, `postgres`, `redis`; optional `sandbox-runner`, `litellm` and an OTLP backend |
| **Kubernetes** (Helm, `deploy/helm/hargent`) | API (HPA on CPU), workers (HPA on CPU, or KEDA on the Redis queue length), scheduler (1 replica), external Postgres/Redis, sandboxes as Kubernetes pods (`kubernetes` sandbox provider) |

**Docker Compose**: `deploy/compose/` has one folder per combination of executor, database and processes (table below), each a `compose.yml` and a `.env.example`: `sqlite`, `postgres`, `postgres-redis`, `workers`, `workers-scheduler`. They run the published image `ghcr.io/dyeto/hargent` at a fixed version (`HARGENT_VERSION`, checked against the release tag), with no configuration file: models, MCP servers and agents are added in Settings, or a commented volume mounts a `hargent.yaml`.

**Helm chart**: Deployments `api`, `worker` and `scheduler` (`scheduler.enabled=false` sets `HARGENT_SCHEDULER_IN_API=true` on the API instead); a `hargent db upgrade` Job as a pre-install and pre-upgrade hook, with pods on `HARGENT_AUTO_MIGRATE=false`; `existingSecret` given to every pod as environment variables (`HARGENT_SECRET_KEY`, `HARGENT_DATABASE_URL`, `HARGENT_REDIS_URL`, provider keys); `hargent.yaml` as a ConfigMap (`config`, or `existingConfigMap`); Service and Ingress; `HARGENT_ENV=production`. Probes: `/readyz` (readiness) and `/healthz` (liveness) for the API, `hargent health` as an exec probe for workers and the scheduler. Worker pods get `terminationGracePeriodSeconds` 45, longer than `HARGENT_WORKER_DRAIN_S`. The KEDA `ScaledObject` scales workers on `{prefix}:runs`, reading the Redis address from the Secret. Pods run as uid 1000 without privilege escalation.

**`hargent health`**: exits 0 when the database answers, and Redis too with `worker`; 1 otherwise, with the reason on stderr. Compose and Helm use it to check workers and the scheduler.

**Sandbox runner**: a separate service owns the Docker socket and exposes a small authenticated API (create, exec, upload, download, destroy) to workers. Workers never mount the Docker socket. Sandboxes run with no network by default, resource limits, a read-only root filesystem and a per-thread workspace volume. The runner can use a hardened runtime (gVisor) when available.

Startup checks: migrations applied (auto-run unless `HARGENT_AUTO_MIGRATE=false`; then pending migrations stop startup; with several processes starting together, a Postgres advisory lock lets one migrate), secret key present (required with Postgres or workers, otherwise a warning when generated), the combination of backend settings (below), auth configured (or first-run setup, 13.2), every agent's model can be built.

**Combinations**

| Setup | `HARGENT_EXECUTOR` | Database | Redis | API processes | Workers | Scheduler |
|---|---|---|---|---|---|---|
| Development, trying Hargent (`hargent dev`, `deploy/compose/sqlite`) | `local` | SQLite | no | 1 | none: runs in the API | in the API |
| One server on Postgres (`deploy/compose/postgres`) | `local` | Postgres | no | 1 | none: runs in the API | in the API |
| One container that can grow (`deploy/compose/postgres-redis`) | `worker` + `HARGENT_WORKER_IN_API=true` + `HARGENT_SCHEDULER_IN_API=true` | Postgres | yes | 1 or more | in each API process, more with `hargent worker` | in the API processes (one at a time) |
| One API process and workers (`deploy/compose/workers`) | `worker` + `HARGENT_SCHEDULER_IN_API=true` | Postgres | yes | 1 | `hargent worker`, as many as the load needs | in the API process |
| Production (`deploy/compose/workers-scheduler`, Helm) | `worker` | Postgres | yes | 1, or 2+ for no downtime and many users | `hargent worker`, as many as the load needs | `hargent scheduler` (1, or 2 for a quick takeover) |

Rules, checked at startup:
- **`local`**: the API process runs the runs itself, so there is **one API process**: it marks runs left `pending` or `running` failed when it starts, and the stop button reaches the runs of that process. `local` uses SQLite or Postgres and not Redis: with `HARGENT_REDIS_URL` set, the log warns that Redis is not used.
- **`worker`**: runs go through the Redis queue and are claimed in the database, so any number of API processes and workers share them. It requires Postgres and Redis.
- **`HARGENT_WORKER_IN_API=true`**: only with `worker`; the API process also runs a worker, which takes runs from the same queue as separate workers.
- **`HARGENT_WORKER_CONCURRENCY`**: runs at once in each worker, separate or inside an API process. Two workers at 10 run up to 20 runs together.
- `hargent worker` needs `worker`: with `local` there is no queue to take runs from.
- **`HARGENT_SCHEDULER_IN_API`**: with `local` the scheduler always runs in the API process (`false` is refused, and so is `hargent scheduler`); with `worker` it runs in `hargent scheduler` unless set to `true`. The leader lock lets one process at a time run it (8.4).

**Processes**: `hargent serve --app main:app` serves the API and UI; with `worker` it submits runs to Redis and runs none itself (unless `HARGENT_WORKER_IN_API=true`). `hargent worker --app main:app [--concurrency N]` builds the same `Hargent(...)` (same code agents and graphs) and runs runs without serving HTTP; `SIGTERM` drains it (8.3). In compose, workers get a `stop_grace_period` longer than `HARGENT_WORKER_DRAIN_S`. `hargent scheduler --app main:app` builds it too and runs the scheduler (8.4); `deploy/compose/workers-scheduler` runs it as the `hargent-scheduler` service; `deploy/compose/workers` runs it in the API process (`HARGENT_SCHEDULER_IN_API=true`).

**Admin changes reach every process.** Agents, MCP servers, model providers, skills, plugins and agent additions live in each process's memory. After each successful admin change, the process that made it increments `config_version` (`system_values`) and publishes it on `{prefix}:config`; every process that sees a newer version reloads that configuration from the database (removed entries disappear). Workers check the version before each run and every process checks it after reconnecting to Redis, so a missed message never leaves a process on an old configuration.

**Test services**: `deploy/compose.test.yml` runs Postgres and Redis only, on `127.0.0.1:55432` and `127.0.0.1:56379`, without volumes, for the tests and local development (19.4).

---

## 19. Cross-cutting

### 19.1 Observability
- **Traces of runs**: each run is a trace of its graph steps, model calls (model, messages, token counts) and
  tool calls (name, arguments, result), MCP tools included, from OpenInference's LangChain instrumentor
  (`openinference-instrumentation-langchain`) on the standard OpenTelemetry SDK. Backends that read OpenInference
  show them natively: Symod, Phoenix, Langfuse; any OTLP backend stores them.
- **Sessions**: LangGraph gives tracers the run's `thread_id` (the chat's id) as metadata, recorded as
  `session.id`: a chat's runs are one session.
- **One trace per turn**: a user message and everything it leads to (resumes after an approval or a Connect
  card, a call allowed for the chat, a run taken over by another worker) are one trace. The first time a run
  streams, Hargent gives the graph a LangChain `run_id` of its own, reads that root span from the LangChain
  instrumentor and stores its W3C `traceparent` as `Run.trace_context`; a resumed run takes its parent's.
  Later parts make it the current context before `astream`, so their root span is a child of the first one
  (the waits show as gaps). Without the LangChain OpenInference instrumentor, `trace_context` stays empty.
- **`Telemetry`** (6.2): `Hargent(telemetry=...)` takes an implementation; `Hargent.start()` calls its
  `register()` in every process (API, worker, scheduler), `Hargent.stop()` its `flush()`. An app can pass its
  own, for example one calling `symod.register()`.
- **Default, `OtlpTelemetry`** (`hargent/telemetry.py`, extra `hargent[otel]`, in the Docker image): with
  `OTEL_EXPORTER_OTLP_ENDPOINT` (or `OTEL_EXPORTER_OTLP_TRACES_ENDPOINT`) set, a tracer provider with a batch
  OTLP/HTTP exporter, made the global one, then every installed OpenInference instrumentor (its
  `openinference_instrumentor` entry point). A global tracer provider the app already set is kept, with the
  instrumentors turned on for it. Set up once per process; configured with the standard `OTEL_*` variables
  (`OTEL_EXPORTER_OTLP_HEADERS`, `OTEL_SERVICE_NAME`, `OTEL_TRACES_SAMPLER`...).
- Provider instrumentors (`openinference-instrumentation-openai`, `-anthropic`) installed next to it add the
  provider's own span under each model call; Symod handles the two spans of one call, other backends may count
  it twice.
- **Content**: messages, arguments and results are in the spans; OpenInference's `OPENINFERENCE_HIDE_INPUTS`,
  `OPENINFERENCE_HIDE_OUTPUTS` and related variables leave them out.
- FastAPI's own request spans are off (`FastAPI(telemetry={"tracing": False})`): a trace is a run, the same with
  the local executor and workers.

### 19.2 Audit
- `AuditMiddleware` + admin services write `AuditRecord`s (who, what, which resource, outcome).
- Sinks: database (default, queryable in admin), stdout JSON, OTLP logs; several sinks can be chained.

### 19.3 Security
- Secrets sealed with `SecretBox` (local AES-GCM key by default; KMS/Vault providers); masked previews in API responses; sending a masked value on update keeps the stored secret.
- MCP hardening from 11.1. URLs an admin typed go through a safe HTTP client (`hargent.net.AddressGuard`): MCP servers added in the admin console or by a plugin (connections, tool lists, OAuth discovery and token calls) and the *Test* of model providers added there. It resolves the host, refuses loopback, private, link-local (the cloud metadata address `169.254.169.254`), reserved and multicast addresses, and connects to the address it checked; redirects are checked the same way. `HARGENT_PRIVATE_HOSTS` lists host names that may resolve to private addresses (an internal MCP server, a Compose service); in development this machine is allowed too. A refused address fails like an unreachable server, with the reason in the logs. Servers and providers from code or `hargent.yaml` are trusted. The admin URL check (`https`, `HARGENT_MCP_ALLOWED_HOSTS`) reads the URL; the safe client checks where it resolves.
- Sandbox: no network by default, CPU/memory/time limits, per-thread workspace.
- CSRF protection for cookie sessions. CORS: `HARGENT_CORS_ORIGINS` (or `cors_origins` in `hargent.yaml`) lists the origins of front ends on another domain that may call the API with cookies; none by default, since the UI is served by the same origin.
- Rate limits: message sends (new chat with a message, new run, edit, regenerate) per user, `HARGENT_RATE_LIMIT_MESSAGES` a minute (30); password sign-in attempts per email and client IP, and `/setup` attempts per client IP, `HARGENT_RATE_LIMIT_LOGINS` a minute (5). Over the limit: `429`, code `rate_limited`, with `Retry-After`. A fixed one-minute window, counted in memory with `local` and in Redis (`INCR` with expiry) with `worker`, so every process shares the count; `0` turns a limit off.
- Prompt-injection posture: tool approvals for write/destructive tools by default; tool results marked as untrusted in instructions.

### 19.4 Testing
- **Contract suites** for every interface (repositories on SQLite and Postgres, EventBus in-process and Redis, executors local and worker, checkpoints in memory, SQLite and Postgres, token store, sandbox), in `hargent.testing.contracts`.
- **Backends**: the suite runs on SQLite by default. With `HARGENT_TEST_DATABASE_URL` and `HARGENT_TEST_REDIS_URL` set (`docker compose -f deploy/compose.test.yml up -d --wait`), the whole suite runs on Postgres + Redis with the worker executor and a second worker process, plus the worker tests (a worker killed mid-run, shutdown hand-back, cancel, streams and admin changes across processes).
- **Fake chat model** with scripted messages and tool calls (`hargent.testing.FakeChatModel`) for deterministic runtime tests.
- **CI** (`.github/workflows/ci.yml`, every pull request and push to `main`): ruff, the suite on SQLite and on Postgres + Redis (`deploy/compose.test.yml`), the UI's typecheck, vitest and build, and the Docker build. **Release** (`release.yml`, a `v*` tag matching `pyproject.toml`, the chart's `appVersion` and `deploy/compose`): the wheel and sdist with the chat UI built in, to PyPI by trusted publishing; `ghcr.io/dyeto/hargent:<version>`, `:<major.minor>` and `:latest` for linux/amd64 and arm64; `hargent-react` (built to `dist/`, its own version) to npm by trusted publishing with provenance, when its version is not on npm yet; a GitHub release with generated notes.
- **Mock MCP servers** (in-process FastMCP) for tool, OAuth and approval flows.
- API tests per surface; AG-UI adapter checked against AG-UI conformance fixtures; LangGraph compat checked with the official SDK client.
- UI: component tests + Playwright end-to-end against `hargent dev` with the fake model.
- Benchmark suite: fixed tasks, mock MCP backends, LLM judge — tracks quality, cost and latency across releases.
