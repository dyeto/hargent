"""HTTP to URLs an admin typed: refused when the host resolves to a private address.

An MCP server or model provider added in the admin console must not turn Hargent into a way to reach the
machines around it (the cloud metadata service, a database, an internal admin page). `AddressGuard`
resolves each host, refuses loopback, private, link-local, reserved and multicast addresses, and
connects to the addresses it checked (each in turn, as `localhost` may be `::1` then `127.0.0.1`), so a
second DNS answer cannot change them. Redirects go through the same
transport, so every hop is checked.
"""

from __future__ import annotations

import asyncio
import ipaddress
import logging
import socket
from fnmatch import fnmatchcase

import httpx

log = logging.getLogger(__name__)


class AddressGuard:
    """`private_hosts`: host names (globs allowed) that may resolve to private addresses. `allow_loopback`:
    this machine is allowed too (development)."""

    def __init__(self, private_hosts: list[str] | None = None, *, allow_loopback: bool = False) -> None:
        self.private_hosts = [h.lower() for h in private_hosts or []]
        self.allow_loopback = allow_loopback

    def transport(self, **kwargs) -> httpx.AsyncBaseTransport:
        return _GuardedTransport(self, **kwargs)

    def client(self, **kwargs) -> httpx.AsyncClient:
        """An `httpx.AsyncClient` whose every connection is checked."""
        return httpx.AsyncClient(transport=self.transport(), **kwargs)

    def listed(self, host: str) -> bool:
        return any(fnmatchcase(host.lower(), pattern) for pattern in self.private_hosts)

    async def resolve(self, host: str, port: int) -> list[str] | None:
        """The addresses to connect to, in order; None to connect by name (a listed host). Raises
        `httpx.ConnectError` when the host resolves to an address that is not allowed."""
        host = host.lower().strip("[]")
        if self.listed(host):
            return None
        try:
            addresses = [ipaddress.ip_address(host)]
        except ValueError:
            loop = asyncio.get_running_loop()
            try:
                infos = await loop.getaddrinfo(host, port, type=socket.SOCK_STREAM)
            except OSError as exc:
                raise httpx.ConnectError(f"Cannot resolve {host}: {exc}") from exc
            addresses = [ipaddress.ip_address(info[4][0]) for info in infos]
        for address in addresses:
            if not self.allowed(address):
                log.warning(
                    "Refused a connection to %s (%s): not a public address; list the host in "
                    "HARGENT_PRIVATE_HOSTS to allow it",
                    host,
                    address,
                )
                raise httpx.ConnectError(f"Cannot connect to {host}")
        return list(dict.fromkeys(str(a) for a in addresses))

    def allowed(self, address: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
        if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped is not None:
            address = address.ipv4_mapped
        if address.is_loopback:
            return self.allow_loopback
        return address.is_global and not address.is_multicast


class _GuardedTransport(httpx.AsyncHTTPTransport):
    def __init__(self, guard: AddressGuard, **kwargs) -> None:
        super().__init__(**kwargs)
        self.guard = guard

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        host = request.url.host
        addresses = await self.guard.resolve(host, request.url.port or _default_port(request.url.scheme))
        if addresses is None or addresses == [host]:
            return await super().handle_async_request(request)
        # Connect to a checked address, the next one when it refuses; the Host header and TLS name stay the
        # host's, and the response keeps the URL (redirects are resolved against it).
        for address in addresses[:-1]:
            try:
                return await self._send(request, host, address)
            except httpx.ConnectError:
                continue
        return await self._send(request, host, addresses[-1])

    async def _send(self, request: httpx.Request, host: str, address: str) -> httpx.Response:
        url, extensions = request.url, request.extensions
        request.url = url.copy_with(host=address)
        if url.scheme == "https":
            request.extensions = {**extensions, "sni_hostname": host}
        try:
            return await super().handle_async_request(request)
        finally:
            request.url, request.extensions = url, extensions


def _default_port(scheme: str) -> int:
    return 443 if scheme == "https" else 80
