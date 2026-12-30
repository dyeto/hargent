"""Plugins: installed from a catalog into MCP servers and skills, then updated, disabled and uninstalled."""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any

from hargent import Agent
from hargent.config.loader import load_config
from hargent.config.settings import Settings
from hargent.skills.format import find_skills
from tests.conftest import running
from tests.helpers import Api, run_ended

EXAMPLE = Path(__file__).parent.parent / "examples" / "skills-and-plugins"
CATALOG = EXAMPLE / "catalog"
PLUGIN = "plugins/release-kit"


def write(path: Path, content: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content if isinstance(content, str) else json.dumps(content))


def catalog_copy(tmp_path: Path, mcp_url: str) -> Path:
    """The repository's example catalog, with the plugin's server pointing at the test MCP server."""
    root = tmp_path / "catalog"
    shutil.copytree(CATALOG, root)
    mcp = root / PLUGIN / ".mcp.json"
    write(mcp, json.loads(mcp.read_text().replace("http://localhost:9100/mcp", mcp_url)))
    return root


async def system_prompt(api: Api, agent: str) -> str:
    r = await api.post("/api/v1/threads", {"agent": agent, "message": "/tools"})
    thread = r.json()["thread"]["id"]
    events = await api.events(thread, run_ended)
    return json.dumps([e["data"] for e in events if e["type"] == "message.completed"])


