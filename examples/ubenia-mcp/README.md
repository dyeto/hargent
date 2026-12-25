# Ubenia MCP example

An agent on an OpenRouter model, connected to the Ubenia MCP server.

```bash
cd examples/ubenia-mcp
export OPENROUTER_API_KEY=sk-or-...
export OPENROUTER_MODEL=openrouter/free        # optional; any OpenRouter model with tool calling
export UBENIA_MCP_URL=http://127.0.0.1:8787/mcp  # optional; default shown

# start the Ubenia MCP server, then:
uv run hargent serve --app main:app --port 8000
```

Open http://127.0.0.1:8000 and sign in (first start: enter the setup token printed in the logs).
Ubenia tools appear as `ubenia__<tool>`; tools not annotated read-only ask for approval.

Data (database, checkpoints, secret key) is stored in `examples/ubenia-mcp/.hargent/`.
