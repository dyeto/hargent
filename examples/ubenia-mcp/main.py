"""Hargent with an OpenRouter model and the Ubenia MCP server.

export OPENROUTER_API_KEY=sk-or-...
# start the Ubenia MCP server (default http://127.0.0.1:8787/mcp)
uv run hargent serve --app main:app --port 8000  # from this folder
"""

import os

from hargent import Agent, Hargent, McpServer, ModelProviderConfig
from hargent.tools import mcp_tools

MODEL = os.environ.get("OPENROUTER_MODEL", "openrouter/free")
UBENIA_MCP = os.environ.get("UBENIA_MCP_URL", "http://127.0.0.1:8787/mcp")

app = Hargent(
    mcp_servers=[McpServer(name="ubenia", url=UBENIA_MCP)],
    model_providers=[
        ModelProviderConfig(
            name="openrouter",
            base_url="https://openrouter.ai/api/v1",
            api_key=os.environ["OPENROUTER_API_KEY"],
        ),
    ],
    agents=[
        Agent(
            name="assistant",
            title="Assistant",
            model=f"openrouter:{MODEL}",
            instructions="You are a helpful assistant. Use available tools to assist users.",
            tools=[mcp_tools("ubenia")],
        )
    ],
).app
