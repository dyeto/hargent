"""Hargent sessions: issued after any login, checked on every request."""

from __future__ import annotations

import hmac
from datetime import timedelta

from fastapi import Request, Response

from hargent.auth.passwords import hash_token, new_token
from hargent.domain.errors import Forbidden, Unauthenticated
from hargent.domain.ids import as_utc, utcnow
from hargent.domain.models import Principal, User
from hargent.interfaces.repositories import Repositories

SESSION_COOKIE = "hargent_session"
CSRF_COOKIE = "hargent_csrf"
CSRF_HEADER = "x-csrf-token"
SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})


class SessionManager:
    def __init__(
        self, repos: Repositories, secret_key: str, *, secure: bool, ttl: timedelta = timedelta(days=7)
    ):
        self.repos = repos
        self.secret_key = secret_key
        self.secure = secure
        self.ttl = ttl

    async def issue(self, response: Response, user: User, method: str) -> None:
        token = new_token()
        await self.repos.sessions.create(
            user_id=user.id,
            token_hash=hash_token(token, self.secret_key),
            login_method=method,
            expires_at=utcnow() + self.ttl,
        )
        max_age = int(self.ttl.total_seconds())
        response.set_cookie(
            SESSION_COOKIE,
            token,
            max_age=max_age,
            httponly=True,
            secure=self.secure,
            samesite="lax",
            path="/",
        )
        response.set_cookie(
            CSRF_COOKIE,
            new_token(),
            max_age=max_age,
            httponly=False,
            secure=self.secure,
            samesite="lax",
            path="/",
        )

    async def revoke(self, request: Request, response: Response) -> None:
        if token := request.cookies.get(SESSION_COOKIE):
            await self.repos.sessions.revoke(hash_token(token, self.secret_key))
        response.delete_cookie(SESSION_COOKIE, path="/")
        response.delete_cookie(CSRF_COOKIE, path="/")

    async def end_others(self, request: Request, user_id: str) -> None:
        """End the user's sessions, except this request's (when it is theirs)."""
        token = request.cookies.get(SESSION_COOKIE)
        await self.repos.sessions.revoke_user(
            user_id, keep=hash_token(token, self.secret_key) if token else None
        )

    async def principal(self, request: Request) -> Principal | None:
        """Dispatch by credential type (13.1). Returns None when no credential is present."""
        if request.headers.get("authorization"):
            raise Unauthenticated("Unsupported credential type")
        token = request.cookies.get(SESSION_COOKIE)
        if not token:
            return None
        session = await self.repos.sessions.get_by_token_hash(hash_token(token, self.secret_key))
        if session is None or session.revoked_at is not None or as_utc(session.expires_at) <= utcnow():
            raise Unauthenticated("Session expired")
        user = await self.repos.users.get(session.user_id)
        if user is None or user.disabled:
            raise Unauthenticated("Session expired")
        if request.method not in SAFE_METHODS:
            self._check_csrf(request)
        return user.to_principal(await self.repos.groups.of_user(user.id))

    @staticmethod
    def _check_csrf(request: Request) -> None:
        cookie = request.cookies.get(CSRF_COOKIE, "")
        header = request.headers.get(CSRF_HEADER, "")
        if not cookie or not hmac.compare_digest(cookie, header):
            raise Forbidden("Missing or invalid CSRF token", code="csrf_failed")
