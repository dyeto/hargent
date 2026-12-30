"""Skills and plugins: an agent with three skills from ./skills, and the plugin catalog in ./catalog.

cp .env.example .env                              # then fill it in (optional: without a key, the fake model)
uv run hargent demo-mcp                           # terminal 1: the MCP server of the example plugin (:9100)
uv run hargent serve --app main:app --port 8000   # terminal 2, from this folder
"""

import os
from pathlib import Path

from dotenv import load_dotenv

from hargent import Agent, Hargent, ModelProviderConfig

HERE = Path(__file__).parent
load_dotenv(HERE / ".env")

KEY = os.environ.get("OPENROUTER_API_KEY")
MODEL = os.environ.get("OPENROUTER_MODEL", "openrouter/free")
MODELS = [
    {"key": "openrouter/free", "title": "OpenRouter Free"},
    {"key": "anthropic/claude-sonnet-5-6", "title": "Claude Sonnet 5.6"},
    {"key": "openai/gpt-6-luna", "title": "GPT-6 Luna"},
]

app = Hargent(
    model_providers=[
        ModelProviderConfig(
            name="openrouter", base_url="https://openrouter.ai/api/v1", api_key=KEY, models=MODELS
        )
    ]
    if KEY
    else [],
    agents=[
        Agent(
            name="writer",
            title="Writer",
            description="Release notes and release checks.",
            model=f"openrouter:{MODEL}" if KEY else "fake",
            instructions="You help the team ship releases.",
            skills=[
                {"name": "release-notes"},  # read when a task calls for it
                {"name": "house-style", "always_apply": True},  # part of the instructions
                {"name": "announcement"},  # disable-model-invocation: only when chosen with /
            ],
            starters=["Write release notes: added dark mode, fixed the login bug, removed the old API"],
        )
    ],
    skill_folders=[HERE / "skills"],
    plugin_catalogs=[HERE / "catalog"],
).app
