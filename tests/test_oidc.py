"""OpenID Connect sign-in, against the demo identity provider."""

from __future__ import annotations

from urllib.parse import parse_qs, urlsplit

import httpx
import pytest

from hargent import LocalLogin, OidcLogin
from hargent.app import _startup_checks
from hargent.config.loader import ConfigError, load_config
from hargent.config.settings import Settings
from hargent.testing.idp import demo_idp_app
from hargent.testing.servers import serve
from tests.conftest import running


async def sign_in(base: str, idp: httpx.AsyncClient, email: str, verified: bool = True, name: str = "Ada"):
    """What the browser does: start, sign in at the provider, come back; returns the client and answer."""
    browser = httpx.AsyncClient(base_url=base)
    start = await browser.get("/auth/oidc/start", params={"next": "/c/abc"})
    assert start.status_code == 303
    params = {k: v[0] for k, v in parse_qs(urlsplit(start.headers["location"]).query).items()}
    form = {**params, "email": email, "name": name, "decision": "allow"}
    if verified:
        form["email_verified"] = "on"
    back = await idp.post("/authorize", data=form)
    location = urlsplit(back.headers["location"])
    done = await browser.get(f"{location.path}?{location.query}")
    return browser, done


@pytest.fixture
async def idp():
    async with serve(demo_idp_app()) as base, httpx.AsyncClient(base_url=base) as client:
        yield base, client


async def test_oidc_sign_in(make_app, idp):
    issuer, provider = idp
    h = make_app(login=[LocalLogin(), OidcLogin(issuer, "hargent", "secret", title="Demo SSO")])
    async with running(h) as (api, _):
        methods = (await api.get("/auth/methods")).json()["methods"]
        assert [(m["name"], m["kind"], m["title"]) for m in methods] == [
            ("local", "credentials", "Email and password"),
            ("oidc", "redirect", "Demo SSO"),
        ]
        base = str(api.client.base_url)
        listed = (await api.get("/api/admin/login-methods")).json()["methods"]
        assert listed[1] == {
            "name": "oidc",
            "kind": "redirect",
            "title": "Demo SSO",
            "issuer": issuer,
            "client_id": "hargent",
            "scopes": ["openid", "email", "profile"],
        }

        # First sign-in: a new regular user, sent back where they started.
        browser, done = await sign_in(base, provider, "grace@example.com", name="Grace Hopper")
        assert done.status_code == 303 and done.headers["location"] == "/c/abc"
        me = (await browser.get("/api/v1/me")).json()
        assert (me["email"], me["name"], me["roles"]) == ("grace@example.com", "Grace Hopper", [])

        # No MCP server is used on users' behalf: their identity provider tokens are not kept.
        assert await h.services.repos.identity_tokens.users() == []

        # Next sign-in: the same user, found by the provider's subject.
        browser2, _ = await sign_in(base, provider, "grace@example.com", name="Grace Hopper")
        assert (await browser2.get("/api/v1/me")).json()["id"] == me["id"]

        # A local account with the same email: linked only when the provider checked the email.
        _, refused = await sign_in(base, provider, "admin@example.com", verified=False)
        assert refused.headers["location"].startswith(
            "/?login_error=An+account+with+this+email+already+exists"
        )
        assert "Verify+your+email+with+your+identity+provider+first" in refused.headers["location"]
        browser3, linked = await sign_in(base, provider, "admin@example.com")
        assert (await browser3.get("/api/v1/me")).json()["roles"] == ["admin"]

        # A cancelled sign-in comes back with the reason.
        start = await httpx.AsyncClient(base_url=base).get("/auth/oidc/start")
        params = {k: v[0] for k, v in parse_qs(urlsplit(start.headers["location"]).query).items()}
        cancelled = await provider.post("/authorize", data={**params, "decision": "deny"})
        location = urlsplit(cancelled.headers["location"])
        back = await httpx.AsyncClient(base_url=base).get(f"{location.path}?{location.query}")
        assert "login_error=Sign-in+failed%3A+access_denied" in back.headers["location"]

        # A callback without the browser's sign-in cookie is refused.
        stolen = await httpx.AsyncClient(base_url=base).get(
            f"/auth/oidc/callback?code=x&state={params['state']}"
        )
        assert "This+sign-in+expired" in stolen.headers["location"]
        for client in (browser, browser2, browser3):
            await client.aclose()


async def test_oidc_from_env_and_yaml(make_app, idp, tmp_path):
    issuer, provider = idp
    settings = Settings(
        data_dir=tmp_path / "env",
        default_model="fake",
        oidc_issuer=issuer,
        oidc_client_id="hargent",
        _env_file=None,
    )
    async with running(make_app(settings=settings)) as (api, _):
        names = [m["name"] for m in (await api.get("/auth/methods")).json()["methods"]]
        assert names == ["local", "oidc"]
        _, done = await sign_in(str(api.client.base_url), provider, "lin@example.com")
        assert done.headers["location"] == "/c/abc"

    config = tmp_path / "hargent.yaml"
    config.write_text(
        f"login:\n  - provider: oidc\n    options: {{issuer: '{issuer}', client_id: hargent, name: corp}}\n"
    )
    h = make_app(config=config)
    assert [m.name for m in h.services.auth.methods.values()] == ["corp"]

    config.write_text("login:\n  - provider: oidc\n    options: {issuer: x}\n")
    with pytest.raises(ConfigError, match=r"login\[0\].options: client_id"):
        load_config(config)


async def test_no_login_is_for_local_development(make_app, tmp_path):
    settings = Settings(data_dir=tmp_path / "d", default_model="fake", no_login=True, _env_file=None)
    async with running(make_app(settings=settings), setup=False) as (api, _):
        me = (await api.get("/api/v1/me")).json()
        assert (me["email"], me["roles"]) == ("dev@localhost", ["admin"])

    settings = Settings(
        data_dir=tmp_path / "p",
        default_model="fake",
        no_login=True,
        public_url="https://hargent.example.com",
        _env_file=None,
    )
    with pytest.raises(RuntimeError, match="development on localhost only"):
        await _startup_checks(make_app(settings=settings).services)