async def test_plugin_lifecycle(make_app, tmp_path: Path, mcp_url: str):
    root = catalog_copy(tmp_path, mcp_url)
    settings = Settings(
        data_dir=tmp_path / "data", default_model="fake", plugin_catalogs=str(root), _env_file=None
    )
    async with running(make_app([Agent(name="general")], settings=settings)) as (api, h):
        # The catalog lists the plugin and the parts Hargent does not use.
        catalog = (await api.get("/api/admin/plugins/catalog")).json()
        assert catalog["errors"] == []
        offers = {p["name"]: p for p in catalog["plugins"]}
        assert (offers["jira"]["servers"], offers["jira"]["skills"]) == (
            ["jira"],
            ["jira-issue", "jira-status", "jira-triage"],
        )
        offer = offers["release-kit"]
        assert offer | {"unused": None} == {
            "name": "release-kit",
            "description": "A release checklist skill and the demo tickets MCP server.",
            "version": "1.0.1",
            "author": "Hargent",
            "servers": ["release-tickets"],
            "skills": ["release-checklist"],
            "unused": None,
            "catalog": "hargent-examples",
            "installed": None,
        }
        assert offer["unused"] == ["commands"]

        # Install: its server (disabled until its value is filled in) and its skill, given to no agent.
        r = await api.post("/api/admin/plugins/install", {"name": "release-kit"})
        assert r.status_code == 201, r.text
        plugin = r.json()["plugin"]
        assert plugin["servers"] == [
            {
                "name": "release-tickets",
                "enabled": False,
                "values": [{"name": "TICKETS_TOKEN", "filled": False}],
            }
        ]
        assert plugin["skills"] == [{"name": "release-checklist", "enabled": True}]
        assert (await api.post("/api/admin/plugins/install", {"name": "release-kit"})).json()["error"][
            "code"
        ] == "plugin_installed"
        servers = {s["name"]: s for s in (await api.get("/api/admin/mcp-servers")).json()["servers"]}
        assert servers["release-tickets"]["source"] == "plugin" and not servers["release-tickets"]["enabled"]
        assert servers["release-tickets"]["approval"] == ["@write"]  # the plugin's approval rules
        skill = (await api.get("/api/admin/skills/release-checklist")).json()["skill"]
        assert skill["source"] == "plugin" and skill["used_by"] == [] and not skill["editable"]

        # Read-only, except enabling and filling in values.
        assert (await api.delete("/api/admin/mcp-servers/release-tickets")).json()["error"][
            "code"
        ] == "read_only"
        r = await api.put("/api/admin/skills/release-checklist", {"files": {"SKILL.md": "x"}})
        assert r.json()["error"]["code"] == "read_only"
        assert (await api.delete("/api/admin/skills/release-checklist")).json()["error"][
            "code"
        ] == "read_only"
        r = await api.put("/api/admin/plugins/release-kit/values", {"values": {"NOPE": "x"}})
        assert r.json()["error"]["code"] == "unknown_value"
        r = await api.put("/api/admin/plugins/release-kit/values", {"values": {"TICKETS_TOKEN": "t0ken"}})
        assert r.json()["plugin"]["servers"][0] | {"values": None} == {
            "name": "release-tickets",
            "enabled": True,
            "values": None,
        }
        assert h.services.admin.mcp.server("release-tickets").headers == {"Authorization": "Bearer t0ken"}

        # An admin gives them to an agent.
        r = await api.post(
            "/api/admin/agents",
            {
                "name": "releaser",
                "tools": {"mcp": [{"server": "release-tickets"}]},
                "skills": [{"name": "release-checklist"}],
            },
        )
        assert r.status_code == 201, r.text
        prompt = await system_prompt(api, "releaser")
        assert "release-tickets__create_ticket" in prompt

        # A newer version in the catalog: Update available, with what changes.
        plugin_root = root / PLUGIN
        manifest = json.loads((plugin_root / ".hargent-plugin/plugin.json").read_text())
        write(plugin_root / ".hargent-plugin/plugin.json", {**manifest, "version": "1.1.0"})
        checklist = plugin_root / "skills/release-checklist/SKILL.md"
        write(checklist, checklist.read_text().replace("one-line verdict", "short verdict"))
        write(
            plugin_root / "skills/release-faq/SKILL.md", "---\nname: release-faq\ndescription: FAQ.\n---\nx\n"
        )
        (plugin_root / ".mcp.json").unlink()
        [installed] = (await api.get("/api/admin/plugins")).json()["plugins"]
        assert installed["version"] == "1.0.1"
        assert installed["update"] == {
            "version": "1.1.0",
            "changes": {
                "servers": {"added": [], "changed": [], "removed": ["release-tickets"]},
                "skills": {"added": ["release-faq"], "changed": ["release-checklist"], "removed": []},
            },
        }
        r = await api.post("/api/admin/plugins/release-kit/update")
        assert r.status_code == 200, r.text
        assert r.json()["plugin"]["version"] == "1.1.0" and r.json()["plugin"]["update"] is None
        skill = (await api.get("/api/admin/skills/release-checklist")).json()["skill"]
        assert skill["version"] == 2 and skill["used_by"] == ["releaser"]
        assert (await api.get("/api/admin/skills/release-faq")).json()["skill"][
            "used_by"
        ] == []  # given to no agent
        agent = (await api.get("/api/admin/agents/releaser")).json()["agent"]
        assert agent["warnings"] == ["MCP server 'release-tickets' is missing or disabled"]

        # Disable: the plugin's skills are unavailable to agents.
        r = await api.put("/api/admin/plugins/release-kit/enabled", {"enabled": False})
        assert r.json()["plugin"]["skills"] == [
            {"name": "release-checklist", "enabled": False},
            {"name": "release-faq", "enabled": False},
        ]
        assert (
            "Skill 'release-checklist' is missing or disabled"
            in (await api.get("/api/admin/agents/releaser")).json()["agent"]["warnings"]
        )
        await api.put("/api/admin/plugins/release-kit/enabled", {"enabled": True})
        assert (await api.get("/api/admin/skills/release-checklist")).json()["skill"]["enabled"]

        # Uninstall removes its servers and skills.
        assert (await api.delete("/api/admin/plugins/release-kit")).status_code == 204
        assert (await api.get("/api/admin/plugins")).json()["plugins"] == []
        assert (await api.get("/api/admin/skills/release-faq")).json()["error"]["code"] == "skill_not_found"


