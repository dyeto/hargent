"""PluginAdmin: plugins from catalogs, installed into Hargent's MCP servers and skills."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from contextlib import AsyncExitStack, asynccontextmanager
from pathlib import Path
from typing import Any

from hargent.admin.service import AdminService
from hargent.domain.errors import Conflict, HargentError, NotFound
from hargent.domain.models import StoredPlugin
from hargent.interfaces.repositories import Repositories
from hargent.interfaces.secret_box import SecretBox
from hargent.plugins.format import InvalidPlugin, PluginPackage, PluginServer, read_catalog, read_plugin
from hargent.skills import git
from hargent.skills.format import normalize_path
from hargent.skills.service import SkillAdmin


class PluginAdmin:
    def __init__(
        self,
        repos: Repositories,
        admin: AdminService,
        skills: SkillAdmin,
        box: SecretBox,
        catalogs: list[str],
        allow_local_git: bool = False,
    ) -> None:
        self.repos = repos
        self.admin = admin
        self.skills = skills
        self.box = box
        self.catalogs = catalogs  # local folders or Git URLs
        self.allow_local_git = allow_local_git

    # --- catalogs --------------------------------------------------------------------------------

    async def catalog(self) -> dict[str, Any]:
        """Every plugin the catalogs offer, and the catalogs that could not be read."""
        available, errors = await self._available()
        installed = {p.name: p for p in await self.repos.plugins.list()}
        plugins = [
            {
                **self._package_view(package),
                "catalog": catalog,
                "installed": installed[name].release if name in installed else None,
            }
            for name, (catalog, package) in available.items()
        ]
        return {"plugins": plugins, "errors": errors}

    async def _available(self) -> tuple[dict[str, tuple[str, PluginPackage]], list[dict[str, str]]]:
        """Plugins by name (the first catalog offering a name wins), with read errors."""
        found: dict[str, tuple[str, PluginPackage]] = {}
        errors: list[dict[str, str]] = []
        for source in self.catalogs:
            try:
                async with self._open(source, "", "") as (root, commit):
                    name, entries = read_catalog(root)
                    for entry in entries:
                        if entry["name"] in found:
                            continue
                        try:
                            package = await self._read_entry(root, commit, entry)
                        except HargentError as exc:
                            errors.append({"catalog": name, "plugin": entry["name"], "message": exc.message})
                            continue
                        if package.name != entry["name"]:
                            message = f"plugin.json names it '{package.name}'"
                            errors.append({"catalog": name, "plugin": entry["name"], "message": message})
                            continue
                        found[package.name] = (name, package)
            except HargentError as exc:
                errors.append({"catalog": source, "plugin": "", "message": exc.message})
        return found, errors

    async def _read_entry(self, root: Path, commit: str | None, entry: dict[str, Any]) -> PluginPackage:
        source = entry["source"]
        if isinstance(source, str) and "://" not in source:
            folder = root.joinpath(normalize_path(source)) if source.strip("./") else root
            if any(p.is_symlink() for p in [folder, *folder.parents] if p != root and p.is_relative_to(root)):
                raise InvalidPlugin(f"'{source}' is a link")
            if not folder.is_dir():
                raise InvalidPlugin(f"No folder '{source}' in the catalog")
            return read_plugin(folder, commit)
        repo, ref, path = _git_source(source)
        async with self._open(repo, ref, path) as (folder, plugin_commit):
            return read_plugin(folder, plugin_commit)

    @asynccontextmanager
    async def _open(self, source: str, ref: str, path: str) -> AsyncIterator[tuple[Path, str | None]]:
        """A local folder as it is, or a Git repository fetched for the time of the block; with its commit."""
        async with AsyncExitStack() as stack:
            if "://" in source:
                checkout = await stack.enter_async_context(
                    git.checkout(source, ref, allow_local=self.allow_local_git)
                )
                root, commit = checkout.root, checkout.sha
            else:
                root, commit = Path(source), None
                if not root.is_dir():
                    raise InvalidPlugin(f"No catalog folder '{source}'")
            yield (root.joinpath(normalize_path(path)) if path else root), commit

    # --- installed plugins -----------------------------------------------------------------------

    async def list(self) -> list[dict[str, Any]]:
        """Installed plugins, each with the update its catalog offers (if any)."""
        stored = await self.repos.plugins.list()
        available, _ = await self._available() if stored else ({}, [])
        return [await self._view(p, available.get(p.name, (None, None))[1]) for p in stored]

    async def get(self, name: str) -> dict[str, Any]:
        plugin = await self._stored(name)
        available, _ = await self._available()
        return await self._view(plugin, available.get(name, (None, None))[1])

    async def install(self, name: str) -> dict[str, Any]:
        available, _ = await self._available()
        if name not in available:
            raise NotFound(f"No catalog offers the plugin '{name}'", code="plugin_not_found")
        if await self.repos.plugins.get(name) is not None:
            raise Conflict(f"Plugin '{name}' is installed", code="plugin_installed")
        catalog, package = available[name]
        self._check_free(package.servers, [s.name for s in package.skills])
        plugin = await self.repos.plugins.create(
            name=name,
            description=package.description,
            release=package.version,
            catalog=catalog,
            manifest=package.manifest(),
            enabled=True,
        )
        for server in package.servers:
            await self._apply_server(plugin, server)
        for skill in package.skills:
            await self.skills.save(skill, "plugin", plugin_id=plugin.id)
        return await self._view(plugin, package)

    async def update(self, name: str) -> dict[str, Any]:
        """Applies the catalog's version: added, changed and removed servers and skills."""
        plugin = await self._stored(name)
        available, _ = await self._available()
        if name not in available:
            raise NotFound(f"No catalog offers the plugin '{name}' any more", code="plugin_not_found")
        _, package = available[name]
        changes = await self._changes(plugin, package)
        self._check_free(
            [s for s in package.servers if s.name in changes["servers"]["added"]], changes["skills"]["added"]
        )
        plugin = await self.repos.plugins.update(
            name, description=package.description, release=package.version, manifest=package.manifest()
        )
        for server_name in changes["servers"]["removed"]:
            await self.admin.remove_plugin_server(server_name)
        for server in package.servers:
            if server.name not in changes["servers"]["unchanged"]:
                await self._apply_server(plugin, server)
        for skill_name in changes["skills"]["removed"]:
            await self.repos.skills.delete(skill_name)
            self.skills.library.remove(skill_name)
        for skill in package.skills:
            if skill.name not in changes["skills"]["unchanged"]:
                await self.skills.save(skill, "plugin", plugin_id=plugin.id)
                await self._enable_skill(skill.name, plugin.enabled)
        return await self._view(plugin, package)

    async def set_enabled(self, name: str, enabled: bool) -> dict[str, Any]:
        """A disabled plugin's servers and skills stay, unavailable to agents."""
        plugin = await self.repos.plugins.update((await self._stored(name)).name, enabled=enabled)
        for server in self._servers(plugin):
            await self._apply_server(plugin, server)
        for skill_name in plugin.manifest.get("skills", []):
            await self._enable_skill(skill_name, enabled)
        return await self.get(name)

    async def set_values(self, name: str, values: dict[str, str]) -> dict[str, Any]:
        """Values for the plugin's `${VAR}`s; its servers are enabled once theirs are all filled in."""
        plugin = await self._stored(name)
        wanted = {v for s in self._servers(plugin) for v in s.variables}
        if unknown := sorted(set(values) - wanted):
            raise HargentError(f"The plugin has no value {unknown} to fill in", code="unknown_value")
        merged = {**self._values(plugin), **{k: v for k, v in values.items() if v}}
        plugin = await self.repos.plugins.update(name, values=self.box.seal(json.dumps(merged)))
        for server in self._servers(plugin):
            await self._apply_server(plugin, server)
        return await self.get(name)

    async def uninstall(self, name: str) -> None:
        """Removes the plugin's servers (with the users' credentials) and skills."""
        plugin = await self._stored(name)
        for server in self._servers(plugin):
            await self.admin.remove_plugin_server(server.name)
        for skill_name in plugin.manifest.get("skills", []):
            await self.repos.skills.delete(skill_name)
            self.skills.library.remove(skill_name)
        await self.repos.plugins.delete(name)

    # --- helpers ---------------------------------------------------------------------------------

    async def _stored(self, name: str) -> StoredPlugin:
        plugin = await self.repos.plugins.get(name)
        if plugin is None:
            raise NotFound(f"Plugin '{name}' is not installed", code="plugin_not_found")
        return plugin

    def _check_free(self, servers: list[PluginServer], skills: list[str]) -> None:
        for server in servers:
            if not self.admin.server_free(server.name):
                raise Conflict(f"An MCP server named '{server.name}' exists", code="name_taken")
        for skill in skills:
            if skill in self.skills.library.skills:
                raise Conflict(f"A skill named '{skill}' exists", code="name_taken")

    def _servers(self, plugin: StoredPlugin) -> list[PluginServer]:
        return [PluginServer(n, c) for n, c in plugin.manifest.get("servers", {}).items()]

    def _values(self, plugin: StoredPlugin) -> dict[str, str]:
        return json.loads(self.box.open(plugin.values)) if plugin.values else {}

    async def _apply_server(self, plugin: StoredPlugin, server: PluginServer) -> None:
        values = self._values(plugin)
        missing = [v for v in server.variables if v not in values]
        await self.admin.put_plugin_server(
            server.build(values), plugin.id, enabled=plugin.enabled and not missing
        )

    async def _enable_skill(self, name: str, enabled: bool) -> None:
        self.skills.library.put(await self.repos.skills.update(name, enabled=enabled))

    async def _changes(self, plugin: StoredPlugin, package: PluginPackage) -> dict[str, dict[str, list[str]]]:
        old_servers: dict[str, Any] = plugin.manifest.get("servers", {})
        new_servers = {s.name: s.config for s in package.servers}
        old_skills = set(plugin.manifest.get("skills", []))
        new_skills = {s.name: s for s in package.skills}
        same_skills = [
            n
            for n in sorted(old_skills & set(new_skills))
            if n in self.skills.library.skills and await self.skills.library.files(n) == new_skills[n].files
        ]
        return {
            "servers": _diff(
                set(old_servers),
                set(new_servers),
                [n for n in old_servers if old_servers[n] == new_servers.get(n)],
            ),
            "skills": _diff(old_skills, set(new_skills), same_skills),
        }

    def _package_view(self, package: PluginPackage) -> dict[str, Any]:
        return {
            "name": package.name,
            "description": package.description,
            "version": package.version,
            "author": package.author,
            "servers": [s.name for s in package.servers],
            "skills": [s.name for s in package.skills],
            "unused": package.unused,
        }

    async def _view(self, plugin: StoredPlugin, package: PluginPackage | None) -> dict[str, Any]:
        values = self._values(plugin)
        servers = self._servers(plugin)
        update = None
        if package is not None and package.version != plugin.release:
            changes = await self._changes(plugin, package)
            update = {
                "version": package.version,
                "changes": {
                    k: {c: v[c] for c in ("added", "changed", "removed")} for k, v in changes.items()
                },
            }
        return {
            "name": plugin.name,
            "description": plugin.description,
            "version": plugin.release,
            "author": plugin.manifest.get("author", ""),
            "catalog": plugin.catalog,
            "enabled": plugin.enabled,
            "servers": [
                {
                    "name": s.name,
                    "enabled": s.name not in self.admin.mcp.disabled,
                    "values": [{"name": v, "filled": v in values} for v in s.variables],
                }
                for s in servers
            ],
            "skills": [
                {
                    "name": n,
                    "enabled": n in self.skills.library.skills and self.skills.library.skills[n].enabled,
                }
                for n in plugin.manifest.get("skills", [])
            ],
            "unused": plugin.manifest.get("unused", []),
            "update": update,
        }


def _diff(old: set[str], new: set[str], unchanged: list[str]) -> dict[str, list[str]]:
    return {
        "added": sorted(new - old),
        "changed": sorted((old & new) - set(unchanged)),
        "removed": sorted(old - new),
        "unchanged": sorted(unchanged),
    }


def _git_source(source: Any) -> tuple[str, str, str]:
    """A catalog entry's Git source: `{"source": "github", "repo": "org/name"}`, `{"source": "url" | "git",
    "url": …}` (each with optional `ref` and `path`), or a URL."""
    if isinstance(source, str):
        return source, "", ""
    if isinstance(source, dict):
        ref, path = str(source.get("ref") or ""), str(source.get("path") or "")
        if source.get("source") == "github" and isinstance(source.get("repo"), str):
            return f"https://github.com/{source['repo']}.git", ref, path
        if source.get("source") in ("url", "git") and isinstance(source.get("url"), str):
            return source["url"], ref, path
    raise InvalidPlugin(f"Unknown plugin source {json.dumps(source)}")
