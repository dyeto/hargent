"""Deployment settings, read from environment variables (and `.env`)."""

from __future__ import annotations

import secrets
from functools import cached_property
from pathlib import Path
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="HARGENT_", env_file=".env", extra="ignore")

    env: Literal["development", "production"] = "development"
    public_url: str = "http://localhost:8000"
    data_dir: Path = Path("./.hargent")
    database_url: str | None = None
    secret_key: str | None = None
    default_model: str = "fake"
    config: Path | None = None  # hargent.yaml to load
    auto_migrate: bool = True  # false: startup fails while migrations are pending (`hargent db upgrade`)
    log_level: str = "info"
    # MCP servers added in the admin console may only use these hosts (comma-separated, globs
    # allowed, e.g. `mcp.example.com,*.internal.example.com`); empty: any host.
    mcp_allowed_hosts: str = ""
    # MCP servers and model providers added in the admin console are refused when their host resolves to a
    # private address (loopback, private networks, link-local, metadata), except these host names
    # (comma-separated, globs allowed). In development this machine is allowed too.
    private_hosts: str = ""
    # Origins (comma-separated) of front ends on another domain allowed to call the API with cookies.
    cors_origins: str = ""
    # Message sends per user per minute, and password sign-in attempts per email and client IP per minute
    # (0: no limit).
    rate_limit_messages: int = 30
    rate_limit_logins: int = 5
    # Plugin catalogs: folders or Git repositories with a marketplace.json (comma-separated).
    plugin_catalogs: str = ""
    # Tool results over this many tokens are stored as files (agents may set their own limit; 0: never).
    large_result_tokens: int = 20000
    # With an agent's `toolsets: auto`, its MCP tools are loaded when needed once their definitions take
    # more than this many tokens (estimated as characters / 4).
    toolsets_threshold_tokens: int = 5000
    # Caps on one run, for agents whose `limits` set none.
    max_steps: int = 200
    run_timeout_s: float = 1800
    # Pending approvals and questions expire after this many seconds (0: never); the run then goes on as
    # if they were rejected or left unanswered.
    inbox_expiry_s: float = 0
    # What each answer shows on hover in the chat: comma-separated `tokens`, `cost` (overrides
    # `chat.show_usage` in hargent.yaml; empty: nothing).
    chat_show_usage: str | None = None
    # Chats shared by link open for anyone with the link, signed in or not (default: signed-in users).
    public_share: bool = False
    # OpenID Connect sign-in, next to local accounts (when `login` is not set in hargent.yaml).
    oidc_issuer: str = ""
    oidc_client_id: str = ""
    oidc_client_secret: str = ""
    oidc_title: str = ""  # label of the button on the login page
    oidc_scopes: str = "openid email profile"
    # Development only: no sign-in, every request is the admin `dev@localhost` (refused in production
    # and when the public URL is not localhost).
    no_login: bool = False
    # Production backends (see "Combinations" in the docs): `local` runs runs inside the API process (one
    # API process); `worker` sends them through Redis to `hargent worker` processes (Postgres and Redis).
    executor: Literal["local", "worker"] | None = None  # None: `executor` in hargent.yaml, then `local`
    redis_url: str = ""
    redis_prefix: str = "hargent"  # prefix of every Redis key and channel
    worker_concurrency: int | None = None  # runs one worker executes at once (default 10)
    worker_in_api: bool | None = None  # with `worker`: the API process also runs a worker
    worker_drain_s: float = 30  # on shutdown, how long a worker waits for its runs before handing them back
    # Schedules: users' tasks run by an agent at set times.
    schedules_enabled: bool | None = None  # None: `schedules.enabled` in hargent.yaml, then on
    schedules_per_user: int = 20
    schedules_min_interval_s: float = 300  # a cron firing more often is refused
    # With `worker`: the API process also runs the scheduler (default: `hargent scheduler` does). With
    # `local` it always runs in the API process.
    scheduler_in_api: bool | None = None
    # Events of each thread's last runs are kept (the history itself is read from checkpoints); older ones are
    # deleted once a day.
    event_retention_runs: int = 20

    @property
    def chat_show_usage_list(self) -> list[str] | None:
        if self.chat_show_usage is None:
            return None
        return [item.strip() for item in self.chat_show_usage.split(",") if item.strip()]

    @cached_property
    def resolved_database_url(self) -> str:
        if self.database_url:
            return database_url(self.database_url)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        return f"sqlite+aiosqlite:///{(self.data_dir / 'hargent.db').resolve()}"

    @property
    def uses_postgres(self) -> bool:
        return self.resolved_database_url.startswith("postgresql")

    @cached_property
    def checkpoint_path(self) -> Path:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        return (self.data_dir / "checkpoints.db").resolve()

    @cached_property
    def resolved_secret_key(self) -> str:
        """Secret from env, or generated once and stored in the data directory."""
        if self.secret_key:
            return self.secret_key
        self.data_dir.mkdir(parents=True, exist_ok=True)
        path = self.data_dir / "secret.key"
        if not path.exists():
            path.write_text(secrets.token_urlsafe(48))
            path.chmod(0o600)
        return path.read_text().strip()

    @property
    def mcp_allowed_host_list(self) -> list[str]:
        return [h.strip().lower() for h in self.mcp_allowed_hosts.split(",") if h.strip()]

    @property
    def private_host_list(self) -> list[str]:
        return _items(self.private_hosts)

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.rstrip("/") for o in _items(self.cors_origins)]

    @property
    def plugin_catalog_list(self) -> list[str]:
        return [c.strip() for c in self.plugin_catalogs.split(",") if c.strip()]

    @property
    def secure_cookies(self) -> bool:
        return self.public_url.startswith("https://")


def database_url(url: str) -> str:
    """The SQLAlchemy URL for `url`: Postgres goes through psycopg 3 (`postgresql://` and `postgres://` are
    read as `postgresql+psycopg://`); another Postgres driver is refused."""
    scheme, sep, rest = url.partition("://")
    if not sep:
        raise ValueError(f"HARGENT_DATABASE_URL is not a URL: {url!r}")
    if scheme in ("postgresql", "postgres", "postgresql+psycopg"):
        return f"postgresql+psycopg://{rest}"
    if scheme.startswith(("postgresql+", "postgres+")):
        raise ValueError(
            f"HARGENT_DATABASE_URL uses the Postgres driver '{scheme.partition('+')[2]}'; Hargent uses "
            "psycopg: start the URL with postgresql:// instead"
        )
    return url


def _items(value: str) -> list[str]:
    return [item.strip() for item in value.split(",") if item.strip()]
