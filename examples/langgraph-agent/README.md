# LangGraph agent example

A LangGraph graph written by hand, run by Hargent with the demo MCP tools (`get_time`, `list_tickets`,
`create_ticket`). The graph asks which team you are on once per conversation, then calls the model and
the tools in a loop.

```bash
cd examples/langgraph-agent
export OPENROUTER_API_KEY=sk-or-...
export OPENROUTER_MODEL=openrouter/free     # optional; any OpenRouter model with tool calling

uv run hargent demo-mcp                     # terminal 1
uv run hargent serve --app main:app --port 8000   # terminal 2
```

Open http://127.0.0.1:8000, enter the setup token printed in terminal 2, then try "Create a ticket titled
VPN down": the graph asks for your team (answer in the message box), then the tool asks for your approval.

Data (database, checkpoints, secret key) is stored in `examples/langgraph-agent/.hargent/`.
