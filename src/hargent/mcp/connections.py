"""Users' own connections to per-user MCP servers: OAuth sign-in, token refresh, personal API keys.

Secrets are sealed in the database (`McpCredential`, one row per user and server). An OAuth sign-in
follows the MCP authorization spec: protected resource metadata → authorization server metadata →
client registration (once per server) → authorization code with PKCE → tokens.
"""

from __future__ import annotations

import asyncio
import json
import logging
import secrets
from datetime import timedelta
from typing import Any
from urllib.parse import urlencode, urlsplit

import httpx
from mcp.client.auth.oauth2 import PKCEParameters
from mcp.client.auth.utils import (
    build_oauth_authorization_server_metadata_discovery_urls,
    build_protected_resource_metadata_discovery_urls,
    create_client_registration_request,
    extract_resource_metadata_from_www_auth,
    handle_auth_metadata_response,
    handle_protected_resource_response,
    handle_registration_response,
)
from mcp.shared.auth import OAuthClientMetadata, OAuthMetadata

from hargent.auth.identity_tokens import IdentityTokens
from hargent.domain.errors import HargentError
from hargent.domain.ids import as_utc, utcnow
from hargent.domain.mcp import McpServer
from hargent.domain.models import StoredCredential
from hargent.interfaces.repositories import Repositories
from hargent.interfaces.secret_box import SecretBox
from hargent.mcp.errors import McpCallFailed
from hargent.net import AddressGuard

log = logging.getLogger(__name__)

FLOW_TTL = timedelta(minutes=15)
REFRESH_MARGIN = timedelta(seconds=60)  # refresh a token this long before it expires
HTTP_TIMEOUT_S = 15


class OAuthError(HargentError):
    def __init__(self, message: str) -> None:
        super().__init__(message, code="oauth_failed")


