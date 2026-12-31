"""In-process EventBus: fan-out to subscribers plus a bounded replay buffer per thread."""

from __future__ import annotations

import asyncio
import contextlib
from collections import defaultdict, deque
from collections.abc import AsyncIterator
from typing import Any

from hargent.domain.models import Event
from hargent.events.envelope import Cursor, channel_of, cursor_of


class InMemoryEventBus:
    """`EventBus` for a single process (`hargent dev`, tests).

    The replay buffer keeps the most recent events of each thread, token deltas included, so a
    client reconnecting mid-run resumes exactly where it stopped.
    """

    def __init__(self, buffer_size: int = 5000, queue_size: int = 10_000) -> None:
        self._queue_size = queue_size
        self._buffers: dict[str, deque[Event]] = defaultdict(lambda: deque(maxlen=buffer_size))
        self._subscribers: dict[str, set[asyncio.Queue[Event | None]]] = defaultdict(set)
        self._users: dict[str, set[asyncio.Queue[dict[str, Any] | None]]] = defaultdict(set)

    async def publish(self, thread_id: str, event: Event) -> None:
        self._buffers[thread_id].append(event)
        for queue in list(self._subscribers.get(thread_id, ())):
            try:
                queue.put_nowait(event)
            except asyncio.QueueFull:
                # Slow consumer: end its stream; the client reconnects and replays.
                self._subscribers[thread_id].discard(queue)
                with contextlib.suppress(asyncio.QueueEmpty):
                    queue.get_nowait()
                queue.put_nowait(None)

    async def publish_user(self, user_id: str, event: dict[str, Any]) -> None:
        for queue in list(self._users.get(user_id, ())):
            if not offer(queue, event):
                self._users[user_id].discard(queue)

    async def subscribe_user(self, user_id: str) -> AsyncIterator[dict[str, Any]]:
        queue: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue(self._queue_size)
        self._users[user_id].add(queue)
        try:
            yield READY
            while (event := await queue.get()) is not None:
                yield event
        finally:
            self._users[user_id].discard(queue)
            if not self._users[user_id]:
                del self._users[user_id]

    async def recent(self, thread_id: str, since: Cursor | None) -> list[Event]:
        last = since or (-1, 0)
        return [e for e in self._buffers.get(thread_id, ()) if cursor_of(e) > last]

    async def subscribe(
        self, thread_id: str, since: Cursor | None, channels: set[str] | None
    ) -> AsyncIterator[Event]:
        queue: asyncio.Queue[Event | None] = asyncio.Queue(self._queue_size)
        self._subscribers[thread_id].add(queue)  # register before reading the buffer: no gap
        try:
            last = since or (-1, 0)
            for event in list(self._buffers.get(thread_id, ())):
                if cursor_of(event) > last:
                    last = cursor_of(event)
                    if channels is None or channel_of(event.type) in channels:
                        yield event
            while (event := await queue.get()) is not None:
                if cursor_of(event) > last:
                    last = cursor_of(event)
                    if channels is None or channel_of(event.type) in channels:
                        yield event
        finally:
            self._subscribers[thread_id].discard(queue)


READY: dict[str, Any] = {"type": "ready"}


def offer(queue: asyncio.Queue[Any], event: Any) -> bool:
    """Queue `event`; a full queue (a slow reader) gets the end of its stream instead. False then."""
    try:
        queue.put_nowait(event)
        return True
    except asyncio.QueueFull:
        with contextlib.suppress(asyncio.QueueEmpty):
            queue.get_nowait()
        queue.put_nowait(None)
        return False
