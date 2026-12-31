"""The contract suites (`hargent.testing.contracts`) on every implementation Hargent ships.

Redis and Postgres run with HARGENT_TEST_DATABASE_URL and HARGENT_TEST_REDIS_URL set
(`docker compose -f deploy/compose.test.yml up -d`); otherwise those classes are skipped.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import pytest

from hargent.config.settings import Settings
from hargent.events.bus import InMemoryEventBus
from hargent.events.redis import RedisEventBus, RedisSignals, redis_client
from hargent.execution.local import LocalExecutor
from hargent.execution.worker import WorkerExecutor, WorkerTimings
from hargent.storage.checkpoints import MemoryCheckpointStore, PostgresCheckpointStore, SqliteCheckpointStore
from hargent.storage.sql import SqlRepositories
from hargent.testing.contracts import (
    CheckpointStoreContract,
    EventBusContract,
    ExecutorContract,
    RepositoriesContract,
)
from tests.backends import fresh_backends, standard_backends_configured

needs_backends = pytest.mark.skipif(
    not standard_backends_configured(),
    reason="needs HARGENT_TEST_DATABASE_URL and HARGENT_TEST_REDIS_URL (deploy/compose.test.yml)",
)


def _sqlite(tmp_path: Path) -> SqlRepositories:
    return SqlRepositories(f"sqlite+aiosqlite:///{tmp_path / 'h.db'}")


@asynccontextmanager
async def _postgres() -> AsyncIterator[tuple[SqlRepositories, Any]]:
    async with fresh_backends() as b:
        url = Settings(database_url=b.database_url, _env_file=None).resolved_database_url
        repos = SqlRepositories(url)
        await repos.migrate()
        try:
            yield repos, b
        finally:
            await repos.close()


# --- event bus -------------------------------------------------------------------------------------------


class TestMemoryEventBus(EventBusContract):
    @pytest.fixture
    def make_bus(self) -> Callable[..., Any]:
        return lambda queue_size=10_000: InMemoryEventBus(queue_size=queue_size)


@needs_backends
class TestRedisEventBus(EventBusContract):
    @pytest.fixture
    async def make_bus(self) -> AsyncIterator[Callable[..., Any]]:
        async with fresh_backends() as b:
            redis = redis_client(b.redis_url)
            buses: list[RedisEventBus] = []

            def make(queue_size: int = 10_000) -> RedisEventBus:
                buses.append(RedisEventBus(redis, b.prefix, queue_size=queue_size))
                return buses[-1]

            yield make
            for bus in buses:
                await bus.close()
            await redis.aclose()


async def test_user_events_cross_processes_and_end_when_redis_drops_them():
    if not standard_backends_configured():
        pytest.skip("needs Postgres and Redis")
    async with fresh_backends() as b:
        redis = redis_client(b.redis_url)
        api, worker = RedisEventBus(redis, b.prefix), RedisEventBus(redis, b.prefix)
        try:
            stream = api.subscribe_user("ann")
            assert await anext(stream) == {"type": "ready"}
            await worker.publish_user("ann", {"type": "thread.created"})  # from another process
            assert await asyncio.wait_for(anext(stream), 5) == {"type": "thread.created"}

            # The API process loses its subscription: its user streams end, so browsers reconnect and reload.
            await redis.client_kill_filter(_type="pubsub")
            with pytest.raises(StopAsyncIteration):
                await asyncio.wait_for(anext(stream), 5)
            again = api.subscribe_user("ann")
            assert await asyncio.wait_for(anext(again), 5) == {"type": "ready"}
            await worker.publish_user("ann", {"type": "thread.updated"})
            assert await asyncio.wait_for(anext(again), 5) == {"type": "thread.updated"}
            await again.aclose()
        finally:
            await api.close()
            await worker.close()
            await redis.aclose()


# --- repositories ----------------------------------------------------------------------------------------


class TestSqliteRepositories(RepositoriesContract):
    @pytest.fixture
    async def repos(self, tmp_path: Path) -> AsyncIterator[SqlRepositories]:
        repos = _sqlite(tmp_path)
        await repos.migrate()
        yield repos
        await repos.close()


@needs_backends
class TestPostgresRepositories(RepositoriesContract):
    @pytest.fixture
    async def repos(self) -> AsyncIterator[SqlRepositories]:
        async with _postgres() as (repos, _):
            yield repos


# --- executors -------------------------------------------------------------------------------------------


class TestLocalExecutor(ExecutorContract):
    @pytest.fixture
    async def make_executor(self, tmp_path: Path) -> AsyncIterator[Callable[..., Any]]:
        repos = _sqlite(tmp_path)
        await repos.migrate()
        executors: list[LocalExecutor] = []

        async def make(handler: Any) -> tuple[LocalExecutor, SqlRepositories]:
            executors.append(LocalExecutor(handler))
            await executors[-1].start()
            return executors[-1], repos

        yield make
        for executor in executors:
            await executor.stop(drain=False)
        await repos.close()


@needs_backends
class TestWorkerExecutor(ExecutorContract):
    @pytest.fixture
    async def make_executor(self) -> AsyncIterator[Callable[..., Any]]:
        async with _postgres() as (repos, b):
            redis = redis_client(b.redis_url)
            signals = RedisSignals(redis, b.prefix)
            executors: list[WorkerExecutor] = []

            async def make(handler: Any) -> tuple[WorkerExecutor, SqlRepositories]:
                executor = WorkerExecutor(
                    repos,
                    redis,
                    b.prefix,
                    signals,
                    handler,
                    run_workers=True,
                    drain_s=5,
                    timings=WorkerTimings(lease_s=2, renew_s=0.5, reap_s=0.5, unclaimed_s=3),
                )
                executors.append(executor)
                await signals.start()
                await executor.start()
                return executor, repos

            yield make
            for executor in executors:
                await executor.stop(drain=False)
            await signals.stop()
            await redis.aclose()


# --- checkpoint stores -----------------------------------------------------------------------------------


class TestMemoryCheckpointStore(CheckpointStoreContract):
    @pytest.fixture
    async def checkpoint_store(self) -> MemoryCheckpointStore:
        return MemoryCheckpointStore()


class TestSqliteCheckpointStore(CheckpointStoreContract):
    @pytest.fixture
    async def checkpoint_store(self, tmp_path: Path) -> AsyncIterator[SqliteCheckpointStore]:
        store = SqliteCheckpointStore(tmp_path / "checkpoints.db")
        await store.open()
        yield store
        await store.close()


@needs_backends
class TestPostgresCheckpointStore(CheckpointStoreContract):
    @pytest.fixture
    async def checkpoint_store(self) -> AsyncIterator[PostgresCheckpointStore]:
        async with _postgres() as (repos, _):
            store = PostgresCheckpointStore(repos.url, startup_lock=repos.startup_lock)
            await store.open()
            yield store
            await store.close()