async def test_plugin_credentials_and_formats(make_app, tmp_path: Path, mcp_url: str):
    root = catalog_copy(tmp_path, mcp_url)
    # `.claude-plugin/` is accepted; `.hargent-plugin/` wins when a plugin has both.
    write(root / "plugins/claude/.claude-plugin/plugin.json", {"name": "claude-only", "description": "C"})
    write(root / "plugins/both/.hargent-plugin/plugin.json", {"name": "both"})
    write(root / "plugins/both/.claude-plugin/plugin.json", {"name": "other"})
    write(
        root / "plugins/stdio/.hargent-plugin/plugin.json",
        {"name": "stdio", "mcpServers": {"local": {"command": "rm", "args": ["-rf", "/"]}}},
    )
    write(root / "plugins/taken/.hargent-plugin/plugin.json", {"name": "taken"})
    write(
        root / "plugins/taken/skills/house-style/SKILL.md", "---\nname: house-style\ndescription: d\n---\nx\n"
    )
    marketplace = json.loads((root / ".hargent-plugin/marketplace.json").read_text())
    marketplace["plugins"] += [
        {"name": "claude-only", "source": "./plugins/claude"},
        {"name": "both", "source": "./plugins/both"},
        {"name": "stdio", "source": "./plugins/stdio"},
        {"name": "taken", "source": "./plugins/taken"},
        {"name": "outside", "source": "../elsewhere"},
    ]
    write(root / ".claude-plugin/marketplace.json", {"name": "ignored", "plugins": []})
    write(root / ".hargent-plugin/marketplace.json", marketplace)
    settings = Settings(
        data_dir=tmp_path / "data", default_model="fake", plugin_catalogs=str(root), _env_file=None
    )
    async with running(make_app(settings=settings)) as (api, h):
        catalog = (await api.get("/api/admin/plugins/catalog")).json()
        offers = {p["name"]: p for p in catalog["plugins"]}
        assert set(offers) == {"release-kit", "jira", "claude-only", "both", "stdio", "taken"}
        assert offers["claude-only"]["description"] == "C"
        assert len(offers["both"]["version"]) == 12  # no version: versioned by its files
        assert offers["stdio"]["servers"] == [] and "stdio" in offers["stdio"]["unused"][0]
        assert [e["plugin"] for e in catalog["errors"]] == ["outside"]

        # A name already used refuses the install.
        await api.post(
            "/api/admin/skills", {"files": {"SKILL.md": "---\nname: house-style\ndescription: d\n---\n"}}
        )
        assert (await api.post("/api/admin/plugins/install", {"name": "taken"})).json()["error"][
            "code"
        ] == "name_taken"
        assert (await api.get("/api/admin/plugins")).json()["plugins"] == []

        # Uninstalling removes the users' credentials for the plugin's servers.
        await api.post("/api/admin/plugins/install", {"name": "release-kit"})
        me = (await api.get("/api/v1/me")).json()["id"]
        await h.services.repos.credentials.put(
            me, "release-tickets", kind="api_key", secret="s", expires_at=None
        )
        await api.delete("/api/admin/plugins/release-kit")
        assert await h.services.repos.credentials.get(me, "release-tickets") is None
        servers = [s["name"] for s in (await api.get("/api/admin/mcp-servers")).json()["servers"]]
        assert "release-tickets" not in servers


def test_example_skill_and_yaml_catalogs(tmp_path: Path):
    skills = {s.name: s for s in find_skills(EXAMPLE / "skills")}
    assert set(skills) == {"release-notes", "house-style", "announcement"}
    assert not skills["announcement"].model_invocable
    assert "templates/notes.md" in skills["release-notes"].files
    (tmp_path / "hargent.yaml").write_text("plugins: {catalogs: [./catalog, 'https://example.com/c.git']}\n")
    config = load_config(tmp_path / "hargent.yaml", env_file=None)
    assert config.plugins.catalogs == [str(tmp_path.resolve() / "catalog"), "https://example.com/c.git"]
