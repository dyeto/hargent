"""CheckpointStore implementations: Postgres (production), SQLite file (one process), memory (tests)."""

from __future__ import annotations

from collections.abc import Callable
from contextlib import AbstractAsyncContextManager, AsyncExitStack, nullcontext
from pathlib import Path
from typing import Any

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver
from langgraph.store.base import BaseStore
from langgraph.store.memory import InMemoryStore
from langgraph.store.sqlite.aio import AsyncSqliteStore


class SqliteCheckpointStore:
    """Checkpoints and store in one SQLite file (development, single node)."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self._stack = AsyncExitStack()
        self._saver: AsyncSqliteSaver | None = None
        self._store: AsyncSqliteStore | None = None

    async def open(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._saver = await self._stack.enter_async_context(AsyncSqliteSaver.from_conn_string(str(self.path)))
        await self._saver.setup()
        self._store = await self._stack.enter_async_context(AsyncSqliteStore.from_conn_string(str(self.path)))
        await self._store.setup()

    async def close(self) -> None:
        await self._stack.aclose()

    def checkpointer(self) -> BaseCheckpointSaver:
        assert self._saver is not None, "CheckpointStore.open() not called"
        return self._saver

    def store(self) -> BaseStore:
        assert self._store is not None, "CheckpointStore.open() not called"
        return self._store


class PostgresCheckpointStore:
    """Checkpoints and store in Postgres, on one psycopg connection pool (shared by every process)."""

    def __init__(
        self,
        url: str,
        *,
        max_size: int = 10,
        startup_lock: Callable[[], AbstractAsyncContextManager[Any]] = nullcontext,
    ) -> None:
        self.conninfo = "postgresql://" + url.partition("://")[2]  # SQLAlchemy URL → libpq URL
        self.max_size = max_size
        self.startup_lock = startup_lock  # creating the tables: one process at a time
        self._pool: Any = None
        self._saver: BaseCheckpointSaver | None = None
        self._store: BaseStore | None = None

    async def open(self) -> None:
        from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
        from langgraph.store.postgres.aio import AsyncPostgresStore
        from psycopg.rows import dict_row
        from psycopg_pool import AsyncConnectionPool

        # autocommit and dict rows as the savers expect; no prepared statements, so PgBouncer works.
        self._pool = AsyncConnectionPool(
            self.conninfo,
            min_size=1,
            max_size=self.max_size,
            open=False,
            kwargs={"autocommit": True, "prepare_threshold": None, "row_factory": dict_row},
        )
        await self._pool.open(wait=True)
        self._saver = AsyncPostgresSaver(self._pool)
        self._store = AsyncPostgresStore(self._pool)
        async with self.startup_lock():
            await self._saver.setup()
            await self._store.setup()

    async def close(self) -> None:
        if self._pool is not None:
            await self._pool.close()

    def checkpointer(self) -> BaseCheckpointSaver:
        assert self._saver is not None, "CheckpointStore.open() not called"
        return self._saver

    def store(self) -> BaseStore:
        assert self._store is not None, "CheckpointStore.open() not called"
        return self._store


class MemoryCheckpointStore:
    """In-memory checkpoints and store (tests)."""

    def __init__(self) -> None:
        self._saver = InMemorySaver()
        self._store = InMemoryStore()

    async def open(self) -> None: ...
    async def close(self) -> None: ...

    def checkpointer(self) -> BaseCheckpointSaver:
        return self._saver

    def store(self) -> BaseStore:
        return self._store
