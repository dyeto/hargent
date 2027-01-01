"""Rate limits on message sends and password sign-ins: a fixed one-minute window per key, counted in memory
(one API process, the `local` executor) or in Redis (`worker`), so every process shares the count."""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from typing import Any

from starlette.requests import Request

from hargent.domain.errors import HargentError

log = logging.getLogger(__name__)

WINDOW_S = 60
MAX_MEMORY_KEYS = 10_000


class RateLimited(HargentError):
    status_code = 429
    code = "rate_limited"

    def __init__(self, message: str, retry_after: int) -> None:
        super().__init__(message, details={"retry_after": retry_after})
        self.headers = {"Retry-After": str(retry_after)}


class RateLimits:
    """`messages`: sends per user per minute; `logins`: password sign-in attempts per email and client IP per
    minute. 0 turns a limit off."""

    def __init__(
        self,
        messages: int,
        logins: int,
        redis: Any = None,  # a `redis.asyncio.Redis` with workers
        prefix: str = "hargent",
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.messages = messages
        self.logins = logins
        self.redis = redis
        self.prefix = prefix
        self.clock = clock
        self._counts: dict[str, tuple[int, int]] = {}  # key → (window, count), without Redis

    async def message_sent(self, user_id: str) -> None:
        await self._hit(f"messages:{user_id}", self.messages, "Too many messages")

    async def sign_in_attempt(self, who: str, client_ip: str) -> None:
        await self._hit(f"logins:{who.lower()}:{client_ip}", self.logins, "Too many sign-in attempts")

    async def _hit(self, key: str, limit: int, message: str) -> None:
        if limit <= 0:
            return
        now = self.clock()
        window = int(now // WINDOW_S)
        count = await self._count(key, window)
        if count > limit:
            retry_after = max(1, WINDOW_S - int(now % WINDOW_S))
            raise RateLimited(f"{message}: try again in {retry_after} s", retry_after)

    async def _count(self, key: str, window: int) -> int:
        if self.redis is None:
            last, count = self._counts.get(key, (window, 0))
            count = count + 1 if last == window else 1
            if len(self._counts) >= MAX_MEMORY_KEYS:
                self._counts = {k: v for k, v in self._counts.items() if v[0] == window}
            self._counts[key] = (window, count)
            return count
        from redis.exceptions import RedisError

        name = f"{self.prefix}:limit:{key}:{window}"
        try:
            async with self.redis.pipeline(transaction=True) as pipe:
                pipe.incr(name)
                pipe.expire(name, WINDOW_S)
                count, _ = await pipe.execute()
        except RedisError as exc:  # without Redis nothing else works either; do not add a second error
            log.warning("Rate limit not counted (Redis): %s", exc)
            return 0
        return int(count)


def client_ip(request: Request) -> str:
    """The client's address (behind a proxy, as the server was told to trust its forwarded headers)."""
    return request.client.host if request.client else "unknown"
