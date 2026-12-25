# Hargent — Open Source Agent Harness

> Run it in Docker with zero code. Customize any layer through an interface.

## 1. The idea

Hargent is an open-source, self-hostable **agent harness**: the runtime layer that turns an LLM, a set of MCP servers and skills into a working agent product — with a ready-to-use, customizable ChatGPT-like UI.

It works at three levels, so the same project serves both "just give me something that works" and "I need to own every layer":

1. **Run** — `docker compose up`. Everything (models, MCP servers, skills, plugins, users) is configured from the UI.
2. **Configure** — YAML / environment variables to swap built-in providers (auth, storage, sandbox, models).
3. **Code** — `pip install hargent`, implement an interface, plug your own LangGraph orchestration, build your own image.

Think of it as **"FastAPI for agents" + "ChatGPT for your company"** in one project, with clean seams between them.

## 2. The problem

Teams building enterprise agents usually finish the knowledge and MCP part first — and then discover that everything around it must be built from scratch:

- orchestration / agent loop
- checkpoints and session state
- API for sessions, chats, messages, streaming
- chat UI (and embedding it in other apps)
- authentication, users, permissions
- adding and governing tools (MCP), skills and connectors

This layer is largely the same from one company to another, yet every team rebuilds it. When the same MCP servers are plugged into Claude or ChatGPT, results are already good — what teams need is a self-hosted harness around them.

## 3. Landscape

| Tool | Strength | Gap Hargent addresses |
|---|---|---|
| **LibreChat** | Mature chat app, SSO, MCP, skills from UI | Monolithic; auth and storage are fixed; limited UI customization and embedding |
| **TrueForge** | Agent harness + API + themeable UI SDK, MCP/skills from UI | TypeScript; fixed auth (OIDC), storage and sandbox; governance in a paid gateway |
| **LangGraph** | Powerful orchestration, checkpointers | Server, API, UI, auth and admin must be assembled around it |
| **Open WebUI, LobeChat, AnythingLLM, Dify** | Good chat / RAG / workflow products | Designed as end products rather than an extensible harness |

Hargent's position: **a Python-first harness that is ready to run, pluggable at every layer, with LangGraph for custom orchestration and a product-grade UI.**

## 4. Core principles

1. **Works out of the box** — sensible defaults, one command to start.
2. **Every layer is an interface** — documented, versioned, replaceable.
3. **Custom orchestration with LangGraph** — built-in agent loop by default; bring your own LangGraph graphs when you need custom flows.
4. **Standards first** — MCP for tools, SKILL.md for skills, AG-UI / Agent Protocol for the API, OIDC for auth, OpenAI-compatible for models.
5. **Reuse proven components** — chat UI kits, LiteLLM, LangGraph checkpointers. Hargent's value is the integration layer and the interfaces.
6. **Enterprise-ready in open source** — permissions, audit and governance included.
7. **Python-first backend** — where most enterprise AI teams already work.

## 5. Capabilities

### 5.1 User experience (ChatGPT-like UI)
- Chat with streaming, history, search, file uploads
- Agent picker / agent library
- Tool approvals, ask-the-user prompts, MCP OAuth inside the chat
- Generative UI / rich tool result rendering
- Fully themeable: colors, fonts, logo, layout (white-label)
- Embeddable: widget, side dock, drawer — inside other company apps
- Component-level overrides for deep customization

### 5.2 Admin console
- Add / remove **MCP servers** (remote, OAuth, headers, stdio)
- Add / remove **skills** (SKILL.md: upload, write, or sync from Git)
- **Plugin catalog**: one-click connectors (Jira, Confluence, GitLab, GitHub, SharePoint, Slack, …) = MCP server + skills + default permissions bundled
- Create / edit agents: model, instructions, tools, skills, sandbox
- Models and providers management
- Users, teams, roles; who can use which agent / tool / skill
- Usage, cost and audit views

### 5.3 Harness runtime
- Agent loop: model calls, tool calling, sub-agents, context management (compaction, large-result offloading)
- Sessions, threads, checkpoints, resume after restart
- Human-in-the-loop: approvals, interrupts, questions
- Long-running / background runs, schedules
- Code execution sandbox (on demand)
- Streaming events (typed event protocol)

### 5.4 Custom orchestration (LangGraph)
- Register a LangGraph graph as a Hargent agent
- Hargent provides around it: API, sessions, auth, UI, MCP tools, skills, permissions, audit
- LangGraph checkpoints, interrupts and streaming mapped to Hargent sessions and events
- Mix in the same instance: built-in agents configured from the UI + custom LangGraph agents from code

### 5.5 API & SDKs
- HTTP API: agents, sessions, messages/turns, runs, streaming (SSE/WebSocket), files
- Standard protocols (AG-UI, Agent Protocol), optional A2A
- Expose agents as an **MCP server** (use Hargent agents from Claude, ChatGPT, IDEs)
- Python SDK (server-side extension + client), TypeScript client SDK, React UI SDK

