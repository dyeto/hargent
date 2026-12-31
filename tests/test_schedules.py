"""Schedules: a task an agent runs at set times, each time in a new chat of its owner."""

from __future__ import annotations

import asyncio
import contextlib
import json
from contextlib import aclosing
from datetime import UTC, datetime, timedelta

import pytest

from hargent import Agent, Hargent, HumanInTheLoop, McpServer
from hargent.config.settings import Settings
from hargent.domain.agent import BuiltinTools
from hargent.schedules import cron
from hargent.schedules.scheduler import SchedulerTimings
from hargent.testing.models import EchoChatModel
from hargent.tools import mcp_tools
from tests.conftest import PASSWORD, running
from tests.helpers import run_ended, signed_in

DAILY = {"name": "Morning brief", "agent": "a", "task": "Summarize the news", "cron": "0 8 * * *"}


def body(**changes):
    return {**DAILY, "timezone": "Europe/Paris", **changes}


def error(r) -> str:
    return r.json()["error"]["code"]


class Clock:
    """The scheduler's clock in tests."""

    def __init__(self, now: datetime) -> None:
        self.now = now

    def __call__(self) -> datetime:
        return self.now


def at_clock(h, now: datetime) -> Clock:
    clock = Clock(now)
    h.services.schedules.clock = clock
    return clock


async def tick(h) -> None:
    await h.services.scheduler.tick()


async def runs_of(api, schedule_id: str) -> list[dict]:
    r = await api.get(f"/api/v1/schedules/{schedule_id}/runs")
    assert r.status_code == 200, r.text
    return r.json()["runs"]


def test_cron_times_words_and_checks():
    after = datetime(2026, 3, 27, 12, tzinfo=UTC)  # Paris moves to summer time on 29 March
    assert cron.next_times("0 8 * * *", "Europe/Paris", after, 3) == [
        datetime(2026, 3, 28, 7, tzinfo=UTC),
        datetime(2026, 3, 29, 6, tzinfo=UTC),
        datetime(2026, 3, 30, 6, tzinfo=UTC),
    ]
    assert cron.describe("0 9 * * 1") == "Mondays at 09:00"
    assert cron.describe("30 8 * * 1-5") == "Weekdays at 08:30"
    assert cron.describe("0 * * * *") == "Every hour"
    assert cron.describe("*/15 * * * *") == "Every 15 minutes"
    assert cron.describe("0 9 1 * *") == "Cron 0 9 1 * *"
    cron.check("*/5 * * * *", "UTC", 300)
    for expr, zone, code in [
        ("* * * * *", "UTC", "schedule_too_frequent"),
        ("0 9 * *", "UTC", "invalid_cron"),
        ("0 9 * * * *", "UTC", "invalid_cron"),
        ("0 9 * * *", "Mars/Olympus", "invalid_timezone"),
    ]:
        with pytest.raises(Exception) as exc:
            cron.check(expr, zone, 300)
        assert exc.value.code == code  # type: ignore[attr-defined]


