"""Skills: written in the admin console or read from `skill_folders`, given to agents, read by the model."""

from __future__ import annotations

import io
import json
import os
import stat
import subprocess
import tempfile
import zipfile
from pathlib import Path
from typing import Any, ClassVar

import pytest
from langchain.agents import create_agent
from langchain_core.messages import BaseMessage
from langgraph.graph import END, START, MessagesState, StateGraph

from hargent import Agent, LangGraphAgent
from hargent.agents import LangGraphDeps
from hargent.skills import format as skill_format
from hargent.skills import git as skill_git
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
            '/tool write_file {"file_path": "/skills/release-notes/x.md", "content": "no"} ; '
            '/tool ls {"path": "/skills/"} ; '
            '/tool read_file {"file_path": "/skills/manual-only/SKILL.md"}',
        )
        prompt = system_prompt()
        assert "release-notes" in prompt and "/skills/release-notes/SKILL.md" in prompt
        assert "manual-only" not in prompt  # disable-model-invocation
        assert "Write short sentences." in prompt  # always_apply: part of the instructions
        results = tool_results(messages)
        assert "Group the changes by kind." in results[0]
        assert "## Added" in results[1]
        assert "read-only" in results[2]
        assert "release-notes" in results[3] and "manual-only" not in results[3]  # listing: model's skills
        assert "Do it by hand." in results[4]  # files of a skill only users choose stay readable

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
    (tmp_path / "conf" / "more" / "house-style").mkdir(parents=True)
    (tmp_path / "conf" / "more" / "house-style" / "SKILL.md").write_text(HOUSE_STYLE)
    (tmp_path / "conf" / "hargent.yaml").write_text("skill_folders: [./more]\n")  # relative to the file

    def with_create_agent(deps: LangGraphDeps) -> Any:
        assert all(m in deps.middleware for m in deps.skills)
        return create_agent(deps.model, deps.tools, middleware=deps.middleware)

    def hand_written(deps: LangGraphDeps) -> Any:
        """Its own graph, with the skills only in the node that adds them."""
        graph = StateGraph(MessagesState)
        graph.add_node("work", create_agent(deps.model, deps.tools, middleware=deps.skills))
        graph.add_edge(START, "work")
        graph.add_edge("work", END)
        return graph

    skills = [{"name": "release-notes"}, {"name": "house-style", "always_apply": True}]
    h = make_app(
        [
            LangGraphAgent(name="lg", model="rec", graph=with_create_agent, skills=skills),
            LangGraphAgent(name="hand", model="rec", graph=hand_written, skills=skills),
        ],
        models={"rec": Recorder()},
        skill_folders=[tmp_path / "skills"],
        config=str(tmp_path / "conf" / "hargent.yaml"),
    )
    async with running(h) as (api, _):
        listed = {s["name"]: s for s in (await api.get("/api/admin/skills")).json()["skills"]}
        assert listed["release-notes"]["source"] == "code" and listed["house-style"]["source"] == "yaml"
        assert not any(s["editable"] or s["stored"] for s in listed.values())
        r = await api.put("/api/admin/skills/release-notes", {"files": {"SKILL.md": RELEASE_NOTES}})
        assert r.json()["error"]["code"] == "read_only"
        assert (await api.delete("/api/admin/skills/house-style")).json()["error"]["code"] == "read_only"
        assert (await api.get("/api/admin/agents/lg")).json()["agent"]["skills"] == [
            {"name": "release-notes", "always_apply": False},
            {"name": "house-style", "always_apply": True},
        ]

        for agent in ("lg", "hand"):
            messages = await ask(
                api, agent, '/tool read_file {"file_path": "/skills/release-notes/templates/notes.md"}'
            )
            assert "/skills/release-notes/SKILL.md" in system_prompt()
            assert "Write short sentences." in system_prompt()  # always_apply
            assert "## Fixed" in tool_results(messages)[0], agent


# --- zip upload and Git import -----------------------------------------------------------------


def make_zip(files: dict[str, str | bytes], links: tuple[str, ...] = ()) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for path, content in files.items():
            z.writestr(path, content)
        for path in links:
            info = zipfile.ZipInfo(path)
            info.external_attr = (stat.S_IFLNK | 0o777) << 16
            z.writestr(info, "/etc/passwd")
    return buf.getvalue()


