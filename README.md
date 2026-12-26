# Hargent

Open-source agent harness: a ready-to-run chat UI and API around LangGraph agents, with MCP tools,
approvals and pluggable layers. Design: [IDEA.md](IDEA.md), [ARCHITECTURE.md](ARCHITECTURE.md).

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
demo MCP server. The configuration is `deploy/hargent.yaml`; point `HARGENT_YAML` at your own file.
`HARGENT_PORT` changes the published port (default 8000).
Secrets and deployment values go in `.env` (optional). Commands run inside the container:
`docker compose exec hargent hargent admin create-user --email you@example.com --admin`.

## Models

A model is referenced as `<provider>:<model id>`. Declare named providers; `openai_compatible` is the
default type and covers OpenRouter, LiteLLM, vLLM, Ollama, Groq, Together, ...:

```python
from hargent import Agent, Hargent, ModelProviderConfig

app = Hargent(
    model_providers=[
        ModelProviderConfig(
            name="openrouter",
            base_url="https://openrouter.ai/api/v1",
            api_key="sk-or-...",
            models=[  # optional: only these can be used; pickers show the titles
                {"key": "anthropic/claude-sonnet-5-6", "title": "Claude Sonnet"},
                {"key": "openai/gpt-4.1-mini", "title": "GPT-4.1 mini"},
            ],
        ),
        ModelProviderConfig(name="ollama", base_url="http://localhost:11434/v1"),
        ModelProviderConfig(name="anthropic", type="anthropic", api_key="sk-ant-..."),  # native API
    ],
    agents=[Agent(name="assistant", model="openrouter:anthropic/claude-sonnet-5-6")],
).app
```

`HARGENT_DEFAULT_MODEL` sets the model of agents that do not name one (default `fake`).

`allowed_models` lets users pick another model per conversation, from a selector in the message box
(no selector when the list is empty); the API refuses models not in the list:

```python
Agent(name="assistant", model="openrouter:openai/gpt-4.1-mini",
      allowed_models=["openrouter:anthropic/claude-sonnet-5-6"])
```

The selector shows each model's `title` from its provider's `models`, or the reference when there is none.

## Configuration file

`hargent.yaml` declares models, MCP servers and agents without code; secrets are referenced as
`${NAME}` (environment or `.env`):

```yaml
models:
  - {name: openrouter, base_url: https://openrouter.ai/api/v1, api_key: "${OPENROUTER_API_KEY}"}
mcp_servers:
  - {name: tickets, url: http://localhost:9000/mcp}            # transport: http (default), sse, stdio
agents:
  - name: assistant
    model: openrouter:anthropic/claude-sonnet-5-6
    instructions: Help the team.
    tools: {mcp: [{server: tickets, approval: ["@write"]}]}
```

`hargent serve` loads `./hargent.yaml`, or the file named by `--config` or `HARGENT_CONFIG`. In code,
`Hargent(config="hargent.yaml", ...)` merges the file with what code declares. Full example:
[examples/yaml-only](examples/yaml-only).

## Your own app

```python
# main.py
from hargent import Agent, Hargent, McpServer
from hargent.tools import code_tools, mcp_tools


def get_rate(currency: str) -> float:
    """Current exchange rate to EUR.

    Args:
        currency: ISO code, e.g. USD.
    """
    return 0.9


app = Hargent(
    mcp_servers=[McpServer(name="tickets", url="http://localhost:9000/mcp")],
    agents=[
        Agent(
            name="assistant",
            instructions="Help the team.",
            tools=[mcp_tools("tickets", approval=["@write"]), code_tools([get_rate])],
        )
    ],
).app
```

- `mcp_tools("<server>")` uses an MCP server declared in `mcp_servers`, by name; `include`, `exclude` and
  `approval` take tool names, globs or tags (`@read_only`, `@write`, `@destructive`). Without `approval`,
  tools not annotated read-only ask for approval.
- `code_tools([...])` takes Python functions (name, docstring and type hints become the tool) and LangChain
  tools. A parameter `runtime: ToolRuntime` gives access to the run context (user, thread). They ask for
  approval only when listed in `approval=[...]`.
- `builtin_tools` turns built-in tools on or off: `todos` (todo list) and `files` (`ls`, `read_file`,
  `write_file`, `edit_file`, `delete`, `glob`, `grep`), each `True` (default), or a list of tool names.
  `read_file` is always kept: large tool results are stored as files.

```bash
uv run hargent serve --app main:app
```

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