async def test_schedule_runs_at_its_time_in_a_new_chat(make_app):
    h = make_app([Agent(name="a")])
    async with running(h) as (api, _):
        clock = at_clock(h, datetime(2026, 6, 1, 5, tzinfo=UTC))
        r = await api.post("/api/v1/schedules", body())
        assert r.status_code == 201, r.text
        schedule = r.json()["schedule"]
        assert schedule["when"] == "Every day at 08:00" and schedule["status"] == "active"
        assert schedule["next_run_at"] == "2026-06-01T06:00:00Z"  # 08:00 in Paris (summer time)

        await tick(h)  # not due yet
        assert await runs_of(api, schedule["id"]) == []

        clock.now = datetime(2026, 6, 1, 6, 0, 10, tzinfo=UTC)
        await tick(h)
        [run] = await runs_of(api, schedule["id"])
        assert run["status"] == "triggered" and run["thread_title"] == "Morning brief · 1 Jun 08:00"
        events = await api.events(run["thread_id"], run_ended)
        assert events[-1]["type"] == "run.completed"
        thread = (await api.get(f"/api/v1/threads/{run['thread_id']}")).json()["thread"]
        assert thread["schedule_id"] == schedule["id"]
        messages = (await api.get(f"/api/v1/threads/{run['thread_id']}/messages")).json()["messages"]
        assert messages[0]["content"] == "Summarize the news"
        assert any(t["id"] == run["thread_id"] for t in (await api.get("/api/v1/threads")).json()["threads"])

        schedule = (await api.get(f"/api/v1/schedules/{schedule['id']}")).json()["schedule"]
        assert schedule["last_run_at"] == "2026-06-01T06:00:10Z"
        assert schedule["next_run_at"] == "2026-06-02T06:00:00Z"

        # A follow-up in the scheduled chat is a normal run and does not hold the schedule back.
        r = await api.post(f"/api/v1/threads/{run['thread_id']}/runs", {"message": "And sports?"})
        assert r.status_code == 202, r.text
        await api.events(run["thread_id"], run_ended, since=str(events[-1]["seq"]))
        clock.now = datetime(2026, 6, 2, 6, 0, 5, tzinfo=UTC)
        await tick(h)
        assert [r["status"] for r in await runs_of(api, schedule["id"])] == ["triggered", "triggered"]


async def test_missed_times_run_once(make_app):
    h = make_app([Agent(name="a")])
    async with running(h) as (api, _):
        clock = at_clock(h, datetime(2026, 6, 1, 5, tzinfo=UTC))
        schedule = (await api.post("/api/v1/schedules", body())).json()["schedule"]
        clock.now = datetime(2026, 6, 4, 12, tzinfo=UTC)  # the server was off for three of its times
        await tick(h)
        await tick(h)
        runs = await runs_of(api, schedule["id"])
        assert [r["status"] for r in runs] == ["triggered"]
        schedule = (await api.get(f"/api/v1/schedules/{schedule['id']}")).json()["schedule"]
        assert schedule["next_run_at"] == "2026-06-05T06:00:00Z"


async def test_a_time_is_skipped_while_the_last_run_waits_for_approval(make_app, mcp_url):
    h = make_app(
        [Agent(name="a", tools=[mcp_tools("demo")], human_in_the_loop=HumanInTheLoop())],
        mcp_servers=[McpServer(name="demo", url=mcp_url)],
    )
    async with running(h) as (api, _):
        clock = at_clock(h, datetime(2026, 6, 1, 5, tzinfo=UTC))
        task = '/tool demo__create_ticket {"title": "Daily check"}'
        schedule = (await api.post("/api/v1/schedules", body(task=task))).json()["schedule"]
        clock.now = datetime(2026, 6, 1, 6, 1, tzinfo=UTC)
        await tick(h)
        [first] = await runs_of(api, schedule["id"])
        events = await api.events(first["thread_id"], run_ended)
        assert events[-1]["type"] == "run.interrupted"

        r = await api.post(f"/api/v1/schedules/{schedule['id']}/run")
        assert r.status_code == 409 and error(r) == "schedule_busy"
        clock.now = datetime(2026, 6, 2, 6, 1, tzinfo=UTC)
        await tick(h)
        runs = await runs_of(api, schedule["id"])
        assert [(r["status"], r["error"]) for r in runs] == [
            ("skipped", "previous run still in progress"),
            ("triggered", None),
        ]

        # Answering the approval ends the run; the next time runs.
        item = next(e for e in events if e["type"] == "inbox.created")["data"]
        answer = {"answers": [{"item_id": item["item_id"], "type": "approve"}]}
        r = await api.post(f"/api/v1/threads/{first['thread_id']}/inbox", answer)
        assert r.status_code == 200, r.text
        await api.events(
            first["thread_id"], lambda e: e["type"] == "run.completed", since=str(events[-1]["seq"])
        )
        clock.now = datetime(2026, 6, 3, 6, 1, tzinfo=UTC)
        await tick(h)
        assert [r["status"] for r in await runs_of(api, schedule["id"])] == [
            "triggered",
            "skipped",
            "triggered",
        ]


