"""Users' own connections to per-user MCP servers: `/api/v1/me/...` and the OAuth callback."""

from __future__ import annotations

import html
import json
import logging
from typing import Any

from fastapi import APIRouter, Request, Response
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field

from hargent.api.deps import CurrentPrincipal, services
from hargent.domain.errors import HargentError, NotFound
from hargent.domain.mcp import McpServer

router = APIRouter()
log = logging.getLogger(__name__)
CALLBACK = "/auth/mcp/callback"


class SaveKey(BaseModel):
    key: str = Field(min_length=1, max_length=4000)


def _server(request: Request, name: str) -> McpServer:
    server = services(request).mcp.servers.get(name)
    if server is None or server.scope_kind != "user":
        raise NotFound(f"No MCP server '{name}' to connect to", code="mcp_server_not_found")
    return server


def _redirect_uri(request: Request) -> str:
    settings = services(request).settings
    base = settings.public_url if "public_url" in settings.model_fields_set else str(request.base_url)
    return base.rstrip("/") + CALLBACK


async def _after_connect(request: Request, server: McpServer, user_id: str) -> None:
    """A new token or key: reconnect with it. A server whose tools were unknown lists them now, with it
    (built-in agents get them at their next model call; LangGraph agents are rebuilt with them)."""
    svc = services(request)
    await svc.mcp_pool.invalidate(server.id, user_id)
    if not await svc.mcp.catalog.known(server):
        try:
            await svc.mcp.catalog.tools(server)
        except Exception:  # listed again when an agent is built
            log.warning("Cannot list the tools of MCP server %s", server.name, exc_info=True)
        svc.agents.tools_listed()


@router.get("/api/v1/me/connections")
async def connections(request: Request, p: CurrentPrincipal) -> dict[str, Any]:
    """Per-user MCP servers and whether the current user is connected to each."""
    svc = services(request)
    stored = {c.server: c for c in await svc.connections.connected(p.id)}
    out = []
    for server in svc.mcp.servers.values():
        if server.scope_kind != "user" or server.auth_type == "obo":  # obo: the sign-in account
            continue
        c = stored.get(server.name)
        out.append(
            {
                "server": server.name,
                "title": server.title or server.name,
                "description": server.description,
                "auth_type": server.auth_type,
                "help_url": server.api_key.help_url if server.auth_type == "api_key" else "",
                "connected": c is not None,
                "connected_at": c.created_at.isoformat() if c else None,
                "last_used_at": c.last_used_at.isoformat() if c and c.last_used_at else None,
            }
        )
    return {"connections": out}


@router.post("/api/v1/me/mcp/{name}/connect")
async def connect(name: str, request: Request, p: CurrentPrincipal) -> dict[str, Any]:
    """Start an OAuth sign-in: open `authorization_url` in a popup; the callback finishes it."""
    url = await services(request).connections.start(_server(request, name), p.id, _redirect_uri(request))
    return {"authorization_url": url}


@router.put("/api/v1/me/mcp/{name}/key")
async def save_key(name: str, body: SaveKey, request: Request, p: CurrentPrincipal) -> dict[str, Any]:
    server = _server(request, name)
    await services(request).connections.save_key(server, p.id, body.key)
    await _after_connect(request, server, p.id)
    return {"status": "connected"}


@router.delete("/api/v1/me/mcp/{name}", status_code=204)
async def disconnect(name: str, request: Request, p: CurrentPrincipal) -> Response:
    server = _server(request, name)
    svc = services(request)
    await svc.connections.disconnect(server.name, p.id)
    await svc.mcp_pool.invalidate(server.id, p.id)
    return Response(status_code=204)


@router.get(CALLBACK, include_in_schema=False)
async def callback(
    request: Request,
    p: CurrentPrincipal,
    state: str = "",
    code: str = "",
    error: str = "",
    error_description: str = "",
) -> HTMLResponse:
    """The authorization server sends the browser back here; the page tells the chat and closes."""
    if error:
        return _page(None, f"The sign-in was not completed: {error_description or error}.")
    try:
        name = await services(request).connections.finish(state, code, p.id)
        server = _server(request, name)
        await _after_connect(request, server, p.id)
    except HargentError as exc:
        return _page(None, exc.message)
    return _page(server, f"Connected to {server.title or server.name}. You can close this window.")


def _page(server: McpServer | None, text: str) -> HTMLResponse:
    message = json.dumps({"type": "hargent:mcp-connected", "server": server.name if server else None})
    script = (
        f"<script>if (window.opener) {{ window.opener.postMessage({message}, location.origin); "
        "window.close(); }</script>"
        if server
        else ""
    )
    body = (
        "<!doctype html><meta charset='utf-8'><title>Hargent</title>"
        "<body style='font-family:system-ui;margin:3rem;color:#27272a'>"
        f"<p>{html.escape(text)}</p>{script}</body>"
    )
    return HTMLResponse(body, status_code=200 if server else 400)
