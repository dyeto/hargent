"""CheckpointStore: LangGraph checkpointer and store (ARCHITECTURE 6.2)."""

from __future__ import annotations

from typing import Protocol

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.store.base import BaseStore


class CheckpointStore(Protocol):
    async def open(self) -> None: ...
    async def close(self) -> None: ...
    def checkpointer(self) -> BaseCheckpointSaver: ...
    def store(self) -> BaseStore: ...