async def test_run_now_pause_resume_and_delete(make_app):
    h = make_app([Agent(name="a")])
    async with running(h) as (api, _):
        clock = at_clock(h, datetime(2026, 6, 1, 5, tzinfo=UTC))
        schedule = (await api.post("/api/v1/schedules", body())).json()["schedule"]
        r = await api.post(f"/api/v1/schedules/{schedule['id']}/run")
        assert r.status_code == 201, r.text
        thread_id = r.json()["thread_id"]
        assert (await api.events(thread_id, run_ended))[-1]["type"] == "run.completed"
        assert [r["thread_id"] for r in await runs_of(api, schedule["id"])] == [thread_id]

        r = await api.patch(f"/api/v1/schedules/{schedule['id']}", {"active": False})
        assert r.json()["schedule"]["status"] == "paused" and r.json()["schedule"]["next_run_at"] is None
        clock.now = datetime(2026, 6, 3, 12, tzinfo=UTC)
        r = await api.patch(f"/api/v1/schedules/{schedule['id']}", {"active": True})
        assert r.json()["schedule"]["next_run_at"] == "2026-06-04T06:00:00Z"  # planned from now
        r = await api.patch(f"/api/v1/schedules/{schedule['id']}", {"cron": "30 9 * * 1", "timezone": "UTC"})
        assert r.json()["schedule"]["when"] == "Mondays at 09:30"
        assert r.json()["schedule"]["next_run_at"] == "2026-06-08T09:30:00Z"

        r = await api.post("/api/v1/schedules/preview", {"cron": "0 18 * * 5", "timezone": "UTC"})
        assert r.json()["when"] == "Fridays at 18:00" and r.json()["next"][0] == "2026-06-05T18:00:00Z"

        assert (await api.delete(f"/api/v1/schedules/{schedule['id']}")).status_code == 204
        assert (await api.get("/api/v1/schedules")).json()["schedules"] == []
        thread = (await api.get(f"/api/v1/threads/{thread_id}")).json()["thread"]
        assert thread["schedule_id"] == schedule["id"]  # the chat stays, with its clock icon


async def test_names_limits_and_checks(make_app, tmp_path):
    settings = Settings(
        data_dir=tmp_path / "data", default_model="fake", schedules_per_user=2, _env_file=None
    )
    h = make_app([Agent(name="a")], settings=settings)
    async with running(h) as (api, _):
        assert (await api.post("/api/v1/schedules", body())).status_code == 201
        r = await api.post("/api/v1/schedules", body(name="  morning BRIEF "))
        assert r.status_code == 409 and error(r) == "schedule_name_taken"
        assert r.json()["error"]["message"] == "You already have a schedule named 'morning BRIEF'"
        r = await api.post("/api/v1/schedules", body(cron="* * * * *"))
        assert error(r) == "schedule_too_frequent"
        r = await api.post("/api/v1/schedules", body(name="Other", agent="nobody"))
        assert r.status_code == 404
        r = await api.post("/api/v1/schedules", body(name="Other", timezone="Nowhere/City"))
        assert error(r) == "invalid_timezone"
        second = (await api.post("/api/v1/schedules", body(name="Evening"))).json()["schedule"]
        r = await api.patch(f"/api/v1/schedules/{second['id']}", {"name": "MORNING brief"})
        assert error(r) == "schedule_name_taken"
        r = await api.post("/api/v1/schedules", body(name="Third"))
        assert r.status_code == 409 and error(r) == "schedule_limit"

        # Another user has their own names, and cannot see or change this user's schedules.
        bob, _ = await signed_in(api, "bob@example.com", PASSWORD)
        async with aclosing(bob.client):
            assert (await bob.post("/api/v1/schedules", body())).status_code == 201
            assert (await bob.get(f"/api/v1/schedules/{second['id']}")).status_code == 404
            assert (await bob.delete(f"/api/v1/schedules/{second['id']}")).status_code == 404
            assert len((await bob.get("/api/v1/schedules")).json()["schedules"]) == 1


