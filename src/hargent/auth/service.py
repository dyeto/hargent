"""AuthService: login methods → user → Hargent session; first-run setup."""

from __future__ import annotations

import asyncio
import logging
import secrets

from fastapi import Response

from hargent.auth.identity_tokens import IdentityTokens
from hargent.auth.passwords import hash_password, verify_password
from hargent.auth.sessions import SessionManager
from hargent.domain.errors import Conflict, Forbidden, HargentError, Unauthenticated
from hargent.domain.models import ExternalIdentity, User
from hargent.interfaces.login_method import LoginMethod
from hargent.interfaces.repositories import Repositories
from hargent.interfaces.secret_box import SecretBox

log = logging.getLogger("hargent.setup")

MIN_PASSWORD_LENGTH = 10
SETUP_TOKEN = "setup_token"  # system value: the first-run setup token, sealed


class AuthService:
    def __init__(
        self,
        repos: Repositories,
        sessions: SessionManager,
        methods: list[LoginMethod],
        box: SecretBox | None = None,
    ) -> None:
        names = [m.name for m in methods]
        if len(names) != len(set(names)):
            raise ValueError(f"Duplicate login method names: {names}")
        self.repos = repos
        self.sessions = sessions
        self.methods = {m.name: m for m in methods}
        self.identity_tokens: IdentityTokens | None = None  # kept for MCP servers used on users' behalf
        self.box = box  # seals the setup token kept in the database (shared by every process)
        self.setup_token: str | None = None
        self._setup_lock = asyncio.Lock()

    async def sign_in(self, identity: ExternalIdentity, response: Response) -> User:
        user = await self.user_for(identity)
        if user is None or user.disabled:
            raise Unauthenticated("Unknown or disabled user")
        await self.sessions.issue(response, user, identity.method)
        if self.identity_tokens is not None and (tokens := identity.claims.get("tokens")):
            await self.identity_tokens.keep(user.id, identity.method, tokens)
        return user

    async def change_password(self, user_id: str, current: str, new: str) -> None:
        user = await self.repos.users.get(user_id)
        if user is None or not user.password_hash:
            raise Conflict(
                "Your account has no password: you sign in with single sign-on", code="no_password"
            )
        if not verify_password(current, user.password_hash):
            raise Forbidden("The current password is wrong", code="wrong_password")
        if len(new) < MIN_PASSWORD_LENGTH:
            raise HargentError(
                f"The password needs at least {MIN_PASSWORD_LENGTH} characters", code="weak_password"
            )
        if new == current:
            raise HargentError("Choose a password different from the current one", code="same_password")
        await self.repos.users.update(user.id, password_hash=hash_password(new), must_change_password=False)

    async def user_for(self, identity: ExternalIdentity) -> User | None:
        """The user an identity signs in as. Local accounts sign in by email. An identity provider's
        subject is tied to a user at its first sign-in: the local account with the same email when the
        provider says it checked the email, else a new regular user."""
        if identity.method == "local":
            return await self.repos.users.get_by_email(identity.email)
        user = await self.repos.users.get_by_identity(identity.method, identity.subject)
        if user is not None:
            return user
        if not identity.email:
            raise Unauthenticated("The identity provider sent no email", code="no_email")
        async with self.repos.transaction():
            user = await self.repos.users.get_by_email(identity.email)
            if user is None:
                user = await self.repos.users.create(
                    email=identity.email, name=identity.name or identity.email, roles=[], password_hash=None
                )
            elif not identity.email_verified:
                raise Forbidden(
                    "An account with this email already exists. Verify your email with your identity "
                    "provider first, or sign in with your password.",
                    code="account_exists",
                )
            await self.repos.users.add_identity(user.id, identity.method, identity.subject)
        return user

    # --- first-run setup -------------------------------------------------------------------

    async def setup_required(self) -> bool:
        return await self.repos.users.count() == 0

    async def prepare_setup(self) -> None:
        """Generate the one-time setup token and print it in the logs while no user exists."""
        if await self.setup_required():
            token = secrets.token_urlsafe(18)
            if self.box is not None:  # every process uses the token the first one stored
                token = self.box.open(
                    await self.repos.system.put_if_absent(SETUP_TOKEN, self.box.seal(token))
                )
            self.setup_token = token
            banner = "=" * 64
            log.warning(
                "\n%s\n  Hargent first-run setup\n  Open /setup and enter this setup token:\n\n      %s\n%s",
                banner,
                self.setup_token,
                banner,
            )

    async def complete_setup(
        self, token: str, email: str, name: str, password: str, response: Response
    ) -> User:
        async with self._setup_lock:
            if not await self.setup_required():
                raise Conflict("Setup is already complete", code="setup_complete")
            if not self.setup_token or not secrets.compare_digest(token.strip(), self.setup_token):
                raise Forbidden("Invalid setup token", code="invalid_setup_token")
            if len(password) < MIN_PASSWORD_LENGTH:
                raise Forbidden(
                    f"Password must have at least {MIN_PASSWORD_LENGTH} characters", code="weak_password"
                )
            if self.box is not None and not await self.repos.system.delete(SETUP_TOKEN):
                raise Conflict("Setup is already complete", code="setup_complete")  # another process did it
            user = await self.repos.users.create(
                email=email, name=name or email, roles=["admin"], password_hash=hash_password(password)
            )
            self.setup_token = None
        await self.sessions.issue(response, user, "local")
        return user
