"""AdminService: models, MCP servers, agents and users managed from the admin console.

Resources declared in code or `hargent.yaml` are listed read-only; an admin entry cannot take
their name. Changes apply to the running server: providers, MCP servers and agents are replaced
in place and cached graphs rebuild on their next run.
"""

from __future__ import annotations

import asyncio
import json
import logging
from datetime import timedelta
from fnmatch import fnmatchcase
from typing import Any, Literal
from urllib.parse import urlsplit

import httpx
from pydantic import SecretStr, ValidationError

from hargent.admin.schemas import (
    AgentAccessInput,
    AgentInput,
    GroupInput,
    McpServerInput,
    ModelProviderInput,
    UserCreate,
    UserUpdate,
)
from hargent.auth.passwords import hash_password
from hargent.auth.secret_box import is_masked
from hargent.auth.service import MIN_PASSWORD_LENGTH
from hargent.config.loader import AgentEntry
from hargent.config.settings import Settings
from hargent.domain.agent import Agent, AgentSpec, AnyAgent, LangGraphAgent, McpToolsRef, ToolsSpec
from hargent.domain.errors import Conflict, HargentError, NotFound
from hargent.domain.ids import utcnow
from hargent.domain.mcp import ApiKeySettings, McpServer, OAuthSettings, OboSettings
from hargent.domain.model_provider import ModelProviderConfig
from hargent.domain.models import (
    Group,
    Principal,
    StoredAgent,
    StoredAgentAdditions,
    StoredMcpServer,
    StoredModelProvider,
    User,
)
from hargent.domain.skills import SkillRef
from hargent.interfaces.repositories import Repositories
from hargent.interfaces.secret_box import SecretBox
from hargent.mcp.catalog import McpToolCatalog
from hargent.mcp.errors import McpAuthRequired
from hargent.mcp.pool import SessionPool
from hargent.mcp.provider import McpToolProvider
from hargent.net import AddressGuard
from hargent.runtime.models import DefaultModelProvider
from hargent.runtime.registry import AgentRegistry
from hargent.skills.library import SkillLibrary

log = logging.getLogger(__name__)

Source = Literal["code", "file", "admin", "plugin"]
Kind = Literal["agent", "mcp_server", "model_provider"]
LOOPBACK = {"localhost", "127.0.0.1", "::1"}
TEST_TIMEOUT_S = 20
MAX_LISTED_MODELS = 500


