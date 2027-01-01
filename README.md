# Hargent

Open-source agent harness: plug-and-play with any MCP server and model, or a fast framework for your own
agents. A ready-to-run chat UI and API around LangGraph agents, with tool approvals and replaceable layers.
[See on GitHub](https://github.com/dyeto/hargent).

**Chat UI**

![An agent asks for approval before creating a Jira issue](https://raw.githubusercontent.com/dyeto/hargent/main/docs/screenshots/chat-approval.png)

**Settings UI**

![The admin console: MCP servers](https://raw.githubusercontent.com/dyeto/hargent/main/docs/screenshots/settings-mcp-servers.png)

## Quick start

```bash
docker run -p 8000:8000 -v hargent-data:/data ghcr.io/dyeto/hargent
# or
pip install hargent && hargent serve         # or: uv add hargent
```

Open http://localhost:8000 and create the admin account with the one-time **setup token** printed in the
logs. Then, in **Settings**:

1. **Models**: add your provider (OpenAI-compatible, Anthropic or Google) with its API key, *Test*, and choose
   the models agents can use.
2. **MCP servers**: add your server's URL, with headers or a sign-in per user (OAuth or each user's API key);
   *Test & discover* lists its tools, and you choose which ones ask for approval.
3. **Agents**: create an agent with its instructions, models and MCP servers, then chat with it.

MCP servers added in Settings cannot reach private addresses: list a server on your network, or on your
machine seen from Docker (`host.docker.internal`), in `HARGENT_PRIVATE_HOSTS` (`-e HARGENT_PRIVATE_HOSTS=...`;
see *Security*).

No MCP server at hand? Start the demo one (the time, and tickets to list and create):

```bash
docker run -d -p 9100:9100 ghcr.io/dyeto/hargent hargent demo-mcp --host 0.0.0.0
# or
hargent demo-mcp
```

Then add it in **MCP servers**: `http://host.docker.internal:9100/mcp` for Hargent in Docker, started
with `-e HARGENT_PRIVATE_HOSTS=host.docker.internal` (on Linux, also
`--add-host=host.docker.internal:host-gateway`), or `http://localhost:9100/mcp` for Hargent installed
with pip.

Extras: `hargent[postgres]`, `hargent[redis]` (workers) and `hargent[otel]` (traces); the image has all three.
For your own front end, see [Chat UI](#chat-ui).

## Deploy

### Docker Compose

[deploy/compose](https://github.com/dyeto/hargent/tree/main/deploy/compose) has one folder per setup, each a
`compose.yml` and a `.env.example`:

| Folder | Runs | For |
|---|---|---|
| [sqlite](https://github.com/dyeto/hargent/tree/main/deploy/compose/sqlite) | one container: API, UI and the runs, SQLite in a volume | trying Hargent, a small team |
| [postgres](https://github.com/dyeto/hargent/tree/main/deploy/compose/postgres) | the API (which runs the runs) and Postgres | one server on a real database |
| [postgres-redis](https://github.com/dyeto/hargent/tree/main/deploy/compose/postgres-redis) | the API, which also runs a worker and the scheduler, Postgres and Redis | one container now, several behind a load balancer later |
| [workers](https://github.com/dyeto/hargent/tree/main/deploy/compose/workers) | the API (with the scheduler), two workers, Postgres and Redis | many or long runs, kept out of the API |
| [workers-scheduler](https://github.com/dyeto/hargent/tree/main/deploy/compose/workers-scheduler) | the API, two workers, the scheduler, Postgres and Redis | production, as the Helm chart runs it |

For example, the `workers` setup:

```bash
cd deploy/compose/workers                                # or a copy of the folder
cp .env.example .env                                     # set HARGENT_SECRET_KEY and POSTGRES_PASSWORD (not in sqlite)
docker compose up -d                                     # http://localhost:8000
docker compose logs hargent-api | grep -A4 "first-run setup"   # the setup token
```

Each runs `ghcr.io/dyeto/hargent` at the version in `HARGENT_VERSION`: to upgrade, change it in `.env` and run
`docker compose up -d` again. Models, MCP servers and agents are added in Settings; a commented volume in
`compose.yml` mounts a `hargent.yaml` instead. Served over https, set `HARGENT_PUBLIC_URL` to its URL and
`HARGENT_ENV=production` (MCP servers added in Settings then need `https`). Commands run in a container:
`docker compose exec hargent-api hargent admin create-user --email you@example.com --admin`. The setups
with one Hargent container name it `hargent`; the others `hargent-api`, `hargent-worker` and
`hargent-scheduler`.

Workers and the scheduler check with `hargent health` that Postgres and Redis answer. Scale the workers with
`docker compose up -d --scale hargent-worker=4`. A stopped worker waits up to `HARGENT_WORKER_DRAIN_S` (30 s)
for its runs to end, then hands the rest to another worker; a worker that dies has its runs taken over by
another one, continuing from the last checkpoint.

### Executor and processes

| Setting | Values | Default |
|---|---|---|
| `HARGENT_DATABASE_URL` | `postgresql://user:pass@host/db` or `sqlite+aiosqlite:///…` | SQLite file in the data folder |
| `HARGENT_REDIS_URL` | `redis://host:6379/0` (`rediss://` for TLS); used with `worker` | none |
| `HARGENT_REDIS_PREFIX` | prefix of every Redis key and channel | `hargent` |
| `HARGENT_EXECUTOR` | `local` (runs inside the API process) or `worker` (runs in `hargent worker` processes) | `local` |
| `HARGENT_WORKER_CONCURRENCY` | runs one worker process executes at once | `10` |
| `HARGENT_WORKER_IN_API` | with `worker`: the API process also runs a worker | `false` |
| `HARGENT_WORKER_DRAIN_S` | on shutdown, how long a worker waits for its runs before handing them back | `30` |
| `HARGENT_SCHEDULER_IN_API` | with `worker`: the API processes run the scheduler instead of `hargent scheduler` | unset |
| `HARGENT_EVENT_RETENTION_RUNS` | each thread keeps the events of its last runs; older ones are deleted daily (the history stays) | `20` |

- `local` runs the runs inside the one API process, on SQLite or Postgres. Run a single API process with it.
- `worker` needs Postgres and Redis; any number of API processes and workers share the runs.
- Postgres or `worker` need `HARGENT_SECRET_KEY` (the same in every process).
- `hargent.yaml` can set the executor too: `executor: {provider: worker, concurrency: 10, in_api: false}`.
- Outside Docker, install the extras: `pip install "hargent[postgres,redis]"`.

### Kubernetes (Helm)

`deploy/helm/hargent` runs the image on an external Postgres and Redis:

```bash
kubectl create secret generic hargent \
  --from-literal=HARGENT_SECRET_KEY=... \
  --from-literal=HARGENT_DATABASE_URL=postgresql://hargent:...@postgres:5432/hargent \
  --from-literal=HARGENT_REDIS_URL=redis://redis:6379/0
helm install hargent deploy/helm/hargent \
  --set existingSecret=hargent \
  --set publicUrl=https://chat.example.com --set ingress.enabled=true --set ingress.host=chat.example.com \
  --set-file config=hargent.yaml
```

The chart runs the API (with an optional HPA), workers (an HPA on CPU, or KEDA on the Redis queue with
`worker.keda.enabled`), one scheduler (`scheduler.enabled=false` runs it in the API pods), and `hargent db
upgrade` as a hook before each install and upgrade. Workers get 45 s to stop, longer than
`HARGENT_WORKER_DRAIN_S`. Other settings go in `env`; secret ones in the Secret. `values.yaml` lists the rest.
The image is `ghcr.io/dyeto/hargent` at the chart's version; `image.repository` and `image.tag` name
another (an image built with `docker build -f deploy/Dockerfile .`).

## Your own app

```python
# main.py
from hargent import Agent, Hargent, McpServer, ModelProviderConfig
from hargent.tools import code_tools, mcp_tools


def get_rate(currency: str) -> float:
    """Current exchange rate to EUR.

    Args:
        currency: ISO code, e.g. USD.
    """
    return 0.9


app = Hargent(
    model_providers=[
        ModelProviderConfig(name="openrouter", base_url="https://openrouter.ai/api/v1", api_key="sk-or-...")
    ],
    mcp_servers=[McpServer(name="tickets", url="http://localhost:9000/mcp")],
    agents=[
        Agent(
            name="assistant",
            model="openrouter:openai/gpt-4.1-mini",
            instructions="Help the team.",
            tools=[mcp_tools("tickets", approval=["@write"]), code_tools([get_rate])],
        )
    ],
).app
```

```bash
uv run hargent serve --app main:app
```

### Tools

- `mcp_tools("<server>")` uses an MCP server declared in `mcp_servers`, by name; `include`, `exclude` and
  `approval` take tool names, globs or tags (`@read_only`, `@write`, `@destructive`). Without `approval`,
  tools not annotated read-only ask for approval. `McpServer` connects over `http` (default), `sse` or
  `stdio`; its `approval` list applies to agents that set none.
- `code_tools([...])` takes Python functions (name, docstring and type hints become the tool) and LangChain
  tools. A parameter `runtime: ToolRuntime` gives access to the run context (user, thread). They ask for
  approval only when listed in `approval=[...]`.
- `builtin_tools` turns the built-in tools (below) on or off: `todos`, `files` and `schedules`, each `True`,
  `False` or a list of tool names. `read_file` is always kept: large tool results are stored as files.

### Built-in tools

Besides its own tools, an agent gets these; the todo list, the files and `task` come from Deep Agents. The
files live in the chat's state, not on the server's disk.

| Tool | Does | When | Asks first |
|---|---|---|---|
| `write_todos` | writes the plan shown in the chat | `builtin_tools.todos` (on) | no |
| `ls`, `read_file`, `write_file`, `edit_file`, `delete`, `glob`, `grep` | the chat's files, large tool results and skills | `builtin_tools.files` (on) | no |
| `task` | hands a task to a subagent | `subagents` | no |
| `ask_user` | asks the user a question | `human_in_the_loop.ask_user` | no |
| `load_toolset` | loads an MCP server's tools | toolsets (below) | no |
| `create_schedule`, `list_schedules`, `update_schedule` | the user's schedules | `builtin_tools.schedules` (off) | creating and changing |

### Toolsets: tools loaded when needed

Each MCP server of an agent is a toolset. When an agent has many MCP tools, it starts a chat with only its
other tools and a list of its toolsets in its prompt (each server's `description`, else the first sentence of
what the server says about itself), and loads a toolset's tools when a task needs them, with `load_toolset`:
a small toolset loads whole; for a large one the agent gets its list and loads the tools it needs. Loaded
tools stay for the rest of the chat. A server's `description` tells agents when to use it.

```python
Agent(
    name="assistant",
    toolsets="auto",  # "on": always; "off": never (all tools sent with every call)
    tools=[mcp_tools("jira", always_load=["search_issues"])],  # sent from the start
)
```

With `auto` (default), toolsets are loaded when needed once the definitions of the agent's MCP tools take
more than `HARGENT_TOOLSETS_THRESHOLD_TOKENS` (5,000). In the admin console: the agent's **Tools** tab,
*Load tools when needed* and, per server, *Always loaded*. Tool lists are stored, and listed again from the
server after an hour, so new tools reach agents without a restart.

### Per-user MCP servers

By default a server has one connection, shared by everyone (with its `headers`). With `auth_type`, each user
connects with their own account, and the server's tools run as them:

```python
McpServer(name="jira", url="https://mcp.atlassian.com/v1/mcp", auth_type="oauth")
McpServer(
    name="tickets",
    url="https://tickets.example.com/mcp",
    auth_type="api_key",  # each user pastes their own key
    api_key=ApiKeySettings(header="Authorization", scheme="Bearer", help_url="https://tickets.example.com/keys"),
)
```

The first time an agent needs the server, the chat asks the user to connect: an OAuth sign-in in a popup,
or a field for their key. Then the run goes on. Users see and remove their connections in **Settings →
Connections**. With OAuth, Hargent registers itself with the server's authorization server
(or uses `oauth=OAuthSettings(client_id=..., client_secret=...)`) and refreshes tokens. Tokens and keys are
stored encrypted. A server's tools are listed once one user has connected; until then agents list it as a
toolset, and loading it asks the user to connect. `hargent demo-mcp --auth oauth`
(or `--auth api_key`, with keys `demo-<name>`) runs a demo server to try it.

With `auth_type="obo"` (on behalf of), calls use the account the user signed in to Hargent with: the token
their identity provider gave at single sign-on is exchanged for one meant for the server (OAuth token
exchange, RFC 8693), so there is nothing to connect:

```python
McpServer(name="hr", url="https://hr.example.com/mcp", auth_type="obo", obo=OboSettings(audience="api://hr"))
```

While such a server exists, the provider's tokens of users who sign in are kept, encrypted, and refreshed.
Users who sign in with a password are told to use single sign-on. To try it: `hargent demo-idp`, then
`hargent demo-mcp --port 9101 --auth obo --issuer http://127.0.0.1:9200 --audience api://hr`.

### Models

A model is referenced as `<provider>:<model key>`. `openai_compatible` is the default provider type and
covers OpenRouter, LiteLLM, vLLM, Ollama, Groq, Together, ...; `anthropic` uses the native API:

```python
model_providers=[
    ModelProviderConfig(
        name="openrouter",
        base_url="https://openrouter.ai/api/v1",
        api_key="sk-or-...",
        models=[  # optional: only these can be used; selectors show the titles
            {"key": "openai/gpt-4.1-mini", "title": "GPT-4.1 mini"},
            {"key": "anthropic/claude-sonnet-5-6", "title": "Claude Sonnet"},
        ],
    ),
    ModelProviderConfig(name="ollama", base_url="http://localhost:11434/v1"),
    ModelProviderConfig(name="anthropic", type="anthropic", api_key="sk-ant-..."),
]
```

An agent's `model` is its default; `HARGENT_DEFAULT_MODEL` sets it for agents that do not name one
(default `fake`, no API key). With `allowed_models`, users pick another model per conversation from a
selector in the message box:

```python
Agent(name="assistant", model="openrouter:openai/gpt-4.1-mini",
      allowed_models=["openrouter:anthropic/claude-sonnet-5-6"])
```

![Model selector](https://raw.githubusercontent.com/dyeto/hargent/main/docs/screenshots/model-menu.png)

### Usage

Every run records its token counts per model (input, output, cached, reasoning). A model's `price`
(USD per million tokens) adds the cost:

```python
{"key": "openai/gpt-4.1-mini", "title": "GPT-4.1 mini",
 "price": {"input": 0.4, "output": 1.6, "cache_read": 0.1}}   # cache prices default to the input price
```

Admins see totals per user, agent or model in **Settings → Usage**. What users see is set by
`chat.show_usage` in `hargent.yaml` (`[tokens, cost]`, default `[]`: nothing), `HARGENT_CHAT_SHOW_USAGE`
(`tokens,cost`) or `Hargent(chat=ChatSettings(show_usage=["tokens"]))`: each answer then shows it on
hover.

The chat displays Markdown, math and Mermaid diagrams. With `chat.mermaid` (default `true`), agents are told
in their system prompt that the chat draws Mermaid diagrams; LangGraph agents keep their own prompts.

### Skills

A skill is a folder with a `SKILL.md` (frontmatter `name` and `description`, then instructions) and the
files it refers to, in the [Agent Skills](https://agentskills.io) format. An agent lists its skills' names
and descriptions in its system prompt and reads a skill under `/skills/<name>/` with `read_file` when a task
calls for it; *Always apply* puts the skill's instructions in the system prompt on every run.

```python
Hargent(
    agents=[Agent(name="writer", skills=[{"name": "release-notes"},
                                         {"name": "house-style", "always_apply": True}])],
    skill_folders=["./skills"],            # each sub-folder with a SKILL.md is a skill
)
```

Admins also write skills in **Settings → Skills**, upload them as a zip file, or import them from a Git
repository (URL, ref, path, and an access token for a private one) and *Sync* them later, or have them synced
every hour or every day (*Sync automatically*; a failed sync keeps the skill and shows the error); *Find skills* lists
what the zip or the repository holds, to check the ones to import. Skills and MCP servers can be added to an
agent declared in code from its page; the code's own stay as they are. Agents cannot change their skills. Frontmatter `disable-model-invocation: true` keeps a skill out of the
model's list. Git imports need the `git` command on the server and use `https` only in production.

### Plugins

A plugin bundles MCP servers and skills under a name and a version, in the files Claude Code plugins use:
`.hargent-plugin/plugin.json` (or `.claude-plugin/plugin.json`), `skills/<name>/SKILL.md` and `.mcp.json`;
an optional `.hargent-plugin/settings.json` adds approval rules and sign-in settings per server. Plugins
come from catalogs, folders or Git repositories with a `marketplace.json`:

```bash
HARGENT_PLUGIN_CATALOGS=./catalog,https://github.com/example/plugins.git
# or plugins.catalogs in hargent.yaml, or Hargent(plugin_catalogs=[...]) in code
```

In **Settings → Plugins**, *Install* adds the plugin's MCP servers and skills; give them to agents like any
other. A server whose headers use `${VAR}` stays disabled until its value is filled in on the plugin's page.
*Update* shows what an update adds, changes and removes; *Uninstall* removes the plugin's servers, skills and
the users' connections to them. The
[skills-and-plugins](https://github.com/dyeto/hargent/tree/main/examples/skills-and-plugins) example has a
catalog with an example plugin.

### Agent options

```python
Agent(
    name="researcher",
    title="Researcher",                                   # shown in the agent selector
    description="Digs into a topic.",                     # shown under the title
    starters=["Summarize the latest tickets"],            # suggested first messages
    context=ContextSpec(large_result_tokens=10_000),     # see below
    limits=LimitsSpec(max_steps=100, timeout_s=600),      # caps on one run
    human_in_the_loop=HumanInTheLoop(ask_user=True),      # the agent may ask the user questions
    subagents=[Subagent(name="reader", description="Reads long documents")],  # see below
    ...
)
```

With more than one agent, the message box shows an agent selector for new conversations.

A tool result longer than `large_result_tokens` is stored as a file: the model gets a preview and the
path, and reads the rest with `read_file`; the chat still shows the full result. The default comes from
`HARGENT_LARGE_RESULT_TOKENS` (20,000); `0` turns it off. LangGraph graphs built with `create_agent` get
the same through `deps.middleware`.

`subagents` are helpers the agent hands tasks to with the `task` tool. Each works in its own context, with
its own tools and instructions, and returns one answer; the chat shows its steps under the task, and its
approvals and usage count like the agent's. A subagent without `model` uses the conversation's model. The
`task` tool also offers a general-purpose subagent with the agent's own tools.

```python
from hargent import Agent, Subagent
from hargent.tools import mcp_tools

Agent(
    name="support",
    subagents=[
        Subagent(
            name="researcher",
            description="Looks up customers and past tickets",
            instructions="Answer with the facts you found, nothing else.",
            tools=[mcp_tools("crm", include=["@read_only"])],
        )
    ],
)
```

With `ask_user`, the model can ask the user a question, optionally with answers to pick from; the run
waits for the answer, given from the message box or a button, and shows in the inbox meanwhile.

An approval can also allow the tool for the rest of the chat (*Always allow in this chat*); it asks again
once an admin changes the tool's MCP server, or the chat moves to a new version of the agent.

Approvals and questions can expire: with `HARGENT_INBOX_EXPIRY_S` set (seconds; off by default), an item
left unanswered that long is closed, and the run goes on as if the tool call was rejected or the question
got no answer.

`limits` caps one run: `max_steps` (model and tool steps) and `timeout_s`; a run that reaches one stops
with a message in the chat. The defaults come from `HARGENT_MAX_STEPS` (200) and `HARGENT_RUN_TIMEOUT_S`
(1800).

### Your own LangGraph graph

`LangGraphAgent` runs a graph you write, with the same chat, tools, approvals and model selector. `graph`
is called once with `LangGraphDeps`: `tools` (the agent's tools; the ones that need approval ask before
running), `model` (the default model), `middleware` (for LangChain `create_agent`) and `chat_model(ctx)`
(the run's model). Return a `StateGraph`, which Hargent compiles with its checkpointer, or a compiled graph:

```python
from langgraph.graph import END, START, MessagesState, StateGraph
from langgraph.prebuilt import ToolNode, tools_condition
from langgraph.runtime import Runtime

from hargent import LangGraphAgent
from hargent.agents import LangGraphDeps, RunContext


def build(deps: LangGraphDeps) -> StateGraph:
    async def model(state: MessagesState, runtime: Runtime[RunContext]) -> dict:
        chat = await deps.chat_model(runtime.context)  # runtime.context: user, thread, model
        return {"messages": [await chat.bind_tools(deps.tools).ainvoke(state["messages"])]}

    graph = StateGraph(MessagesState, context_schema=RunContext)
    graph.add_node("model", model)
    graph.add_node("tools", ToolNode(deps.tools))
    graph.add_edge(START, "model")
    graph.add_conditional_edges("model", tools_condition, ["tools", END])
    graph.add_edge("tools", "model")
    return graph


LangGraphAgent(name="tickets", graph=build, tools=[mcp_tools("tickets")])
```

With `create_agent`: `graph=lambda deps: create_agent(deps.model, deps.tools, middleware=deps.middleware)`.
`LangGraphAgent(skills=[{"name": "release-notes"}])` gives the graph skills: `deps.middleware` includes
them, and a hand-written graph adds `deps.skills` where it calls `create_agent` (`middleware=deps.skills`).
A node can ask the user a question with LangGraph's `interrupt("...")`: it shows in the chat, and the
answer typed in the message box resumes the graph.

## Configuration file

`hargent.yaml` declares the same models, MCP servers and agents without code; secrets are referenced as
`${NAME}` (environment or `.env`):

```yaml
models:
  - name: openrouter
    base_url: https://openrouter.ai/api/v1
    api_key: ${OPENROUTER_API_KEY}
    models:
      - {key: openai/gpt-4.1-mini, title: GPT-4.1 mini}
      - {key: anthropic/claude-sonnet-5-6, title: Claude Sonnet}
mcp_servers:
  - {name: tickets, url: http://localhost:9000/mcp}            # transport: http (default), sse, stdio
agents:
  - name: assistant
    model: openrouter:openai/gpt-4.1-mini
    allowed_models: [openrouter:anthropic/claude-sonnet-5-6]
    instructions: Help the team.
    tools: {mcp: [{server: tickets, approval: ["@write"]}]}
    skills: [{name: release-notes}]
skill_folders: [./skills]                                      # relative to this file
plugins: {catalogs: [./catalog]}
```

`hargent serve` loads `./hargent.yaml`, or the file named by `--config` or `HARGENT_CONFIG`. In code,
`Hargent(config="hargent.yaml", ...)` merges the file with what code declares; Python tools are declared
in code only.

## Sign-in

Local accounts (email and password) are on by default. To add single sign-on with an OpenID Connect
provider (Entra ID, Okta, Keycloak, Google Workspace…), register Hargent there with the redirect URI
`<public URL>/auth/oidc/callback`, then set:

```bash
HARGENT_OIDC_ISSUER=https://login.example.com
HARGENT_OIDC_CLIENT_ID=hargent
HARGENT_OIDC_CLIENT_SECRET=...          # empty for a public client
HARGENT_OIDC_TITLE="Sign in with Example"
```

or list the methods in `hargent.yaml` (only those listed are enabled):

```yaml
login:
  - provider: local
  - provider: oidc
    options: {issuer: https://login.example.com, client_id: hargent, client_secret: "${OIDC_SECRET}"}
```

In code: `Hargent(login=[LocalLogin(), OidcLogin(issuer, client_id, client_secret)])`. A user's first
sign-in creates a regular user (not admin); it uses an existing local account with the same email only
when the provider says it checked the email. `hargent demo-idp` runs a fake provider to try it
(`HARGENT_OIDC_ISSUER=http://127.0.0.1:9200`, any client id). `HARGENT_NO_LOGIN=true` turns sign-in off
for development on localhost: every request is the admin `dev@localhost`.

## Chat UI

The chat UI served at `/` is built on [hargent-react](https://www.npmjs.com/package/hargent-react), a React
client published on npm, for your own front end or a customized chat:

```bash
npm install hargent-react @assistant-ui/react react
```

It provides the API client (`HargentClient`), `useHargentThread` (a thread's history and live events, with
send, cancel, approvals and questions) and `useHargentRuntime`, an [assistant-ui](https://www.assistant-ui.com)
runtime, so the look is yours. Serve your app from the Hargent server's origin, or proxy `/api` and `/auth` to
it; on another domain, list it in `HARGENT_CORS_ORIGINS`. The
[package README](https://github.com/dyeto/hargent/tree/main/ui/packages/react) has a chat in a few lines.

## Schedules

*Scheduled* in the sidebar lists your schedules: a task an agent runs for you at set times (every day,
weekdays, every week, every hour, or a cron), in your time zone, with the agent's default model or another
model the agent offers. Each run starts a new chat, marked with a clock; you can follow up in it like in any chat. *Run now* starts one at once. A time comes while the last
run still waits for an approval: it is skipped. A schedule whose agent you can no longer use pauses, with the
reason. Admins see every schedule in Settings → Schedules and can pause them.

![A schedule that summarises the Jira tickets on weekdays at 08:30](https://raw.githubusercontent.com/dyeto/hargent/main/docs/screenshots/schedule-form.png)

An agent with the `schedules` built-in tools (`builtin_tools: {schedules: true}`, or the *Schedules* toggle in
Settings → Agents) makes one from a description: "every Monday at 9, summarise my tickets". It asks for what
is missing, then shows the schedule in words for your approval; the schedule keeps the model of that chat. It
also lists your schedules and changes,
renames, pauses or resumes one ("move my weekly summary to weekdays at 8:30"), again after your approval. *Describe
it*, next to *New schedule*, opens a chat with such an agent.

| Setting | Values | Default |
|---|---|---|
| `HARGENT_SCHEDULES_ENABLED` | users' schedules (`schedules: {enabled: false}` in `hargent.yaml`) | `true` |
| `HARGENT_SCHEDULES_PER_USER` | schedules one user can have | `20` |
| `HARGENT_SCHEDULES_MIN_INTERVAL_S` | a cron firing more often is refused | `300` |

With `local` the scheduler runs in the API process. With `worker`, run one `hargent scheduler` (or set
`HARGENT_SCHEDULER_IN_API=true`); a lock lets one process at a time start the runs.

## Shared chats

**Share** (top right of an open chat, or in a chat's "…" menu) creates a link to a read-only copy of the
chat as it is, tool results included. *Update link* adds the newer messages; *Delete link* stops access.
Anyone signed in can open a link; with `HARGENT_PUBLIC_SHARE=true`, anyone who has it. Each user finds
their links in **Settings → Shared links**.

## Telemetry

Hargent sends traces of its runs over OpenTelemetry (OTLP/HTTP) when `OTEL_EXPORTER_OTLP_ENDPOINT` is set:
each run is a trace of its graph steps, model calls (messages, token counts) and tool calls (arguments,
results), and the runs of a chat are one session. A message and its resumes (after an approval or a Connect
card, in any worker) are one trace. Spans follow OpenInference, read natively by
[Symod](https://github.com/dyeto/symod), Phoenix or Langfuse; any OTLP backend stores them.

```bash
pip install "hargent[otel]"            # included in the Docker image
docker run -d -p 127.0.0.1:8338:8338 -v symod-data:/data ghcr.io/dyeto/symod:latest

export OTEL_EXPORTER_OTLP_ENDPOINT=http://localhost:8338          # spans go to <endpoint>/v1/traces
export OTEL_SERVICE_NAME=hargent                                  # the project in Symod
# export OTEL_EXPORTER_OTLP_HEADERS="Authorization=Bearer <key>"  # when the backend asks for a key
hargent serve
```

Every process traces what it runs: the API, `hargent worker` and `hargent scheduler`. With Docker Compose the
variables go in `.env`, with Helm in `env`. The other standard
`OTEL_*` variables apply (`OTEL_TRACES_SAMPLER`, `OTEL_RESOURCE_ATTRIBUTES`...), and OpenInference's
`OPENINFERENCE_HIDE_INPUTS` / `OPENINFERENCE_HIDE_OUTPUTS` leave messages and tool data out of the spans.

Other OpenInference instrumentors installed next to Hargent are turned on too:
`pip install openinference-instrumentation-openai` adds the provider's own span under each model call, with
what the provider received and returned. Symod handles the two spans of one call; other backends may count
the call twice.

In your own app, a tracer provider you set before `start()` is kept (Hargent turns the instrumentors on for
it), or pass your own setup as `telemetry`: an object with `register()` (called at start, in every process) and
`flush()` (called at stop):

```python
import symod

class SymodTelemetry:
    def register(self) -> None:
        symod.register(project="hargent")
    def flush(self) -> None:
        symod.flush()

app = Hargent(agents=[...], telemetry=SymodTelemetry()).app
```

## Admin console

**Settings** opens from the user menu (`/settings`). Every user has **Connections** there (their own
accounts on per-user MCP servers), **Shared links** and **Account** (change their password). Admins also manage, without restart:

- **MCP servers**: URL, headers or per-user sign-in (OAuth or each user's API key), *Test & discover* to
  list the tools, and which tools ask for approval;
- **Models**: providers (OpenAI-compatible, Anthropic, Google), API key, *Test*, and the models agents can use;
- **Agents**: who can use it (everyone, or only chosen groups and users; admins use every agent),
  instructions, default and other models, MCP servers (all or chosen tools), built-in tools,
  questions to the user, skills, subagents, limits, suggested prompts, enabled. Saving a changed
  configuration publishes a new version: conversations keep their version and move with *Use latest
  version*;
- **Skills**: write, upload (zip) or import from Git, *Sync*, enable or disable, and the agents using each;
- **Plugins**: catalog, install, values to fill in, update, disable, uninstall;
- **Users**: add (with a generated password to send; the user chooses their own at first sign-in), admin
  role, disable, and each user's groups; a new password (changed by the user or reset here) ends the user's
  other sessions;
- **Groups**: groups of users, made by hand, to choose who can use an agent (a group in an agent's access
  cannot be deleted);
- **Sign-in**: the enabled login methods, read-only;
- **Usage**: runs, tokens and cost per user, agent or model.

![An agent's MCP servers and how their tools load](https://raw.githubusercontent.com/dyeto/hargent/main/docs/screenshots/settings-agent-tools.png)

Models, MCP servers and agents declared in code or `hargent.yaml` show read-only (agents still get added
MCP servers and skills, and their access); a new entry cannot reuse their names. API keys and headers are stored encrypted with `HARGENT_SECRET_KEY` (or the key generated in
the data directory). MCP server URLs need `https`, or `http` on localhost (any host in development);
`HARGENT_MCP_ALLOWED_HOSTS` limits the hosts (comma-separated, globs such as `*.example.com`). The same
operations are available under `/api/admin`.

## Security

MCP servers and model providers added in the admin console (or by a plugin) cannot reach private addresses:
Hargent resolves their host and refuses loopback, private networks, link-local addresses (the cloud metadata
service) and reserved ranges, redirects included. List the internal hosts they may use in
`HARGENT_PRIVATE_HOSTS`; in development this machine is allowed too. Servers and providers in code or
`hargent.yaml` are trusted.

| Setting | Values | Default |
|---|---|---|
| `HARGENT_CORS_ORIGINS` | origins of front ends on another domain that may call the API with cookies (comma-separated; `cors_origins` in `hargent.yaml`) | none |
| `HARGENT_RATE_LIMIT_MESSAGES` | message sends per user per minute (`0`: no limit) | `30` |
| `HARGENT_RATE_LIMIT_LOGINS` | password sign-in attempts per email and client IP per minute, and `/setup` attempts (`0`: no limit) | `5` |
| `HARGENT_PRIVATE_HOSTS` | hosts that servers and providers added in the admin console may use at private addresses (comma-separated, globs allowed) | none |

Over a limit the API answers `429` (code `rate_limited`) with `Retry-After`. The counts are kept in memory with
the `local` executor and in Redis with `worker`, shared by every process.

`/healthz` answers while the process runs; `/readyz` answers `200` when the database (and Redis with `worker`)
answers, else `503` with what failed. The Helm chart uses `/readyz` as the API's readiness probe.

## Chat shortcuts

| Keys | Action |
|---|---|
| ⇧⌘O / Ctrl+Shift+O | New chat |
| ⌘K / Ctrl+K | Search chats |
| Esc | Stop the run |
| Shift+Esc | Focus the message box |

## Examples

- [yaml-only](https://github.com/dyeto/hargent/tree/main/examples/yaml-only): an OpenRouter agent with the
  demo MCP tools, from `hargent.yaml` only.
- [openrouter](https://github.com/dyeto/hargent/tree/main/examples/openrouter): the same agent in Python.
- [mcp-docker](https://github.com/dyeto/hargent/tree/main/examples/mcp-docker): the Docker image with
  `hargent.yaml`, `.env` and an MCP server on your machine.
- [workers-docker](https://github.com/dyeto/hargent/tree/main/examples/workers-docker): production setup in
  Docker: Postgres, Redis, the API and two workers; kill a worker in the middle of an answer and another one
  finishes it.
- [ubenia-mcp](https://github.com/dyeto/hargent/tree/main/examples/ubenia-mcp): an agent with a Python tool,
  an MCP server and a model selector.
- [langgraph-agent](https://github.com/dyeto/hargent/tree/main/examples/langgraph-agent): a hand-written
  LangGraph graph with a question and an approval.
- [create-agent](https://github.com/dyeto/hargent/tree/main/examples/create-agent): a LangChain `create_agent`
  graph with approvals and a model selector.
- [skills-and-plugins](https://github.com/dyeto/hargent/tree/main/examples/skills-and-plugins): an agent with
  skills (one always applied), and a plugin catalog with two plugins: a skill with the demo MCP server, and
  Jira (Atlassian's MCP server and three skills).

## Commands

```bash
hargent init                    # hargent.yaml and .env (with a new secret key) in this folder
hargent serve                   # loads ./hargent.yaml; the first start prints a setup token
hargent worker --app main:app   # runs runs (HARGENT_EXECUTOR=worker); --concurrency N
hargent scheduler --app main:app   # starts schedules' runs at their times (HARGENT_EXECUTOR=worker)
hargent db upgrade              # apply database migrations
hargent health                  # exit 0 when the database (and Redis with worker) answers, 1 otherwise
hargent admin create-user --email ops@example.com --admin   # asks for the password
hargent demo-mcp --auth oauth   # demo MCP server (--auth none | oauth | api_key | obo --issuer URL)
hargent demo-idp                # fake OpenID Connect provider on port 9200
```

Creating a user with `hargent admin create-user` skips the first-run setup page.

## Development

From a clone of the repository:

```bash
uv sync
pnpm --dir ui install && pnpm --dir ui build   # builds the chat UI into src/hargent/static
uv run hargent dev --demo-mcp                  # http://127.0.0.1:8000
```

Checks:

```bash
uv run pytest                  # backend: end-to-end over HTTP with a real MCP server
uv run ruff check src tests
pnpm --dir ui typecheck && pnpm --dir ui test
pnpm --dir ui dev              # UI with hot reload, proxied to the API on :8000
```

The same suite runs on Postgres + Redis with workers (plus the worker tests) when the test services are up:

```bash
docker compose -f deploy/compose.test.yml up -d --wait
HARGENT_TEST_DATABASE_URL=postgresql://hargent:hargent@127.0.0.1:55432/hargent \
HARGENT_TEST_REDIS_URL=redis://127.0.0.1:56379/0 uv run pytest
docker compose -f deploy/compose.test.yml down
```

GitHub Actions runs these checks on every pull request (`.github/workflows/ci.yml`). A release is a tag
matching the version in `pyproject.toml`, the Helm chart and `deploy/compose`: `git tag v0.1.1 && git push
origin v0.1.1` publishes the Python package and the Docker image (tags `0.1.1`, `0.1` and `latest`)
(`.github/workflows/release.yml`). `hargent-react` has its own version: a release publishes it when
`ui/packages/react/package.json` has a version not yet on npm. Trusted publishers are set up once for the
repository: on PyPI with the environment `pypi`, and on npm with `npm publish` allowed. npm sets one up only
on an existing package, so the first version was published by hand:

```bash
pnpm --dir ui install && pnpm --dir ui --filter hargent-react build
pnpm --dir ui --filter hargent-react pack --pack-destination /tmp   # publishConfig points to dist/
npm publish /tmp/hargent-react-0.1.0.tgz --access public
```
