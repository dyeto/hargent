"""Repositories: one repository per aggregate.

Calls made inside `async with repos.transaction():` share one unit of work (commit on success,
rollback on error). Calls made outside a transaction run in their own short transaction.
"""

from __future__ import annotations

from collections.abc import Sequence
from contextlib import AbstractAsyncContextManager
from datetime import datetime
from typing import Any, Protocol

from hargent.domain.models import (
    AuthSession,
    Event,
    Group,
    IdentityToken,
    InboxItem,
    Run,
    ShareLink,
    StoredAgent,
    StoredCredential,
    StoredMcpServer,
    StoredModelProvider,
    StoredOAuthFlow,
    StoredPlugin,
    Thread,
    User,
)
from hargent.domain.policy import QueryFilter
from hargent.domain.skills import Skill


class ActiveRunExists(Exception):
    """The thread already has a pending or running run."""


class UserRepo(Protocol):
    async def count(self) -> int: ...
    async def get(self, user_id: str) -> User | None: ...
    async def get_by_email(self, email: str) -> User | None: ...
    async def create(
        self,
        *,
        email: str,
        name: str,
        roles: list[str],
        password_hash: str | None,
        must_change_password: bool = False,
    ) -> User: ...
    async def list(self) -> list[User]: ...
    async def update(self, user_id: str, **fields: Any) -> None: ...
    async def get_by_identity(self, method: str, subject: str) -> User | None:
        """The user an identity provider's subject is tied to."""
        ...

    async def search(self, query: str, limit: int) -> list[User]:
        """Users whose email or name contains `query` (case ignored), by email."""
        ...

    async def get_many(self, user_ids: Sequence[str]) -> list[User]: ...

    async def add_identity(self, user_id: str, method: str, subject: str) -> None: ...


class SessionRepo(Protocol):
    async def create(
        self, *, user_id: str, token_hash: str, login_method: str, expires_at: datetime
    ) -> None: ...
    async def get_by_token_hash(self, token_hash: str) -> AuthSession | None: ...
    async def revoke(self, token_hash: str) -> None: ...


class ThreadRepo(Protocol):
    async def create(
        self,
        *,
        agent_id: str,
        agent_version: int,
        owner_id: str,
        title: str,
        model_override: str | None = None,
    ) -> Thread: ...
    async def get(self, thread_id: str, *, for_update: bool = False) -> Thread | None: ...
    async def list(self, where: QueryFilter, *, archived: bool = False, limit: int = 100) -> list[Thread]: ...
    async def update(self, thread_id: str, **fields: Any) -> None: ...
    async def delete(self, thread_id: str) -> None: ...
    async def count_for_agent(self, agent_id: str) -> int: ...

    async def next_seq(self, thread_id: str) -> int:
        """Atomically increment and return the thread's event sequence."""
        ...


class RunRepo(Protocol):
    async def create(self, **fields: Any) -> Run:
        """Raises `ActiveRunExists` when the thread already has a pending or running run."""
        ...

    async def get(self, run_id: str) -> Run | None: ...
    async def get_active(self, thread_id: str) -> Run | None: ...
    async def list_for_thread(self, thread_id: str, limit: int = 50) -> list[Run]: ...
    async def update(self, run_id: str, **fields: Any) -> None: ...

    async def transition(
        self, run_id: str, from_statuses: Sequence[str], to_status: str, **fields: Any
    ) -> bool:
        """Set `to_status` only if the run is in one of `from_statuses`; returns whether it changed."""
        ...


class EventRepo(Protocol):
    async def append(self, event: Event) -> None: ...
    async def list_after(self, thread_id: str, after_seq: int, limit: int = 5000) -> list[Event]: ...


class InboxRepo(Protocol):
    async def create_many(self, items: Sequence[dict[str, Any]]) -> list[InboxItem]: ...
    async def get(self, item_id: str) -> InboxItem | None: ...
    async def list_for_run(self, run_id: str) -> list[InboxItem]: ...
    async def list_pending(self, where: QueryFilter, *, thread_id: str | None = None) -> list[InboxItem]: ...
    async def update(self, item_id: str, **fields: Any) -> None: ...
    async def list_expired(self, now: datetime) -> list[InboxItem]:
        """Pending items whose `expires_at` has passed."""
        ...


