"""Hargent with OpenRouter models and the Ubenia MCP server.

export OPENROUTER_API_KEY=sk-or-...
export OPENROUTER_MODEL=openrouter/free   # optional; one of the keys in MODELS
# start the Ubenia MCP server (default http://127.0.0.1:8787/mcp)
uv run hargent serve --app main:app --port 8000  # from this folder
"""

import os
from datetime import datetime

from dotenv import load_dotenv

from hargent import Agent, Hargent, McpServer, ModelProviderConfig
from hargent.tools import code_tools, mcp_tools

load_dotenv(override=True)  # Load environment variables from .env file

# The OpenRouter models that can be used; model selectors show the titles.
MODELS = [
    {"key": "openrouter/free", "title": "OpenRouter Free"},
    {"key": "anthropic/claude-sonnet-5-6", "title": "Claude Sonnet 5.6"},
    {"key": "openai/gpt-6-luna", "title": "GPT-6 Luna"},
]
MODEL = os.environ.get("OPENROUTER_MODEL", "openrouter/free")
UBENIA_MCP = os.environ.get("UBENIA_MCP_URL", "http://127.0.0.1:8787/mcp")


def get_datetime() -> str:
    """Return the current date and time as an ISO 8601 string."""
    return datetime.now().astimezone().isoformat()


app = Hargent(
    mcp_servers=[McpServer(name="ubenia", url=UBENIA_MCP)],
    model_providers=[
        ModelProviderConfig(
            name="openrouter",
            base_url="https://openrouter.ai/api/v1",
            api_key=os.environ["OPENROUTER_API_KEY"],
            models=MODELS,
        ),
    ],
    agents=[
        Agent(
            name="assistant",
            title="Assistant",
            model=f"openrouter:{MODEL}",
            instructions="You are a helpful assistant. Use available tools to assist users.",
            tools=[mcp_tools("ubenia")],
        ),
        Agent(
            name="date-agent",
            title="Assistant with Datetime Tool",
            description="Knows the current date and time; you can pick its model.",
            model=f"openrouter:{MODEL}",
            instructions="You are a helpful assistant. Use available tools to assist users.",
            tools=[mcp_tools("ubenia"), code_tools([get_datetime])],
            allowed_models=["openrouter:anthropic/claude-sonnet-5-6", "openrouter:openai/gpt-6-luna"],
        ),
    ],
    # chat=ChatSettings(show_usage=["tokens", "cost"]),  # or ["tokens"] or ["cost"]
).app
