"""Hargent with an OpenRouter model and the demo MCP tools.

export OPENROUTER_API_KEY=sk-or-...
uv run hargent demo-mcp                         # terminal 1 (demo tools on :9100)
uv run hargent serve --app main:app --port 8000  # terminal 2, from this folder
"""

import os

from hargent import Agent, Hargent, McpServer, ModelProviderConfig
from hargent.tools import mcp_tools

MODEL = os.environ.get("OPENROUTER_MODEL", "openrouter/free")
DEMO_MCP = os.environ.get("DEMO_MCP_URL", "http://127.0.0.1:9100/mcp")

app = Hargent(
    mcp_servers=[McpServer(name="demo", url=DEMO_MCP)],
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
            tools=[mcp_tools("demo")],
        )
    ],
).app
