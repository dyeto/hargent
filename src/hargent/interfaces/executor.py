"""Executor: runs agent runs."""

from __future__ import annotations

from typing import Protocol

from pydantic import BaseModel


class RunJob(BaseModel):
    run_id: str
    thread_id: str
    tenant_id: str
    # Claims of the run so far (worker executor: the run is already `running`); 0: not claimed yet.
    attempt: int = 0


class Executor(Protocol):
    async def submit(self, job: RunJob) -> None: ...
    async def cancel(self, run_id: str, reason: str) -> None: ...
    async def start(self) -> None: ...
    async def stop(self, drain: bool = True) -> None: ...
