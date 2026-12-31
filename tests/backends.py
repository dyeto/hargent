"""Postgres + Redis for the tests, chosen by HARGENT_TEST_DATABASE_URL and HARGENT_TEST_REDIS_URL
(`docker compose -f deploy/compose.test.yml up -d` provides both).

Each test gets a fresh database, copied from a migrated template database (fast), and its own Redis prefix.
"""

from __future__ import annotations

import asyncio
import os
import threading
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

from hargent.config.settings import Settings
from hargent.domain.ids import new_id

SECRET_KEY = "test-secret-key-for-postgres-and-redis-backends"
_template_lock = asyncio.Lock()
_template: str | None = None


def standard_backends_configured() -> bool:
    return bool(os.environ.get("HARGENT_TEST_DATABASE_URL") and os.environ.get("HARGENT_TEST_REDIS_URL"))


@dataclass
class Backends:
    """Postgres + Redis for one test: one database and Redis prefix per data folder, so an app started with
    another data folder starts fresh, as it would on SQLite."""

    template: str
    redis_url: str
    databases: dict[str, tuple[str, str]] = field(default_factory=dict)  # data folder → (database, prefix)

    def settings(self, base: Settings) -> Settings:
        """`base` on these backends, with the worker executor and a worker in the API process."""
        key = str(base.data_dir.resolve())
        if key not in self.databases:
            name = f"t_{new_id().lower()}"
            _create_database(name, self.template)
            self.databases[key] = (name, f"t{new_id()[-10:].lower()}")
        name, prefix = self.databases[key]
        return base.model_copy(
            update={
                "database_url": _with_database(os.environ["HARGENT_TEST_DATABASE_URL"], name),
                "redis_url": self.redis_url,
                "redis_prefix": prefix,
                "executor": "worker",
                "worker_in_api": True,
                "scheduler_in_api": True,
                "worker_drain_s": 0.5,
                "secret_key": base.secret_key or SECRET_KEY,
            }
        )

    @property
    def database_url(self) -> str:
        """The database of the first data folder (for tests that use the backends directly)."""
        return _with_database(os.environ["HARGENT_TEST_DATABASE_URL"], self._first()[0])

    @property
    def prefix(self) -> str:
        return self._first()[1]

    def _first(self) -> tuple[str, str]:
        if not self.databases:
            self.settings(Settings(data_dir=Path(f"/nonexistent/{new_id()}"), _env_file=None))
        return next(iter(self.databases.values()))


def _with_database(url: str, name: str) -> str:
    parts = urlsplit(url)
    return urlunsplit(parts._replace(path=f"/{name}"))


async def _admin(sql: str) -> None:
    import psycopg

    url = os.environ["HARGENT_TEST_DATABASE_URL"]
    async with await psycopg.AsyncConnection.connect(url, autocommit=True) as conn:
        await conn.execute(sql)  # type: ignore[arg-type]


async def _template_database() -> str:
    """A database migrated to the latest revision, created once per head revision."""
    global _template
    async with _template_lock:
        if _template is not None:
            return _template
        import psycopg
        from alembic.script import ScriptDirectory

        from hargent.storage.checkpoints import PostgresCheckpointStore
        from hargent.storage.sql import SqlRepositories, _alembic_config

        base = os.environ["HARGENT_TEST_DATABASE_URL"]
        head = ScriptDirectory.from_config(_alembic_config(base)).get_current_head()
        name = f"hargent_template_{head}"
        async with await psycopg.AsyncConnection.connect(base, autocommit=True) as conn:
            found = await (
                await conn.execute("SELECT 1 FROM pg_database WHERE datname = %s", [name])
            ).fetchone()
        if not found:
            await _admin(f'CREATE DATABASE "{name}"')
            url = Settings(database_url=_with_database(base, name), _env_file=None).resolved_database_url
            repos = SqlRepositories(url)
            await repos.migrate()
            await repos.close()
            store = PostgresCheckpointStore(url)
            await store.open()
            await store.close()
        _template = name
        return name


@asynccontextmanager
async def fresh_backends() -> AsyncIterator[Backends]:
    backends = Backends(template=await _template_database(), redis_url=os.environ["HARGENT_TEST_REDIS_URL"])
    try:
        yield backends
    finally:
        for name, prefix in backends.databases.values():
            await _admin(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
            await _clear_redis(prefix)


def _create_database(name: str, template: str) -> None:
    """A copy of the template; when someone is connected to the template (a database tool, say), Postgres
    cannot copy it: the database is then created empty and migrated."""
    import psycopg

    try:
        _admin_sync(f'CREATE DATABASE "{name}" TEMPLATE "{template}"')
    except psycopg.errors.ObjectInUse:
        _admin_sync(f'CREATE DATABASE "{name}"')
        url = Settings(
            database_url=_with_database(os.environ["HARGENT_TEST_DATABASE_URL"], name), _env_file=None
        ).resolved_database_url
        thread = threading.Thread(target=lambda: asyncio.run(_migrate(url)))
        thread.start()
        thread.join()


async def _migrate(url: str) -> None:
    from hargent.storage.sql import SqlRepositories

    repos = SqlRepositories(url)
    await repos.migrate()
    await repos.close()


def _admin_sync(sql: str) -> None:
    import psycopg

    with psycopg.connect(os.environ["HARGENT_TEST_DATABASE_URL"], autocommit=True) as conn:
        conn.execute(sql)  # type: ignore[arg-type]


async def _clear_redis(prefix: str) -> None:
    from redis.asyncio import Redis

    redis = Redis.from_url(os.environ["HARGENT_TEST_REDIS_URL"])
    try:
        keys = [key async for key in redis.scan_iter(match=f"{prefix}:*", count=500)]
        if keys:
            await redis.delete(*keys)
    finally:
        await redis.aclose()
