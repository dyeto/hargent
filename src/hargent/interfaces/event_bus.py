"""EventBus: live fan-out with a short replay buffer."""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any, Protocol

from hargent.domain.models import Event


class EventBus(Protocol):
    async def publish(self, thread_id: str, event: Event) -> None: ...

    async def recent(self, thread_id: str, since: tuple[int, int] | None) -> list[Event]:
        """Buffered events after cursor `since` = (seq, sub), without waiting."""
        ...

    def subscribe(
        self, thread_id: str, since: tuple[int, int] | None, channels: set[str] | None
    ) -> AsyncIterator[Event]:
        """Buffered events after cursor `since` = (seq, sub), then live events."""
        ...

    async def publish_user(self, user_id: str, event: dict[str, Any]) -> None:
        """A list-level event for one user's streams (`GET /api/v1/me/stream`), in every process."""
        ...

    def subscribe_user(self, user_id: str) -> AsyncIterator[dict[str, Any]]:
        """The user's live events, without replay: first `{"type": "ready"}` once subscribed (the client
        loads its lists then), then the events. It ends when events may have been missed (a slow reader, a
        lost connection): the client connects again and reloads."""
        ...
