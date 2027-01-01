"""Contract suites: the behaviour every implementation of an interface must have.

Subclass a suite in your tests and provide its fixture; pytest then runs every check on your implementation.
Hargent runs them on its own implementations (memory and Redis, SQLite and Postgres, local and worker).

    class TestMyBus(EventBusContract):
        @pytest.fixture
        def make_bus(self):
            return lambda queue_size=10_000: MyBus(queue_size=queue_size)
"""

from __future__ import annotations

import asyncio
import operator
from collections.abc import Callable
from datetime import timedelta
from typing import Annotated, Any, TypedDict

import pytest

from hargent.domain.ids import new_id, utcnow
from hargent.domain.models import Event, Run
from hargent.interfaces.executor import RunJob
from hargent.interfaces.repositories import ActiveRunExists, Repositories

WAIT_S = 10


def event(thread_id: str, seq: int, type: str = "run.started", sub: int = 0) -> Event:
    return Event(
        id=new_id(),
        thread_id=thread_id,
        run_id=None,
        seq=seq,
        sub=sub,
        type=type,
        ns=[],
        data={},
        ts=utcnow(),
    )


async def new_run(repos: Repositories, **fields: Any) -> Run:
    """A user, a thread and a pending run on it."""
    user = await repos.users.create(
        email=f"{new_id().lower()}@example.com", name="Ada", roles=[], password_hash=None
    )
    thread = await repos.threads.create(agent_id="assistant", agent_version=1, owner_id=user.id, title="Test")
    return await repos.runs.create(thread_id=thread.id, agent_version=1, status="pending", **fields)


