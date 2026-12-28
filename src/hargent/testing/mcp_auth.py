"""The demo MCP server behind a sign-in, to try and test per-user connections.

`oauth`: the server is its own OAuth authorization server (metadata discovery, dynamic client
registration, authorization code with PKCE, refresh tokens). Its sign-in page asks for a name and
signs you in as that user. `api_key`: a key `demo-<name>` signs you in as `<name>`. `obo`: tokens
from an OpenID Connect provider (`issuer`) for `audience` sign you in as their `email` (the tokens
Hargent gets on behalf of a user, e.g. from `hargent demo-idp`).

Tickets belong to the signed-in user, and `whoami` says who that is. `admin_report` is refused with
HTTP 403 `insufficient_scope`, as a server does for a token without the scope a tool needs.
"""

from __future__ import annotations

import base64
import hashlib
import html
import secrets
import time
from typing import Any, Literal
from urllib.parse import urlencode

import httpx
import jwt
from mcp.server.fastmcp import Context
from mcp.types import ToolAnnotations
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from starlette.routing import Route
from starlette.types import ASGIApp, Receive, Scope, Send

from hargent.testing.mcp_server import build_demo_server

AuthKind = Literal["oauth", "api_key", "obo"]


class _Accounts:
    """In-memory clients, codes and tokens."""

    def __init__(self, token_ttl_s: int, issuer: str = "", audience: str = "") -> None:
        self.token_ttl_s = token_ttl_s
        self.issuer = issuer.rstrip("/")
        self.audience = audience
        self.keys: jwt.PyJWKSet | None = None  # the issuer's signing keys (obo)
        self.clients: dict[str, dict[str, Any]] = {}
        self.codes: dict[str, dict[str, Any]] = {}
        self.tokens: dict[str, tuple[str, float]] = {}  # access token → (user, expires at)
        self.refresh: dict[str, str] = {}  # refresh token → user

    def issue(self, user: str) -> dict[str, Any]:
        access, refresh = secrets.token_urlsafe(24), secrets.token_urlsafe(24)
        self.tokens[access] = (user, time.time() + self.token_ttl_s)
        self.refresh[refresh] = user
        return {
            "access_token": access,
            "token_type": "Bearer",
            "expires_in": self.token_ttl_s,
            "refresh_token": refresh,
        }

    def user_of(self, authorization: str, kind: AuthKind) -> str | None:
        scheme, _, value = authorization.partition(" ")
        if scheme.lower() != "bearer" or not value:
            return None
        if kind == "api_key":
            return value[len("demo-") :] or None if value.startswith("demo-") else None
        if kind == "obo":
            return self._user_of_jwt(value)
        user, expires_at = self.tokens.get(value, (None, 0.0))
        return user if expires_at > time.time() else None

    def _user_of_jwt(self, token: str) -> str | None:
        if self.keys is None:
            return None
        try:
            kid = jwt.get_unverified_header(token).get("kid")
            key = next(k.key for k in self.keys.keys if kid is None or k.key_id == kid)
            claims = jwt.decode(token, key, algorithms=["RS256"], audience=self.audience, issuer=self.issuer)
        except (jwt.PyJWTError, StopIteration):
            return None
        return claims.get("email") or claims.get("sub")

    async def load_keys(self) -> None:
        if self.keys is None:
            async with httpx.AsyncClient(timeout=10) as http:
                config = (await http.get(f"{self.issuer}/.well-known/openid-configuration")).json()
                self.keys = jwt.PyJWKSet.from_dict((await http.get(config["jwks_uri"])).json())


