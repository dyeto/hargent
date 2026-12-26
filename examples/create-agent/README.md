# create_agent example

A graph made with LangChain `create_agent`, run by Hargent with the demo MCP tools (`get_time`,
`list_tickets`, `create_ticket`) and a model selector.

```bash
cd examples/create-agent
export OPENROUTER_API_KEY=sk-or-...

uv run hargent demo-mcp                     # terminal 1
uv run hargent serve --app main:app --port 8000   # terminal 2
```

Open http://127.0.0.1:8000, enter the setup token printed in terminal 2, then try "Create a ticket titled
VPN down": the tool asks for your approval first. The model selector in the message box switches between
the two models.

Data (database, checkpoints, secret key) is stored in `examples/create-agent/.hargent/`.
