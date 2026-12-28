"""MCP servers used on behalf of the signed-in user (`auth_type: obo`): the token the identity provider
gave at sign-in is exchanged for one meant for the server."""

from __future__ import annotations

import httpx

from hargent import Agent, LocalLogin, McpServer, OboSettings, OidcLogin
from hargent.testing.idp import demo_idp_app
from hargent.testing.mcp_auth import secured_demo_app
from hargent.testing.servers import serve
from hargent.tools import mcp_tools
from tests.conftest import running
from tests.helpers import Api
from tests.test_mcp_connections import WHOAMI, answer_of, ask
from tests.test_oidc import sign_in


async def test_obo_server_runs_as_the_signed_in_user(make_app):
    # Tokens that expire within the refresh margin: every call refreshes them and exchanges again.
    async with (
        serve(demo_idp_app(token_ttl_s=30)) as issuer,
        serve(secured_demo_app("obo", issuer=issuer, audience="tickets-api")) as tickets,
    ):
        server = McpServer(
            name="tix",
            title="Tickets",
            url=f"{tickets}/mcp",
            auth_type="obo",
            obo=OboSettings(audience="tickets-api"),
        )
        h = make_app(
            [Agent(name="a", tools=[mcp_tools("tix")])],
            mcp_servers=[server],
            login=[LocalLogin(), OidcLogin(issuer, "hargent", "secret")],
        )
        async with running(h) as (api, _):
            # Before any SSO sign-in the server's tools are unknown: the agent is built without them.
            _, events = await ask(api, WHOAMI)
            assert "Unknown tool" in answer_of(events)
            async with httpx.AsyncClient(base_url=issuer) as idp:
                grace, _ = await sign_in(str(api.client.base_url), idp, "grace@example.com")
                lin, _ = await sign_in(str(api.client.base_url), idp, "lin@example.com")
            grace_api, lin_api = Api(grace), Api(lin)
            # No Connect card: the server is not in the user's connections.
            assert (await grace_api.get("/api/v1/me/connections")).json()["connections"] == []

            _, events = await ask(grace_api, WHOAMI)
            assert "returned: grace@example.com" in answer_of(events)
            _, events = await ask(lin_api, WHOAMI)
            assert "returned: lin@example.com" in answer_of(events)
            _, events = await ask(grace_api, WHOAMI)  # refreshed and exchanged again
            assert "returned: grace@example.com" in answer_of(events)

            # A user who signed in with a password has no token to exchange: the tool says so.
            _, events = await ask(api, WHOAMI)
            assert events[-1]["type"] == "run.completed"
            assert "sign in with single sign-on" in answer_of(events)
            # Admins add such servers in Settings.
            body = {"name": "tix2", "url": f"{tickets}/mcp", "auth_type": "obo", "obo": {"audience": "x"}}
            tested = (await api.post("/api/admin/mcp-servers/test", body)).json()
            assert "single sign-on" in tested["note"]
            r = await api.post("/api/admin/mcp-servers", body)
            assert r.status_code == 201, r.text
            assert r.json()["server"]["obo"] == {"audience": "x", "scopes": []}
            for client in (grace, lin):
                await client.aclose()