async def test_a_schedule_pauses_when_its_owner_cannot_run_it(make_app):
    h = make_app([Agent(name="a"), Agent(name="hr")])
    async with running(h) as (api, _):
        clock = at_clock(h, datetime(2026, 6, 1, 5, tzinfo=UTC))
        me = (await api.get("/api/v1/me")).json()
        bob, bob_id = await signed_in(api, "bob@example.com", PASSWORD)
        async with aclosing(bob.client):
            hr = (await bob.post("/api/v1/schedules", body(agent="hr"))).json()["schedule"]
            daily = (await bob.post("/api/v1/schedules", body(name="Daily"))).json()["schedule"]

            await api.put("/api/admin/agents/hr/access", {"everyone": False, "users": [me["id"]]})
            clock.now = datetime(2026, 6, 1, 6, 1, tzinfo=UTC)
            await tick(h)
            [run] = await runs_of(bob, hr["id"])
            assert (run["status"], run["error"]) == ("failed", "You can no longer use the agent 'hr'")
            hr = (await bob.get(f"/api/v1/schedules/{hr['id']}")).json()["schedule"]
            assert (hr["status"], hr["paused_reason"]) == ("paused", "You can no longer use the agent 'hr'")
            assert hr["next_run_at"] is None
            r = await bob.patch(f"/api/v1/schedules/{hr['id']}", {"active": True})
            assert r.status_code == 403

            r = await api.patch(f"/api/admin/users/{bob_id}", {"disabled": True})
            assert r.status_code == 200, r.text
            clock.now = datetime(2026, 6, 2, 6, 1, tzinfo=UTC)
            await tick(h)
        statuses = [(t.status, t.error) for t in await h.services.repos.schedules.times(daily["id"])]
        assert statuses[0] == ("failed", "The owner's account is disabled")
        stored = await h.services.repos.schedules.get(daily["id"])
        assert stored is not None and stored.status == "paused"


async def test_admins_see_and_pause_every_schedule(make_app):
    h = make_app([Agent(name="a")])
    async with running(h) as (api, _):
        bob, _ = await signed_in(api, "bob@example.com", PASSWORD, name="Bob")
        async with aclosing(bob.client):
            schedule = (await bob.post("/api/v1/schedules", body())).json()["schedule"]
            assert (await bob.get("/api/admin/schedules")).status_code == 403
            [listed] = (await api.get("/api/admin/schedules")).json()["schedules"]
            assert listed["owner"]["email"] == "bob@example.com" and listed["name"] == "Morning brief"
            r = await api.patch(f"/api/admin/schedules/{schedule['id']}", {"active": False})
            assert r.json()["schedule"]["paused_reason"] == "Paused by an admin"
            mine = (await bob.get(f"/api/v1/schedules/{schedule['id']}")).json()["schedule"]
            assert mine["status"] == "paused"


async def test_schedules_can_be_turned_off(make_app, tmp_path):
    settings = Settings(
        data_dir=tmp_path / "data", default_model="fake", schedules_enabled=False, _env_file=None
    )
    h = make_app([Agent(name="a")], settings=settings)
    async with running(h) as (api, _):
        assert (await api.get("/api/v1/config")).json()["schedules"] == {"enabled": False}
        r = await api.get("/api/v1/schedules")
        assert r.status_code == 403 and error(r) == "schedules_disabled"
        assert error(await api.post("/api/v1/schedules", body())) == "schedules_disabled"
        assert error(await api.get("/api/admin/schedules")) == "schedules_disabled"


