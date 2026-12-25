"""First-run setup, sessions, CSRF and thread privacy."""

from __future__ import annotations

from hargent.auth.passwords import hash_password
from tests.conftest import PASSWORD, running


async def test_setup_flow(make_app):
    h = make_app()
    async with running(h, setup=False) as (api, _):
        r = await api.get("/api/v1/agents")
        assert r.status_code == 403 and r.json()["error"]["code"] == "setup_required"
        assert (await api.get("/auth/methods")).json()["setup_required"] is True

        bad = await api.post("/setup", {"token": "wrong", "email": "a@x.io", "password": PASSWORD})
        assert bad.status_code == 403 and bad.json()["error"]["code"] == "invalid_setup_token"
        weak = await api.post(
            "/setup", {"token": h.services.auth.setup_token, "email": "a@x.io", "password": "short"}
        )
        assert weak.json()["error"]["code"] == "weak_password"

        token = h.services.auth.setup_token
        ok = await api.post("/setup", {"token": token, "email": "a@x.io", "password": PASSWORD})
        assert ok.status_code == 200 and ok.json()["user"]["roles"] == ["admin"]
        assert (await api.get("/api/v1/me")).json()["email"] == "a@x.io"

        again = await api.post("/setup", {"token": token, "email": "b@x.io", "password": PASSWORD})
        assert again.status_code == 409


async def test_login_logout_and_csrf(make_app):
    h = make_app()
    async with running(h) as (api, _):
        assert (await api.post("/auth/logout")).status_code == 200
        assert (await api.get("/api/v1/me")).status_code == 401

        wrong = await api.post(
            "/auth/local/login", {"email": "admin@example.com", "password": "nope-nope-nope"}
        )
        assert wrong.status_code == 401 and wrong.json()["error"]["code"] == "invalid_credentials"
        ok = await api.post("/auth/local/login", {"email": "ADMIN@example.com", "password": PASSWORD})
        assert ok.status_code == 200

        no_csrf = await api.client.post("/api/v1/threads", json={"agent": "assistant"})
        assert no_csrf.status_code == 403 and no_csrf.json()["error"]["code"] == "csrf_failed"
        assert (await api.post("/api/v1/threads", {"agent": "assistant"})).status_code == 201

        bearer = await api.client.get("/api/v1/me", headers={"authorization": "Bearer something"})
        assert bearer.status_code == 401


async def test_threads_are_private_to_their_owner(make_app):
    h = make_app()
    async with running(h) as (admin, _):
        await h.services.repos.users.create(
            email="bob@example.com", name="Bob", roles=["user"], password_hash=hash_password(PASSWORD)
        )
        import httpx

        from tests.helpers import Api

        thread_id = (await admin.post("/api/v1/threads", {"agent": "assistant"})).json()["thread"]["id"]
        async with httpx.AsyncClient(base_url=str(admin.client.base_url)) as raw:
            bob = Api(raw)
            assert (
                await bob.post("/auth/local/login", {"email": "bob@example.com", "password": PASSWORD})
            ).is_success
            assert (await bob.get(f"/api/v1/threads/{thread_id}")).status_code == 404
            assert (await bob.get("/api/v1/threads")).json()["threads"] == []
            r = await bob.post(f"/api/v1/threads/{thread_id}/runs", {"message": "hi"})
            assert r.status_code == 404