class FeedbackRepo(Protocol):
    async def set(
        self, *, thread_id: str, message_id: str, user_id: str, rating: str | None, comment: str
    ) -> None:
        """Store or replace the user's rating of a message; `rating=None` removes it."""
        ...

    async def for_thread(self, thread_id: str, user_id: str) -> dict[str, str]:
        """message id → rating, for one user."""
        ...


class AgentRepo(Protocol):
    """Agents created in the admin console, with one frozen spec per published version."""

    async def list(self) -> list[StoredAgent]: ...
    async def get(self, name: str) -> StoredAgent | None: ...
    async def create(
        self,
        *,
        name: str,
        title: str,
        description: str,
        starters: list[str],
        spec: dict[str, Any],
        created_by: str | None,
    ) -> StoredAgent: ...
    async def update(self, name: str, **fields: Any) -> None:
        """Fields that are not versioned: title, description, starters, enabled."""
        ...

    async def publish(self, name: str, spec: dict[str, Any], created_by: str | None) -> int:
        """Store `spec` as the next version; returns its number."""
        ...

    async def spec(self, name: str, version: int) -> dict[str, Any] | None: ...
    async def delete(self, name: str) -> None: ...


class McpServerRepo(Protocol):
    async def list(self) -> list[StoredMcpServer]: ...
    async def get(self, name: str) -> StoredMcpServer | None: ...
    async def create(self, **fields: Any) -> StoredMcpServer: ...
    async def update(self, name: str, /, **fields: Any) -> StoredMcpServer:
        """Also increments `version` (connections and tool catalogs are keyed by it)."""
        ...

    async def delete(self, name: str) -> None: ...


class PluginRepo(Protocol):
    """Installed plugins."""

    async def list(self) -> list[StoredPlugin]: ...
    async def get(self, name: str) -> StoredPlugin | None: ...
    async def create(self, **fields: Any) -> StoredPlugin: ...
    async def update(self, name: str, /, **fields: Any) -> StoredPlugin: ...
    async def delete(self, name: str) -> None: ...


class SkillRepo(Protocol):
    """Skills added in the admin console or by plugins, with their files (`SKILL.md` included)."""

    async def list(self) -> list[Skill]: ...
    async def get(self, name: str) -> Skill | None: ...
    async def files(self, name: str) -> dict[str, bytes]:
        """Every file of the skill, by path."""
        ...

    async def git_token(self, name: str) -> str | None:
        """The sealed access token of a skill imported from a private repository."""
        ...

    async def create(self, files: dict[str, bytes], **fields: Any) -> Skill: ...
    async def update(self, name: str, /, files: dict[str, bytes] | None = None, **fields: Any) -> Skill:
        """`files` replace every file when given. Increments `version` when the files change."""
        ...

    async def delete(self, name: str) -> None: ...


class ModelProviderRepo(Protocol):
    async def list(self) -> list[StoredModelProvider]: ...
    async def get(self, name: str) -> StoredModelProvider | None: ...
    async def create(self, **fields: Any) -> StoredModelProvider: ...
    async def update(self, name: str, /, **fields: Any) -> StoredModelProvider: ...
    async def delete(self, name: str) -> None: ...


class UsageRepo(Protocol):
    async def add(self, rows: list[dict[str, Any]]) -> None:
        """One row per run and model: `run_id`, `thread_id`, `user_id`, `agent_id`, `model`, token
        counts and `cost`."""
        ...

    async def for_runs(self, run_ids: list[str]) -> dict[str, dict[str, Any]]:
        """Token counts and cost per run (summed over models)."""
        ...

    async def totals(self, group_by: str, since: datetime | None = None) -> list[dict[str, Any]]:
        """Sums per `user_id`, `agent_id` or `model` (key `key`), largest cost first."""
        ...