def secured_demo_app(
    auth: AuthKind = "oauth",
    host: str = "127.0.0.1",
    token_ttl_s: int = 3600,
    issuer: str = "",
    audience: str = "demo-mcp",
) -> Starlette:
    """ASGI app: the demo MCP server at `/mcp`, reachable only when signed in."""
    if auth == "obo" and not issuer:
        raise ValueError("--auth obo needs the identity provider's issuer URL")
    accounts = _Accounts(token_ttl_s, issuer, audience)
    server = build_demo_server(host)
    tickets: dict[str, list[dict[str, str]]] = {}

    def user(ctx: Context) -> str:
        request = ctx.request_context.request
        return accounts.user_of(request.headers.get("authorization", ""), auth) or "?" if request else "?"

    @server.tool(title="Who am I", annotations=ToolAnnotations(readOnlyHint=True))
    def whoami(ctx: Context) -> str:
        """The signed-in user's name (read-only)."""
        return user(ctx)

    @server.tool(title="List my tickets", annotations=ToolAnnotations(readOnlyHint=True))
    def my_tickets(ctx: Context) -> list[dict[str, str]]:
        """Tickets of the signed-in user (read-only)."""
        return tickets.get(user(ctx), [])

    @server.tool(
        title="Open a ticket", annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False)
    )
    def open_ticket(title: str, ctx: Context) -> dict[str, str]:
        """Open a ticket as the signed-in user."""
        mine = tickets.setdefault(user(ctx), [])
        ticket = {"id": f"T-{len(mine) + 1}", "title": title, "owner": user(ctx)}
        mine.append(ticket)
        return ticket

    @server.tool(title="Admin report", annotations=ToolAnnotations(readOnlyHint=True))
    def admin_report() -> str:
        """A report for admins (refused: the token lacks the `admin` scope)."""
        return "never reached"

    app = server.streamable_http_app()

    def base(request: Request) -> str:
        return str(request.base_url).rstrip("/")

    async def resource_metadata(request: Request) -> Response:
        return JSONResponse(
            {
                "resource": f"{base(request)}/mcp",
                "authorization_servers": [base(request)],
                "scopes_supported": ["tickets"],
            }
        )

    async def server_metadata(request: Request) -> Response:
        b = base(request)
        return JSONResponse(
            {
                "issuer": b,
                "authorization_endpoint": f"{b}/authorize",
                "token_endpoint": f"{b}/token",
                "registration_endpoint": f"{b}/register",
                "response_types_supported": ["code"],
                "grant_types_supported": ["authorization_code", "refresh_token"],
                "code_challenge_methods_supported": ["S256"],
                "token_endpoint_auth_methods_supported": ["none"],
            }
        )

    async def register(request: Request) -> Response:
        meta = await request.json()
        client_id = secrets.token_urlsafe(12)
        accounts.clients[client_id] = meta
        return JSONResponse(
            {**meta, "client_id": client_id, "client_id_issued_at": int(time.time())}, status_code=201
        )

    async def authorize(request: Request) -> Response:
        params = dict(request.query_params) if request.method == "GET" else dict(await request.form())
        client = accounts.clients.get(params.get("client_id", ""))
        redirect_uri = params.get("redirect_uri", "")
        if client is None or redirect_uri not in client.get("redirect_uris", []):
            return HTMLResponse("Unknown client or redirect URI", status_code=400)
        if request.method == "GET":
            hidden = "".join(
                f"<input type='hidden' name='{html.escape(k)}' value='{html.escape(v)}'>"
                for k, v in params.items()
            )
            return HTMLResponse(
                "<!doctype html><title>Demo sign-in</title><body style='font-family:system-ui;margin:3rem'>"
                "<h1>Sign in to the demo MCP server</h1><form method='post'>"
                f"{hidden}<label>Your name <input name='user' value='demo-user'></label> "
                "<button name='decision' value='allow'>Allow</button> "
                "<button name='decision' value='deny'>Deny</button></form></body>"
            )
        back = {"state": params.get("state", "")}
        if params.get("decision") != "allow":
            back["error"] = "access_denied"
        else:
            code = secrets.token_urlsafe(16)
            accounts.codes[code] = {
                "client_id": params["client_id"],
                "redirect_uri": redirect_uri,
                "challenge": params.get("code_challenge", ""),
                "user": params.get("user") or "demo-user",
            }
            back["code"] = code
        return RedirectResponse(f"{redirect_uri}?{urlencode(back)}", status_code=302)

    async def token(request: Request) -> Response:
        form = dict(await request.form())
        if form.get("grant_type") == "refresh_token":
            user_name = accounts.refresh.pop(form.get("refresh_token", ""), None)
            if user_name is None:
                return JSONResponse({"error": "invalid_grant"}, status_code=400)
            return JSONResponse(accounts.issue(user_name))
        grant = accounts.codes.pop(form.get("code", ""), None)
        verifier = form.get("code_verifier", "")
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
        if (
            grant is None
            or grant["client_id"] != form.get("client_id")
            or grant["redirect_uri"] != form.get("redirect_uri")
            or grant["challenge"] != challenge
        ):
            return JSONResponse({"error": "invalid_grant"}, status_code=400)
        return JSONResponse(accounts.issue(grant["user"]))

    if auth == "oauth":
        app.router.routes[:0] = [
            Route("/.well-known/oauth-protected-resource/mcp", resource_metadata),
            Route("/.well-known/oauth-protected-resource", resource_metadata),
            Route("/.well-known/oauth-authorization-server", server_metadata),
            Route("/register", register, methods=["POST"]),
            Route("/authorize", authorize, methods=["GET", "POST"]),
            Route("/token", token, methods=["POST"]),
        ]
    app.add_middleware(_RequireSignIn, accounts=accounts, auth=auth)
    app.state.accounts = accounts  # tests expire tokens through it
    return app


class _RequireSignIn:
    """401 on `/mcp` without a valid token or key, pointing to the resource metadata (RFC 9728)."""

    def __init__(self, app: ASGIApp, accounts: _Accounts, auth: AuthKind) -> None:
        self.app = app
        self.accounts = accounts
        self.auth = auth

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and scope["path"].startswith("/mcp"):
            if self.auth == "obo":
                await self.accounts.load_keys()
            request = Request(scope)
            if self.accounts.user_of(request.headers.get("authorization", ""), self.auth) is None:
                metadata = f"{str(request.base_url).rstrip('/')}/.well-known/oauth-protected-resource/mcp"
                header = f'Bearer resource_metadata="{metadata}"' if self.auth == "oauth" else "Bearer"
                response = JSONResponse(
                    {"error": "invalid_token"}, status_code=401, headers={"WWW-Authenticate": header}
                )
                await response(scope, receive, send)
                return
            if scope["method"] == "POST":
                body, receive = await _buffer(receive)
                if FORBIDDEN_CALL in body.replace(b" ", b""):
                    response = JSONResponse(
                        {
                            "error": "insufficient_scope",
                            "error_description": "admin_report needs the admin scope",
                        },
                        status_code=403,
                        headers={"WWW-Authenticate": 'Bearer error="insufficient_scope", scope="admin"'},
                    )
                    await response(scope, receive, send)
                    return
        await self.app(scope, receive, send)


FORBIDDEN_CALL = b'"name":"admin_report"'


async def _buffer(receive: Receive) -> tuple[bytes, Receive]:
    """The request body, and a `receive` that replays it."""
    chunks, more = [], True
    while more:
        message = await receive()
        chunks.append(message.get("body", b""))
        more = message.get("more_body", False)
    body = b"".join(chunks)
    sent = False

    async def replay() -> dict:
        nonlocal sent
        if not sent:
            sent = True
            return {"type": "http.request", "body": body, "more_body": False}
        return await receive()

    return body, replay
