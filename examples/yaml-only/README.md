# Configuration without code

The same agent as the OpenRouter example, from `hargent.yaml` only.

```bash
cd examples/yaml-only
export OPENROUTER_API_KEY=sk-or-...         # or put it in .env next to hargent.yaml

uv run hargent demo-mcp                     # terminal 1
uv run hargent serve --port 8000            # terminal 2: loads ./hargent.yaml
```

`hargent serve` loads `./hargent.yaml`, or the file named by `--config` or `HARGENT_CONFIG`.
Environment variables win over the file: `HARGENT_DEFAULT_MODEL=openrouter:other/model` changes the
model without editing it.

Keys: `default_model`, `models` (model providers), `mcp_servers` (`http`, `sse` or `stdio`),
`agents` (the AgentSpec keys plus `title`, `description`, `starters`), `login`, `default_approval`.
An unknown key, an unknown MCP server name or an unset `${VARIABLE}` stops the server at startup with
the file and the value it is about.