class CredentialRepo(Protocol):
    """Users' own connections to per-user MCP servers, one per user and server."""

    async def get(self, user_id: str, server: str) -> StoredCredential | None: ...
    async def put(
        self, user_id: str, server: str, *, kind: str, secret: str, expires_at: datetime | None
    ) -> None:
        """Create or replace."""
        ...

    async def touch(self, user_id: str, server: str) -> None:
        """Record that the connection was used now."""
        ...

    async def delete(self, user_id: str, server: str) -> None: ...
    async def delete_server(self, server: str) -> None:
        """Every user's connection to a server (its sign-in settings changed or it was removed)."""
        ...

    async def for_user(self, user_id: str) -> list[StoredCredential]: ...
    async def users_of(self, server: str) -> list[str]:
        """Users connected to a server, most recently used first."""
        ...


class OAuthFlowRepo(Protocol):
    async def create(
        self, *, state: str, user_id: str, server: str, secret: str, expires_at: datetime
    ) -> None: ...
    async def claim(self, state: str, now: datetime) -> StoredOAuthFlow | None:
        """Remove the flow and return it, if it exists and has not expired (a state is used once)."""
        ...


class OAuthClientRepo(Protocol):
    """Hargent's client registration per MCP server (sealed)."""

    async def get(self, server: str) -> str | None: ...
    async def put(self, server: str, secret: str) -> None: ...
    async def delete(self, server: str) -> None: ...


class GroupRepo(Protocol):
    async def list(self) -> list[Group]: ...
    async def get(self, group_id: str) -> Group | None: ...
    async def get_by_name(self, name: str) -> Group | None: ...
    async def search(self, query: str, limit: int) -> list[Group]:
        """Groups whose name or description contains `query` (case ignored), by name."""
        ...

    async def get_many(self, group_ids: Sequence[str]) -> list[Group]: ...
    async def create(self, name: str, description: str, member_ids: Sequence[str]) -> Group: ...
    async def update(self, group_id: str, name: str, description: str, member_ids: Sequence[str]) -> None: ...
    async def delete(self, group_id: str) -> None: ...
    async def of_user(self, user_id: str) -> list[str]:
        """Ids of the groups a user is a member of."""
        ...


class AclRepo(Protocol):
    """Who may do what with a resource: principals are `user:<id>` or `group:<id>`."""

    async def list(self, resource_type: str, permission: str) -> dict[str, list[str]]:
        """resource id → principals, for resources with at least one entry."""
        ...

    async def get(self, resource_type: str, resource_id: str, permission: str) -> list[str]: ...
    async def set(
        self, resource_type: str, resource_id: str, permission: str, principals: Sequence[str]
    ) -> None: ...
    async def remove_principal(self, principal: str) -> None: ...


class ShareRepo(Protocol):
    async def get_by_thread(self, thread_id: str) -> ShareLink | None: ...
    async def get_by_token(self, token: str) -> ShareLink | None: ...
    async def put(self, thread_id: str, owner_id: str, snapshot: dict[str, Any]) -> ShareLink:
        """Create the thread's link, or replace its snapshot (the link stays the same)."""
        ...

    async def delete(self, thread_id: str) -> None: ...
    async def list_for_owner(self, owner_id: str) -> list[ShareLink]: ...


class IdentityTokenRepo(Protocol):
    async def get(self, user_id: str) -> IdentityToken | None:
        """The user's most recently kept tokens."""
        ...

    async def put(self, user_id: str, method: str, secret: str, expires_at: datetime | None) -> None: ...
    async def users(self) -> list[str]:
        """Users with kept tokens, most recent first."""
        ...


class Repositories(Protocol):
    users: UserRepo
    sessions: SessionRepo
    threads: ThreadRepo
    runs: RunRepo
    events: EventRepo
    inbox: InboxRepo
    feedback: FeedbackRepo
    agents: AgentRepo
    mcp_servers: McpServerRepo
    plugins: PluginRepo
    skills: SkillRepo
    model_providers: ModelProviderRepo
    usage: UsageRepo
    credentials: CredentialRepo
    oauth_flows: OAuthFlowRepo
    oauth_clients: OAuthClientRepo
    groups: GroupRepo
    acl: AclRepo
    shares: ShareRepo
    identity_tokens: IdentityTokenRepo

    def transaction(self) -> AbstractAsyncContextManager[None]: ...
    async def migrate(self) -> None: ...
    async def pending_migrations(self) -> bool: ...
    async def close(self) -> None: ...
