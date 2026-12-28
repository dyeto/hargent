"""A fake OpenID Connect provider, to try and test sign-in without a real one (`hargent demo-idp`).

Any client id is accepted, with any secret. The sign-in page asks for an email and a name, and whether
the provider says it checked the email (`email_verified`). ID and access tokens are RS256 JWTs signed
with a key made at startup; refresh tokens are kept in memory. Token exchange (RFC 8693) turns a
user's access token into one for another service (`audience`), as MCP servers used on behalf of the
user need: `hargent demo-mcp --auth obo` accepts those.
"""

from __future__ import annotations

import base64
import hashlib
import html
import secrets
import time
from typing import Any
from urllib.parse import urlencode

import jwt
from cryptography.hazmat.primitives.asymmetric import rsa
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from starlette.routing import Route

KID = "demo-idp"
TOKEN_EXCHANGE = "urn:ietf:params:oauth:grant-type:token-exchange"


def demo_idp_app(token_ttl_s: int = 3600) -> Starlette:
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    public_jwk = {
        **jwt.algorithms.RSAAlgorithm.to_jwk(key.public_key(), as_dict=True),
        "kid": KID,
        "use": "sig",
    }
    codes: dict[str, dict[str, Any]] = {}
    refresh_tokens: dict[str, dict[str, Any]] = {}

    def base(request: Request) -> str:
        return str(request.base_url).rstrip("/")

    def sign(claims: dict[str, Any]) -> str:
        return jwt.encode(claims, key, algorithm="RS256", headers={"kid": KID})

    def tokens(request: Request, user: dict[str, Any], client_id: str, nonce: str | None) -> dict[str, Any]:
        now = int(time.time())
        common = {"iss": base(request), "sub": user["sub"], "iat": now, "exp": now + token_ttl_s}
        refresh = secrets.token_urlsafe(24)
        refresh_tokens[refresh] = {"user": user, "client_id": client_id}
        id_claims = {**common, "aud": client_id, "email": user["email"], "name": user["name"]}
        id_claims["email_verified"] = user["email_verified"]
        if nonce:
            id_claims["nonce"] = nonce
        return {
            "access_token": sign(
                {**common, "aud": client_id, "email": user["email"], "scope": "openid email"}
            ),
            "id_token": sign(id_claims),
            "refresh_token": refresh,
            "token_type": "Bearer",
            "expires_in": token_ttl_s,
        }

    async def configuration(request: Request) -> Response:
        b = base(request)
        return JSONResponse(
            {
                "issuer": b,
                "authorization_endpoint": f"{b}/authorize",
                "token_endpoint": f"{b}/token",
                "userinfo_endpoint": f"{b}/userinfo",
                "jwks_uri": f"{b}/jwks",
                "response_types_supported": ["code"],
                "subject_types_supported": ["public"],
                "id_token_signing_alg_values_supported": ["RS256"],
                "code_challenge_methods_supported": ["S256"],
                "grant_types_supported": ["authorization_code", "refresh_token", TOKEN_EXCHANGE],
                "token_endpoint_auth_methods_supported": [
                    "client_secret_basic",
                    "client_secret_post",
                    "none",
                ],
                "scopes_supported": ["openid", "email", "profile", "offline_access"],
            }
        )

    async def jwks(_: Request) -> Response:
        return JSONResponse({"keys": [public_jwk]})

    async def authorize(request: Request) -> Response:
        params = dict(request.query_params) if request.method == "GET" else dict(await request.form())
        if request.method == "GET":
            hidden = "".join(
                f"<input type='hidden' name='{html.escape(k)}' value='{html.escape(v)}'>"
                for k, v in params.items()
            )
            return HTMLResponse(
                "<!doctype html><title>Demo sign-in</title><body style='font-family:system-ui;margin:3rem'>"
                "<h1>Demo identity provider</h1><form method='post'>"
                f"{hidden}<p><label>Email <input name='email' value='ada@example.com'></label></p>"
                "<p><label>Name <input name='name' value='Ada Lovelace'></label></p>"
                "<p><label><input type='checkbox' name='email_verified' checked> Email verified</label></p>"
                "<button name='decision' value='allow'>Sign in</button> "
                "<button name='decision' value='deny'>Cancel</button></form></body>"
            )
        back = {"state": params.get("state", "")}
        if params.get("decision") != "allow":
            back["error"] = "access_denied"
        else:
            email = params.get("email", "").strip().lower()
            code = secrets.token_urlsafe(16)
            codes[code] = {
                "client_id": params.get("client_id", ""),
                "redirect_uri": params.get("redirect_uri", ""),
                "challenge": params.get("code_challenge", ""),
                "nonce": params.get("nonce"),
                "user": {
                    "sub": "demo-" + hashlib.sha256(email.encode()).hexdigest()[:16],
                    "email": email,
                    "name": params.get("name", ""),
                    "email_verified": params.get("email_verified") == "on",
                },
            }
            back["code"] = code
        return RedirectResponse(f"{params.get('redirect_uri', '')}?{urlencode(back)}", status_code=302)

    async def token(request: Request) -> Response:
        form = dict(await request.form())
        client_id = form.get("client_id") or _basic_user(request)
        grant = form.get("grant_type")
        if grant == "refresh_token":
            found = refresh_tokens.pop(form.get("refresh_token", ""), None)
            if found is None:
                return JSONResponse({"error": "invalid_grant"}, status_code=400)
            return JSONResponse(tokens(request, found["user"], found["client_id"], None))
        if grant == TOKEN_EXCHANGE:
            try:
                subject = jwt.decode(
                    form.get("subject_token", ""), key.public_key(), algorithms=["RS256"], audience=client_id
                )
            except jwt.PyJWTError:
                return JSONResponse({"error": "invalid_grant"}, status_code=400)
            now = int(time.time())
            exchanged = {
                "iss": base(request),
                "sub": subject["sub"],
                "aud": form.get("audience") or client_id,
                "email": subject.get("email"),
                "scope": form.get("scope", ""),
                "azp": client_id,
                "iat": now,
                "exp": now + token_ttl_s,
            }
            return JSONResponse(
                {
                    "access_token": sign(exchanged),
                    "issued_token_type": "urn:ietf:params:oauth:token-type:access_token",
                    "token_type": "Bearer",
                    "expires_in": token_ttl_s,
                }
            )
        if grant != "authorization_code":
            return JSONResponse({"error": "unsupported_grant_type"}, status_code=400)
        found = codes.pop(form.get("code", ""), None)
        verifier = form.get("code_verifier", "")
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
        if (
            found is None
            or found["client_id"] != client_id
            or found["redirect_uri"] != form.get("redirect_uri")
            or (found["challenge"] and found["challenge"] != challenge)
        ):
            return JSONResponse({"error": "invalid_grant"}, status_code=400)
        return JSONResponse(tokens(request, found["user"], client_id, found["nonce"]))

    async def userinfo(request: Request) -> Response:
        scheme, _, value = request.headers.get("authorization", "").partition(" ")
        try:
            claims = jwt.decode(value, key.public_key(), algorithms=["RS256"], options={"verify_aud": False})
        except jwt.PyJWTError:
            return JSONResponse({"error": "invalid_token"}, status_code=401)
        return JSONResponse({"sub": claims["sub"], "email": claims.get("email")})

    return Starlette(
        routes=[
            Route("/.well-known/openid-configuration", configuration),
            Route("/jwks", jwks),
            Route("/authorize", authorize, methods=["GET", "POST"]),
            Route("/token", token, methods=["POST"]),
            Route("/userinfo", userinfo),
        ]
    )


def _basic_user(request: Request) -> str:
    scheme, _, value = request.headers.get("authorization", "").partition(" ")
    if scheme.lower() != "basic":
        return ""
    return base64.b64decode(value).decode().partition(":")[0]