class EventBusContract:
    """Fixture `make_bus(queue_size=10_000)` returns a new, empty bus (closed by the fixture)."""

    async def test_recent_after_a_cursor(self, make_bus: Callable[..., Any]) -> None:
        bus = make_bus()
        for seq in (1, 2, 3):
            await bus.publish("t1", event("t1", seq))
        await bus.publish("t1", event("t1", 3, "message.delta", sub=1))
        await bus.publish("t2", event("t2", 1))
        recent = await bus.recent("t1", (2, 0))
        assert [(e.seq, e.sub) for e in recent] == [(3, 0), (3, 1)]
        assert [e.seq for e in await bus.recent("t1", None)] == [1, 2, 3, 3]

    async def test_replay_then_live_without_gap(self, make_bus: Callable[..., Any]) -> None:
        bus = make_bus()
        await bus.publish("t1", event("t1", 1))
        seen: list[int] = []

        async def read() -> None:
            async for e in bus.subscribe("t1", None, None):
                seen.append(e.seq)
                if e.seq == 50:
                    return

        reader = asyncio.create_task(read())
        for seq in range(2, 51):
            await bus.publish("t1", event("t1", seq))
            if seq == 3:
                await asyncio.sleep(0.05)  # the subscriber starts in the middle of the publishing
        await asyncio.wait_for(reader, WAIT_S)
        assert seen == list(range(1, 51))

    async def test_since_and_channels(self, make_bus: Callable[..., Any]) -> None:
        bus = make_bus()
        await bus.publish("t1", event("t1", 1, "run.started"))
        await bus.publish("t1", event("t1", 2, "tool.started"))
        seen: list[str] = []

        async def read() -> None:
            async for e in bus.subscribe("t1", (1, 0), {"tools"}):
                seen.append(e.type)
                if e.seq == 4:
                    return

        reader = asyncio.create_task(read())
        await asyncio.sleep(0.05)
        await bus.publish("t1", event("t1", 3, "run.completed"))
        await bus.publish("t1", event("t1", 4, "tool.completed"))
        await asyncio.wait_for(reader, WAIT_S)
        assert seen == ["tool.started", "tool.completed"]

    async def test_several_subscribers(self, make_bus: Callable[..., Any]) -> None:
        bus = make_bus()

        async def read() -> list[int]:
            got = []
            async for e in bus.subscribe("t1", None, None):
                got.append(e.seq)
                if e.seq == 3:
                    return got
            return got

        readers = [asyncio.create_task(read()) for _ in range(3)]
        await asyncio.sleep(0.1)
        for seq in (1, 2, 3):
            await bus.publish("t1", event("t1", seq))
        assert await asyncio.wait_for(asyncio.gather(*readers), WAIT_S) == [[1, 2, 3]] * 3

    async def test_slow_subscriber_is_dropped(self, make_bus: Callable[..., Any]) -> None:
        bus = make_bus(queue_size=5)
        stream = bus.subscribe("t1", None, None)
        first = asyncio.create_task(anext(stream))
        await asyncio.sleep(0.1)
        await bus.publish("t1", event("t1", 1))
        assert (await asyncio.wait_for(first, WAIT_S)).seq == 1
        for seq in range(2, 30):  # nobody reads: the queue fills up
            await bus.publish("t1", event("t1", seq))
        await asyncio.sleep(0.3)
        got = []
        with pytest.raises(StopAsyncIteration):
            while True:
                got.append((await asyncio.wait_for(anext(stream), WAIT_S)).seq)
        assert len(got) < 28  # the stream ended before the last events; the client reconnects and replays

    async def test_user_events_reach_only_that_user(self, make_bus: Callable[..., Any]) -> None:
        bus = make_bus()
        ready = {"ann": asyncio.Event(), "bob": asyncio.Event()}

        async def read(user_id: str, count: int) -> list[dict[str, Any]]:
            got = []
            async for e in bus.subscribe_user(user_id):
                got.append(e)
                ready[user_id].set()  # events published from now on reach the stream
                if len(got) == count:
                    return got
            return got

        ann = asyncio.create_task(read("ann", 3))
        bob = asyncio.create_task(read("bob", 2))
        await asyncio.wait_for(asyncio.gather(*(r.wait() for r in ready.values())), WAIT_S)
        await bus.publish_user("ann", {"type": "thread.created", "n": 1})
        await bus.publish_user("bob", {"type": "thread.created", "n": 2})
        await bus.publish_user("ann", {"type": "thread.deleted", "n": 3})
        assert await asyncio.wait_for(ann, WAIT_S) == [
            {"type": "ready"},
            {"type": "thread.created", "n": 1},
            {"type": "thread.deleted", "n": 3},
        ]
        assert await asyncio.wait_for(bob, WAIT_S) == [{"type": "ready"}, {"type": "thread.created", "n": 2}]

    async def test_user_events_after_ready_are_not_missed(self, make_bus: Callable[..., Any]) -> None:
        bus = make_bus()
        stream = bus.subscribe_user("ann")
        assert await asyncio.wait_for(anext(stream), WAIT_S) == {"type": "ready"}
        await bus.publish_user("ann", {"type": "inbox.created"})
        assert await asyncio.wait_for(anext(stream), WAIT_S) == {"type": "inbox.created"}
        await stream.aclose()

    async def test_slow_user_stream_ends(self, make_bus: Callable[..., Any]) -> None:
        bus = make_bus(queue_size=5)
        stream = bus.subscribe_user("ann")
        assert await asyncio.wait_for(anext(stream), WAIT_S) == {"type": "ready"}
        for n in range(30):  # nobody reads: the queue fills up
            await bus.publish_user("ann", {"type": "thread.updated", "n": n})
        await asyncio.sleep(0.3)
        got = []
        with pytest.raises(StopAsyncIteration):
            while True:
                got.append(await asyncio.wait_for(anext(stream), WAIT_S))
        assert len(got) < 30  # ended: the client connects again and reloads


