"""An app whose answers stream slowly, for the worker tests; also run as a real worker process:

    hargent worker --app tests.worker_app:harness

`TEST_WORD_DELAY_S` sets the delay per streamed word, `TEST_LEASE_S` the worker lease (other worker timings
follow it). The rest comes from the usual HARGENT_* variables.
"""

from __future__ import annotations

import asyncio
import os
from collections.abc import AsyncIterator
from typing import Any

from langchain_core.callbacks import AsyncCallbackManagerForLLMRun
from langchain_core.messages import BaseMessage
from langchain_core.outputs import ChatGenerationChunk

from hargent import Agent, Hargent
from hargent.config.settings import Settings
from hargent.events.messages import text_of
from hargent.execution.worker import WorkerTimings
from hargent.testing.models import EchoChatModel, _chunks

LONG_MESSAGE = " ".join(f"word{i}" for i in range(1, 25))


class SlowEchoModel(EchoChatModel):
    """The echo model, streaming one word every `delay` seconds."""

    delay: float = 0.25

    async def _astream(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: AsyncCallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> AsyncIterator[ChatGenerationChunk]:
        for chunk in _chunks(self._respond(messages)):
            await asyncio.sleep(self.delay)
            if run_manager:
                await run_manager.on_llm_new_token(text_of(chunk.message.content), chunk=chunk)
            yield chunk


def timings(lease_s: float = 2) -> WorkerTimings:
    return WorkerTimings(lease_s=lease_s, renew_s=lease_s / 4, reap_s=lease_s / 4, unclaimed_s=lease_s * 1.5)


def build(settings: Settings | None = None, **kwargs: Any) -> Hargent:
    delay = float(os.environ.get("TEST_WORD_DELAY_S", "0.25"))
    kwargs.setdefault("worker_timings", timings(float(os.environ.get("TEST_LEASE_S", "2"))))
    return Hargent(
        agents=[Agent(name="assistant", model="slow")],
        models={"slow": SlowEchoModel(delay=delay)},
        settings=settings or Settings(default_model="slow"),
        **kwargs,
    )


def __getattr__(name: str) -> Any:
    if name == "harness":  # built on first use, from the environment of the worker process
        return build()
    raise AttributeError(name)