async def test_the_scheduler_loop_runs_due_times(make_app):
    h = make_app([Agent(name="a")], scheduler_timings=SchedulerTimings(interval_s=0.2))
    async with running(h) as (api, _):
        clock = at_clock(h, datetime.now(UTC))
        schedule = (await api.post("/api/v1/schedules", body(cron="*/5 * * * *"))).json()["schedule"]
        clock.now += timedelta(minutes=6)
        for _ in range(50):
            if runs := await runs_of(api, schedule["id"]):
                break
            await asyncio.sleep(0.1)
        assert [r["status"] for r in runs] == ["triggered"]


@pytest.mark.sqlite_only
async def test_where_the_scheduler_runs(make_app, tmp_path):
    def app(**settings):
        return make_app(
            [Agent(name="a")],
            settings=Settings(data_dir=tmp_path / "data", default_model="fake", _env_file=None, **settings),
        )

    with pytest.raises(RuntimeError, match="HARGENT_SCHEDULER_IN_API=false needs HARGENT_EXECUTOR=worker"):
        app(scheduler_in_api=False)
    h = app(scheduler_in_api=True)  # with `local` the API process always runs it
    with pytest.raises(RuntimeError, match="needs HARGENT_EXECUTOR=worker"):
        await h.start(serve=False, schedule=True)
    async with running(h):
        assert h.schedules_here


async def test_where_the_scheduler_runs_with_workers(make_app, tmp_path, backends):
    if backends is None:
        pytest.skip("needs Postgres and Redis")
    base = Settings(data_dir=tmp_path / "data", default_model="fake", _env_file=None)

    def app(**changes):
        return Hargent(agents=[Agent(name="a")], settings=backends.settings(base).model_copy(update=changes))

    api_only = app(scheduler_in_api=None)
    scheduler = app(scheduler_in_api=None)
    both = app(scheduler_in_api=True)
    started = [api_only, scheduler]
    await api_only.start(serve=True)
    await scheduler.start(serve=False, schedule=True)  # `hargent scheduler`
    try:
        assert not api_only.schedules_here and scheduler.schedules_here
        await both.start(serve=True)
        started.append(both)
        assert both.schedules_here
        # One process holds the leader lock; another takes over once it stops.
        assert await scheduler.services.scheduler.lock.held()
        assert not await both.services.scheduler.lock.held()
        started.remove(scheduler)
        await scheduler.stop()
        assert await both.services.scheduler.lock.held()
    finally:
        for h in reversed(started):
            await h.stop()


# --- schedules from the chat ------------------------------------------------------------------------


def scheduling_agents() -> list[Agent]:
    return [Agent(name="a", builtin_tools=BuiltinTools(schedules=True)), Agent(name="plain")]


async def ask(api, text: str) -> tuple[str, list[dict]]:
    """Send `text` to agent `a` in a new chat (the browser's time zone is Europe/Paris); the run's events."""
    r = await api.post("/api/v1/threads", {"agent": "a", "message": text, "timezone": "Europe/Paris"})
    assert r.status_code == 201, r.text
    thread_id = r.json()["thread"]["id"]
    return thread_id, await api.events(thread_id, run_ended)


def tool_result(events: list[dict]) -> str:
    result = next(e for e in events if e["type"] in ("tool.completed", "tool.failed"))
    return result["data"]["message"]["content"]


async def answer(api, thread_id: str, events: list[dict], decision: str) -> list[dict]:
    item = next(e for e in events if e["type"] == "inbox.created")["data"]
    r = await api.post(
        f"/api/v1/threads/{thread_id}/inbox", {"answers": [{"item_id": item["item_id"], "type": decision}]}
    )
    assert r.status_code == 200, r.text
    return await api.events(thread_id, run_ended, since=str(events[-1]["seq"]))


