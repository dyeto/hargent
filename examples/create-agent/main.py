"""A graph made with LangChain `create_agent`, run by Hargent with the demo MCP tools and a model
selector (creating a ticket asks for approval).

export OPENROUTER_API_KEY=sk-or-...
uv run hargent demo-mcp                         # terminal 1 (demo tools on :9100)
uv run hargent serve --app main:app --port 8000  # terminal 2, from this folder
"""

import os

from langchain.agents import create_agent

from hargent import Hargent, LangGraphAgent, McpServer, ModelProviderConfig
from hargent.agents import LangGraphDeps
from hargent.tools import mcp_tools

DEMO_MCP = os.environ.get("DEMO_MCP_URL", "http://127.0.0.1:9100/mcp")


def build(deps: LangGraphDeps):
    """Called once. `deps.middleware` switches to the model picked in the chat."""
    return create_agent(
        deps.model,
        deps.tools,  # tools that need approval ask first
        system_prompt="You help the team with their tickets. Use the tools.",
        middleware=deps.middleware,
    )


app = Hargent(
    mcp_servers=[McpServer(name="demo", url=DEMO_MCP)],
    model_providers=[
        ModelProviderConfig(
            name="openrouter",
            base_url="https://openrouter.ai/api/v1",
            api_key=os.environ["OPENROUTER_API_KEY"],
            models=[
                {"key": "openrouter/free", "title": "OpenRouter Free"},
                {"key": "openai/gpt-4.1-mini", "title": "GPT-4.1 mini"},
            ],
        ),
    ],
    agents=[
        LangGraphAgent(
            name="tickets",
            title="Tickets",
            description="A LangChain create_agent graph with the demo tools.",
            model="openrouter:openrouter/free",
            allowed_models=["openrouter:openai/gpt-4.1-mini"],
            starters=["Create a ticket titled VPN down", "List the open tickets"],
            graph=build,
            tools=[mcp_tools("demo")],
        )
    ],
).app