class RepositoriesContract:
    """Fixture `repos`: migrated, empty repositories."""

    async def test_one_active_run_per_thread(self, repos: Repositories) -> None:
        run = await new_run(repos)
        with pytest.raises(ActiveRunExists):
            await repos.runs.create(thread_id=run.thread_id, agent_version=1, status="pending")
        assert await repos.runs.transition(run.id, ["pending"], "completed")
        assert not await repos.runs.transition(run.id, ["pending"], "running")
        await repos.runs.create(thread_id=run.thread_id, agent_version=1, status="pending")

    async def test_seq_is_unique_under_concurrent_writers(self, repos: Repositories) -> None:
        run = await new_run(repos)

        async def next_seq() -> int:
            async with repos.transaction():
                return await repos.threads.next_seq(run.thread_id)

        seqs = await asyncio.gather(*(next_seq() for _ in range(20)))
        assert sorted(seqs) == list(range(1, 21))

    async def test_claim_renew_release_and_expiry(self, repos: Repositories) -> None:
        run = await new_run(repos)
        soon = utcnow() + timedelta(seconds=30)
        claimed = await repos.runs.claim(run.id, "w1", soon)
        assert claimed is not None and (claimed.status, claimed.claimed_by, claimed.attempts) == (
            "running",
            "w1",
            1,
        )
        assert claimed.started_at is not None
        assert await repos.runs.claim(run.id, "w2", soon) is None
        assert await repos.runs.renew(run.id, "w2", soon) is None
        await repos.runs.update(run.id, cancel_requested_at=utcnow())
        renewed = await repos.runs.renew(run.id, "w1", utcnow() - timedelta(seconds=1))
        assert renewed is not None and renewed.cancel_requested_at is not None
        assert [r.id for r in await repos.runs.expired(utcnow())] == [run.id]
        assert await repos.runs.requeue_expired(run.id, utcnow())
        assert not await repos.runs.requeue_expired(run.id, utcnow())  # once
        again = await repos.runs.claim(run.id, "w2", soon)
        assert again is not None and again.attempts == 2 and again.started_at == claimed.started_at
        assert not await repos.runs.release(run.id, "w1")
        assert await repos.runs.release(run.id, "w2")
        released = await repos.runs.get(run.id)
        assert released is not None and (released.status, released.attempts) == ("pending", 1)
        assert [r.id for r in await repos.runs.unclaimed(utcnow() + timedelta(seconds=1))] == [run.id]

    async def test_system_values(self, repos: Repositories) -> None:
        assert await repos.system.get("k") is None
        assert sorted(await asyncio.gather(*(repos.system.increment("v") for _ in range(10)))) == list(
            range(1, 11)
        )
        assert await repos.system.put_if_absent("k", "a") == "a"
        assert await repos.system.put_if_absent("k", "b") == "a"
        deleted = await asyncio.gather(repos.system.delete("k"), repos.system.delete("k"))
        assert sorted(deleted) == [False, True]

    async def test_inbox_item_settles_once(self, repos: Repositories) -> None:
        run = await new_run(repos)
        [item] = await repos.inbox.create_many(
            [{"thread_id": run.thread_id, "run_id": run.id, "interrupt_id": "i1", "kind": "tool_approval"}]
        )
        results = await asyncio.gather(*(repos.inbox.settle(item.id, "expired") for _ in range(3)))
        assert sorted(results) == [False, False, True]

    async def test_a_users_sessions_are_revoked_but_one(self, repos: Repositories) -> None:
        user = await repos.users.create(email="s@example.com", name="S", roles=[], password_hash=None)
        other = await repos.users.create(email="o@example.com", name="O", roles=[], password_hash=None)
        later = utcnow() + timedelta(days=1)
        for owner, token in [(user, "a"), (user, "b"), (user, "c"), (other, "d")]:
            await repos.sessions.create(
                user_id=owner.id, token_hash=token, login_method="local", expires_at=later
            )
        await repos.sessions.revoke_user(user.id, keep="b")
        revoked = {
            token: (await repos.sessions.get_by_token_hash(token)).revoked_at is not None  # type: ignore[union-attr]
            for token in "abcd"
        }
        assert revoked == {"a": True, "b": False, "c": True, "d": False}
        await repos.sessions.revoke_user(user.id)
        assert (await repos.sessions.get_by_token_hash("b")).revoked_at is not None  # type: ignore[union-attr]

    async def test_oauth_flow_is_used_once(self, repos: Repositories) -> None:
        run = await new_run(repos)
        thread = await repos.threads.get(run.thread_id)
        assert thread is not None
        await repos.oauth_flows.create(
            state="s1",
            user_id=thread.owner_id,
            server="jira",
            secret="x",
            expires_at=utcnow() + timedelta(minutes=5),
        )
        claims = await asyncio.gather(*(repos.oauth_flows.claim("s1", utcnow()) for _ in range(3)))
        assert sum(c is not None for c in claims) == 1

    async def test_skill_files(self, repos: Repositories) -> None:
        files = {
            "SKILL.md": b"---\nname: notes\ndescription: Notes.\n---\nWrite notes.",
            "logo.png": b"\x89PNG\x00",
        }
        await repos.skills.create(files, name="notes", description="Notes.", source="editor")
        assert await repos.skills.files("notes") == files
        await repos.skills.update("notes", files={"SKILL.md": files["SKILL.md"]})
        assert set(await repos.skills.files("notes")) == {"SKILL.md"}