class AdminService:
    def __init__(
        self,
        repos: Repositories,
        box: SecretBox,
        settings: Settings,
        models: DefaultModelProvider | None,
        mcp: McpToolProvider,
        agents: AgentRegistry,
        declared: dict[Kind, dict[str, Source]],
        skills: SkillLibrary | None = None,
    ) -> None:
        self.repos = repos
        self.box = box
        self.settings = settings
        self.models = models
        self.mcp = mcp
        self.agents = agents
        self.declared = declared  # kind → name → "code" | "file"
        self.skills = skills
        self.plugin_servers: set[str] = set()  # MCP servers installed by plugins (read-only)
        # Checks the addresses of the MCP servers and model providers added here.
        self.guard = AddressGuard(settings.private_host_list, allow_loopback=settings.env == "development")
        agents.load_spec = repos.agents.spec

    # --- startup ---------------------------------------------------------------------------------

    async def load(self) -> None:
        """Put the stored providers, MCP servers and agents into the running registries."""
        if self.models is not None:
            for p in await self.repos.model_providers.list():
                if self._shadowed("model_provider", p.name):
                    continue
                self.models.put(self._provider(p))
        for s in await self.repos.mcp_servers.list():
            if not self._shadowed("mcp_server", s.name):
                await self.mcp.put(self._server(s))
                if s.plugin_id:
                    self.plugin_servers.add(s.name)
                if not s.enabled:
                    self.mcp.disabled.add(s.name)
        self.agents.access = await self.repos.acl.list("agent", "use")
        for a in await self.repos.agents.list():
            if self._shadowed("agent", a.name):
                continue
            spec = await self.repos.agents.spec(a.name, a.version)
            try:
                self.agents.put(self._agent(a, spec or {}), enabled=a.enabled)
            except (ValidationError, ValueError) as exc:
                log.warning("Admin agent '%s' cannot be loaded: %s", a.name, exc)
        for added in await self.repos.agent_additions.list():
            if added.name in self.agents.code:
                await self._add_to(added)

    async def reload(self) -> None:
        """Make memory match the database again (another process changed it): providers, MCP servers, agents,
        agent access and additions. Only what differs is replaced; removed entries disappear."""
        rebuild = False
        if self.models is not None:
            providers = {
                p.name: self._provider(p)
                for p in await self.repos.model_providers.list()
                if p.name not in self.declared["model_provider"]
            }
            for name in [n for n in self.models.providers if n not in self.declared["model_provider"]]:
                if name not in providers:
                    self.models.remove(name)
                    rebuild = True
            for name, provider in providers.items():
                if self.models.providers.get(name) != provider:
                    self.models.put(provider)
                    rebuild = True
        stored_servers = [
            s for s in await self.repos.mcp_servers.list() if s.name not in self.declared["mcp_server"]
        ]
        names = {s.name for s in stored_servers}
        for name in [n for n in self.mcp.servers if n not in self.declared["mcp_server"] and n not in names]:
            await self.mcp.remove(name)
            self.plugin_servers.discard(name)
            rebuild = True
        for stored in stored_servers:
            server = self._server(stored)
            if self.mcp.servers.get(stored.name) != server:
                await self.mcp.put(server)
                rebuild = True
            if stored.plugin_id:
                self.plugin_servers.add(stored.name)
            else:
                self.plugin_servers.discard(stored.name)
            if stored.enabled == (stored.name in self.mcp.disabled):
                rebuild = True
                (self.mcp.disabled.discard if stored.enabled else self.mcp.disabled.add)(stored.name)
        self.agents.access = await self.repos.acl.list("agent", "use")
        stored_agents = [a for a in await self.repos.agents.list() if a.name not in self.declared["agent"]]
        names = {a.name for a in stored_agents}
        for name in [n for n in self.agents.agents if n not in self.agents.declared and n not in names]:
            self.agents.remove(name)
        for stored_agent in stored_agents:
            spec = await self.repos.agents.spec(stored_agent.name, stored_agent.version)
            try:
                agent = self._agent(stored_agent, spec or {})
            except (ValidationError, ValueError) as exc:
                log.warning("Admin agent '%s' cannot be loaded: %s", stored_agent.name, exc)
                continue
            enabled = stored_agent.enabled
            if self.agents.agents.get(agent.name) != agent or enabled == (agent.name in self.agents.disabled):
                self.agents.put(agent, enabled=enabled)
        additions = {a.name: a for a in await self.repos.agent_additions.list()}
        for name in self.agents.code:
            added = additions.get(name)
            mcp = [McpToolsRef.model_validate(r) for r in added.mcp] if added else []
            skills = [SkillRef.model_validate(r) for r in added.skills] if added else []
            if self.agents.additions.get(name, ([], [])) != (mcp, skills):
                self.agents.add_to(name, mcp, skills)
        if rebuild:
            self.agents.invalidate()

    async def _add_to(self, added: StoredAgentAdditions) -> None:
        """Gives a code agent its additions; those its code now declares are dropped."""
        mcp = [McpToolsRef.model_validate(r) for r in added.mcp]
        skills = [SkillRef.model_validate(s) for s in added.skills]
        self.agents.add_to(added.name, mcp, skills)
        kept_mcp, kept_skills = self.agents.additions[added.name]
        if len(kept_mcp) < len(mcp) or len(kept_skills) < len(skills):
            log.info("Agent '%s' now declares some of its additions in code; they are dropped", added.name)
            await self._store_additions(added.name, kept_mcp, kept_skills)

    def _shadowed(self, kind: Kind, name: str) -> bool:
        if name in self.declared[kind]:
            log.warning("%s '%s' is declared in code or hargent.yaml; the admin entry is ignored", kind, name)
            return True
        return False

    # --- model providers -------------------------------------------------------------------------

    async def list_providers(self) -> list[dict[str, Any]]:
        stored = {p.name: p for p in await self.repos.model_providers.list()}
        out = []
        for name, provider in (self.models.providers if self.models else {}).items():
            source = self.declared["model_provider"].get(name, "admin")
            out.append(self._provider_view(provider, source, stored[name].version if name in stored else 1))
        return out

    async def create_provider(self, data: ModelProviderInput) -> dict[str, Any]:
        models = self._require_models()
        await self._check_free("model_provider", data.name, self.repos.model_providers.get)
        config = self._provider_config(data, None)
        stored = await self.repos.model_providers.create(**self._provider_fields(config))
        models.put(config)
        self.agents.invalidate()
        return self._provider_view(config, "admin", stored.version)

    async def update_provider(self, name: str, data: ModelProviderInput) -> dict[str, Any]:
        models = self._require_models()
        current = await self._stored(name, data.name, self.repos.model_providers.get, "model_provider")
        config = self._provider_config(data, self._provider(current))
        stored = await self.repos.model_providers.update(name, **self._provider_fields(config))
        models.put(config)
        self.agents.invalidate()
        return self._provider_view(config, "admin", stored.version)

    async def delete_provider(self, name: str) -> None:
        models = self._require_models()
        await self._stored(name, name, self.repos.model_providers.get, "model_provider")
        users = [a.name for a in self.agents.agents.values() if _uses_provider(a, name)]
        if users:
            raise Conflict(f"Model provider '{name}' is used by agents {users}", code="in_use")
        await self.repos.model_providers.delete(name)
        models.remove(name)
        self.agents.invalidate()

    async def test_provider(self, data: ModelProviderInput) -> dict[str, Any]:
        """The models the provider lists (OpenAI-compatible, Anthropic or Google model list)."""
        current = await self.repos.model_providers.get(data.name)
        config = self._provider_config(data, self._provider(current) if current else None)
        key = config.api_key.get_secret_value() if config.api_key else None
        try:
            async with self.guard.client(timeout=TEST_TIMEOUT_S, headers=config.headers) as http:
                if config.type == "anthropic":
                    base = (config.base_url or "https://api.anthropic.com").rstrip("/")
                    r = await http.get(
                        f"{base}/v1/models",
                        params={"limit": 1000},
                        headers={"x-api-key": key or "", "anthropic-version": "2023-06-01"},
                    )
                    ids = [m["id"] for m in r.raise_for_status().json().get("data", [])]
                elif config.type == "google":
                    r = await http.get(
                        "https://generativelanguage.googleapis.com/v1beta/models", params={"key": key or ""}
                    )
                    ids = [m["name"].removeprefix("models/") for m in r.raise_for_status().json()["models"]]
                else:
                    base = (config.base_url or "https://api.openai.com/v1").rstrip("/")
                    auth = {"Authorization": f"Bearer {key}"} if key else {}
                    r = await http.get(f"{base}/models", headers=auth)
                    ids = [m["id"] for m in r.raise_for_status().json().get("data", [])]
        except (httpx.HTTPError, KeyError, TypeError, ValueError) as exc:
            raise HargentError(f"The provider did not answer: {exc}", code="provider_unreachable") from exc
        return {"models": sorted(ids)[:MAX_LISTED_MODELS]}

    async def model_choices(self) -> list[dict[str, str]]:
        """Every model an agent can reference by name (providers that list their models, aliases)."""
        models = self.models
        if models is None:
            return []
        return [{"ref": m.ref, "title": m.title} for m in await models.list_models()]

    def _require_models(self) -> DefaultModelProvider:
        if self.models is None:
            raise Conflict("Models are provided by custom code", code="models_managed_in_code")
        return self.models

    def _provider_config(
        self, data: ModelProviderInput, current: ModelProviderConfig | None
    ) -> ModelProviderConfig:
        api_key = data.api_key
        if api_key is not None and is_masked(api_key):
            api_key = current.api_key.get_secret_value() if current and current.api_key else None
        headers = _keep_masked(data.headers, current.headers if current else {})
        try:
            return ModelProviderConfig(
                name=data.name,
                type=data.type,
                base_url=data.base_url or None,
                api_key=SecretStr(api_key) if api_key else None,
                headers=headers,
                models=data.models,
            )
        except ValidationError as exc:
            raise HargentError(str(exc), code="invalid_model_provider") from exc

    def _provider_fields(self, config: ModelProviderConfig) -> dict[str, Any]:
        return {
            "name": config.name,
            "type": config.type,
            "base_url": config.base_url,
            "api_key": self.box.seal(config.api_key.get_secret_value()) if config.api_key else None,
            "headers": self.box.seal(json.dumps(config.headers)) if config.headers else None,
            "models": [m.model_dump() for m in config.models],
        }

    def _provider(self, p: StoredModelProvider) -> ModelProviderConfig:
        return ModelProviderConfig(
            name=p.name,
            type=p.type,  # type: ignore[arg-type]
            base_url=p.base_url,
            api_key=SecretStr(self.box.open(p.api_key)) if p.api_key else None,
            headers=json.loads(self.box.open(p.headers)) if p.headers else {},
            models=p.models,  # type: ignore[arg-type]
        )

    def _provider_view(self, p: ModelProviderConfig, source: Source, version: int) -> dict[str, Any]:
        return {
            "name": p.name,
            "type": p.type,
            "base_url": p.base_url,
            "api_key": self.box.mask(p.api_key.get_secret_value()) if p.api_key else None,
            "headers": {k: self.box.mask(v) for k, v in p.headers.items()},
            "models": [m.model_dump() for m in p.models],
            "source": source,
            "editable": source == "admin",
            "version": version,
        }

    # --- MCP servers -----------------------------------------------------------------------------

    async def list_servers(self) -> list[dict[str, Any]]:
        return [self._server_view(s, self._server_source(name)) for name, s in self.mcp.servers.items()]

    def _server_source(self, name: str) -> Source:
        if name in self.plugin_servers:
            return "plugin"
        return self.declared["mcp_server"].get(name, "admin")

    async def put_plugin_server(self, server: McpServer, plugin_id: str, *, enabled: bool) -> None:
        """Create or replace an MCP server of a plugin; a disabled one gives agents no tools."""
        if server.url and "${" not in server.url:
            self._check_url(server.url)
        fields = {**self._server_fields(server), "plugin_id": plugin_id, "enabled": enabled}
        current = await self.repos.mcp_servers.get(server.name)
        if current is None:
            stored = await self.repos.mcp_servers.create(**fields)
        else:
            stored = await self.repos.mcp_servers.update(server.name, **fields)
            if _sign_in(self._server(current)) != _sign_in(server):
                await self.repos.credentials.delete_server(server.name)
                await self.repos.oauth_clients.delete(server.name)
        await self.mcp.put(server.model_copy(update={"version": stored.version}).guarded(self.guard))
        self.plugin_servers.add(server.name)
        if enabled:
            self.mcp.disabled.discard(server.name)
        else:
            self.mcp.disabled.add(server.name)
        self.agents.invalidate()

    async def remove_plugin_server(self, name: str) -> None:
        """Remove an MCP server of a plugin and the users' credentials for it."""
        await self.repos.mcp_servers.delete(name)
        await self.repos.credentials.delete_server(name)
        await self.repos.oauth_clients.delete(name)
        await self.mcp.remove(name)
        self.plugin_servers.discard(name)
        self.agents.invalidate()

    def server_free(self, name: str) -> bool:
        return name not in self.mcp.servers and name not in self.declared["mcp_server"]

    async def create_server(self, data: McpServerInput) -> dict[str, Any]:
        await self._check_free("mcp_server", data.name, self.repos.mcp_servers.get)
        server = self._server_from_input(data, None)
        stored = await self.repos.mcp_servers.create(**self._server_fields(server))
        await self.mcp.put(server.model_copy(update={"version": stored.version}))
        self.agents.invalidate()
        return self._server_view(self.mcp.server(data.name), "admin")

    async def update_server(self, name: str, data: McpServerInput) -> dict[str, Any]:
        self._not_plugin(name)
        current = await self._stored(name, data.name, self.repos.mcp_servers.get, "mcp_server")
        before = self._server(current)
        server = self._server_from_input(data, before)
        stored = await self.repos.mcp_servers.update(name, **self._server_fields(server))
        if _sign_in(before) != _sign_in(server):
            # Users' tokens and keys were for the previous sign-in settings.
            await self.repos.credentials.delete_server(name)
            await self.repos.oauth_clients.delete(name)
        await self.mcp.put(server.model_copy(update={"version": stored.version}))
        self.agents.invalidate()
        return self._server_view(self.mcp.server(name), "admin")

    async def delete_server(self, name: str) -> None:
        self._not_plugin(name)
        await self._stored(name, name, self.repos.mcp_servers.get, "mcp_server")
        users = [
            a.name for a in self.agents.agents.values() if any(r.server == name for r in a.spec.tools.mcp)
        ]
        if users:
            raise Conflict(f"MCP server '{name}' is used by agents {users}", code="in_use")
        await self.repos.mcp_servers.delete(name)
        await self.repos.credentials.delete_server(name)
        await self.repos.oauth_clients.delete(name)
        await self.mcp.remove(name)
        self.agents.invalidate()

    def _not_plugin(self, name: str) -> None:
        if name in self.plugin_servers:
            raise Conflict(
                f"MCP server '{name}' comes from a plugin: change it on the plugin's page", code="read_only"
            )

    async def test_server(self, data: McpServerInput) -> dict[str, Any]:
        """Connect with the given settings (nothing is saved) and list the server's tools."""
        current = await self.repos.mcp_servers.get(data.name)
        server = self._server_from_input(data, self._server(current) if current else None)
        if server.auth_type == "oauth":
            try:
                issuer = await self.mcp.pool.connections.check(server)
            except HargentError as exc:
                raise HargentError(exc.message, code="mcp_unreachable") from exc
            return {
                "tools": [],
                "note": f"Users sign in with {issuer}. Its tools are listed once someone connects.",
            }
        if server.auth_type == "api_key":
            return {
                "tools": [],
                "note": "Each user enters their own key. Its tools are listed once someone does.",
            }
        if server.auth_type == "obo":
            return {
                "tools": [],
                "note": "Calls use the account each user signs in to Hargent with (single sign-on). "
                "Its tools are listed once such a user has signed in.",
            }
        pool = SessionPool(connect_timeout_s=TEST_TIMEOUT_S)  # `server` is guarded
        try:
            tools = await asyncio.wait_for(McpToolCatalog(pool).discover(server), TEST_TIMEOUT_S)
        except Exception as exc:
            raise HargentError(f"Cannot list the server's tools: {exc}", code="mcp_unreachable") from exc
        finally:
            await pool.close()
        return {"tools": [_tool_view(t) for t in tools]}

    async def server_tools(self, name: str) -> dict[str, Any]:
        try:
            server = self.mcp.server(name)
        except KeyError as exc:
            raise NotFound(f"MCP server '{name}' not found", code="mcp_server_not_found") from exc
        try:
            tools = await self.mcp.catalog.tools(server)
        except McpAuthRequired as exc:
            raise HargentError(
                "Nobody has connected to this server yet: its tools are listed once someone does.",
                code="mcp_not_connected",
            ) from exc
        except Exception as exc:
            raise HargentError(f"Cannot list the server's tools: {exc}", code="mcp_unreachable") from exc
        return {"tools": [_tool_view(t) for t in tools]}

    def _server_from_input(self, data: McpServerInput, current: McpServer | None) -> McpServer:
        self._check_url(data.url)
        try:
            return McpServer(
                name=data.name,
                title=data.title,
                description=data.description,
                transport=data.transport,
                url=data.url,
                headers=_keep_masked(data.headers, current.headers if current else {}),
                auth_type=data.auth_type,
                oauth=_keep_masked_oauth(data.oauth, current.oauth if current else None),
                api_key=data.api_key,
                obo=data.obo,
                approval=data.approval,
                timeout_s=data.timeout_s,
            ).guarded(self.guard)
        except ValidationError as exc:
            raise HargentError(str(exc), code="invalid_mcp_server") from exc

    def _check_url(self, url: str) -> None:
        """https, or http for this machine (or any host in development); host in the allow-list."""
        parts = urlsplit(url)
        host = (parts.hostname or "").lower()
        if parts.scheme not in ("http", "https") or not host:
            raise HargentError("The URL must start with https:// and name a host", code="invalid_url")
        if parts.scheme == "http" and host not in LOOPBACK and self.settings.env != "development":
            raise HargentError("Use https:// (http:// is allowed for localhost only)", code="invalid_url")
        allowed = self.settings.mcp_allowed_host_list
        if allowed and not any(fnmatchcase(host, pattern) for pattern in allowed):
            raise HargentError(f"Host '{host}' is not in HARGENT_MCP_ALLOWED_HOSTS", code="host_not_allowed")

    def _server_fields(self, s: McpServer) -> dict[str, Any]:
        return {
            "name": s.name,
            "title": s.title,
            "description": s.description,
            "transport": s.transport,
            "url": s.url,
            "headers": self.box.seal(json.dumps(s.headers)) if s.headers else None,
            "auth_type": s.auth_type,
            "oauth": self.box.seal(s.oauth.model_dump_json()) if s.auth_type == "oauth" else None,
            "api_key": s.api_key.model_dump() if s.auth_type == "api_key" else None,
            "obo": s.obo.model_dump() if s.auth_type == "obo" else None,
            "approval": s.approval,
            "timeout_s": s.timeout_s,
        }

    def _server(self, s: StoredMcpServer) -> McpServer:
        return McpServer(
            name=s.name,
            title=s.title,
            description=s.description,
            transport=s.transport,  # type: ignore[arg-type]
            url=s.url,
            headers=json.loads(self.box.open(s.headers)) if s.headers else {},
            auth_type=s.auth_type,  # type: ignore[arg-type]
            oauth=OAuthSettings.model_validate_json(self.box.open(s.oauth)) if s.oauth else OAuthSettings(),
            api_key=ApiKeySettings.model_validate(s.api_key) if s.api_key else ApiKeySettings(),
            obo=OboSettings.model_validate(s.obo) if s.obo else OboSettings(),
            approval=s.approval,
            timeout_s=s.timeout_s,
            version=s.version,
        ).guarded(self.guard)

    def _server_view(self, s: McpServer, source: Source) -> dict[str, Any]:
        return {
            "name": s.name,
            "title": s.title,
            "description": s.description,
            "transport": s.transport,
            "url": s.url,
            "command": s.command,
            "headers": {k: self.box.mask(v) for k, v in s.headers.items()},
            "auth_type": s.auth_type,
            "oauth": {
                **s.oauth.model_dump(),
                "client_secret": self.box.mask(s.oauth.client_secret) if s.oauth.client_secret else None,
            },
            "api_key": s.api_key.model_dump(),
            "obo": s.obo.model_dump(),
            "approval": s.approval,
            "timeout_s": s.timeout_s,
            "source": source,
            "editable": source == "admin",
            "enabled": s.name not in self.mcp.disabled,
            "version": s.version,
        }

    # --- agents ----------------------------------------------------------------------------------

    async def list_agents(self) -> list[dict[str, Any]]:
        stored = {a.name: a for a in await self.repos.agents.list()}
        return [self._agent_view(a, stored.get(a.name)) for a in self.agents.agents.values()]

    async def get_agent(self, name: str) -> dict[str, Any]:
        return self._agent_view(self.agents.get(name), await self.repos.agents.get(name))

    async def create_agent(self, data: AgentInput, actor: Principal) -> dict[str, Any]:
        await self._check_free("agent", data.name, self.repos.agents.get)
        spec = await self._spec(data)
        stored = await self.repos.agents.create(
            name=data.name,
            title=data.title,
            description=data.description,
            starters=data.starters,
            spec=spec,
            created_by=actor.id,
        )
        if not data.enabled:
            await self.repos.agents.update(data.name, enabled=False)
            stored = stored.model_copy(update={"enabled": False})
        self.agents.put(self._agent(stored, spec), enabled=data.enabled)
        return await self.get_agent(data.name)

    async def update_agent(self, name: str, data: AgentInput, actor: Principal) -> dict[str, Any]:
        """Saves the shown fields; a changed spec is published as a new version."""
        current = await self._stored(name, data.name, self.repos.agents.get, "agent")
        spec = await self._spec(data)
        if spec != await self.repos.agents.spec(name, current.version):
            await self.repos.agents.publish(name, spec, actor.id)
        await self.repos.agents.update(
            name, title=data.title, description=data.description, starters=data.starters, enabled=data.enabled
        )
        stored = await self.repos.agents.get(name)
        assert stored is not None
        self.agents.put(self._agent(stored, spec), enabled=stored.enabled)
        return await self.get_agent(name)

    async def delete_agent(self, name: str) -> None:
        await self._stored(name, name, self.repos.agents.get, "agent")
        if await self.repos.threads.count_for_agent(name):
            raise Conflict(f"Agent '{name}' has conversations; disable it instead", code="agent_in_use")
        async with self.repos.transaction():
            await self.repos.agents.delete(name)
            await self.repos.acl.set("agent", name, "use", [])
        self.agents.remove(name)
        self.agents.access.pop(name, None)

    async def set_additions(
        self, name: str, mcp: list[McpToolsRef], skills: list[SkillRef]
    ) -> dict[str, Any]:
        """MCP servers and skills given to an agent declared in code or `hargent.yaml`, besides its own (which
        cannot be removed). Used from the next message."""
        agent = self.agents.get(name)
        if name not in self.agents.code:
            raise Conflict(f"Agent '{name}' is not declared in code: edit it instead", code="not_declared")
        own = self.agents.code[name]
        for ref in mcp:
            if ref.server in {r.server for r in own.mcp_refs}:
                raise Conflict(f"MCP server '{ref.server}' is set in code", code="read_only")
            if ref.server not in self.mcp.servers:
                raise HargentError(f"Unknown MCP server '{ref.server}'", code="unknown_mcp_server")
        for ref in skills:
            if ref.name in {s.name for s in own.skills}:
                raise Conflict(f"Skill '{ref.name}' is set in code", code="read_only")
            if self.skills is None or ref.name not in self.skills.skills:
                raise HargentError(f"Unknown skill '{ref.name}'", code="unknown_skill")
        for kind, names in (("MCP server", [r.server for r in mcp]), ("skill", [s.name for s in skills])):
            if duplicates := sorted({n for n in names if names.count(n) > 1}):
                raise HargentError(f"Each {kind} once: {duplicates}", code="duplicate")
        await self._store_additions(name, mcp, skills)
        self.agents.add_to(name, mcp, skills)
        if isinstance(agent, LangGraphAgent):  # built now, to tell whether its graph uses the additions
            try:
                await self.agents.graph(name, agent.version)
            except Exception:
                log.exception("Agent '%s' cannot be built", name)
        return await self.get_agent(name)

    async def _store_additions(self, name: str, mcp: list[McpToolsRef], skills: list[SkillRef]) -> None:
        fields = {"mcp": [r.model_dump(mode="json") for r in mcp], "skills": [s.model_dump() for s in skills]}
        if not mcp and not skills:
            await self.repos.agent_additions.delete(name)
        elif await self.repos.agent_additions.get(name):
            await self.repos.agent_additions.update(name, **fields)
        else:
            await self.repos.agent_additions.create(name=name, **fields)

    async def get_agent_access(self, name: str) -> dict[str, Any]:
        """Who may use the agent, with names: everyone, or the chosen groups and users."""
        self.agents.get(name)
        access = _access_view(self.agents.access.get(name, []))
        groups = await self.repos.groups.get_many(access["groups"])
        users = await self.repos.users.get_many(access["users"])
        return {
            "everyone": access["everyone"],
            "groups": [{"id": g.id, "name": g.name} for g in sorted(groups, key=lambda g: g.name)],
            "users": [_person(u) for u in sorted(users, key=lambda u: u.email)],
        }

    async def set_agent_access(self, name: str, data: AgentAccessInput) -> dict[str, Any]:
        """Every user, or only the chosen groups and users. Applies to every agent, declared in code too."""
        self.agents.get(name)
        principals: list[str] = []
        if not data.everyone:
            groups = {g.id for g in await self.repos.groups.list()}
            users = {u.id for u in await self.repos.users.list()}
            if unknown := [g for g in data.groups if g not in groups] + [
                u for u in data.users if u not in users
            ]:
                raise NotFound(f"Unknown groups or users: {unknown}", code="principal_not_found")
            principals = [*(f"group:{g}" for g in data.groups), *(f"user:{u}" for u in data.users)]
            if not principals:
                raise HargentError("Choose at least one group or user", code="access_empty")
        await self.repos.acl.set("agent", name, "use", principals)
        self.agents.access[name] = principals
        if not principals:
            self.agents.access.pop(name)
        return await self.get_agent(name)

    async def _spec(self, data: AgentInput) -> dict[str, Any]:
        """The versioned part of an agent, checked against the running servers and models."""
        for ref in [*data.tools.mcp, *(r for s in data.subagents for r in s.tools.mcp)]:
            if ref.server not in self.mcp.servers:
                raise HargentError(f"Unknown MCP server '{ref.server}'", code="unknown_mcp_server")
        for ref in data.skills:
            if self.skills is None or ref.name not in self.skills.skills:
                raise HargentError(f"Unknown skill '{ref.name}'", code="unknown_skill")
        if any(s.tools.native or s.tools.client for s in data.subagents):
            raise HargentError("Subagents take MCP tools only", code="unsupported_tools")
        own_models = [s.model for s in data.subagents if s.model]
        for model in [data.model or self.settings.default_model, *data.allowed_models, *own_models]:
            try:
                await self.agents.deps.models.chat_model(model)
            except Exception as exc:
                raise HargentError(f"Model '{model}' cannot be used: {exc}", code="invalid_model") from exc
        spec = AgentSpec(
            model=data.model or None,
            allowed_models=data.allowed_models,
            instructions=data.instructions,
            tools=ToolsSpec(mcp=data.tools.mcp),
            toolsets=data.toolsets,
            builtin_tools=data.builtin_tools,
            context=data.context,
            limits=data.limits,
            human_in_the_loop=data.human_in_the_loop,
            subagents=data.subagents,
            skills=data.skills,
        )
        return spec.model_dump(mode="json", by_alias=True)

    @staticmethod
    def _agent(stored: StoredAgent, spec: dict[str, Any]) -> Agent:
        return AgentEntry.model_validate(
            {
                **spec,
                "name": stored.name,
                "title": stored.title,
                "description": stored.description,
                "starters": stored.starters,
                "version": stored.version,
            }
        ).to_agent()

    def _agent_view(self, agent: AnyAgent, stored: StoredAgent | None) -> dict[str, Any]:
        source = self.declared["agent"].get(agent.name, "admin")
        spec = agent.spec.model_dump(mode="json", by_alias=True) if isinstance(agent, Agent) else None
        return {
            "name": agent.name,
            "title": agent.title,
            "description": agent.description,
            "starters": agent.starters,
            "kind": agent.kind,
            "version": agent.version,
            "enabled": agent.name not in self.agents.disabled,
            "source": source,
            "editable": source == "admin" and stored is not None,
            "code_tools": [t.name for c in agent.code_tools for t in c.tools],
            "spec": spec,
            "skills": [s.model_dump() for s in agent.spec.skills],
            "code": self._code_view(agent.name),
            "warnings": self._warnings(agent),
            "access": _access_view(self.agents.access.get(agent.name, [])),
        }

    def _code_view(self, name: str) -> dict[str, Any] | None:
        """For an agent declared in code: what its code sets (locked) and what an admin added."""
        if name not in self.agents.code:
            return None
        own = self.agents.code[name]
        mcp, skills = self.agents.additions.get(name, ([], []))
        return {
            "mcp": [r.model_dump(mode="json") for r in own.mcp_refs],
            "skills": [s.model_dump() for s in own.skills],
            "added_mcp": [r.model_dump(mode="json") for r in mcp],
            "added_skills": [s.model_dump() for s in skills],
        }

    def _warnings(self, agent: AnyAgent) -> list[str]:
        """What the agent uses that is missing or disabled, and additions its graph does not use."""
        warnings = [
            f"MCP server '{r.server}' is missing or disabled"
            for r in agent.spec.tools.mcp
            if r.server not in self.mcp.servers or r.server in self.mcp.disabled
        ]
        if self.skills is not None:
            warnings += [
                f"Skill '{n}' is missing or disabled" for n in self.skills.unavailable(agent.spec.skills)
            ]
        used = self.agents.langgraph.used.get(agent.name)
        mcp, skills = self.agents.additions.get(agent.name, ([], []))
        if isinstance(agent, LangGraphAgent) and used is not None:
            if skills and not used & {"skills", "middleware"}:
                warnings.append("The graph does not use deps.skills: the added skills are not used")
            if mcp and "tools" not in used:
                warnings.append("The graph does not use deps.tools: the added MCP servers are not used")
        return warnings

    # --- usage -----------------------------------------------------------------------------------

    async def usage(self, group_by: Literal["user", "agent", "model"], days: int | None) -> dict[str, Any]:
        """Token counts and cost per user, agent or model, over the last `days` (None: all time)."""
        since = utcnow() - timedelta(days=days) if days else None
        rows = await self.repos.usage.totals(group_by, since)
        # (label, detail) per key: name and email, title and name, title and model ref.
        labels: dict[str, tuple[str, str]] = {}
        if group_by == "user":
            labels = {u.id: (u.name or u.email, u.email) for u in await self.repos.users.list()}
        elif group_by == "agent":
            labels = {a.name: (a.title or a.name, a.name) for a in self.agents.agents.values()}
        elif group_by == "model":
            labels = {m.ref: (m.title, m.ref) for m in await self.agents.deps.models.list_models()}
        for row in rows:
            row["label"], row["detail"] = labels.get(row["key"], (row["key"], row["key"]))
        return {"group_by": group_by, "days": days, "rows": rows}

    # --- users -----------------------------------------------------------------------------------

    async def list_users(self, query: str | None = None, limit: int = 20) -> list[dict[str, Any]]:
        """Every user, or those matching `query` (at most `limit`)."""
        groups = await self.repos.groups.list()
        users = (
            await self.repos.users.list() if query is None else await self.repos.users.search(query, limit)
        )
        return [_user_view(u, groups) for u in users]

    # --- groups ----------------------------------------------------------------------------------

    async def list_groups(self, query: str | None = None, limit: int = 20) -> list[dict[str, Any]]:
        """Every group, or those matching `query` (at most `limit`)."""
        groups = (
            await self.repos.groups.list() if query is None else await self.repos.groups.search(query, limit)
        )
        return [_group_view(g) for g in groups]

    async def get_group(self, group_id: str) -> dict[str, Any]:
        """A group with its members' names and emails."""
        group = await self.repos.groups.get(group_id)
        if group is None:
            raise NotFound("Group not found", code="group_not_found")
        members = await self.repos.users.get_many(group.member_ids)
        return {**_group_view(group), "members": [_person(u) for u in sorted(members, key=lambda u: u.email)]}

    async def create_group(self, data: GroupInput) -> dict[str, Any]:
        await self._check_group(data, None)
        return _group_view(await self.repos.groups.create(data.name.strip(), data.description, data.members))

    async def update_group(self, group_id: str, data: GroupInput) -> dict[str, Any]:
        group = await self.repos.groups.get(group_id)
        if group is None:
            raise NotFound("Group not found", code="group_not_found")
        await self._check_group(data, group)
        await self.repos.groups.update(group_id, data.name.strip(), data.description, data.members)
        updated = await self.repos.groups.get(group_id)
        assert updated is not None
        return _group_view(updated)

    async def delete_group(self, group_id: str) -> None:
        """Delete a group; refused while it is in an agent's access (removing it could open the agent to
        everyone)."""
        group = await self.repos.groups.get(group_id)
        if group is None:
            raise NotFound("Group not found", code="group_not_found")
        access = await self.repos.acl.list("agent", "use")
        if agents := sorted(name for name, who in access.items() if f"group:{group_id}" in who):
            raise Conflict(
                f"Group '{group.name}' is in the access of {', '.join(agents)}: remove it there first",
                code="in_use",
                details={"agents": agents},
            )
        async with self.repos.transaction():
            await self.repos.acl.remove_principal(f"group:{group_id}")
            await self.repos.groups.delete(group_id)
        self.agents.access = await self.repos.acl.list("agent", "use")

    async def _check_group(self, data: GroupInput, current: Group | None) -> None:
        same = await self.repos.groups.get_by_name(data.name.strip())
        if same is not None and (current is None or same.id != current.id):
            raise Conflict("A group with this name exists", code="group_name_taken")
        users = {u.id for u in await self.repos.users.list()}
        if unknown := [m for m in data.members if m not in users]:
            raise NotFound(f"Unknown users: {unknown}", code="user_not_found")

    async def create_user(self, data: UserCreate) -> dict[str, Any]:
        _check_password(data.password)
        if await self.repos.users.get_by_email(data.email) is not None:
            raise Conflict("A user with this email exists", code="email_taken")
        user = await self.repos.users.create(
            email=data.email,
            name=data.name,
            roles=["admin"] if data.admin else [],
            password_hash=hash_password(data.password),
            must_change_password=True,
        )
        return _user_view(user)

    async def update_user(self, actor: Principal, user_id: str, data: UserUpdate) -> dict[str, Any]:
        user = await self.repos.users.get(user_id)
        if user is None:
            raise NotFound("User not found", code="user_not_found")
        if user.id == actor.id and (data.disabled or data.admin is False):
            raise Conflict(
                "You cannot disable yourself or remove your own admin role", code="cannot_change_self"
            )
        fields: dict[str, Any] = {}
        if data.name is not None:
            fields["name"] = data.name
        if data.disabled is not None:
            fields["disabled"] = data.disabled
        if data.admin is not None:
            others = [r for r in user.roles if r != "admin"]
            fields["roles"] = [*others, "admin"] if data.admin else others
        if data.password is not None:
            _check_password(data.password)
            fields["password_hash"] = hash_password(data.password)
            fields["must_change_password"] = user.id != actor.id
        if fields:
            await self.repos.users.update(user.id, **fields)
        updated = await self.repos.users.get(user.id)
        assert updated is not None
        return _user_view(updated)

    # --- shared ----------------------------------------------------------------------------------

    async def _check_free(self, kind: Kind, name: str, get: Any) -> None:
        if name in self.declared[kind]:
            where = "code" if self.declared[kind][name] == "code" else "hargent.yaml"
            raise Conflict(f"'{name}' is declared in {where}", code="name_taken")
        if await get(name) is not None:
            raise Conflict(f"'{name}' exists", code="name_taken")

    async def _stored(self, name: str, new_name: str, get: Any, kind: Kind) -> Any:
        if name in self.declared[kind]:
            raise Conflict(f"'{name}' is declared in code or hargent.yaml (read-only)", code="read_only")
        current = await get(name)
        if current is None:
            raise NotFound(f"'{name}' not found", code=f"{kind}_not_found")
        if new_name != name:
            raise HargentError("The name cannot change", code="name_immutable")
        return current


