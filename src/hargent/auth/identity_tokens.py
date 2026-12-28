"""The tokens users' identity providers give at sign-in, kept for MCP servers used on their behalf.

A user who signs in with OpenID Connect while an MCP server uses `auth_type: obo` has their tokens kept,
sealed. A call to such a server exchanges the user's access token for one meant for the server (OAuth
token exchange); exchanged tokens are cached in memory until shortly before they expire.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from collections.abc import Awaitable, Callable
from datetime import timedelta
from typing import Any

from hargent.domain.errors import HargentError
from hargent.domain.ids import as_utc, utcnow
from hargent.interfaces.login_method import LoginMethod
from hargent.interfaces.repositories import Repositories
from hargent.interfaces.secret_box import SecretBox

log = logging.getLogger(__name__)

MARGIN_S = 60  # renew a token this long before it expires


class IdentityTokens:
    def __init__(self, repos: Repositories, box: SecretBox, methods: dict[str, LoginMethod]) -> None:
        self.repos = repos
        self.box = box
        self.methods = methods
        # Whether tokens are kept at sign-in: set by the app (true while an MCP server uses `obo`).
        self.wanted: Callable[[], bool] = lambda: False
        # Called after a sign-in kept tokens (the app lists the tools of servers that had none yet).
        self.on_kept: Callable[[str], Awaitable[None]] | None = None
        self._exchanged: dict[tuple[str, str, str], tuple[str, float]] = {}  # → (token, expires at)
        self._locks: dict[str, asyncio.Lock] = {}

    async def keep(self, user_id: str, method: str, tokens: dict[str, Any]) -> None:
        """Keep the tokens of a sign-in, when an MCP server needs them."""
        if not self.wanted() or not tokens.get("access_token"):
            return
        await self._save(user_id, method, tokens, tokens.get("refresh_token"))
        if self.on_kept is not None:
            await self.on_kept(user_id)

    async def users(self) -> list[str]:
        return await self.repos.identity_tokens.users()

    async def exchange(self, user_id: str, audience: str, scopes: list[str]) -> str | None:
        """A token for `audience`, on behalf of the user; None when the user has no kept tokens (they
        signed in with a password, or before such a server was added)."""
        key = (user_id, audience, " ".join(scopes))
        token, expires_at = self._exchanged.get(key, ("", 0.0))
        if expires_at - MARGIN_S > time.time():
            return token
        async with self._locks.setdefault(user_id, asyncio.Lock()):
            access = await self._access_token(user_id)
            if access is None:
                return None
            method, subject = access
            result = await method.exchange(subject, audience, scopes)  # type: ignore[attr-defined]
        token = result["access_token"]
        self._exchanged[key] = (token, time.time() + float(result.get("expires_in") or 300))
        return token

    def forget(self, user_id: str, audience: str, scopes: list[str]) -> None:
        """The server refused an exchanged token: the next call exchanges again."""
        self._exchanged.pop((user_id, audience, " ".join(scopes)), None)

    async def _access_token(self, user_id: str) -> tuple[LoginMethod, str] | None:
        """The user's access token at their identity provider, refreshed when it is about to expire."""
        stored = await self.repos.identity_tokens.get(user_id)
        if stored is None or stored.method not in self.methods:
            return None
        method = self.methods[stored.method]
        secret = json.loads(self.box.open(stored.secret))
        fresh = (
            stored.expires_at is None or as_utc(stored.expires_at) - timedelta(seconds=MARGIN_S) > utcnow()
        )
        if fresh:
            return method, secret["access_token"]
        if not secret.get("refresh_token"):
            return None
        try:
            tokens = await method.refresh(secret["refresh_token"])  # type: ignore[attr-defined]
        except HargentError as exc:
            log.info("Cannot refresh the identity provider tokens of user %s: %s", user_id, exc.message)
            return None
        await self._save(
            user_id, stored.method, tokens, tokens.get("refresh_token") or secret["refresh_token"]
        )
        return method, tokens["access_token"]

    async def _save(self, user_id: str, method: str, tokens: dict[str, Any], refresh: str | None) -> None:
        expires_in = tokens.get("expires_in")
        expires_at = utcnow() + timedelta(seconds=float(expires_in)) if expires_in else None
        secret = self.box.seal(json.dumps({"access_token": tokens["access_token"], "refresh_token": refresh}))
        await self.repos.identity_tokens.put(user_id, method, secret, expires_at)