class Connections:
    """Connect, refresh and disconnect users' accounts on per-user MCP servers."""

    def __init__(
        self, repos: Repositories, box: SecretBox, transport: httpx.AsyncBaseTransport | None = None
    ):
        self.repos = repos
        self.box = box
        self.transport = transport  # tests route OAuth calls to an in-process server
        self.guard: AddressGuard | None = None  # checks OAuth calls for servers added in the admin console
        self.identity: IdentityTokens | None = None  # servers used on behalf of the user (`obo`)
        self._locks: dict[tuple[str, str], asyncio.Lock] = {}

    def _http(self, guard: AddressGuard | None = None) -> httpx.AsyncClient:
        transport = self.transport or (guard.transport() if guard is not None else None)
        return httpx.AsyncClient(timeout=HTTP_TIMEOUT_S, transport=transport, follow_redirects=False)

    # --- what a connection sends ------------------------------------------------------------------

    async def headers(self, server: McpServer, user_id: str) -> dict[str, str] | None:
        """Headers for the user's connection to the server; None when they are not connected."""
        if server.auth_type == "obo":
            token = await self._on_behalf_of(server, user_id)
            return {"Authorization": f"Bearer {token}"} if token else None
        async with self._locks.setdefault((user_id, server.name), asyncio.Lock()):
            stored = await self.repos.credentials.get(user_id, server.name)
            if stored is None:
                return None
            secret = json.loads(self.box.open(stored.secret))
            if stored.kind == "api_key":
                key = secret["key"]
                scheme = server.api_key.scheme
                return {server.api_key.header: f"{scheme} {key}" if scheme else key}
            if _expiring(stored):
                secret = await self._refresh(server, user_id, secret)
                if secret is None:
                    return None
            return {"Authorization": f"Bearer {secret['access_token']}"}

    async def used(self, server: McpServer, user_id: str) -> None:
        if server.auth_type != "obo":
            await self.repos.credentials.touch(user_id, server.name)

    async def rejected(self, server: McpServer, user_id: str) -> None:
        """The server refused the user's token or key: forget it, so they are asked to connect again."""
        log.info("MCP server %s rejected the credentials of user %s", server.name, user_id)
        if server.auth_type == "obo":
            if self.identity is not None:
                self.identity.forget(user_id, server.obo.audience, server.obo.scopes)
            return
        await self.repos.credentials.delete(user_id, server.name)

    async def users(self, server: McpServer) -> list[str]:
        """Users connected to the server, most recently used first."""
        if server.auth_type == "obo":
            return await self.identity.users() if self.identity is not None else []
        return await self.repos.credentials.users_of(server.name)

    async def _on_behalf_of(self, server: McpServer, user_id: str) -> str | None:
        if self.identity is None:
            return None
        try:
            return await self.identity.exchange(user_id, server.obo.audience, server.obo.scopes)
        except HargentError as exc:
            raise McpCallFailed(f"{server.title or server.name}: {exc.message}") from exc

    async def connected(self, user_id: str) -> list[StoredCredential]:
        return await self.repos.credentials.for_user(user_id)

    async def disconnect(self, server: str, user_id: str) -> None:
        await self.repos.credentials.delete(user_id, server)

    # --- personal API keys ------------------------------------------------------------------------

    async def save_key(self, server: McpServer, user_id: str, key: str) -> None:
        if server.auth_type != "api_key":
            raise HargentError(f"MCP server '{server.name}' does not take an API key", code="not_api_key")
        if not key.strip():
            raise HargentError("The key is empty", code="invalid_key")
        sealed = self.box.seal(json.dumps({"key": key.strip()}))
        await self.repos.credentials.put(user_id, server.name, kind="api_key", secret=sealed, expires_at=None)

    # --- OAuth sign-in ----------------------------------------------------------------------------

    async def start(self, server: McpServer, user_id: str, redirect_uri: str) -> str:
        """Begin a sign-in: returns the authorization URL to open in the user's browser."""
        if server.auth_type != "oauth" or not server.url:
            raise HargentError(f"MCP server '{server.name}' does not use OAuth", code="not_oauth")
        async with self._http(server.address_guard) as http:
            resource, scopes, metadata, auth_base = await self._discover(http, server)
            if metadata is None or metadata.authorization_endpoint is None or metadata.token_endpoint is None:
                raise OAuthError(f"MCP server '{server.name}' publishes no OAuth endpoints")
            client = await self._client(http, server, metadata, auth_base, redirect_uri, scopes)
        pkce = PKCEParameters.generate()
        state = secrets.token_urlsafe(32)
        flow = {
            "code_verifier": pkce.code_verifier,
            "client": client,
            "token_endpoint": str(metadata.token_endpoint),
            "redirect_uri": redirect_uri,
            "resource": resource,
            "guarded": server.address_guard is not None,
        }
        await self.repos.oauth_flows.create(
            state=state,
            user_id=user_id,
            server=server.name,
            secret=self.box.seal(json.dumps(flow)),
            expires_at=utcnow() + FLOW_TTL,
        )
        params = {
            "response_type": "code",
            "client_id": client["client_id"],
            "redirect_uri": redirect_uri,
            "state": state,
            "code_challenge": pkce.code_challenge,
            "code_challenge_method": "S256",
            "resource": resource,
        }
        if scopes:
            params["scope"] = " ".join(scopes)
        endpoint = str(metadata.authorization_endpoint)
        return f"{endpoint}{'&' if '?' in endpoint else '?'}{urlencode(params)}"

    async def check(self, server: McpServer) -> str:
        """The authorization server users will sign in with (its issuer); fails when there is none."""
        async with self._http(server.address_guard) as http:
            _, _, metadata, _ = await self._discover(http, server)
        if metadata is None or metadata.authorization_endpoint is None or metadata.token_endpoint is None:
            raise OAuthError(f"MCP server '{server.name}' publishes no OAuth endpoints")
        return str(metadata.issuer)

    async def finish(self, state: str, code: str, user_id: str) -> str:
        """Complete the user's sign-in from the callback; returns the server's name."""
        flow_row = await self.repos.oauth_flows.claim(state, utcnow())
        if flow_row is None:
            raise OAuthError("This sign-in link expired or was already used. Start again from the chat.")
        if flow_row.user_id != user_id:
            raise OAuthError("This sign-in was started by another user.")
        flow = json.loads(self.box.open(flow_row.secret))
        data = {
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": flow["redirect_uri"],
            "code_verifier": flow["code_verifier"],
            "resource": flow["resource"],
        }
        guard = self.guard if flow.get("guarded") else None
        tokens = await self._token_request(flow["token_endpoint"], flow["client"], data, guard)
        await self._save_tokens(user_id, flow_row.server, flow, tokens)
        return flow_row.server

    async def _save_tokens(
        self, user_id: str, server: str, flow: dict[str, Any], tokens: dict[str, Any]
    ) -> None:
        secret = {
            "access_token": tokens["access_token"],
            "refresh_token": tokens.get("refresh_token"),
            "token_endpoint": flow["token_endpoint"],
            "client": flow["client"],
            "resource": flow["resource"],
        }
        expires_in = tokens.get("expires_in")
        expires_at = utcnow() + timedelta(seconds=int(expires_in)) if expires_in else None
        sealed = self.box.seal(json.dumps(secret))
        await self.repos.credentials.put(user_id, server, kind="oauth", secret=sealed, expires_at=expires_at)

    async def _refresh(
        self, server: McpServer, user_id: str, secret: dict[str, Any]
    ) -> dict[str, Any] | None:
        """New tokens from the refresh token; None (and the connection dropped) when that fails."""
        if not secret.get("refresh_token"):
            await self.rejected(server, user_id)
            return None
        data = {
            "grant_type": "refresh_token",
            "refresh_token": secret["refresh_token"],
            "resource": secret["resource"],
        }
        try:
            tokens = await self._token_request(
                secret["token_endpoint"], secret["client"], data, server.address_guard
            )
        except OAuthError:
            await self.rejected(server, user_id)
            return None
        tokens.setdefault("refresh_token", secret["refresh_token"])  # servers may keep the old one
        await self._save_tokens(user_id, server.name, secret, tokens)
        return {**secret, **tokens}

    async def _token_request(
        self, endpoint: str, client: dict[str, Any], data: dict[str, Any], guard: AddressGuard | None
    ) -> dict[str, Any]:
        data = {**data, "client_id": client["client_id"]}
        auth = None
        if client.get("client_secret"):
            if client.get("token_endpoint_auth_method") == "client_secret_basic":
                auth = httpx.BasicAuth(client["client_id"], client["client_secret"])
            else:
                data["client_secret"] = client["client_secret"]
        async with self._http(guard) as http:
            try:
                r = await http.post(endpoint, data=data, auth=auth, headers={"Accept": "application/json"})
            except httpx.HTTPError as exc:
                raise OAuthError(f"Cannot reach the token endpoint: {exc}") from exc
        if r.status_code != 200:
            raise OAuthError(f"The token request failed ({r.status_code}): {r.text[:300]}")
        tokens = r.json()
        if not tokens.get("access_token"):
            raise OAuthError("The token response has no access token")
        return tokens

    async def _discover(
        self, http: httpx.AsyncClient, server: McpServer
    ) -> tuple[str, list[str], OAuthMetadata | None, str]:
        """(resource, scopes, authorization server metadata, authorization server base URL)."""
        url = server.url or ""
        www_auth = None
        try:  # an unauthenticated request answers 401 with the metadata URL
            probe = await http.get(url, headers={"Accept": "text/event-stream, application/json"})
            www_auth = extract_resource_metadata_from_www_auth(probe)
        except httpx.HTTPError:
            pass
        resource, scopes, auth_server = url, list(server.oauth.scopes), None
        for candidate in build_protected_resource_metadata_discovery_urls(www_auth, url):
            try:
                prm = await handle_protected_resource_response(await http.get(candidate))
            except httpx.HTTPError:
                continue
            if prm is not None:
                resource = str(prm.resource)
                auth_server = str(prm.authorization_servers[0]) if prm.authorization_servers else None
                scopes = scopes or list(prm.scopes_supported or [])
                break
        metadata = None
        for candidate in build_oauth_authorization_server_metadata_discovery_urls(auth_server, url):
            try:
                ok, metadata = await handle_auth_metadata_response(await http.get(candidate))
            except httpx.HTTPError:
                continue
            if metadata is not None or not ok:
                break
        parts = urlsplit(auth_server or url)
        return resource, scopes, metadata, f"{parts.scheme}://{parts.netloc}"

    async def _client(
        self,
        http: httpx.AsyncClient,
        server: McpServer,
        metadata: OAuthMetadata,
        auth_base: str,
        redirect_uri: str,
        scopes: list[str],
    ) -> dict[str, Any]:
        """The OAuth client: configured by the admin, or Hargent's registration (made once per server)."""
        if server.oauth.client_id:
            return {
                "client_id": server.oauth.client_id,
                "client_secret": server.oauth.client_secret,
                "token_endpoint_auth_method": "client_secret_post" if server.oauth.client_secret else "none",
            }
        issuer = str(metadata.issuer)
        if stored := await self.repos.oauth_clients.get(server.name):
            client = json.loads(self.box.open(stored))
            if client.get("redirect_uri") == redirect_uri and client.get("issuer") == issuer:
                return client
        wanted = OAuthClientMetadata(
            client_name="Hargent",
            redirect_uris=[redirect_uri],  # type: ignore[list-item]
            grant_types=["authorization_code", "refresh_token"],
            response_types=["code"],
            token_endpoint_auth_method="none",
            scope=" ".join(scopes) or None,
        )
        try:
            response = await http.send(create_client_registration_request(metadata, wanted, auth_base))
            info = await handle_registration_response(response)
        except Exception as exc:
            raise OAuthError(f"Hargent could not register with the authorization server: {exc}") from exc
        client = {
            "client_id": info.client_id,
            "client_secret": info.client_secret,
            "token_endpoint_auth_method": info.token_endpoint_auth_method or "none",
            "redirect_uri": redirect_uri,
            "issuer": issuer,
        }
        await self.repos.oauth_clients.put(server.name, self.box.seal(json.dumps(client)))
        return client


def _expiring(stored: StoredCredential) -> bool:
    return stored.expires_at is not None and as_utc(stored.expires_at) - REFRESH_MARGIN <= utcnow()


def connection_view(stored: StoredCredential) -> dict[str, Any]:
    return {
        "server": stored.server,
        "kind": stored.kind,
        "connected_at": stored.created_at,
        "last_used_at": stored.last_used_at,
    }