def _keep_masked(new: dict[str, str], current: dict[str, str]) -> dict[str, str]:
    """Header values sent back masked keep their stored value."""
    return {k: (current.get(k, "") if is_masked(v) else v) for k, v in new.items()}


def _keep_masked_oauth(new: OAuthSettings, current: OAuthSettings | None) -> OAuthSettings:
    """A client secret sent back masked keeps its stored value."""
    if new.client_secret and is_masked(new.client_secret):
        return new.model_copy(update={"client_secret": current.client_secret if current else None})
    return new


def _sign_in(server: McpServer) -> tuple[Any, ...]:
    """What users' connections depend on: changing it disconnects everyone."""
    return (
        server.url,
        server.auth_type,
        server.oauth.client_id,
        server.oauth.scopes,
        server.api_key.header,
        server.obo.audience,
        server.obo.scopes,
    )


def _uses_provider(agent: AnyAgent, provider: str) -> bool:
    refs = [agent.spec.model or "", *agent.spec.allowed_models]
    return any(ref.partition(":")[0] == provider for ref in refs)


def _tool_view(tool: Any) -> dict[str, Any]:
    return {"name": tool.name, "title": tool.title, "description": tool.description, "tags": tool.tags}


def _user_view(u: User, groups: list[Group] | None = None) -> dict[str, Any]:
    return {
        "id": u.id,
        "email": u.email,
        "name": u.name,
        "admin": "admin" in u.roles,
        "disabled": u.disabled,
        "created_at": u.created_at,
        "groups": [{"id": g.id, "name": g.name} for g in groups or [] if u.id in g.member_ids],
    }


def _person(u: User) -> dict[str, Any]:
    return {"id": u.id, "name": u.name, "email": u.email}


def _group_view(g: Group) -> dict[str, Any]:
    return {"id": g.id, "name": g.name, "description": g.description, "members": g.member_ids}


def _access_view(principals: list[str]) -> dict[str, Any]:
    ids = [p.partition(":") for p in principals]
    return {
        "everyone": not principals,
        "groups": [i for kind, _, i in ids if kind == "group"],
        "users": [i for kind, _, i in ids if kind == "user"],
    }


def _check_password(password: str) -> None:
    if len(password) < MIN_PASSWORD_LENGTH:
        raise HargentError(
            f"The password needs at least {MIN_PASSWORD_LENGTH} characters", code="weak_password"
        )
