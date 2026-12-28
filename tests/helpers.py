"""Test helpers: signed-in API client and SSE collection."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable
from typing import Any

import httpx


class Api:
    def __init__(self, client: httpx.AsyncClient) -> None:
        self.client = client

    def _headers(self) -> dict[str, str]:
        csrf = self.client.cookies.get("hargent_csrf")
        return {"x-csrf-token": csrf} if csrf else {}

    async def get(self, path: str, **kw: Any) -> httpx.Response:
        return await self.client.get(path, **kw)

    async def post(self, path: str, json_body: Any = None, **kw: Any) -> httpx.Response:
        return await self.client.post(path, json=json_body, headers=self._headers(), **kw)

    async def put(self, path: str, json_body: Any = None) -> httpx.Response:
        return await self.client.put(path, json=json_body, headers=self._headers())

    async def patch(self, path: str, json_body: Any = None) -> httpx.Response:
        return await self.client.patch(path, json=json_body, headers=self._headers())

    async def delete(self, path: str) -> httpx.Response:
        return await self.client.delete(path, headers=self._headers())

    async def events(
        self,
        thread_id: str,
        until: Callable[[dict[str, Any]], bool],
        since: str | None = None,
        wait_s: float = 20,
        channels: str | None = None,
    ) -> list[dict[str, Any]]:
        """Collect SSE events of a thread until `until(event)` is true."""
        params = {k: v for k, v in {"since": since, "channels": channels}.items() if v}
        out: list[dict[str, Any]] = []

        async def read() -> None:
            async with self.client.stream("GET", f"/api/v1/threads/{thread_id}/stream", params=params) as r:
                assert r.status_code == 200, await r.aread()
                async for line in r.aiter_lines():
                    if line.startswith("data:"):
                        event = json.loads(line[5:].strip())
                        out.append(event)
                        if until(event):
                            return

        await asyncio.wait_for(read(), wait_s)
        return out


def run_ended(event: dict[str, Any]) -> bool:
    return event["type"] in {"run.completed", "run.failed", "run.cancelled", "run.interrupted"}


async def signed_in(api: Api, email: str, password: str, name: str = "") -> tuple[Api, str]:
    """A user added by the admin `api`, signed in with the password they chose at first sign-in.
    Returns their client (to close) and id."""
    r = await api.post("/api/admin/users", {"email": email, "password": "admin-set-password", "name": name})
    assert r.status_code == 201, r.text
    user = Api(httpx.AsyncClient(base_url=str(api.client.base_url), timeout=30))
    await user.post("/auth/local/login", {"email": email, "password": "admin-set-password"})
    r = await user.post(
        "/api/v1/me/password", {"current_password": "admin-set-password", "new_password": password}
    )
    assert r.status_code == 204, r.text
    return user, (await user.get("/api/v1/me")).json()["id"]
