"""`hargent init`, `hargent db upgrade` and `hargent admin create-user`."""

from __future__ import annotations

import asyncio
import getpass
import secrets
import sys
from pathlib import Path

from hargent.auth.passwords import hash_password
from hargent.auth.service import MIN_PASSWORD_LENGTH
from hargent.config.settings import Settings
from hargent.storage.sql import SqlRepositories

YAML_TEMPLATE = """\
# Hargent configuration. Secrets are referenced by name: ${NAME} reads the environment or .env.

# default_model: openrouter:openrouter/free     # agents without `model` use it (default: fake)

models: []
#  - name: openrouter                            # referenced as openrouter:<model id>
#    base_url: https://openrouter.ai/api/v1
#    api_key: ${OPENROUTER_API_KEY}
#    models:                                     # optional: only these can be used; pickers show titles
#      - {key: openrouter/free, title: OpenRouter free}

mcp_servers: []
#  - {name: tickets, url: http://localhost:9000/mcp}          # transport: http (default), sse, stdio
#  - {name: files, transport: stdio, command: npx,
#     args: ["-y", "@modelcontextprotocol/server-filesystem", "/data"]}

agents:
  - name: assistant
    title: Assistant
    instructions: You are a helpful assistant.
    starters: ["What can you do?"]
#    tools:
#      mcp:
#        - {server: tickets, approval: ["@write"]}

# Tools that ask before running, for sources without their own `approval` list.
default_approval: ["@write", "@destructive"]
"""


def init(directory: Path) -> list[str]:
    """Write `hargent.yaml` and `.env` (with a new secret key); existing files are kept."""
    lines = []
    files = {
        "hargent.yaml": YAML_TEMPLATE,
        ".env": (
            "HARGENT_ENV=development\n"
            "HARGENT_PUBLIC_URL=http://localhost:8000\n"
            f"HARGENT_SECRET_KEY={secrets.token_urlsafe(48)}\n"
            "# Postgres + Redis + workers (docker compose --profile standard up):\n"
            f"POSTGRES_PASSWORD={secrets.token_urlsafe(24)}\n"
            "# HARGENT_DATABASE_URL=postgresql://hargent:<POSTGRES_PASSWORD>@localhost:5432/hargent\n"
            "# HARGENT_REDIS_URL=redis://localhost:6379/0\n"
            "# HARGENT_EXECUTOR=worker\n"
            "# OPENROUTER_API_KEY=\n"
        ),
    }
    for name, content in files.items():
        path = directory / name
        if path.exists():
            lines.append(f"kept      {path} (already exists)")
            continue
        path.write_text(content)
        if name == ".env":
            path.chmod(0o600)
        lines.append(f"created   {path}")
    lines += ["", "Next: hargent serve   (loads ./hargent.yaml; the first start prints a setup token)"]
    return lines


async def db_upgrade(settings: Settings) -> str:
    repos = SqlRepositories(settings.resolved_database_url)
    try:
        await repos.migrate()
    finally:
        await repos.close()
    return f"Database is up to date ({_safe_url(settings.resolved_database_url)})"


async def create_user(settings: Settings, email: str, name: str, password: str, admin: bool) -> str:
    if len(password) < MIN_PASSWORD_LENGTH:
        raise SystemExit(f"Password must have at least {MIN_PASSWORD_LENGTH} characters")
    repos = SqlRepositories(settings.resolved_database_url)
    try:
        await repos.migrate()
        if await repos.users.get_by_email(email):
            raise SystemExit(f"A user with email {email} already exists")
        roles = ["admin"] if admin else []
        await repos.users.create(
            email=email, name=name or email, roles=roles, password_hash=hash_password(password)
        )
    finally:
        await repos.close()
    return f"Created {'admin' if admin else 'user'} {email}"


HEALTH_TIMEOUT_S = 5


async def health(settings: Settings, executor: str) -> str | None:
    """None when the database answers, and Redis too with the `worker` executor; otherwise what failed (the
    exec probe of workers and the scheduler, `hargent health`)."""
    from sqlalchemy import text
    from sqlalchemy.ext.asyncio import create_async_engine

    from hargent.events.redis import redis_client

    engine = create_async_engine(settings.resolved_database_url)
    try:
        async with asyncio.timeout(HEALTH_TIMEOUT_S), engine.connect() as conn:
            await conn.execute(text("SELECT 1"))
    except Exception as exc:
        return f"database: {exc or type(exc).__name__}"
    finally:
        await engine.dispose()
    if executor != "worker":
        return None
    if not settings.redis_url:
        return "redis: HARGENT_REDIS_URL is not set"
    redis = redis_client(settings.redis_url)
    try:
        async with asyncio.timeout(HEALTH_TIMEOUT_S):
            await redis.ping()
    except Exception as exc:
        return f"redis: {exc or type(exc).__name__}"
    finally:
        await redis.aclose()
    return None


def read_password(from_stdin: bool) -> str:
    if from_stdin:
        return sys.stdin.readline().rstrip("\n")
    first = getpass.getpass("Password: ")
    if getpass.getpass("Repeat password: ") != first:
        raise SystemExit("Passwords do not match")
    return first


def _safe_url(url: str) -> str:
    """The database URL without its password."""
    if "@" not in url or "://" not in url:
        return url
    scheme, rest = url.split("://", 1)
    creds, host = rest.rsplit("@", 1)
    user = creds.split(":", 1)[0]
    return f"{scheme}://{user}:***@{host}"
