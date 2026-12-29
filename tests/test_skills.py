"""Skills: written in the admin console or read from `skill_folders`, given to agents, read by the model."""

from __future__ import annotations

from pathlib import Path
from typing import Any, ClassVar

from langchain.agents import create_agent
from langchain_core.messages import BaseMessage

from hargent import Agent, LangGraphAgent
from hargent.agents import LangGraphDeps
from hargent.testing.models import EchoChatModel
from tests.conftest import running
from tests.helpers import Api, run_ended

RELEASE_NOTES = """---
name: release-notes
description: Write release notes from a list of changes.
---
# Release notes

Group the changes by kind. Use templates/notes.md.
"""
HOUSE_STYLE = """---
name: house-style
description: How we write.
---
Write short sentences.
"""
MANUAL = """---
name: manual-only
description: Only when the user asks.
disable-model-invocation: true
---
Do it by hand.
"""


class Recorder(EchoChatModel):
    """The echo model, keeping the messages of every call."""

    seen: ClassVar[list[list[BaseMessage]]] = []

    def _respond(self, messages: list[BaseMessage]) -> Any:
        Recorder.seen.append(list(messages))
        return super()._respond(messages)


def system_prompt() -> str:
    return str(Recorder.seen[-1][0].content)


async def ask(api: Api, agent: str, text: str) -> list[dict[str, Any]]:
    r = await api.post("/api/v1/threads", {"agent": agent, "message": text})
    assert r.status_code == 201, r.text
    thread = r.json()["thread"]["id"]
    await api.events(thread, run_ended)
    return (await api.get(f"/api/v1/threads/{thread}/messages")).json()["messages"]


def tool_results(messages: list[dict[str, Any]]) -> list[str]:
    return [str(m["content"]) for m in messages if m["role"] == "tool"]


