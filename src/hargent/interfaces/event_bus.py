"""EventBus: live fan-out with a short replay buffer (ARCHITECTURE 6.2, 9.3)."""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Protocol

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
