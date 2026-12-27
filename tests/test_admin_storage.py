"""Admin storage: secret box, agents with versions, MCP servers, model providers, users."""

from __future__ import annotations

import pytest
from cryptography.exceptions import InvalidTag

from hargent.auth.secret_box import LocalSecretBox, is_masked
from hargent.storage.sql import SqlRepositories


@pytest.fixture
async def repos(tmp_path):
    r = SqlRepositories(f"sqlite+aiosqlite:///{tmp_path / 'h.db'}")
    await r.migrate()
    yield r
    await r.close()


def test_secret_box_round_trip_and_mask():
    box = LocalSecretBox("key-1")
    sealed = box.seal("sk-or-1234567890")
    assert sealed != "sk-or-1234567890" and box.open(sealed) == "sk-or-1234567890"
    assert box.seal("x") != box.seal("x")  # random nonce
    with pytest.raises(InvalidTag):
        LocalSecretBox("key-2").open(sealed)
    assert box.mask("sk-or-1234567890") == "••••7890" and is_masked(box.mask("short"))


async def test_agents_keep_one_spec_per_version(repos):
    agent = await repos.agents.create(
        name="helper",
        title="Helper",
        description="",
        starters=[],
        spec={"instructions": "v1"},
        created_by=None,
    )
    assert agent.version == 1
    assert await repos.agents.publish("helper", {"instructions": "v2"}, None) == 2
    assert await repos.agents.spec("helper", 1) == {"instructions": "v1"}
    assert await repos.agents.spec("helper", 2) == {"instructions": "v2"}
    await repos.agents.update("helper", enabled=False, title="Helper 2")
    stored = await repos.agents.get("helper")
    assert (stored.version, stored.enabled, stored.title) == (2, False, "Helper 2")
    await repos.agents.delete("helper")
    assert await repos.agents.list() == [] and await repos.agents.spec("helper", 1) is None


async def test_named_records_bump_their_version(repos):
    await repos.mcp_servers.create(name="crm", url="https://crm.example.com/mcp", headers="sealed")
    updated = await repos.mcp_servers.update("crm", url="https://crm2.example.com/mcp")
    assert (updated.version, updated.url, updated.headers) == (2, "https://crm2.example.com/mcp", "sealed")
    await repos.model_providers.create(name="or", base_url="https://or.example.com/v1", models=[{"key": "a"}])
    assert [p.name for p in await repos.model_providers.list()] == ["or"]
    await repos.model_providers.delete("or")
    assert await repos.model_providers.get("or") is None


async def test_users_list_and_update(repos):
    user = await repos.users.create(email="A@example.com", name="A", roles=[], password_hash=None)
    await repos.users.update(user.id, roles=["admin"], disabled=True)
    [listed] = await repos.users.list()
    assert (listed.email, listed.roles, listed.disabled) == ("a@example.com", ["admin"], True)