async def upload(api: Api, data: bytes) -> Any:
    return await api.client.post(
        "/api/admin/skills/import/zip",
        content=data,
        headers={**api._headers(), "content-type": "application/zip"},
    )


def git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args],
        cwd=repo,
        check=True,
        capture_output=True,
        text=True,
    ).stdout


def make_repo(root: Path, files: dict[str, str]) -> Path:
    root.mkdir(parents=True)
    git(root, "init", "-q", "-b", "main")
    commit(root, files)
    return root


def commit(repo: Path, files: dict[str, str]) -> None:
    for path, content in files.items():
        (repo / path).parent.mkdir(parents=True, exist_ok=True)
        (repo / path).write_text(content)
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "change")


def temp_clones() -> list[Path]:
    return list(Path(tempfile.gettempdir()).glob(f"{skill_git.TEMP_PREFIX}*"))


async def test_zip_upload(make_app):
    async with running(make_app()) as (api, _):
        # One skill at the root of the archive (its name from the frontmatter).
        r = await upload(api, make_zip({"SKILL.md": RELEASE_NOTES, "templates/notes.md": "## Added\n"}))
        assert r.status_code == 201, r.text
        [skill] = r.json()["skills"]
        assert skill["name"] == "release-notes" and skill["source"] == "upload" and skill["editable"]
        assert [f["path"] for f in skill["files"]] == ["SKILL.md", "templates/notes.md"]

        # One skill in a top folder (named as the skill); several skill folders; archiver leftovers skipped.
        r = await upload(
            api, make_zip({"house-style/SKILL.md": HOUSE_STYLE, "__MACOSX/house-style/._SKILL.md": "x"})
        )
        assert [s["name"] for s in r.json()["skills"]] == ["house-style"]
        r = await upload(
            api,
            make_zip(
                {
                    "skills/manual-only/SKILL.md": MANUAL,
                    "skills/b/SKILL.md": MANUAL.replace("manual-only", "b"),
                }
            ),
        )
        assert sorted(s["name"] for s in r.json()["skills"]) == ["b", "manual-only"]
        assert {s["name"] for s in (await api.get("/api/admin/skills")).json()["skills"]} == {
            "release-notes",
            "house-style",
            "manual-only",
            "b",
        }

        # Refused, and nothing from a refused archive is added.
        big = "x" * (skill_format.MAX_FILE_BYTES + 1)
        for files, links, message in [
            ({"SKILL.md": "# no frontmatter"}, (), "frontmatter"),
            ({"x/SKILL.md": "---\nname: Bad\ndescription: d\n---\n"}, (), "name"),
            ({"other/SKILL.md": HOUSE_STYLE}, (), "folder named"),
            ({"SKILL.md": RELEASE_NOTES.replace("release-notes", "fresh"), "../up.md": "x"}, (), "leaves"),
            (
                {"SKILL.md": RELEASE_NOTES.replace("release-notes", "fresh"), "big.bin": big},
                (),
                "larger than",
            ),
            ({"SKILL.md": RELEASE_NOTES.replace("release-notes", "fresh")}, ("link.md",), "link"),
            ({"readme.md": "x"}, (), "no SKILL.md"),
        ]:
            error = (await upload(api, make_zip(files, links))).json()["error"]
            assert error["code"] == "invalid_skill" and message in error["message"], error
        assert (await upload(api, b"not a zip")).json()["error"]["message"] == "Not a zip file"
        r = await upload(
            api,
            make_zip(
                {"a/SKILL.md": HOUSE_STYLE.replace("house-style", "a"), "house-style/SKILL.md": HOUSE_STYLE}
            ),
        )
        assert r.json()["error"]["code"] == "name_taken"
        assert "a" not in {s["name"] for s in (await api.get("/api/admin/skills")).json()["skills"]}


