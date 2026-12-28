"""`oidc` login: OpenID Connect authorization code flow with PKCE.

The browser goes to `/auth/<name>/start`, signs in at the identity provider and comes back to
`/auth/<name>/callback`. The ID token is checked with the provider's keys (signature, issuer,
audience, expiry, nonce); the user is then signed in with a Hargent session. The state of a sign-in
in progress is kept in a signed, short-lived cookie.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import time
from typing import Any, Literal
from urllib.parse import urlencode

import httpx
import jwt
from fastapi import APIRouter, Request
from fastapi.responses import RedirectResponse

from hargent.domain.errors import HargentError, Unauthenticated
from hargent.domain.models import ExternalIdentity

FLOW_TTL_S = 600
HTTP_TIMEOUT_S = 15
TOKEN_EXCHANGE = "urn:ietf:params:oauth:grant-type:token-exchange"
ACCESS_TOKEN_TYPE = "urn:ietf:params:oauth:token-type:access_token"
ALGORITHMS = ["RS256", "RS384", "RS512", "PS256", "PS384", "PS512", "ES256", "ES384", "ES512"]


class OidcLogin:
    """Sign-in with an OpenID Connect provider (Entra ID, Okta, Keycloak, Google Workspace, ...).

    `issuer`: the provider's issuer URL (its `/.well-known/openid-configuration` is read from there).
    `client_secret`: empty for a public client (PKCE only). `name` is the path (`/auth/<name>/...`) and
    `title` the label of the button on the login page."""

    kind: Literal["redirect", "credentials"] = "redirect"

    def __init__(
        self,
        issuer: str,
        client_id: str,
        client_secret: str = "",
        *,
        name: str = "oidc",
        title: str = "",
        scopes: list[str] | None = None,
    ) -> None:
        self.issuer = issuer.rstrip("/")
        self.client_id = client_id
        self.client_secret = client_secret
        self.name = name
        self.title = title or "Single sign-on"
        self.scopes = scopes or ["openid", "email", "profile"]
        self._metadata: dict[str, Any] | None = None
        self._keys: jwt.PyJWKSet | None = None

    @property
    def cookie(self) -> str:
        return f"hargent_oidc_{self.name}"

    def info(self) -> dict[str, Any]:
        """What Settings shows (no secret)."""
        return {"issuer": self.issuer, "client_id": self.client_id, "scopes": self.scopes}

    def routes(self) -> APIRouter:
        router = APIRouter()

        @router.get("/start")
        async def start(request: Request, next: str = "/") -> RedirectResponse:
            return await self._start(request, next)

        @router.get("/callback")
        async def callback(request: Request) -> RedirectResponse:
            flow = self._read_flow(request)
            target = flow.get("next", "/") if flow else "/"
            response = RedirectResponse(target, status_code=303)
            try:
                identity = await self.complete(request)
                await request.app.state.hargent.auth.sign_in(identity, response)
            except HargentError as exc:
                response = RedirectResponse(f"/?{urlencode({'login_error': exc.message})}", status_code=303)
            response.delete_cookie(self.cookie, path=f"/auth/{self.name}")
            return response

        return router

    # --- the flow ---------------------------------------------------------------------------------

    async def _start(self, request: Request, next: str) -> RedirectResponse:
        metadata = await self.metadata()
        verifier = secrets.token_urlsafe(48)
        flow = {
            "state": secrets.token_urlsafe(24),
            "nonce": secrets.token_urlsafe(24),
            "verifier": verifier,
            "next": next if next.startswith("/") and not next.startswith("//") else "/",
            "redirect_uri": self._redirect_uri(request),
            "exp": int(time.time()) + FLOW_TTL_S,
        }
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
        params = {
            "response_type": "code",
            "client_id": self.client_id,
            "redirect_uri": flow["redirect_uri"],
            "scope": " ".join(self.scopes),
            "state": flow["state"],
            "nonce": flow["nonce"],
            "code_challenge": challenge,
            "code_challenge_method": "S256",
        }
        response = RedirectResponse(
            f"{metadata['authorization_endpoint']}?{urlencode(params)}", status_code=303
        )
        response.set_cookie(
            self.cookie,
            self._sign(request, flow),
            max_age=FLOW_TTL_S,
            httponly=True,
            secure=request.app.state.hargent.settings.secure_cookies,
            samesite="lax",
            path=f"/auth/{self.name}",
        )
        return response

    async def complete(self, request: Request) -> ExternalIdentity:
        params = request.query_params
        if error := params.get("error"):
            raise Unauthenticated(
                f"Sign-in failed: {params.get('error_description') or error}", code="oidc_error"
            )
        flow = self._read_flow(request)
        if flow is None or not secrets.compare_digest(flow["state"], params.get("state", "")):
            raise Unauthenticated("This sign-in expired. Try again.", code="oidc_state")
        tokens = await self._token_request(
            {
                "grant_type": "authorization_code",
                "code": params.get("code", ""),
                "redirect_uri": flow["redirect_uri"],
                "code_verifier": flow["verifier"],
            }
        )
        claims = await self.verify_id_token(tokens.get("id_token", ""), nonce=flow["nonce"])
        if not claims.get("email") and tokens.get("access_token"):
            claims = {**await self._userinfo(tokens["access_token"]), **claims}
        verified = claims.get("email_verified")
        return ExternalIdentity(
            method=self.name,
            subject=str(claims["sub"]),
            email=str(claims.get("email") or "").strip().lower(),
            name=str(claims.get("name") or claims.get("preferred_username") or ""),
            email_verified=verified is True or str(verified).lower() == "true",
            claims={"tokens": tokens},
        )

    # --- the provider -----------------------------------------------------------------------------

    async def metadata(self) -> dict[str, Any]:
        if self._metadata is None:
            async with httpx.AsyncClient(timeout=HTTP_TIMEOUT_S) as http:
                r = await http.get(f"{self.issuer}/.well-known/openid-configuration")
            if r.status_code != 200:
                raise HargentError(
                    f"Cannot read the OpenID configuration of {self.issuer}", code="oidc_discovery"
                )
            self._metadata = r.json()
        return self._metadata

    async def verify_id_token(self, token: str, nonce: str | None = None) -> dict[str, Any]:
        if not token:
            raise Unauthenticated("The identity provider sent no ID token", code="oidc_token")
        metadata = await self.metadata()
        try:
            key = await self._key(jwt.get_unverified_header(token).get("kid"))
            claims = jwt.decode(
                token,
                key,
                algorithms=ALGORITHMS,
                audience=self.client_id,
                issuer=metadata.get("issuer", self.issuer),
                options={"require": ["exp", "iat", "sub"]},
                leeway=60,
            )
        except jwt.PyJWTError as exc:
            raise Unauthenticated(f"Invalid ID token: {exc}", code="oidc_token") from exc
        if nonce is not None and claims.get("nonce") != nonce:
            raise Unauthenticated("Invalid ID token: nonce mismatch", code="oidc_token")
        return claims

    async def _key(self, kid: str | None) -> Any:
        for refresh in (False, True):
            if self._keys is None or refresh:
                async with httpx.AsyncClient(timeout=HTTP_TIMEOUT_S) as http:
                    r = await http.get((await self.metadata())["jwks_uri"])
                self._keys = jwt.PyJWKSet.from_dict(r.json())
            for key in self._keys.keys:
                if kid is None or key.key_id == kid:
                    return key.key
        raise Unauthenticated("Invalid ID token: unknown signing key", code="oidc_token")

    async def refresh(self, refresh_token: str) -> dict[str, Any]:
        """New tokens for a user, from their refresh token."""
        return await self._token_request(
            {"grant_type": "refresh_token", "refresh_token": refresh_token}, "the token refresh"
        )

    async def exchange(self, subject_token: str, audience: str, scopes: list[str]) -> dict[str, Any]:
        """A token for another service (`audience`), in exchange for the user's access token
        (OAuth token exchange, RFC 8693)."""
        data = {
            "grant_type": TOKEN_EXCHANGE,
            "subject_token": subject_token,
            "subject_token_type": ACCESS_TOKEN_TYPE,
            "requested_token_type": ACCESS_TOKEN_TYPE,
        }
        if audience:
            data["audience"] = audience
        if scopes:
            data["scope"] = " ".join(scopes)
        return await self._token_request(data, "the token exchange")

    async def _token_request(self, data: dict[str, str], what: str = "the sign-in") -> dict[str, Any]:
        """A request to the token endpoint, authenticated as this client."""
        metadata = await self.metadata()
        auth = None
        if self.client_secret:
            methods = metadata.get("token_endpoint_auth_methods_supported") or ["client_secret_basic"]
            if "client_secret_basic" in methods:
                auth = httpx.BasicAuth(self.client_id, self.client_secret)
            else:
                data = {**data, "client_secret": self.client_secret}
        async with httpx.AsyncClient(timeout=HTTP_TIMEOUT_S) as http:
            r = await http.post(
                metadata["token_endpoint"], data={**data, "client_id": self.client_id}, auth=auth
            )
        if r.status_code != 200:
            raise Unauthenticated(f"The identity provider refused {what}: {r.text[:300]}", code="oidc_token")
        return r.json()

    async def _userinfo(self, access_token: str) -> dict[str, Any]:
        endpoint = (await self.metadata()).get("userinfo_endpoint")
        if not endpoint:
            return {}
        async with httpx.AsyncClient(timeout=HTTP_TIMEOUT_S) as http:
            r = await http.get(endpoint, headers={"Authorization": f"Bearer {access_token}"})
        return r.json() if r.status_code == 200 else {}

    # --- helpers ----------------------------------------------------------------------------------

    def _redirect_uri(self, request: Request) -> str:
        settings = request.app.state.hargent.settings
        base = settings.public_url if "public_url" in settings.model_fields_set else str(request.base_url)
        return f"{base.rstrip('/')}/auth/{self.name}/callback"

    def _sign(self, request: Request, flow: dict[str, Any]) -> str:
        body = base64.urlsafe_b64encode(json.dumps(flow).encode()).decode()
        return f"{body}.{self._mac(request, body)}"

    def _read_flow(self, request: Request) -> dict[str, Any] | None:
        body, _, mac = request.cookies.get(self.cookie, "").partition(".")
        if not body or not hmac.compare_digest(mac, self._mac(request, body)):
            return None
        flow = json.loads(base64.urlsafe_b64decode(body))
        return flow if flow.get("exp", 0) > time.time() else None

    def _mac(self, request: Request, body: str) -> str:
        key = request.app.state.hargent.sessions.secret_key.encode()
        return hmac.new(key, f"{self.name}:{body}".encode(), hashlib.sha256).hexdigest()
