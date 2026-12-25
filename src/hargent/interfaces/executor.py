"""Executor: runs agent runs (ARCHITECTURE 6.2, 8.3)."""

from __future__ import annotations

from typing import Protocol

from pydantic import BaseModel


class RunJob(BaseModel):
    run_id: str
    thread_id: str
    tenant_id: str


class Executor(Protocol):
    async def submit(self, job: RunJob) -> None: ...
    async def cancel(self, run_id: str, reason: str) -> None: ...
    async def start(self) -> None: ...
    async def stop(self, drain: bool = True) -> None: ...
