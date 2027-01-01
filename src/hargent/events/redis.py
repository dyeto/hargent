"""Redis: the event bus (one stream per thread) and pub/sub signals between processes.

Redis wakes processes up; the database holds the truth. Events are kept in streams (a reader resumes from its
position after a reconnect); signals (cancel, configuration changed) are pub/sub messages, and every process
also checks the database after reconnecting, so a missed signal only delays it.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Any

from hargent.domain.ids import new_id
from hargent.domain.models import Event
from hargent.events.bus import READY, offer
from hargent.events.envelope import Cursor, channel_of, cursor_of

log = logging.getLogger(__name__)

BUFFER_SIZE = 5000  # events kept per thread
BUFFER_TTL_S = 3600  # kept one hour after the thread's last event
READ_BLOCK_MS = 2000
RETRY_S = 1.0
SUBSCRIBE_TIMEOUT_S = 10.0

SignalHandler = Callable[[str], Awaitable[None]]
ReconnectHandler = Callable[[], Awaitable[None]]


async def _confirmed(pubsub: Any, count: int) -> None:
    """Wait until Redis confirms `count` subscriptions: `subscribe` only sends the command, and a message
    published meanwhile on another connection could reach Redis first and be missed."""
    async with asyncio.timeout(SUBSCRIBE_TIMEOUT_S):
        while count:
            message = await pubsub.get_message(timeout=SUBSCRIBE_TIMEOUT_S)
            if message is not None and message["type"] in ("subscribe", "psubscribe"):
                count -= 1


def redis_client(url: str) -> Any:
    """A Redis client (connection pool) for `url`; needs the `redis` extra (`pip install hargent[redis]`)."""
    try:
        from redis.asyncio import Redis
    except ImportError as exc:  # pragma: no cover - depends on the installed extras
        raise RuntimeError("HARGENT_REDIS_URL needs the redis extra: pip install 'hargent[redis]'") from exc
    return Redis.from_url(url, health_check_interval=30)


class MemorySignals:
    """Signals within one process: handlers are called at once."""

    def __init__(self) -> None:
        self._handlers: dict[str, list[SignalHandler]] = {}

    def on(self, channel: str, handler: SignalHandler) -> None:
        self._handlers.setdefault(channel, []).append(handler)

    def on_reconnect(self, handler: ReconnectHandler) -> None: ...

    async def publish(self, channel: str, message: str) -> None:
        for handler in self._handlers.get(channel, []):
            await handler(message)

    async def start(self) -> None: ...
    async def stop(self) -> None: ...


class RedisSignals:
    """Pub/sub between processes on `{prefix}:{channel}`. After a lost connection the subscription is made
    again and the reconnect handlers run (they read what was missed from the database)."""

    def __init__(self, redis: Any, prefix: str) -> None:
        self.redis = redis
        self.prefix = prefix
        self._handlers: dict[str, list[SignalHandler]] = {}
        self._reconnect: list[ReconnectHandler] = []
        self._task: asyncio.Task[None] | None = None
        self._ready = asyncio.Event()

    def on(self, channel: str, handler: SignalHandler) -> None:
        self._handlers.setdefault(channel, []).append(handler)

    def on_reconnect(self, handler: ReconnectHandler) -> None:
        self._reconnect.append(handler)

    async def publish(self, channel: str, message: str) -> None:
        await self.redis.publish(f"{self.prefix}:{channel}", message)

    async def start(self) -> None:
        if self._handlers and self._task is None:
            self._task = asyncio.create_task(self._listen(), name="hargent:signals")
            await asyncio.wait_for(self._ready.wait(), 10)

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task
            self._task = None

    async def _listen(self) -> None:
        channels = {f"{self.prefix}:{c}": c for c in self._handlers}
        first = True
        while True:
            pubsub = self.redis.pubsub()
            try:
                await pubsub.subscribe(*channels)
                await _confirmed(pubsub, len(channels))
                self._ready.set()
                if not first:
                    log.info("Reconnected to Redis")
                    for reconnected in self._reconnect:
                        await _safely(reconnected())
                first = False
                async for message in pubsub.listen():
                    if message.get("type") != "message":
                        continue
                    channel = channels.get(_text(message["channel"]))
                    for handler in self._handlers.get(channel or "", []):
                        await _safely(handler(_text(message["data"])))
            except asyncio.CancelledError:
                raise
            except Exception:
                log.warning("Lost the Redis subscription; reconnecting", exc_info=True)
                await asyncio.sleep(RETRY_S)
            finally:
                with contextlib.suppress(Exception):
                    await pubsub.aclose()


class RedisEventBus:
    """`EventBus` on Redis: one stream per thread (`{prefix}:events:{thread_id}`) is the replay buffer, every
    event included (token deltas too). One reading loop per process serves all its subscribers.

    Users' events go through pub/sub, one channel per user (`{prefix}:user:{user_id}`); each process with user
    streams listens to them all with one pattern subscription. When that subscription breaks, the process
    ends its user streams: the browsers connect again and reload what they show."""

    def __init__(
        self, redis: Any, prefix: str, buffer_size: int = BUFFER_SIZE, queue_size: int = 10_000
    ) -> None:
        self.redis = redis
        self.prefix = prefix
        self.buffer_size = buffer_size
        self.queue_size = queue_size
        # thread id → [last stream id read, subscriber queues]
        self._watched: dict[str, tuple[list[str], set[asyncio.Queue[Event | None]]]] = {}
        self._wake = f"{prefix}:wake:{new_id()}"  # a stream of this process, to interrupt the blocking read
        self._wake_id = "0-0"
        self._reader: asyncio.Task[None] | None = None
        self._changed = asyncio.Event()
        self._users: dict[str, set[asyncio.Queue[dict[str, Any] | None]]] = {}
        self._user_reader: asyncio.Task[None] | None = None
        self._users_ready = asyncio.Event()

    def _key(self, thread_id: str) -> str:
        return f"{self.prefix}:events:{thread_id}"

    async def publish(self, thread_id: str, event: Event) -> None:
        key = self._key(thread_id)
        async with self.redis.pipeline(transaction=False) as pipe:
            pipe.xadd(key, {"e": event.model_dump_json()}, maxlen=self.buffer_size, approximate=True)
            pipe.expire(key, BUFFER_TTL_S)
            await pipe.execute()

    async def recent(self, thread_id: str, since: Cursor | None) -> list[Event]:
        last = since or (-1, 0)
        events = [_event(fields) for _, fields in await self.redis.xrange(self._key(thread_id))]
        return [e for e in events if cursor_of(e) > last]

    async def subscribe(
        self, thread_id: str, since: Cursor | None, channels: set[str] | None
    ) -> AsyncIterator[Event]:
        queue: asyncio.Queue[Event | None] = asyncio.Queue(self.queue_size)
        try:
            await self._watch(thread_id, queue)  # before reading the buffer: no gap
            last = since or (-1, 0)
            for event in await self.recent(thread_id, last):
                last = cursor_of(event)
                if channels is None or channel_of(event.type) in channels:
                    yield event
            while (event := await queue.get()) is not None:
                if cursor_of(event) > last:
                    last = cursor_of(event)
                    if channels is None or channel_of(event.type) in channels:
                        yield event
        finally:
            self._unwatch(thread_id, queue)

    async def publish_user(self, user_id: str, event: dict[str, Any]) -> None:
        await self.redis.publish(f"{self.prefix}:user:{user_id}", json.dumps(event))

    async def subscribe_user(self, user_id: str) -> AsyncIterator[dict[str, Any]]:
        queue: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue(self.queue_size)
        self._users.setdefault(user_id, set()).add(queue)
        try:
            if self._user_reader is None or self._user_reader.done():
                self._users_ready.clear()
                self._user_reader = asyncio.create_task(self._read_users(), name="hargent:user-events")
            await asyncio.wait_for(self._users_ready.wait(), 10)
            yield READY
            while (event := await queue.get()) is not None:
                yield event
        finally:
            queues = self._users.get(user_id, set())
            queues.discard(queue)
            if not queues:
                self._users.pop(user_id, None)

    async def _read_users(self) -> None:
        pattern = f"{self.prefix}:user:*"
        while True:
            pubsub = self.redis.pubsub()
            try:
                await pubsub.psubscribe(pattern)
                await _confirmed(pubsub, 1)
                self._users_ready.set()
                async for message in pubsub.listen():
                    if message.get("type") != "pmessage":
                        continue
                    user_id = _text(message["channel"]).removeprefix(f"{self.prefix}:user:")
                    event = json.loads(_text(message["data"]))
                    for queue in list(self._users.get(user_id, ())):
                        if not offer(queue, event):
                            self._users[user_id].discard(queue)
            except asyncio.CancelledError:
                raise
            except Exception:
                log.warning("Lost the Redis subscription of user events; ending user streams", exc_info=True)
                self._users_ready.clear()
                self._end_users()
                await asyncio.sleep(RETRY_S)
            finally:
                with contextlib.suppress(Exception):
                    await pubsub.aclose()

    def _end_users(self) -> None:
        """End every user stream of this process (their clients reconnect and reload)."""
        for queues in self._users.values():
            for queue in queues:
                _end(queue)
        self._users.clear()

    async def close(self) -> None:
        if self._user_reader is not None:
            self._user_reader.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._user_reader
            self._user_reader = None
        self._end_users()
        if self._reader is not None:
            self._reader.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._reader
            self._reader = None
        for _, queues in self._watched.values():
            for queue in queues:
                _end(queue)
        self._watched.clear()

    async def _watch(self, thread_id: str, queue: asyncio.Queue[Event | None]) -> None:
        if thread_id not in self._watched:
            # Read the stream's position first: a subscriber cancelled meanwhile leaves nothing behind.
            latest = await self.redis.xrevrange(self._key(thread_id), count=1)
            if thread_id not in self._watched:  # subscribers starting together share one entry
                self._watched[thread_id] = ([_text(latest[0][0]) if latest else "0-0"], set())
                self._watched[thread_id][1].add(queue)
                self._start_reader()
                await self._interrupt()
                return
        self._watched[thread_id][1].add(queue)
        self._start_reader()

    def _start_reader(self) -> None:
        if self._reader is None or self._reader.done():
            self._reader = asyncio.create_task(self._read(), name="hargent:events")
        self._changed.set()

    def _unwatch(self, thread_id: str, queue: asyncio.Queue[Event | None]) -> None:
        watched = self._watched.get(thread_id)
        if watched is None:
            return
        watched[1].discard(queue)
        if not watched[1]:
            del self._watched[thread_id]

    async def _interrupt(self) -> None:
        """End the reader's blocking read, so it reads the new thread too."""
        if self._reader is not None and not self._reader.done():
            with contextlib.suppress(Exception):
                async with self.redis.pipeline(transaction=False) as pipe:
                    pipe.xadd(self._wake, {"w": "1"}, maxlen=10, approximate=False)
                    pipe.expire(self._wake, 60)
                    await pipe.execute()

    async def _read(self) -> None:
        while True:
            if not self._watched:
                self._changed.clear()
                await self._changed.wait()
                continue
            streams = {self._key(tid): ids[0] for tid, (ids, _) in self._watched.items()}
            streams[self._wake] = self._wake_id
            try:
                replies = await self.redis.xread(streams, block=READ_BLOCK_MS)
            except asyncio.CancelledError:
                raise
            except Exception:
                log.warning("Reading events from Redis failed; retrying", exc_info=True)
                await asyncio.sleep(RETRY_S)
                continue
            for key, entries in replies or []:
                key = _text(key)
                if key == self._wake:
                    self._wake_id = _text(entries[-1][0])
                    continue
                thread_id = key.removeprefix(f"{self.prefix}:events:")
                watched = self._watched.get(thread_id)
                if watched is None:
                    continue
                ids, queues = watched
                for entry_id, fields in entries:
                    ids[0] = _text(entry_id)
                    event = _event(fields)
                    for queue in list(queues):
                        try:
                            queue.put_nowait(event)
                        except asyncio.QueueFull:
                            # Slow consumer: end its stream; the client reconnects and replays.
                            queues.discard(queue)
                            _end(queue)


def _event(fields: dict[Any, Any]) -> Event:
    raw = fields.get(b"e", fields.get("e"))
    return Event.model_validate_json(raw)


def _text(value: Any) -> str:
    return value.decode() if isinstance(value, bytes) else str(value)


def _end(queue: asyncio.Queue[Any]) -> None:
    with contextlib.suppress(asyncio.QueueEmpty):
        while queue.full():
            queue.get_nowait()
    queue.put_nowait(None)


async def _safely(awaitable: Awaitable[Any]) -> None:
    try:
        await awaitable
    except Exception:
        log.exception("A Redis signal handler failed")
