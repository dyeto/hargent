# Hargent: next steps (by priority)

Built so far: local login + setup (CSRF, setup token), threads and runs (one active per thread, cancel, title, upgrade endpoint), event log with SSE stream and replay, inbox approvals (approve/edit/reject/respond), deepagents runtime with ModelSelect, MCP over HTTP (app scope, persistent pool with idle timeout, include/exclude), named model providers, chat UI, examples (OpenRouter, Ubenia), 23 e2e tests.

## 0. Cleanup: comments and sidebar polling
- Remove the 44 `(ARCHITECTURE x.y)` references from docstrings and comments (43 files: src, tests, ui)
- Where the reference was the only explanation, write one short line saying what the code does and why
- Rule from then on: code comments never point to design docs; the docs may link to code paths
- Sidebar without polling: remove the 5 s thread-list timer in `Chat.tsx`; refresh the list on create/delete and on
  `thread.updated` / `run.*` events pushed to the open thread (title and "needs approval" dot)
- Done when: `grep -rn ARCHITECTURE src/hargent tests ui/packages/react/src ui/apps/chat/src` returns nothing, no thread-list polling,
  tests and lint green

## 1. Tool sources, and running without code (5.2, 6.1, 6.2, 11, 16, 18)
- Tool sources: servers declared in `Hargent(mcp_servers=[...])` with required, unique names; `mcp_tools`,
  `code_tools` (+ `native_tools`, `client_tools`) as the items of `Agent.tools`, anything else fails at startup;
  `mcp(url)` removed; `ToolProvider` over all sources with a `ToolInfo` catalog; examples and README updated
- `builtin_tools` agent option (`todos`, `files`: true | false | list) enforced by ToolFilter; `task` tool from
  `subagents`; startup checks (skills need file reads, duplicate tool names); approval rules `code:` and `builtin:`
- `config/` loader for `hargent.yaml`: models, MCP servers, agents (AgentSpec 5.2), login, approval defaults
- `${ENV}` expansion for secrets; precedence code > env > yaml > defaults; unknown/duplicate names fail at startup
- `deploy/Dockerfile` (UI built in, `/data` volume) and `docker-compose.yml` profile `lite` (SQLite)
- Support sse and stdio MCP transports (pool + yaml) (11.1)
- CLI: `hargent init`, `hargent db upgrade`, `hargent admin create-user` (17)
- Startup checks and warning when the secret key is auto-generated (13.2, 18)
- Done when: `docker compose up` + a yaml file gives a working chat with an MCP server and a real model

## 2. Chat UX (15)
- Tool calls: consecutive calls grouped in one collapsible block; live header ("Creating ticket…" + spinner),
  then summary ("Used 3 tools"); one line per tool, click for arguments and result
- Fixed tool icon, status as a separate indicator (spinner, check, error); spinner as soon as the run is active
  and the tool has no result (not only after `tool.started`); approval card stays visible when collapsed
- Readable tool names: MCP `title`, else a cleaned-up name; server as a small label (backend sends tool display info)
- Reasoning: collapsible "Thinking…" block with duration; pass reasoning through for OpenAI-compatible endpoints
- "Working" indicator before the first token
- URL per conversation (`/c/<thread id>`): reload keeps the thread, links are shareable
- Markdown: typography plugin, GFM tables, code highlighting + copy button
- Scroll-to-bottom button; inline errors with Retry; "Reconnecting…" when the stream drops
- Message actions: copy, regenerate (`POST /threads/{id}/regenerate`: rerun from the previous checkpoint),
  thumbs up/down (with the feedback API on the server)
- Sidebar: date groups, inline rename (rename API), search, archive, collapsible, mobile layout; text-only thread rows (no
  icon), actions (rename, archive, delete) in a "…" menu shown on hover
- Generated titles: one model call with the first user message only (cut to ~1000 chars), started with the run,
  thread's model, max 60 chars, `thread.updated` event; first line of the message as fallback
- New conversation: agent picker with descriptions, suggested prompts; inbox badge; user menu
- Done when: a 10-tool answer takes one line collapsed, and a browser check covers each item

## 3. Custom LangGraph agents (6.3, 7.3, 17)
- `LangGraphAgent(name=..., graph=build)` + `LangGraphRuntime`; `build(deps)` is called once per agent version,
  nodes get the RunContext at run time
- `LangGraphDeps`: tools with approvals (MCP auth and audit when steps 6 and 10 land), default model, Hargent
  middleware for `create_agent`, the run's model; questions from the graph answered in the chat
