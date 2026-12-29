"""Reading plugins and catalogs, in the JSON files Claude Code plugins use.

A plugin is a folder with `.hargent-plugin/plugin.json` (or `.claude-plugin/plugin.json`), skills in
`skills/<name>/SKILL.md`, MCP servers in `.mcp.json`, and optionally `.hargent-plugin/settings.json`
(approval rules and sign-in settings per server). A catalog is a folder with
`.hargent-plugin/marketplace.json` (or `.claude-plugin/marketplace.json`)."""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from hargent.domain.errors import HargentError
from hargent.domain.mcp import McpServer
from hargent.domain.skills import SKILL_NAME, SkillFolder
from hargent.skills.format import InvalidSkill, locate_skills, read_folder

FOLDERS = (".hargent-plugin", ".claude-plugin")  # the first found is used
VARIABLE = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}")
UNUSED_PARTS = ("commands", "agents", "hooks", "output-styles", "lspServers")
SERVER_FIELDS = ("transport", "url", "headers", "title", "description", "timeout_s")
SETTINGS_FIELDS = ("auth_type", "oauth", "api_key", "obo")


class InvalidPlugin(HargentError):
    def __init__(self, message: str) -> None:
        super().__init__(message, code="invalid_plugin")


@dataclass
class PluginServer:
    """An MCP server of a plugin: `config` holds `McpServer` fields, values to fill in as `${VAR}`."""

    name: str
    config: dict[str, Any]

    @property
    def variables(self) -> list[str]:
        return sorted(set(VARIABLE.findall(json.dumps(self.config))))

    def build(self, values: dict[str, str]) -> McpServer:
        """The server with `values` filled in (a missing value stays `${VAR}`)."""
        text = VARIABLE.sub(
            lambda m: json.dumps(values.get(m.group(1), m.group(0)))[1:-1], json.dumps(self.config)
        )
        return McpServer.model_validate({"name": self.name, **json.loads(text)})


@dataclass
class PluginPackage:
    name: str
    version: str
    description: str
    author: str
    servers: list[PluginServer] = field(default_factory=list)
    skills: list[SkillFolder] = field(default_factory=list)
    unused: list[str] = field(default_factory=list)  # parts Hargent does not use

    def manifest(self) -> dict[str, Any]:
        return {
            "author": self.author,
            "servers": {s.name: s.config for s in self.servers},
            "skills": [s.name for s in self.skills],
            "unused": self.unused,
        }


def _json(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text())
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise InvalidPlugin(f"{path.name}: {exc}") from None
    if not isinstance(data, dict):
        raise InvalidPlugin(f"{path.name} must hold a JSON object")
    return data


def find_file(root: Path, name: str) -> Path | None:
    """`.hargent-plugin/<name>`, else `.claude-plugin/<name>`."""
    for folder in FOLDERS:
        path = root / folder / name
        if path.is_symlink():
            raise InvalidPlugin(f"{folder}/{name} is a link")
        if path.is_file():
            return path
    return None


def read_plugin(root: Path, commit: str | None = None) -> PluginPackage:
    """The plugin in `root`. Without a `version`, it is versioned by `commit`, else by its files."""
    manifest_path = find_file(root, "plugin.json")
    if manifest_path is None:
        raise InvalidPlugin("No .hargent-plugin/plugin.json (or .claude-plugin/plugin.json)")
    manifest = _json(manifest_path)
    name = manifest.get("name")
    if not isinstance(name, str) or not re.match(SKILL_NAME, name):
        raise InvalidPlugin("plugin.json needs a `name`: lowercase letters, digits and -")
    author = manifest.get("author")
    package = PluginPackage(
        name=name,
        version=str(manifest.get("version") or (commit[:12] if commit else _content_hash(root))),
        description=str(manifest.get("description") or ""),
        author=str(author.get("name", "") if isinstance(author, dict) else author or ""),
    )
    settings_path = root / FOLDERS[0] / "settings.json"
    settings = _json(settings_path) if settings_path.is_file() and not settings_path.is_symlink() else {}

    servers = manifest.get("mcpServers")
    if isinstance(servers, str) or servers is None:
        mcp_file = root / (servers or ".mcp.json")
        servers = _json(mcp_file).get("mcpServers", {}) if mcp_file.is_file() else {}
    if not isinstance(servers, dict):
        raise InvalidPlugin("mcpServers must be an object of servers by name")
    approval = settings.get("approval_rules", {})
    per_server = settings.get("servers", {})
    for server_name, raw in servers.items():
        if not isinstance(raw, dict):
            raise InvalidPlugin(f"MCP server '{server_name}' must be an object")
        if raw.get("command") or raw.get("type") == "stdio":
            package.unused.append(f"MCP server '{server_name}' (stdio: it would run a command on the server)")
            continue
        extra = per_server.get(server_name, {})
        config: dict[str, Any] = {
            "transport": raw.get("type") if raw.get("type") in ("http", "sse") else "http",
            "url": raw.get("url"),
            "headers": raw.get("headers") or {},
            **{k: extra[k] for k in SETTINGS_FIELDS if k in extra},
        }
        if server_name in approval:
            config["approval"] = approval[server_name]
        if "tool_filter" in extra:
            package.unused.append(f"tool_filter of MCP server '{server_name}'")
        server = PluginServer(server_name, config)
        try:
            server.build({v: "x" for v in server.variables})
        except ValidationError as exc:
            raise InvalidPlugin(f"MCP server '{server_name}': {exc.errors()[0]['msg']}") from None
        package.servers.append(server)

    skills_root = root / "skills"
    if skills_root.is_dir() or skills_root.is_symlink():
        try:
            package.skills = [skill for _, skill in locate_skills(skills_root, None)]
        except InvalidSkill as exc:
            raise InvalidPlugin(f"Skills: {exc.message}") from None
    for part in UNUSED_PARTS:
        if (root / part).exists() or part in manifest:
            package.unused.append(part)
    return package


def read_catalog(root: Path) -> tuple[str, list[dict[str, Any]]]:
    """The catalog's name and its plugin entries (`name`, `source`, optional `description`, `version`)."""
    path = find_file(root, "marketplace.json")
    if path is None:
        raise InvalidPlugin("No .hargent-plugin/marketplace.json (or .claude-plugin/marketplace.json)")
    data = _json(path)
    plugins = data.get("plugins")
    if not isinstance(plugins, list):
        raise InvalidPlugin("marketplace.json needs a `plugins` list")
    entries = [p for p in plugins if isinstance(p, dict) and isinstance(p.get("name"), str) and "source" in p]
    return str(data.get("name") or root.name), entries


def _content_hash(root: Path) -> str:
    digest = hashlib.sha256()
    for path, content in sorted(read_folder(root).items()):
        digest.update(path.encode() + b"\0" + content)
    return digest.hexdigest()[:12]
