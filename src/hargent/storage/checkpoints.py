"""CheckpointStore implementations: SQLite file for persistence, memory for tests."""

from __future__ import annotations

from contextlib import AsyncExitStack
from pathlib import Path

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
