"""ConfigSync: admin changes reach every process (several API processes and workers).

Agents, MCP servers, model providers, skills and agent additions live in each process's memory. After an
admin change, the process bumps `config_version` in the database and publishes it; a process that sees a
newer version reloads from the database. A process also checks the version after reconnecting to Redis and
(workers) before each run, so a missed message never leaves it on an old configuration.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from typing import Any

from hargent.interfaces.repositories import Repositories

log = logging.getLogger(__name__)

KEY = "config_version"
CHANNEL = "config"


class ConfigSync:
    def __init__(
        self, repos: Repositories, signals: Any, reload: Callable[[], Awaitable[None]], *, shared: bool
    ) -> None:
        self.repos = repos
        self.signals = signals
        self.reload = reload
        self.shared = shared  # several processes (worker executor); otherwise nothing to do
        self.version = 0
        self._lock = asyncio.Lock()
        if shared:
            signals.on(CHANNEL, self._on_signal)
            signals.on_reconnect(self.check)

    async def start(self) -> None:
        """The version the configuration loaded at start matches."""
        if self.shared:
            self.version = int(await self.repos.system.get(KEY) or 0)

    async def changed(self) -> None:
        """This process changed the configuration: tell the others."""
        if not self.shared:
            return
        async with self._lock:
            before = self.version
            self.version = await self.repos.system.increment(KEY)
            if self.version != before + 1:  # another process changed it too meanwhile
                await self.reload()
        await self.signals.publish(CHANNEL, str(self.version))

    async def check(self) -> None:
        """Reload if another process changed the configuration since."""
        if not self.shared:
            return
        current = int(await self.repos.system.get(KEY) or 0)
        if current == self.version:
            return
        async with self._lock:
            current = int(await self.repos.system.get(KEY) or 0)
            if current != self.version:
                log.info("Configuration changed (version %s → %s): reloading", self.version, current)
                await self.reload()
                self.version = current

    async def _on_signal(self, message: str) -> None:
        if int(message) > self.version:
            await self.check()
