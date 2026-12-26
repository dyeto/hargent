"""`hargent.yaml`: resources without code, `${ENV}` expansion, merge with code, errors."""

from __future__ import annotations

from pathlib import Path

import pytest

from hargent import Agent, McpServer
from hargent.config.loader import ConfigError, load_config
from tests.conftest import running
from tests.helpers import run_ended

YAML = """
default_model: fake
models:
  - {name: router, base_url: "${ROUTER_URL:-http://localhost:4000}", api_key: "${ROUTER_KEY}"}
mcp_servers:
  - {name: demo, url: "${DEMO_URL}"}
agents:
  - name: helpdesk
    title: Helpdesk
    starters: [List my tickets]
    instructions: Help the team.
    tools:
      mcp:
        - {server: demo, include: ["@read_only", create_ticket]}
    builtin_tools: {files: [read_file, ls]}
login:
  - provider: local
default_approval: ["@destructive"]
"""


def write(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "hargent.yaml"
    path.write_text(text)
    return path


async def test_agent_from_yaml_uses_its_mcp_server(make_app, mcp_url, tmp_path, monkeypatch):
    monkeypatch.setenv("DEMO_URL", mcp_url)
    monkeypatch.setenv("ROUTER_KEY", "secret")
    h = make_app(config=write(tmp_path, YAML))
    assert h.services.policy.default_ask == ["@destructive"]
    async with running(h) as (api, _):
        agents = (await api.get("/api/v1/agents")).json()["agents"]
        assert [(a["name"], a["starters"]) for a in agents] == [("helpdesk", ["List my tickets"])]
        r = await api.post("/api/v1/threads", {"agent": "helpdesk", "message": "/tool demo__get_time"})
        events = await api.events(r.json()["thread"]["id"], run_ended)
        assert events[-1]["type"] == "run.completed"
        tools = (await api.get("/api/v1/agents/helpdesk/tools")).json()["tools"]
        names = {t["name"] for t in tools}
        assert "demo__create_ticket" in names and "demo__fail" not in names
        assert {"read_file", "ls"} <= names and "write_file" not in names


def test_env_expansion_and_defaults(tmp_path, monkeypatch):
    monkeypatch.setenv("DEMO_URL", "http://demo/mcp")
    monkeypatch.delenv("ROUTER_URL", raising=False)
    (tmp_path / ".env").write_text("ROUTER_KEY=from-dotenv\n")
    config = load_config(write(tmp_path, YAML), env_file=tmp_path / ".env")
    assert config.models[0].base_url == "http://localhost:4000"
    assert config.models[0].api_key.get_secret_value() == "from-dotenv"
    assert config.mcp_servers[0].url == "http://demo/mcp"


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("mcp_servers: [{name: demo, url: '${NOPE}'}]", "mcp_servers[0].url uses ${NOPE}, which is not set"),
        ("sandbox: {provider: docker}", "sandbox: unknown key"),
        ("agents: [{name: a, modle: x}]", "agents.0.modle: unknown key"),
        ("login: [{provider: saml}]", "unknown login provider 'saml'"),
        ("agents: [{name: a, builtin_tools: {files: [ls]}}]", "must include ['read_file']"),
        ("agents: [\n  - name: a\n  bad", "invalid YAML"),
    ],
)
def test_errors_name_the_value(tmp_path, text, message):
    with pytest.raises(ConfigError, match="hargent.yaml") as err:
        load_config(write(tmp_path, text), env_file=None)
    assert message in str(err.value)


def test_names_defined_in_code_and_yaml_fail(make_app, tmp_path):
    path = write(tmp_path, "mcp_servers: [{name: demo, url: 'http://x/mcp'}]\nagents: [{name: assistant}]")
    with pytest.raises(ValueError, match=r"agent \['assistant'\] defined both"):
        make_app([Agent(name="assistant")], config=path)
    with pytest.raises(ValueError, match=r"MCP server \['demo'\] defined both"):
        make_app([Agent(name="other")], config=path, mcp_servers=[McpServer(name="demo", url="http://y/mcp")])


def test_unknown_server_in_yaml_agent_fails(make_app, tmp_path):
    path = write(tmp_path, "agents: [{name: a, tools: {mcp: [{server: crm}]}}]")
    with pytest.raises(ValueError, match="uses MCP server 'crm'"):
        make_app(config=path)


def test_env_beats_yaml_default_model(tmp_path, monkeypatch):
    from hargent import Hargent
    from hargent.config.settings import Settings

    path = write(tmp_path, "default_model: from-yaml")
    assert (
        Hargent(config=path, settings=Settings(data_dir=tmp_path, _env_file=None)).settings.default_model
        == "from-yaml"
    )
    monkeypatch.setenv("HARGENT_DEFAULT_MODEL", "from-env")
    assert (
        Hargent(config=path, settings=Settings(data_dir=tmp_path, _env_file=None)).settings.default_model
        == "from-env"
    )


def test_allowed_models_from_yaml(tmp_path):
    config = load_config(
        write(tmp_path, "agents: [{name: a, model: small, allowed_models: [large]}]"), env_file=None
    )
    agent = config.build_agents()[0]
    assert (agent.model, agent.allowed_models) == ("small", ["large"])