- Example in `examples/`: a hand-written LangGraph graph with an approval and a question interrupt
- Done when: a custom graph runs in the chat with streaming and inbox, like built-in agents

## 4. Admin console (5.3, 14.2, 15)
- DB tables + repos: Agent/AgentVersion, McpServer, ModelProviderConfig; `SecretBox` for API keys (19.3)
- `/api/admin` CRUD + "Test & discover" for MCP servers and models; agent publish → thread "Use latest version"
- Registry reads DB agents next to code agents; graph cache invalidated on version change
- Admin pages in the chat app (Settings, `/settings`, from the user menu): models, MCP servers (tools + approval
  rules), agents, users (list, create, change role, disable); resources from code or `hargent.yaml` read-only,
  database entries with the same name refused
- MCP user-input hardening: http/sse only, https outside localhost, domain allow-list (11.1)
- Chat UI: "Use latest version" button on threads (the upgrade endpoint exists)
- Done when: an admin adds an MCP server and an agent from the UI, without restart

## 5. Agent features (5.2, 7.3, 8.2, 10)
- Large tool results: deepagents' offload to a file, limit from the agent's `context.large_result_tokens` (server
  default `HARGENT_LARGE_RESULT_TOKENS`); LangGraph agents get it through `LangGraphDeps`
- Usage: `run_usage` table, one row per run and model (input, output, cache read, cache write and reasoning tokens,
  cost); `usage.updated` event; admin totals per user, agent or model
- AgentSpec: subagents (+ `subagent.*` events), `limits` (`max_steps`, `timeout_s`, server defaults, readable
  message in the chat), `ask_user` questions (`question` inbox items in the UI)
- Inbox expiry: `expires_at` on pending items, `inbox.expired` event, the run resumes as rejected
- Done: per-thread model picker (`model_override` API + UI) limited to the agent's `allowed_models` (AgentSpec
  field; empty = no picker; the API rejects other models)
- Chat UI: todos display (`write_todos`); send `state.files` and `state.updated` events (9.2)
- Chat UI: Mermaid diagrams (drawn once the block is complete, code toggle, loaded on first use) and math (KaTeX);
  JSON highlighting for tool arguments and results
- Chat UI: copy on user messages; edit a user message: the conversation restarts from it and later messages are
  removed (confirmation for an older message; disabled during a run or with pending inbox items)
- Chat UI: usage tooltip on agent messages, shown per `chat.show_usage` (`[tokens, cost]`, default `[]`; yaml,
  `HARGENT_CHAT_SHOW_USAGE`, code): answers carry only the usage it allows, `/api/v1/config` returns it; Usage page
  in Settings
- Code splitting: Settings pages, Mermaid and KaTeX loaded on first use
- Settings: generated password in the new-user form (copy button, can be typed instead); Created column in Users
- Keyboard shortcuts: new chat, search chats, stop the run, focus the message box
- Done when: an agent with subagents and `ask_user` runs end to end with its usage recorded, a Mermaid diagram
  renders, and a user switches the thread's model within `allowed_models`

## 6. Per-user MCP connections and OAuth (11.2, 11.4)
- Only admins add MCP servers. A server is per-user when the admin sets `auth_type: oauth` or `auth_type: api_key`
  (`api_key: {header, scheme, help_url}`, with a link to where users get one); other servers stay shared
- Connect card: the first tool call to a per-user server without a connection pauses the run (`mcp_auth` inbox
  item); the user signs in with OAuth in a popup or pastes their key, and the run resumes
- OAuth: discovery with the MCP SDK helpers, `/auth/mcp/callback`; the client registration is made once per server
  and kept, encrypted (`McpOAuthClient`)
- Storage: `McpCredential`, one row per user and server (OAuth tokens or the key, encrypted; a refresh rewrites
  the row); `OAuthFlow`, one short-lived row per sign-in in progress (state, PKCE verifier)
- User-scope connections (pool keys and `ConnectionScope` exist): every call runs as the user
- Connections in Settings, for every user; the only section non-admins see (`GET /me/connections`,
  `PUT /me/mcp/{server}/key`, disconnect); a rejected token or key shows the Connect card again
- Pool hardening: max concurrent connects, circuit breaker, `tools/list_changed` (11.2, 11.5)
- Approvals: "allow for this thread" (11.5)
- Plugins and their catalog are step 8
- Done when: a user connects their own Jira account from the chat and the agent works with their tickets

## 7. Identity and access (13.1, 13.3, 5.4)
- OIDC login (authorization code + PKCE), configured in `hargent.yaml` or env and shown read-only in Settings; the
  login page lists the enabled methods; dev-only `none` mode
