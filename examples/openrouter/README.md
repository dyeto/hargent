# OpenRouter example

An agent on an OpenRouter model, with the demo MCP tools (`get_time`, `list_tickets`, `create_ticket`).

```bash
cd examples/openrouter
export OPENROUTER_API_KEY=sk-or-...
export OPENROUTER_MODEL=openrouter/free     # optional; any OpenRouter model with tool calling

uv run hargent demo-mcp                     # terminal 1
uv run hargent serve --app main:app --port 8000   # terminal 2
```

Open http://127.0.0.1:8000, enter the setup token printed in terminal 2, then try:

- "What time is it?" → read-only tool, runs directly
- "Create a ticket titled VPN down" → asks for your approval first

Data (database, checkpoints, secret key) is stored in `examples/openrouter/.hargent/`.