async def test_an_agent_creates_lists_and_changes_schedules_after_approval(make_app):
    async with running(make_app(scheduling_agents())) as (api, _):
        agents = {a["name"]: a["schedules"] for a in (await api.get("/api/v1/agents")).json()["agents"]}
        assert agents == {"a": True, "plain": False}
        tools = {t["name"] for t in (await api.get("/api/v1/agents/a/tools")).json()["tools"]}
        assert {"create_schedule", "list_schedules", "update_schedule"} <= tools
        tools = {t["name"] for t in (await api.get("/api/v1/agents/plain/tools")).json()["tools"]}
        assert not tools & {"create_schedule", "list_schedules", "update_schedule"}

        create = {"name": "Weekly summary", "task": "Summarize my tickets", "cron": "0 9 * * 1"}
        thread_id, events = await ask(api, f"/tool create_schedule {json.dumps(create)}")
        assert events[-1]["type"] == "run.interrupted"
        item = next(e for e in events if e["type"] == "inbox.created")["data"]
        assert item["message"].startswith("Weekly summary · Mondays at 09:00, Europe/Paris · next: Mon ")
        assert (await api.get("/api/v1/schedules")).json()["schedules"] == []  # nothing before approval

        events = await answer(api, thread_id, events, "approve")
        assert events[-1]["type"] == "run.completed"
        assert tool_result(events).startswith("Created the schedule 'Weekly summary': Mondays at 09:00")
        [schedule] = (await api.get("/api/v1/schedules")).json()["schedules"]
        assert (schedule["agent"], schedule["timezone"], schedule["task"]) == (
            "a",
            "Europe/Paris",
            create["task"],
        )

        # Invalid ones come back as errors the agent explains; nothing is asked.
        for args, error_text in [
            ({**create, "name": "weekly SUMMARY"}, "You already have a schedule named 'weekly SUMMARY'"),
            ({**create, "name": "Spam", "cron": "* * * * *"}, "runs more often than once every 5 minutes"),
            ({**create, "name": "Bad", "cron": "every monday"}, "is not a cron expression"),
            ({**create, "name": "Other", "agent": "nobody"}, "Agent 'nobody' not found"),
        ]:
            _, events = await ask(api, f"/tool create_schedule {json.dumps(args)}")
            assert events[-1]["type"] == "run.completed"
            assert error_text in tool_result(events)

        # Only the user's own schedules are listed.
        bob, _ = await signed_in(api, "bob@example.com", PASSWORD)
        async with aclosing(bob.client):
            assert (await bob.post("/api/v1/schedules", body(name="Bob's"))).status_code == 201
        _, events = await ask(api, "/tool list_schedules {}")
        listed = tool_result(events)
        assert "Weekly summary: Mondays at 09:00 (Europe/Paris)" in listed and "Bob's" not in listed

        async def update(args: dict, decision: str) -> tuple[str, str]:
            thread_id, events = await ask(api, f"/tool update_schedule {json.dumps(args)}")
            item = next(e for e in events if e["type"] == "inbox.created")["data"]
            events = await answer(api, thread_id, events, decision)
            return item["message"], tool_result(events)

        pause = {"name": "weekly summary", "active": False}
        card, result = await update(pause, "reject")
        assert card == "Pause 'Weekly summary' · Mondays at 09:00, Europe/Paris"
        assert result == "The user did not change the schedule."
        card, result = await update(pause, "approve")
        assert result.startswith("Updated the schedule: - Weekly summary:") and "paused" in result
        [schedule] = (await api.get("/api/v1/schedules")).json()["schedules"]
        assert schedule["status"] == "paused"
        _, events = await ask(api, f"/tool update_schedule {json.dumps(pause)}")
        assert "Nothing to change" in tool_result(events)  # asks nothing

        # New times, task and resume in one change.
        change = {
            "name": "Weekly summary",
            "cron": "30 8 * * 1-5",
            "task": "Summarize new tickets",
            "active": True,
        }
        card, result = await update(change, "approve")
        assert card.startswith(
            "Resume 'Weekly summary' · Mondays at 09:00, Europe/Paris → Weekdays at 08:30, Europe/Paris"
            " · task: Summarize new tickets · next: "
        )
        [schedule] = (await api.get("/api/v1/schedules")).json()["schedules"]
        assert (schedule["status"], schedule["cron"], schedule["task"]) == (
            "active",
            "30 8 * * 1-5",
            "Summarize new tickets",
        )
        _, events = await ask(api, '/tool update_schedule {"name": "Weekly summary", "cron": "* * * * *"}')
        assert "runs more often than once every 5 minutes" in tool_result(events)
        card, _ = await update({"name": "weekly summary", "new_name": "Ticket digest"}, "approve")
        assert card == "Change 'Weekly summary' · name: Weekly summary → Ticket digest"
        [schedule] = (await api.get("/api/v1/schedules")).json()["schedules"]
        assert schedule["name"] == "Ticket digest"
        await api.post("/api/v1/schedules", body(name="Other"))
        _, events = await ask(api, '/tool update_schedule {"name": "Other", "new_name": "ticket DIGEST"}')
        assert "You already have a schedule named 'ticket DIGEST'" in tool_result(events)
        _, events = await ask(api, '/tool update_schedule {"name": "nope", "active": false}')
        assert tool_result(events).startswith("Could not update the schedule:")


