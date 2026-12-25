"""Event channels and cursors (ARCHITECTURE 9.1, 9.2)."""

from __future__ import annotations

from hargent.domain.models import Event

# Token-level events: published and buffered, never stored in the database.
DELTA_TYPES = frozenset({"message.delta", "reasoning.delta", "tool.args.delta"})

_CHANNEL_BY_PREFIX = {
    "run": "lifecycle",
    "thread": "lifecycle",
    "message": "messages",
    "reasoning": "messages",
    "tool": "tools",
    "inbox": "inbox",
    "subagent": "agents",
    "state": "state",
    "usage": "usage",
    "custom": "custom",
}
CHANNELS = frozenset(_CHANNEL_BY_PREFIX.values())

Cursor = tuple[int, int]  # (seq, sub)


def channel_of(event_type: str) -> str:
    return _CHANNEL_BY_PREFIX.get(event_type.split(".", 1)[0], "custom")


def cursor_of(event: Event) -> Cursor:
    return (event.seq, event.sub)


def parse_cursor(value: str | None) -> Cursor | None:
    """`"42"` or `"42.3"` → (42, 3). Invalid or empty → None."""
    if not value:
        return None
    seq, _, sub = value.partition(".")
    try:
        return (int(seq), int(sub or 0))
    except ValueError:
        return None
