"""The scheduler's timed jobs: skills' automatic Git sync and event retention (schedules on or off)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from hargent import Agent
from hargent.config.settings import Settings
from tests.conftest import running
from tests.helpers import run_ended
from tests.test_schedules import at_clock, tick
from tests.test_skills import RELEASE_NOTES, commit, git, make_repo


async def test_a_git_skill_syncs_automatically(make_app, tmp_path):
    repo = make_repo(tmp_path / "repo", {"skills/release-notes/SKILL.md": RELEASE_NOTES})
    h = make_app([Agent(name="a")])
    async with running(h) as (api, _):
        r = await api.post("/api/admin/skills/import/git", {"repo": str(repo), "path": "skills"})
        assert r.status_code == 201, r.text
        r = await api.put("/api/admin/skills/release-notes/sync-interval", {"interval": "hourly"})
        assert r.json()["skill"]["sync_interval"] == "hourly", r.text
        start = datetime.now(UTC)

        async def skill() -> dict:
            return (await api.get("/api/admin/skills/release-notes")).json()["skill"]

        commit(repo, {"skills/release-notes/SKILL.md": RELEASE_NOTES.replace("by kind", "by date")})
        clock = at_clock(h, start + timedelta(minutes=30))
        await tick(h)
        assert (await skill())["version"] == 1  # not due yet

        clock.now = start + timedelta(minutes=61)
        await tick(h)
        synced = await skill()
        assert synced["version"] == 2 and synced["last_sync_error"] is None
        assert synced["source_ref"]["sha"] == git(repo, "rev-parse", "HEAD").strip()
        assert datetime.fromisoformat(synced["last_synced_at"]) > start

        # The repository is gone: the skill stays as it was, with the error; the next try is an hour later.
        repo.rename(tmp_path / "moved")
        clock.now = start + timedelta(minutes=125)
        await tick(h)
        failed = await skill()
        assert failed["version"] == 2 and failed["last_sync_error"]
        (tmp_path / "moved").rename(repo)
        clock.now = start + timedelta(minutes=150)
        await tick(h)
        assert (await skill())["last_sync_error"] == failed["last_sync_error"]  # not tried again yet
        clock.now = start + timedelta(minutes=190)
        await tick(h)
        assert (await skill())["last_sync_error"] is None

        r = await api.put("/api/admin/skills/release-notes/sync-interval", {"interval": None})
        assert r.json()["skill"]["sync_interval"] is None


async def test_sync_interval_is_for_git_skills(make_app):
    async with running(make_app([Agent(name="a")])) as (api, _):
        await api.post("/api/admin/skills", {"files": {"SKILL.md": RELEASE_NOTES}})
        r = await api.put("/api/admin/skills/release-notes/sync-interval", {"interval": "daily"})
        assert r.json()["error"]["code"] == "not_git"


@pytest.mark.parametrize("schedules_enabled", [True, False])
async def test_events_of_older_runs_are_deleted_daily(make_app, tmp_path, schedules_enabled):
    settings = Settings(
        data_dir=tmp_path / "data",
        default_model="fake",
        event_retention_runs=2,
        schedules_enabled=schedules_enabled,
        _env_file=None,
    )
    h = make_app([Agent(name="a")], settings=settings)
    async with running(h) as (api, _):
        r = await api.post("/api/v1/threads", {"agent": "a", "message": "one"})
        thread_id = r.json()["thread"]["id"]
        events = await api.events(thread_id, run_ended)
        for text in ("two", "three", "four"):
            await api.post(f"/api/v1/threads/{thread_id}/runs", {"message": text})
            events = await api.events(thread_id, run_ended, since=str(events[-1]["seq"]))
        stored = await h.services.repos.events.list_after(thread_id, 0)
        runs = (await api.get(f"/api/v1/threads/{thread_id}/runs")).json()["runs"]
        kept_runs = {r["id"] for r in sorted(runs, key=lambda r: r["created_at"])[-2:]}

        now = datetime.now(UTC) + timedelta(hours=25)  # the first check, at start, did today's pass
        at_clock(h, now)
        await tick(h)
        left = await h.services.repos.events.list_after(thread_id, 0)
        assert len(left) < len(stored) and {e.run_id for e in left} == kept_runs
        messages = (await api.get(f"/api/v1/threads/{thread_id}/messages")).json()["messages"]
        assert [m["content"] for m in messages if m["role"] == "user"] == ["one", "two", "three", "four"]

        # A stream from an old cursor goes on from what is kept (and what the replay buffer still holds).
        replay = await api.events(thread_id, lambda e: e["seq"] == left[-1].seq, since="1")
        seqs = [e["seq"] for e in replay if e["sub"] == 0]
        assert seqs == sorted(seqs) and {e.seq for e in left} <= set(seqs)

        # Once a day: another run now is kept until the next day's pass.
        await api.post(f"/api/v1/threads/{thread_id}/runs", {"message": "five"})
        await api.events(thread_id, run_ended, since=str(left[-1].seq))
        await tick(h)
        assert len({e.run_id for e in await h.services.repos.events.list_after(thread_id, 0)}) == 3
        at_clock(h, now + timedelta(hours=25))
        await tick(h)
        assert len({e.run_id for e in await h.services.repos.events.list_after(thread_id, 0)}) == 2