async def test_no_schedule_tools_while_schedules_are_off(make_app, tmp_path):
    settings = Settings(
        data_dir=tmp_path / "data", default_model="fake", schedules_enabled=False, _env_file=None
    )
    async with running(make_app(scheduling_agents(), settings=settings)) as (api, _):
        [a] = [a for a in (await api.get("/api/v1/agents")).json()["agents"] if a["name"] == "a"]
        assert a["schedules"] is False
        tools = {t["name"] for t in (await api.get("/api/v1/agents/a/tools")).json()["tools"]}
        assert not tools & {"create_schedule", "list_schedules", "update_schedule"}
        _, events = await ask(api, "/tools")
        text = "".join(e["data"]["delta"] for e in events if e["type"] == "message.delta")
        assert "create_schedule" not in text


# --- the user's stream ----------------------------------------------------------------------------------


class UserStream:
    """`GET /api/v1/me/stream` read in the background."""

    def __init__(self, api) -> None:
        self.api = api
        self.events: list[dict] = []
        self.task = asyncio.create_task(self._read())

    async def _read(self) -> None:
        async with self.api.client.stream("GET", "/api/v1/me/stream") as r:
            assert r.status_code == 200
            async for line in r.aiter_lines():
                if line.startswith("data:"):
                    self.events.append(json.loads(line[5:].strip()))

    async def until(self, check, wait_s: float = 15) -> dict:
        for _ in range(int(wait_s * 20)):
            if found := next((e for e in self.events if check(e)), None):
                return found
            await asyncio.sleep(0.05)
        raise AssertionError(f"not seen; got {[e['type'] for e in self.events]}")

    async def close(self) -> None:
        self.task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await self.task


async def test_the_users_stream_shows_scheduled_chats_titles_and_approvals(make_app, mcp_url):
    h = make_app(
        [Agent(name="a", tools=[mcp_tools("demo")], human_in_the_loop=HumanInTheLoop())],
        mcp_servers=[McpServer(name="demo", url=mcp_url)],
    )
    async with running(h) as (api, _):
        bob, _ = await signed_in(api, "bob@example.com", PASSWORD)
        mine, bobs = UserStream(api), UserStream(bob)
        try:
            await mine.until(lambda e: e["type"] == "ready")
            await bobs.until(lambda e: e["type"] == "ready")
            clock = at_clock(h, datetime(2026, 6, 1, 5, tzinfo=UTC))
            task = '/tool demo__create_ticket {"title": "Daily check"}'
            schedule = (await api.post("/api/v1/schedules", body(task=task))).json()["schedule"]
            clock.now = datetime(2026, 6, 1, 6, 1, tzinfo=UTC)
            await tick(h)

            created = await mine.until(lambda e: e["type"] == "thread.created")
            thread = created["thread"]
            assert thread["schedule_id"] == schedule["id"]
            assert thread["title"] == "Morning brief · 1 Jun 08:01"
            item = await mine.until(lambda e: e["type"] == "inbox.created")
            assert item["thread"]["id"] == thread["id"]
            await mine.until(
                lambda e: e["type"] == "thread.updated" and e["thread"]["status"] == "interrupted"
            )
            assert item["item"]["action"]["name"] == "demo__create_ticket"

            await api.patch(f"/api/v1/threads/{thread['id']}", {"title": "Renamed"})
            await mine.until(lambda e: e["type"] == "thread.updated" and e["thread"]["title"] == "Renamed")
            await api.post(f"/api/v1/threads/{thread['id']}/inbox/cancel")
            await mine.until(lambda e: e["type"] == "inbox.resolved")
            await mine.until(lambda e: e["type"] == "thread.updated" and e["thread"]["status"] == "idle")
            assert (await api.delete(f"/api/v1/threads/{thread['id']}")).status_code == 204
            await mine.until(lambda e: e["type"] == "thread.deleted" and e["thread"]["id"] == thread["id"])
            assert [e["type"] for e in bobs.events] == ["ready"]  # nothing of another user's
        finally:
            await mine.close()
            await bobs.close()
            await bob.client.aclose()