### 5.6 Operations
- Docker image + Docker Compose + Helm chart
- Observability: OpenTelemetry traces, Langfuse integration, token/cost tracking
- Model gateway integration (LiteLLM or any OpenAI-compatible gateway)
- Audit log of every tool call and admin action

## 6. Architecture

```
┌──────────────────────────────────────────────────────────────────────┐
│ UI: Chat app + Admin console + embeddable React UI SDK               │
│     (built on an existing chat UI kit, fully themeable/overridable)  │
├──────────────────────────────────────────────────────────────────────┤
│ API: agents · sessions · messages · runs · streaming · files         │
│      (AG-UI / Agent Protocol compatible) · MCP server endpoint       │
├──────────────────────────────────────────────────────────────────────┤
│ Harness core (Python / FastAPI)                                      │
│   Agent registry · Plugin manager · Policy engine (RBAC) · Events    │
│                                                                      │
│   Interfaces:                                                        │
│   AuthProvider │ SessionStore │ CheckpointStore │ SandboxProvider    │
│   ToolProvider (MCP) │ SkillProvider │ ModelProvider │ PolicyProvider│
│   AuditSink │ FileStore │ EventBus                                   │
├──────────────────────────────────────────────────────────────────────┤
│ Orchestration                                                        │
│   Built-in agent loop (default) │ Custom LangGraph graphs            │
├──────────────────────────────────────────────────────────────────────┤
│ Default implementations                                              │
│   OIDC/JWT/API keys · Postgres (SQLite local) · Redis · LiteLLM ·    │
│   Docker sandbox · Git/S3 skills · Langfuse/OTel                     │
└──────────────────────────────────────────────────────────────────────┘
```

### Key interfaces (sketch)

| Interface | Responsibility | Default | Examples of swaps |
|---|---|---|---|
| `AuthProvider` | Identify user/service, map roles | OIDC + JWT + API keys | Custom SSO, internal token service |
| `SessionStore` | Sessions, messages, metadata | Postgres / SQLite | MongoDB, DynamoDB, internal DB |
| `CheckpointStore` | Agent state for resume / HITL | Postgres | Redis, any LangGraph checkpointer |
| `ModelProvider` | LLM access | LiteLLM / OpenAI-compatible | Direct Anthropic, Bedrock, Vertex, vLLM |
| `ToolProvider` | Tools (MCP and native) | MCP client | Internal tool registry |
| `SkillProvider` | Load SKILL.md packs | Local + Git | S3, internal registry |
| `SandboxProvider` | Code execution | Docker | Daytona, E2B, Kubernetes jobs |
| `PolicyProvider` | Who can use what, approvals | Built-in RBAC | OPA, internal IAM |
| `AuditSink` | Record actions | Database | SIEM, Kafka |

### Developer experience (target)

Zero code:
```bash
docker compose up   # → http://localhost:8080, configure everything in the UI
```

Minimal code (illustrative):
```python
from hargent import Hargent, Agent
from hargent.tools import MCP

app = Hargent(
    agents=[Agent(name="assistant", model="openai/gpt-4o",
                  tools=[MCP("http://my-mcp/mcp")], skills="./skills")],
).app   # FastAPI app with API + UI
```

Custom orchestration and auth (illustrative):
```python
from hargent import Hargent
from hargent.auth import AuthProvider
from hargent.langgraph import LangGraphAgent

class MyCompanyAuth(AuthProvider):
    async def authenticate(self, request): ...

app = Hargent(
    auth=MyCompanyAuth(),
    agents=[LangGraphAgent(name="claims", graph=my_graph)],
).app
```

## 7. Target users

- **Enterprise AI / platform teams** who have knowledge + MCP ready and need the rest of the stack.
- **Developers** who want a FastAPI-like starting point for agents with a real UI.
- **IT / admins** who need to govern which tools, skills and connectors agents can use.
- **Business users** who chat with agents (and optionally build simple ones).

## 8. Differentiation summary

1. Ready to run and pluggable at every layer.
2. Custom orchestration with LangGraph, fully integrated with the harness.
3. Python-first harness with a product-grade, white-label UI.
4. Admin console for MCP, skills and plugins with governance built in.
5. Open governance features: RBAC, audit, policies.
6. Standards-based: MCP, SKILL.md, AG-UI, OIDC, OpenAI-compatible.

## 9. Risks & open questions

- **Scope** — UI + harness + governance is a large surface. Reuse existing components aggressively.
- **Competition** — TrueForge, LibreChat and vendor platforms move fast. Positioning must stay sharp.
- **Interface design** — the value depends on getting the interfaces right and keeping them stable.
- **LangGraph integration** — how to map LangGraph checkpoints, interrupts and streaming cleanly onto Hargent sessions and events.
- **UI choice** — build on an existing chat UI kit (assistant-ui, CopilotKit) or own components.