class ExecutorContract:
    """Fixture `make_executor(handler)`: a started executor calling `handler(job)` for each run, and the
    repositories its runs live in; stopped by the fixture."""

    async def test_runs_each_submitted_run_once(self, make_executor: Callable[..., Any]) -> None:
        done: list[str] = []
        finished = asyncio.Event()

        async def handler(job: RunJob) -> None:
            done.append(job.run_id)
            if len(done) == 3:
                finished.set()

        executor, repos = await make_executor(handler)
        runs = [await new_run(repos) for _ in range(3)]
        for run in runs:
            await executor.submit(RunJob(run_id=run.id, thread_id=run.thread_id, tenant_id=run.tenant_id))
        await asyncio.wait_for(finished.wait(), WAIT_S)
        await asyncio.sleep(0.2)
        assert sorted(done) == sorted(r.id for r in runs)

    async def test_an_ended_run_finishes_its_last_steps(self, make_executor: Callable[..., Any]) -> None:
        """A run is marked ended before its last events are written: the executor lets it finish them."""
        finished = asyncio.Event()

        async def handler(job: RunJob) -> None:
            await repos.runs.transition(job.run_id, ["pending", "running"], "completed", ended_at=utcnow())
            await asyncio.sleep(1.5)  # longer than a lease renewal
            finished.set()

        executor, repos = await make_executor(handler)
        run = await new_run(repos)
        await executor.submit(RunJob(run_id=run.id, thread_id=run.thread_id, tenant_id=run.tenant_id))
        await asyncio.wait_for(finished.wait(), WAIT_S)

    async def test_cancel_a_running_run(self, make_executor: Callable[..., Any]) -> None:
        started, cancelled = asyncio.Event(), asyncio.Event()

        async def handler(job: RunJob) -> None:
            started.set()
            try:
                await asyncio.sleep(60)
            except asyncio.CancelledError:
                cancelled.set()
                raise

        executor, repos = await make_executor(handler)
        run = await new_run(repos)
        await executor.submit(RunJob(run_id=run.id, thread_id=run.thread_id, tenant_id=run.tenant_id))
        await asyncio.wait_for(started.wait(), WAIT_S)
        await executor.cancel(run.id, "user")
        await asyncio.wait_for(cancelled.wait(), WAIT_S)

    async def test_stop_waits_for_runs_in_progress(self, make_executor: Callable[..., Any]) -> None:
        started, done = asyncio.Event(), asyncio.Event()

        async def handler(job: RunJob) -> None:
            started.set()
            await asyncio.sleep(0.2)
            done.set()

        executor, repos = await make_executor(handler)
        run = await new_run(repos)
        await executor.submit(RunJob(run_id=run.id, thread_id=run.thread_id, tenant_id=run.tenant_id))
        await asyncio.wait_for(started.wait(), WAIT_S)
        await executor.stop(drain=True)
        assert done.is_set()


class _Items(TypedDict):
    items: Annotated[list[str], operator.add]


class CheckpointStoreContract:
    """Fixture `checkpoint_store`: an opened store (closed by the fixture)."""

    async def test_a_graph_keeps_its_state(self, checkpoint_store: Any) -> None:
        from langgraph.graph import END, START, StateGraph

        builder = StateGraph(_Items)
        builder.add_node("add", lambda state: {"items": ["x"]})
        builder.add_edge(START, "add")
        builder.add_edge("add", END)
        graph = builder.compile(checkpointer=checkpoint_store.checkpointer())
        thread = {"thread_id": new_id()}
        await graph.ainvoke({"items": ["a"]}, {"configurable": thread, "metadata": {"run_id": "r1"}})
        result = await graph.ainvoke({"items": ["b"]}, {"configurable": thread, "metadata": {"run_id": "r2"}})
        assert result["items"] == ["a", "x", "b", "x"]
        state = await graph.aget_state({"configurable": thread})
        assert state.metadata.get("run_id") == "r2"  # Hargent finds the run that wrote the last checkpoint

    async def test_the_store_keeps_values(self, checkpoint_store: Any) -> None:
        store = checkpoint_store.store()
        namespace = ("users", new_id())
        await store.aput(namespace, "prefs", {"theme": "dark"})
        item = await store.aget(namespace, "prefs")
        assert item is not None and item.value == {"theme": "dark"}
