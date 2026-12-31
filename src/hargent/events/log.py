"""EventLog: stores durable events with an atomic per-thread `seq` and publishes every event."""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any

from hargent.domain.ids import new_id, utcnow
from hargent.domain.models import Event, Thread
from hargent.events.envelope import DELTA_TYPES, Cursor, channel_of, cursor_of
from hargent.interfaces.event_bus import EventBus
from hargent.interfaces.repositories import Repositories

# Thread events that change what the thread list shows: the owner's stream gets the thread as it is now.
THREAD_CHANGES = {
    "thread.updated",
    "run.created",
    "run.completed",
    "run.failed",
    "run.cancelled",
    "run.interrupted",
}
INBOX_CHANGES = {"inbox.created", "inbox.resolved", "inbox.expired"}


class EventLog:
    def __init__(self, repos: Repositories, bus: EventBus) -> None:
        self.repos = repos
        self.bus = bus

    async def to_owner(self, thread: Thread, type: str, data: dict[str, Any] | None = None) -> None:
        """A list-level event for the thread owner's streams (`thread.created`, `thread.updated`,
        `thread.deleted`, `inbox.*`), with the thread as the thread list shows it."""
        event: dict[str, Any] = {"type": type, "thread": thread.model_dump(mode="json"), **(data or {})}
        await self.bus.publish_user(thread.owner_id, event)

    async def append(
        self,
        thread_id: str,
        type: str,
        data: dict[str, Any] | None = None,
        *,
        run_id: str | None = None,
        ns: list[str] | None = None,
    ) -> Event:
        """Store a durable event (seq + insert in one transaction), then publish it."""
        if type in DELTA_TYPES:
            raise ValueError(f"{type} is a delta event; use EventLog.delta")
        async with self.repos.transaction():
            seq = await self.repos.threads.next_seq(thread_id)
            event = Event(
                id=new_id(),
                thread_id=thread_id,
                run_id=run_id,
                seq=seq,
                type=type,
                ns=ns or [],
                data=data or {},
                ts=utcnow(),
            )
            await self.repos.events.append(event)
        await self.bus.publish(thread_id, event)
        if type in THREAD_CHANGES or type in INBOX_CHANGES:
            thread = await self.repos.threads.get(thread_id)
            if thread is not None:
                extra = {"item": data or {}} if type in INBOX_CHANGES else {}
                await self.to_owner(thread, type if type in INBOX_CHANGES else "thread.updated", extra)
        return event

    async def delta(
        self,
        thread_id: str,
        run_id: str,
        type: str,
        data: dict[str, Any],
        *,
        seq: int,
        sub: int,
        ns: list[str],
    ) -> Event:
        """Publish a token delta positioned after durable event `seq` (cursor `seq.sub`)."""
        event = Event(
            id=new_id(),
            thread_id=thread_id,
            run_id=run_id,
            seq=seq,
            sub=sub,
            type=type,
            ns=ns,
            data=data,
            ts=utcnow(),
        )
        await self.bus.publish(thread_id, event)
        return event

    async def stream(
        self, thread_id: str, since: Cursor | None, channels: set[str] | None = None
    ) -> AsyncIterator[Event]:
        """Stored events and buffered deltas after `since`, in cursor order, then live events."""
        start: Cursor = since or (0, 0)
        merged: dict[str, Event] = {}
        for event in await self.repos.events.list_after(thread_id, start[0]):
            merged[event.id] = event
        for event in await self.bus.recent(thread_id, start):
            merged.setdefault(event.id, event)
        last = start
        for event in sorted(merged.values(), key=cursor_of):
            if cursor_of(event) > last:
                last = cursor_of(event)
                if channels is None or channel_of(event.type) in channels:
                    yield event
        async for event in self.bus.subscribe(thread_id, last, channels):
            yield event