async def test_a_schedule_runs_with_its_model(make_app):
    agents = [
        Agent(name="a", allowed_models=["fast"], builtin_tools=BuiltinTools(schedules=True)),
        Agent(name="plain"),
    ]
    h = make_app(agents, models={"fast": EchoChatModel()})
    async with running(h) as (api, _):
        clock = at_clock(h, datetime(2026, 6, 1, 5, tzinfo=UTC))
        r = await api.post("/api/v1/schedules", body(model="nope"))
        assert r.status_code == 400 and error(r) == "model_not_allowed"
        r = await api.post("/api/v1/schedules", body(model="fast"))
        assert r.status_code == 201, r.text
        schedule = r.json()["schedule"]
        assert schedule["model"] == "fast"

        clock.now = datetime(2026, 6, 1, 6, 0, 10, tzinfo=UTC)
        await tick(h)
        [run] = await runs_of(api, schedule["id"])
        events = await api.events(run["thread_id"], run_ended)
        assert next(e for e in events if e["type"] == "run.started")["data"]["model"] == "fast"
        thread = (await api.get(f"/api/v1/threads/{run['thread_id']}")).json()["thread"]
        assert thread["model_override"] == "fast"

        # Null: the agent's default; another agent that does not offer it: its default too.
        path = f"/api/v1/schedules/{schedule['id']}"
        assert (await api.patch(path, {"model": None})).json()["schedule"]["model"] is None
        assert (await api.patch(path, {"model": "fast"})).json()["schedule"]["model"] == "fast"
        assert (await api.patch(path, {"agent": "plain"})).json()["schedule"]["model"] is None
        await api.delete(path)

        # The agent's tools: a schedule made in a chat keeps the chat's model.
        create = {"name": "Weekly summary", "task": "Summarize my tickets", "cron": "0 9 * * 1"}
        text = f"/tool create_schedule {json.dumps(create)}"
        r = await api.post(
            "/api/v1/threads", {"agent": "a", "message": text, "timezone": "Europe/Paris", "model": "fast"}
        )
        thread_id = r.json()["thread"]["id"]
        events = await api.events(thread_id, run_ended)
        item = next(e for e in events if e["type"] == "inbox.created")["data"]
        assert "Europe/Paris · model: fast · next: Mon " in item["message"]
        events = await answer(api, thread_id, events, "approve")
        assert "with the agent 'a' (model fast)" in tool_result(events)
        [schedule] = (await api.get("/api/v1/schedules")).json()["schedules"]
        assert schedule["model"] == "fast"

        change = {"name": "Weekly summary", "model": "fake"}  # the agent's default model
        thread_id, events = await ask(api, f"/tool update_schedule {json.dumps(change)}")
        item = next(e for e in events if e["type"] == "inbox.created")["data"]
        assert item["message"] == "Change 'Weekly summary' · model: fast → default"
        await answer(api, thread_id, events, "approve")
        assert (await api.get("/api/v1/schedules")).json()["schedules"][0]["model"] is None
