"""Local accounts: users change their own password; a password set by an admin is changed at first sign-in."""

from __future__ import annotations

import httpx

from hargent.config.settings import Settings
from tests.conftest import PASSWORD, running
from tests.helpers import Api


def code(r: httpx.Response) -> str:
    return r.json()["error"]["code"]


async def test_password_set_by_an_admin_is_changed_at_first_sign_in(make_app):
    async with running(make_app()) as (api, _):
        r = await api.post("/api/admin/users", {"email": "bob@example.com", "password": "from-the-admin"})
        bob_id = r.json()["user"]["id"]
        async with httpx.AsyncClient(base_url=str(api.client.base_url)) as client:
            bob = Api(client)
            await bob.post("/auth/local/login", {"email": "bob@example.com", "password": "from-the-admin"})
            me = (await bob.get("/api/v1/me")).json()
            assert me["must_change_password"] and me["has_password"]
            assert code(await bob.get("/api/v1/agents")) == "password_change_required"

            change = lambda current, new: bob.post(  # noqa: E731
                "/api/v1/me/password", {"current_password": current, "new_password": new}
            )
            assert code(await change("wrong-password", "bobs-own-password")) == "wrong_password"
            assert code(await change("from-the-admin", "short")) == "weak_password"
            assert code(await change("from-the-admin", "from-the-admin")) == "same_password"
            assert (await change("from-the-admin", "bobs-own-password")).status_code == 204
            assert not (await bob.get("/api/v1/me")).json()["must_change_password"]
            assert (await bob.get("/api/v1/agents")).status_code == 200

            # The new password signs in; a reset by an admin ends Bob's sessions and asks for a new one again.
            await bob.post("/auth/logout")
            r = await bob.post(
                "/auth/local/login", {"email": "bob@example.com", "password": "bobs-own-password"}
            )
            assert r.status_code == 200
            await api.patch(f"/api/admin/users/{bob_id}", {"password": "reset-by-admin"})
            assert (await bob.get("/api/v1/me")).status_code == 401
            await bob.post("/auth/local/login", {"email": "bob@example.com", "password": "reset-by-admin"})
            assert (await bob.get("/api/v1/me")).json()["must_change_password"]

        # Admins changing their own password from Users are not asked again; nor at setup.
        me = (await api.get("/api/v1/me")).json()
        assert not me["must_change_password"]
        await api.patch(f"/api/admin/users/{me['id']}", {"password": "admin-new-password"})
        assert not (await api.get("/api/v1/me")).json()["must_change_password"]
        r = await api.post(
            "/api/v1/me/password", {"current_password": "admin-new-password", "new_password": PASSWORD}
        )
        assert r.status_code == 204


async def test_a_new_password_ends_the_other_sessions(make_app):
    async with running(make_app()) as (api, _):
        async with httpx.AsyncClient(base_url=str(api.client.base_url)) as other:
            laptop = Api(other)
            await laptop.post("/auth/local/login", {"email": "admin@example.com", "password": PASSWORD})
            assert (await laptop.get("/api/v1/me")).status_code == 200
            r = await api.post(
                "/api/v1/me/password", {"current_password": PASSWORD, "new_password": "a-brand-new-password"}
            )
            assert r.status_code == 204
            assert (await api.get("/api/v1/me")).status_code == 200  # this session stays
            assert (await laptop.get("/api/v1/me")).status_code == 401

            # An admin's reset of their own password from Users keeps their current session too.
            await laptop.post(
                "/auth/local/login", {"email": "admin@example.com", "password": "a-brand-new-password"}
            )
            me = (await api.get("/api/v1/me")).json()
            await api.patch(f"/api/admin/users/{me['id']}", {"password": "reset-by-myself"})
            assert (await api.get("/api/v1/me")).status_code == 200
            assert (await laptop.get("/api/v1/me")).status_code == 401


async def test_accounts_without_a_password(make_app, tmp_path):
    settings = Settings(data_dir=tmp_path, default_model="fake", no_login=True, _env_file=None)
    async with running(make_app(settings=settings), setup=False) as (api, _):
        assert not (await api.get("/api/v1/me")).json()["has_password"]
        r = await api.post("/api/v1/me/password", {"current_password": "", "new_password": "something-long"})
        assert r.status_code == 409 and code(r) == "no_password"
