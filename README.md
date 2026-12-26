# Hargent

Open-source agent harness: plug-and-play with any MCP server and model, or a fast framework for your own
agents. A ready-to-run chat UI and API around LangGraph agents, with tool approvals and replaceable
layers. Design: [IDEA.md](IDEA.md), [ARCHITECTURE.md](ARCHITECTURE.md).

![Tool calls in the chat](docs/screenshots/chat-tools.png)

## Quick start (development)

```bash
uv sync
pnpm --dir ui install && pnpm --dir ui build   # builds the chat UI into src/hargent/static
uv run hargent dev --demo-mcp                  # http://127.0.0.1:8000
```

The first start prints a one-time **setup token** in the logs; open the app and create the admin account.

The default model is `fake` (no API key). In the chat:

- `/tools` lists the agent's tools;
- `/tool demo__get_time` runs a read-only tool;
- `/tool demo__create_ticket {"title": "VPN down"}` asks for approval first.

## Docker

```bash
docker compose --profile lite up --build      # http://localhost:8000, setup token in the logs
```

`lite` runs one container (API, UI, in-process executor, SQLite in the `hargent-data` volume) and the
demo MCP server. Compose mounts `deploy/hargent.yaml` as the configuration; `HARGENT_YAML` names another
file. `HARGENT_PORT` changes the published port (default 8000). Secrets and deployment values go in
`.env` (optional). Commands run inside the container:
`docker compose exec hargent hargent admin create-user --email you@example.com --admin`.

To run the image on its own, build it once with `docker build -f deploy/Dockerfile -t hargent:dev .`;
[examples/mcp-docker](examples/mcp-docker) runs it with a `hargent.yaml` and an MCP server on your machine.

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
  `stdio`.
- `code_tools([...])` takes Python functions (name, docstring and type hints become the tool) and LangChain
  tools. A parameter `runtime: ToolRuntime` gives access to the run context (user, thread). They ask for
  approval only when listed in `approval=[...]`.
- `builtin_tools` turns built-in tools on or off: `todos` (todo list) and `files` (`ls`, `read_file`,
  `write_file`, `edit_file`, `delete`, `glob`, `grep`), each `True` (default), or a list of tool names.
  `read_file` is always kept: large tool results are stored as files.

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

![Model selector](docs/screenshots/model-menu.png)

### Agent options

```python
Agent(
    name="researcher",
    title="Researcher",                                   # shown in the agent selector
    description="Digs into a topic.",                     # shown under the title
    starters=["Summarize the latest tickets"],            # suggested first messages
    ...
)
```

With more than one agent, the message box shows an agent selector for new conversations.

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
```

`hargent serve` loads `./hargent.yaml`, or the file named by `--config` or `HARGENT_CONFIG`. In code,
`Hargent(config="hargent.yaml", ...)` merges the file with what code declares; Python tools are declared
in code only.

## Examples

- [yaml-only](examples/yaml-only): an OpenRouter agent with the demo MCP tools, from `hargent.yaml` only.
- [openrouter](examples/openrouter): the same agent in Python.
- [mcp-docker](examples/mcp-docker): the Docker image with `hargent.yaml`, `.env` and an MCP server on
  your machine.
- [ubenia-mcp](examples/ubenia-mcp): an agent with a Python tool, an MCP server and a model selector.

## Commands

```bash
hargent init                    # hargent.yaml and .env (with a new secret key) in this folder
hargent serve                   # loads ./hargent.yaml; the first start prints a setup token
hargent db upgrade              # apply database migrations
hargent admin create-user --email ops@example.com --admin   # asks for the password
```

Creating a user with `hargent admin create-user` skips the first-run setup page.

## Development

```bash
uv run pytest                  # backend: end-to-end over HTTP with a real MCP server
uv run ruff check src tests
pnpm --dir ui typecheck && pnpm --dir ui test
pnpm --dir ui dev              # UI with hot reload, proxied to the API on :8000
```