async def test_git_import_and_sync(make_app, tmp_path: Path):
    repo = make_repo(
        tmp_path / "repo",
        {
            "skills/release-notes/SKILL.md": RELEASE_NOTES,
            "skills/release-notes/templates/notes.md": "## Added\n",
            "skills/house-style/SKILL.md": HOUSE_STYLE,
            "README.md": "Skills",
        },
    )
    Recorder.seen.clear()
    h = make_app(
        [Agent(name="writer", model="rec", skills=[{"name": "release-notes"}])], models={"rec": Recorder()}
    )
    async with running(h) as (api, _):
        before = temp_clones()
        r = await api.post("/api/admin/skills/import/git", {"repo": str(repo), "path": "skills"})
        assert r.status_code == 201, r.text
        imported = {s["name"]: s for s in r.json()["skills"]}
        sha = git(repo, "rev-parse", "HEAD").strip()
        assert imported["release-notes"]["source_ref"] == {
            "repo": str(repo),
            "ref": "",
            "path": "skills/release-notes",
            "sha": sha,
        }
        assert imported["house-style"]["source"] == "git" and not imported["house-style"]["editable"]
        assert temp_clones() == before  # the clone is deleted
        r = await api.put("/api/admin/skills/release-notes", {"files": {"SKILL.md": RELEASE_NOTES}})
        assert r.json()["error"]["code"] == "read_only"

        messages = await ask(api, "writer", '/tool read_file {"file_path": "/skills/release-notes/SKILL.md"}')
        assert "Group the changes by kind." in tool_results(messages)[0]

        # Nothing new: same version, same files.
        r = await api.post("/api/admin/skills/release-notes/sync")
        assert r.json()["changed"] is False and r.json()["skill"]["version"] == 1

        # A new commit: Sync replaces the files and the agent reads the new ones.
        commit(repo, {"skills/release-notes/SKILL.md": RELEASE_NOTES.replace("by kind", "by date")})
        r = await api.post("/api/admin/skills/release-notes/sync")
        assert r.json()["changed"] is True
        skill = r.json()["skill"]
        assert skill["version"] == 2 and skill["source_ref"]["sha"] == git(repo, "rev-parse", "HEAD").strip()
        messages = await ask(api, "writer", '/tool read_file {"file_path": "/skills/release-notes/SKILL.md"}')
        assert "Group the changes by date." in tool_results(messages)[0]

        # A single skill folder, at a ref; a name already taken; a missing path.
        git(repo, "tag", "v1")
        commit(repo, {"one/solo/SKILL.md": HOUSE_STYLE.replace("house-style", "solo")})
        r = await api.post(
            "/api/admin/skills/import/git", {"repo": str(repo), "path": "one/solo", "ref": "main"}
        )
        assert [s["name"] for s in r.json()["skills"]] == ["solo"]
        r = await api.post(
            "/api/admin/skills/import/git", {"repo": str(repo), "path": "one/solo", "ref": "v1"}
        )
        assert r.json()["error"]["code"] == "invalid_skill"  # not there at v1
        r = await api.post("/api/admin/skills/import/git", {"repo": str(repo), "path": "skills/house-style"})
        assert r.json()["error"]["code"] == "name_taken"
        assert temp_clones() == before  # also deleted after failures


async def test_git_limits(make_app, tmp_path: Path, monkeypatch):
    # Only https in production, and no credentials in the URL.
    with pytest.raises(skill_git.GitError, match="https://"):
        skill_git.check_url(str(tmp_path), allow_local=False)
    for url in (
        "http://example.com/r.git",
        "ssh://git@example.com/r.git",
        "ext::sh -c touch% /tmp/x",
        "file:///tmp/r",
    ):
        with pytest.raises(skill_git.GitError):
            skill_git.check_url(url, allow_local=True)
    with pytest.raises(skill_git.GitError, match="token"):
        skill_git.check_url("https://user:secret@example.com/r.git", allow_local=False)

    link_repo = make_repo(tmp_path / "links", {"s/SKILL.md": HOUSE_STYLE.replace("house-style", "s")})
    (link_repo / "s" / "passwd").symlink_to("/etc/passwd")
    commit(link_repo, {})
    big_repo = make_repo(tmp_path / "big", {"s/SKILL.md": HOUSE_STYLE.replace("house-style", "s")})
    (big_repo / "s" / "data.bin").write_bytes(os.urandom(300_000))
    commit(big_repo, {})

    async with running(make_app()) as (api, _):
        before = temp_clones()

        async def refused(body: dict[str, Any]) -> dict[str, Any]:
            r = await api.post("/api/admin/skills/import/git", body)
            assert r.status_code == 400, r.text
            return r.json()["error"]

        assert "link" in (await refused({"repo": str(link_repo), "path": "s"}))["message"]

        # The token never shows in errors.
        error = await refused({"repo": str(big_repo), "ref": "s3cret-token", "token": "s3cret-token"})
        assert error["code"] == "git_failed" and "s3cret-token" not in json.dumps(error)

        monkeypatch.setattr(skill_git, "CLONE_MAX_BYTES", 100_000)
        assert "larger than" in (await refused({"repo": str(big_repo), "path": "s"}))["message"]
        monkeypatch.setattr(skill_git, "CLONE_MAX_BYTES", 50_000_000)
        monkeypatch.setattr(skill_git, "CLONE_TIMEOUT_S", 0.001)
        assert "longer than" in (await refused({"repo": str(big_repo), "path": "s"}))["message"]
        assert temp_clones() == before