async def test_skills_in_the_editor_and_agents(make_app):
    Recorder.seen.clear()
    h = make_app(
        [
            Agent(
                name="writer",
                model="rec",
                skills=[
                    {"name": "release-notes"},
                    {"name": "house-style", "always_apply": True},
                    {"name": "manual-only"},
                ],
            )
        ],
        models={"rec": Recorder()},
    )
    async with running(h) as (api, _):
        # Written in the editor; the name comes from the frontmatter.
        r = await api.post(
            "/api/admin/skills",
            {"files": {"SKILL.md": RELEASE_NOTES, "templates/notes.md": "## Added\n"}},
        )
        assert r.status_code == 201, r.text
        skill = r.json()["skill"]
        assert skill["name"] == "release-notes"
        assert skill["source"] == "editor" and skill["editable"] and skill["used_by"] == ["writer"]
        assert [f["path"] for f in skill["files"]] == ["SKILL.md", "templates/notes.md"]
        for text in (HOUSE_STYLE, MANUAL):
            assert (await api.post("/api/admin/skills", {"files": {"SKILL.md": text}})).status_code == 201
        assert (await api.post("/api/admin/skills", {"files": {"SKILL.md": HOUSE_STYLE}})).json()["error"][
            "code"
        ] == "name_taken"
        file = await api.get("/api/admin/skills/release-notes/files/templates/notes.md")
        assert file.text == "## Added\n"

        # The model is told about the skills it may choose, and reads them with read_file.
        messages = await ask(
            api,
            "writer",
            '/tool read_file {"file_path": "/skills/release-notes/SKILL.md"} ; '
            '/tool read_file {"file_path": "/skills/release-notes/templates/notes.md"} ; '
            '/tool write_file {"file_path": "/skills/release-notes/x.md", "content": "no"}',
        )
        prompt = system_prompt()
        assert "release-notes" in prompt and "/skills/release-notes/SKILL.md" in prompt
        assert "manual-only" not in prompt  # disable-model-invocation
        assert "Write short sentences." in prompt  # always_apply: part of the instructions
        results = tool_results(messages)
        assert "Group the changes by kind." in results[0]
        assert "## Added" in results[1]
        assert "read-only" in results[2]

        # Edits publish a new version and reach the agent's next run.
        changed = RELEASE_NOTES.replace("Group the changes by kind.", "List the changes by date.")
        r = await api.put("/api/admin/skills/release-notes", {"files": {"SKILL.md": changed}})
        assert r.json()["skill"]["version"] == 2
        assert [f["path"] for f in r.json()["skill"]["files"]] == ["SKILL.md", "templates/notes.md"]  # kept
        r = await api.put(
            "/api/admin/skills/release-notes",
            {"files": {"templates/fixed.md": "## Fixed\n"}, "remove": ["templates/notes.md"]},
        )
        assert [f["path"] for f in r.json()["skill"]["files"]] == ["SKILL.md", "templates/fixed.md"]
        messages = await ask(api, "writer", '/tool read_file {"file_path": "/skills/release-notes/SKILL.md"}')
        assert "List the changes by date." in tool_results(messages)[0]

        # Disabled: the agent no longer has it, and the agent form warns.
        await api.put("/api/admin/skills/release-notes/enabled", {"enabled": False})
        await ask(api, "writer", "hello")
        assert "release-notes" not in system_prompt()
        agent = (await api.get("/api/admin/agents/writer")).json()["agent"]
        assert agent["warnings"] == ["Skill 'release-notes' is missing or disabled"]

        # Checks: frontmatter, names, paths; in use; agents only list known skills.
        for files, message in [
            ({"SKILL.md": "# no frontmatter"}, "frontmatter"),
            ({"SKILL.md": "---\nname: Bad Name\ndescription: x\n---\n"}, "name"),
            ({"SKILL.md": "---\nname: ok\n---\n"}, "description"),
            ({"SKILL.md": "---\nname: ok\ndescription: x\n---\n", "../up.md": "x"}, "leaves"),
            ({"notes.md": "x"}, "SKILL.md"),
        ]:
            error = (await api.post("/api/admin/skills", {"files": files})).json()["error"]
            assert error["code"] == "invalid_skill" and message in error["message"], error
        assert (await api.delete("/api/admin/skills/house-style")).json()["error"]["code"] == "in_use"
        r = await api.post("/api/admin/agents", {"name": "other", "skills": [{"name": "nope"}]})
        assert r.json()["error"]["code"] == "unknown_skill"
        r = await api.post("/api/admin/agents", {"name": "other", "skills": [{"name": "house-style"}]})
        assert r.status_code == 201, r.text
        assert r.json()["agent"]["spec"]["skills"] == [{"name": "house-style", "always_apply": False}]


async def test_skill_folders_and_langgraph_agents(make_app, tmp_path: Path):
    Recorder.seen.clear()
    folder = tmp_path / "skills" / "release-notes"
    (folder / "templates").mkdir(parents=True)
    (folder / "SKILL.md").write_text(RELEASE_NOTES)
    (folder / "templates" / "notes.md").write_text("## Fixed\n")

    def graph(deps: LangGraphDeps) -> Any:
        assert len(deps.skills) == 1 and deps.skills[0] in deps.middleware
        return create_agent(deps.model, deps.tools, middleware=deps.middleware)

    h = make_app(
        [LangGraphAgent(name="lg", model="rec", graph=graph, skills=[{"name": "release-notes"}])],
        models={"rec": Recorder()},
        skill_folders=[tmp_path / "skills"],
    )
    async with running(h) as (api, _):
        skill = (await api.get("/api/admin/skills/release-notes")).json()["skill"]
        assert skill["source"] == "code" and not skill["editable"] and not skill["stored"]
        r = await api.put("/api/admin/skills/release-notes", {"files": {"SKILL.md": RELEASE_NOTES}})
        assert r.json()["error"]["code"] == "read_only"
        assert (await api.delete("/api/admin/skills/release-notes")).json()["error"]["code"] == "read_only"

        messages = await ask(
            api, "lg", '/tool read_file {"file_path": "/skills/release-notes/templates/notes.md"}'
        )
        assert "release-notes" in system_prompt()
        assert "## Fixed" in tool_results(messages)[0]
