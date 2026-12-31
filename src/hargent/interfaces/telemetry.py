"""Telemetry: sets up tracing for the process; Hargent only calls it."""

from __future__ import annotations

from typing import Protocol


class Telemetry(Protocol):
    def register(self) -> None:
        """Called by `Hargent.start()`, in every process (API, worker, scheduler)."""
        ...

    def flush(self) -> None:
        """Called by `Hargent.stop()`: sends the spans still buffered."""
        ...