# --- choosing a skill with / ----------------------------------------------------------------------


async def test_choosing_a_skill(make_app):
    Recorder.seen.clear()
    folder_skills = {
        "release-notes": RELEASE_NOTES,
        "house-style": HOUSE_STYLE,
        "manual-only": MANUAL,
        "hidden": "---\nname: hidden\ndescription: Not in the list.\nuser-invocable: false\n---\nx\n",
    }
    agent_skills = [
        {"name": "release-notes"},
        {"name": "house-style", "always_apply": True},
        {"name": "manual-only"},
        {"name": "hidden"},
    ]

    def graph(deps: LangGraphDeps) -> Any:  # no skills middleware: chosen skills still reach the model
        return create_agent(deps.model, deps.tools)

    h = make_app(
        [
            Agent(name="writer", model="rec", skills=agent_skills),
            LangGraphAgent(name="lg", model="rec", graph=graph, skills=agent_skills),
            Agent(name="plain", model="rec"),
        ],
        models={"rec": Recorder()},
    )
    async with running(h) as (api, _):
        for text in folder_skills.values():
            assert (await api.post("/api/admin/skills", {"files": {"SKILL.md": text}})).status_code == 201

        # The / list: not the always-applied skill, not user-invocable: false.
        listed = (await api.get("/api/v1/agents/writer/skills")).json()["skills"]
        assert [s["name"] for s in listed] == ["release-notes", "manual-only"]
        assert listed[0]["description"] == "Write release notes from a list of changes."

        for agent in ("writer", "lg"):
            r = await api.post(
                "/api/v1/threads", {"agent": agent, "message": "Notes for 1.2", "skills": ["manual-only"]}
            )
            assert r.status_code == 201, r.text
            thread = r.json()["thread"]["id"]
            await api.events(thread, run_ended)

            # The model gets the skill's SKILL.md, then the message.
            human = [m for m in Recorder.seen[-1] if m.type == "human"]
            assert "Do it by hand." in str(human[-2].content) and "/skills/manual-only/" in str(
                human[-2].content
            )
            assert human[-1].content == "Notes for 1.2"

            # The history marks it; it stays in the chat for the next question.
            history = (await api.get(f"/api/v1/threads/{thread}/messages")).json()["messages"]
            marker = history[0]
            assert marker["role"] == "user"
            assert marker["skill"] == {"name": "manual-only", "description": "Only when the user asks."}
            assert history[1]["content"] == "Notes for 1.2" and "skill" not in history[1]
            since = (await api.get(f"/api/v1/threads/{thread}/messages")).json()["last_seq"]
            await api.post(f"/api/v1/threads/{thread}/runs", {"message": "And for 1.3?"})
            await api.events(thread, run_ended, since=str(since))
            assert any("Do it by hand." in str(m.content) for m in Recorder.seen[-1] if m.type == "human")
            shared = (await api.put(f"/api/v1/threads/{thread}/share")).json()["share"]
            copy = (await api.get(f"/api/v1/shares/{shared['token']}")).json()["share"]
            assert copy["messages"][0]["skill"]["name"] == "manual-only"  # the marker, in a shared chat too

        # Only the agent's own skills users can choose.
        for agent, skill in [
            ("writer", "house-style"),
            ("writer", "hidden"),
            ("writer", "nope"),
            ("plain", "release-notes"),
        ]:
            r = await api.post("/api/v1/threads", {"agent": agent, "message": "x", "skills": [skill]})
            assert r.json()["error"]["code"] == "unknown_skill", (agent, skill)
        assert (await api.get("/api/v1/agents/plain/skills")).json()["skills"] == []
        threads = (await api.get("/api/v1/threads")).json()["threads"]
        assert len(threads) == 2  # no thread left by a refused message