- First OIDC sign-in creates a regular user (not admin); an existing local account with the same email is linked
  only when the identity provider marks the email verified (`email_verified`), otherwise the sign-in is refused
- `hargent demo-idp`: a fake OIDC provider (with token exchange) for tests and local trial
- Groups, created by hand in Settings → Groups (members are users); Settings → Users shows each user's groups
- Agent access: *Everyone* (default) or *Only* chosen groups and users; admins can use every agent; roles only say
  who is an admin
- Share links: *Share* (top right of an open chat, and in the thread's "…" menu) creates a link to a read-only
  snapshot of the chat as it is; *Update* includes newer messages, *Delete* stops access; anyone signed in can open
  a link (`HARGENT_PUBLIC_SHARE=true`: anyone with it); Settings → Shared links lists the user's links
- `PolicyProvider.filter` on every list endpoint (agents)
- Local accounts: users change their own password in Settings → Account, and a password set by an admin must be
  changed at first sign-in
- MCP on-behalf-of (`auth_type: obo`, 11.4): OIDC keeps the user's IdP tokens (`IdentityToken`, encrypted); a call
  to the server exchanges them for a downstream token (token exchange), so users of an OBO server never see a
  Connect card
- Done when: a user signs in with OIDC, sees only the agents they may use, opens a chat shared by link, and an OBO
  MCP server runs as the signed-in user

## 8. Skills and plugins (12)
- Skills (Agent Skills format) from the admin editor, zip upload, Git import with *Sync*, `skill_folders`, plugins;
  stored in the database; Settings → Skills
- Agents list skills (`skills: [{name, always_apply}]`, agent form *Skills* tab); `SkillProvider` → read-only
  `/skills/` → deepagents `SkillsMiddleware`; LangGraph agents get `deps.skills`, included in `deps.middleware`
- `/` in the message box chooses a skill: its `SKILL.md` joins the conversation before the message
- Plugins in the `.hargent-plugin` (or `.claude-plugin`) format from catalogs (`marketplace.json`): install, update,
  disable, uninstall; Settings → Plugins
- Plan: docs/prompts/step-8-skills-and-plugins.md
- Done when: an admin imports a skill from Git, adds it to an agent, and the agent uses it in a chat; an admin
  installs a plugin from the catalog and its MCP servers and skills are ready to add to agents

## 9. Production backends (8.3, 9.3, 18)
- Postgres repositories + checkpoints, Redis EventBus (Streams), `WorkerExecutor` (leases, heartbeat, reaper)
- Compose profile `standard`; contract suites in `hargent.testing` shared by memory and Redis/Postgres
- Scheduler + schedules (8.4), event retention (9.3), Helm chart (18)
- Scheduled Git sync of skills (with the scheduler)
- Per-user push stream for list-level events (new thread, title, status, new inbox item) so background and
  scheduled runs update the sidebar and inbox; add it to ARCHITECTURE.md 14.1 first
- Done when: the same e2e suite passes on Postgres + Redis with two workers, and a scheduled run shows in the sidebar
- In two parts, each with its own plan and pull request:
  - 9a: Postgres, Redis EventBus, `WorkerExecutor`, contract suites, compose profile `standard`; plan:
    docs/prompts/step-9a-postgres-redis-workers.md
  - 9b: scheduler and schedules, scheduled Git sync, the per-user stream, event retention, Helm chart; plan:
    docs/prompts/step-9b-scheduler-live-lists.md

## 10. Toolsets: tools loaded when needed (5.2, 6.1, 11)
- First, compare this design with how other platforms give agents many tools (ChatGPT apps and connectors,
  Claude's tool search, LangChain tool selection, others) and adjust it before the plan
- An agent with many tools (MCP tool definitions above `HARGENT_TOOLSETS_THRESHOLD_TOKENS`, 5000) gets a
  *Toolsets* list in its prompt instead of every tool: one line per MCP server (name and description), and the
  built-in tools; `toolsets: auto | on | off` per agent; `always_load` pins a few tools
- `load_toolset(toolset, tools?, page?)`: loads a small toolset whole; lists a large one by page (names and
  short descriptions) and loads the `tools` named; from the next model call on, Hargent sends the loaded tools
  with their schemas, as real tools, for the rest of the chat
- An agent at or below the threshold gets all its tools directly, as now
- The tools sent are worked out at each model call, not when the agent's graph is built: a per-user server's
  tools appear once a user connects, without a restart; its tool list is stored, so a restart or the last user
  disconnecting keeps it, and a user without a connection gets the Connect card
- Toolset descriptions: the admin's, else the MCP server's `instructions`, else its title
- Done when: an agent with 10 servers of 50 tools answers with one server's tools after `load_toolset`, its
  prompt holding only the toolsets list; Gmail's tools work right after connecting, without a restart
- Plan: docs/prompts/step-10-toolsets.md

## 11. Telemetry: traces of runs over OpenTelemetry (19.1)
- With `OTEL_EXPORTER_OTLP_ENDPOINT` set, each run is a trace of its graph steps, model calls and tool calls,
  from OpenInference's LangChain instrumentor on the OpenTelemetry SDK; a chat's runs are one session
- Optional extra `hargent[otel]` (in the Docker image); other installed OpenInference instrumentors are turned on
  too; an app's own tracer provider is kept
- `Telemetry` interface (`register()`, `flush()`) passed as `Hargent(telemetry=...)`, for example one calling
  `symod.register()`; the OTLP setup above is the default
- Done when: a chat with a tool call shows in Symod as a trace, and its runs as one session
- Plan: docs/prompts/step-11-telemetry.md

## 12. One trace per turn (19.1)
- A user message and everything it leads to (resumes after an approval or a Connect card, a call allowed for
  the chat, a run taken over by another worker) are one trace: the first root span is stored on the run as a
  `traceparent`, and the later parts start under it
- Done when: a chat with an approval shows in Symod as one trace, with a gap where it waited
- Plan: docs/prompts/step-12-run-traces.md

## 13. Hardening and release basics (13.1, 13.3, 19.3, 19.4)
- CORS allow-list (`HARGENT_CORS_ORIGINS`); rate limits on message sends and password sign-ins (`429` with
  `Retry-After`, counted in Redis with workers); a safe HTTP client for the MCP servers and model providers
  added in the admin console (no private addresses unless listed in `HARGENT_PRIVATE_HOSTS`); `/readyz`
- In-app confirmations; a new password ends the other sessions; a group in an agent's access cannot be deleted;
  the Share dialog warns about tool results; a chat whose agent is gone turns off its message box; sending waits
  for the agent list; OBO and OAuth *Scopes* hints
- CI on every pull request (lint, tests on SQLite and on Postgres + Redis, UI, Docker build); a version tag
  publishes PyPI, `@hargent/react` on npm, `ghcr.io/dyeto/hargent` and a GitHub release; version 0.1.0
- Done when: the checks run on every pull request and a `v0.1.0` tag publishes the three packages
- Plan: docs/prompts/step-13-hardening-and-release.md

## 14. Then
- Infrastructure spans (FastAPI's own request spans, off in step 11; httpx, SQLAlchemy, Redis instrumentors) and
  metrics with `/metrics` (19.1)
- A run's trace under the request that started it, once request spans come
- LDAP and SAML login (13.1)
- API keys + JWT sessions, `ServiceTokenVerifier` for external service tokens (13.1), sandbox runner (7.2, 18), AG-UI and LangGraph compat (14.3)
- Audit sinks + AuditMiddleware (19.2)
- Files/attachments (5.1, 14.1); `@hargent/embed` widget (15); `/mcp` server surface (14.3)
- ClientToolMiddleware + `tools.client` in AgentSpec: tools run by the front end (embed widget, custom apps)
- Native tools run by the model provider (`native: [web_search]`), for models whose capabilities list them (5.2)
- UI: translations (`locale`), code splitting (700 KB bundle), accessibility and keyboard shortcuts
- UI: message branches: an edited message keeps its earlier versions, with a `< 1/2 >` switcher
- Theming and branding from config: logo, name, colors, light and dark mode
- Documentation site (`docs/`)
- Users' own skills: create, upload, switch off a skill an admin gave them
- Skill revisions: history and restore

## Next version
- Queued messages (multitask `enqueue`, 8.2): during a run the message box stays usable; a message sent then
  shows as *Queued* under the answer (with a button to remove it) and starts when the run ends. One queued
  message per thread; it waits while the thread waits for an approval.
- Schedules with *Same chat for every run*: each time posts the task in the schedule's one chat, with the
  earlier runs as context, instead of a new chat. Needs queued messages (a time that comes during a follow-up
  waits for it); a new chat starts when the chat gets too long.
- Provider-native tool search for models that support it (OpenAI `tool_search`, Anthropic tool search),
  keeping `load_toolset` for the others; a toolset @mentioned in the chat loaded up front.

## Each step
- Follow the layout and signatures in ARCHITECTURE.md; flag any deviation first and update the doc
- E2E tests over HTTP, lint and typecheck green, browser check for UI changes
- One pull request per step; a large step is done in parts, one commit each, every commit with tests and
  lint green
