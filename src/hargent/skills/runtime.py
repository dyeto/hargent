"""Skills inside an agent: a read-only `/skills/` folder, and the middleware telling the model about them."""

from __future__ import annotations

import base64
from typing import Any

from deepagents.backends import CompositeBackend, StateBackend
from deepagents.backends.protocol import (
    BackendProtocol,
    DeleteResult,
    EditResult,
    FileUploadResponse,
    WriteResult,
)
from deepagents.backends.utils import create_file_data
from deepagents.middleware.skills import SkillMetadata, SkillsMiddleware
from langchain.agents.middleware.types import ModelRequest
from langchain_core.messages import SystemMessage

from hargent.domain.skills import AgentSkills

SKILLS_ROOT = "/skills/"
READ_ONLY = "Skills are read-only: files under /skills/ cannot be changed"


class SkillsBackend(StateBackend):
    """The agent's skill files (by path, e.g. `/release-notes/SKILL.md`), read-only."""

    def __init__(self, files: dict[str, bytes]) -> None:
        super().__init__()
        self._files: dict[str, Any] = {}
        for path, content in files.items():
            try:
                self._files[path] = create_file_data(content.decode("utf-8"))
            except UnicodeDecodeError:
                self._files[path] = create_file_data(
                    base64.standard_b64encode(content).decode(), encoding="base64"
                )

    def _read_files(self) -> dict[str, Any]:
        return self._files

    def _send_files_update(self, update: dict[str, Any]) -> None:
        raise PermissionError(READ_ONLY)

    def write(self, file_path: str, content: str) -> WriteResult:
        return WriteResult(error=READ_ONLY)

    async def awrite(self, file_path: str, content: str) -> WriteResult:
        return self.write(file_path, content)

    def edit(self, file_path: str, old_string: str, new_string: str, replace_all: bool = False) -> EditResult:  # noqa: FBT001, FBT002
        return EditResult(error=READ_ONLY)

    async def aedit(
        self,
        file_path: str,
        old_string: str,
        new_string: str,
        replace_all: bool = False,  # noqa: FBT001, FBT002
    ) -> EditResult:
        return self.edit(file_path, old_string, new_string, replace_all)

    def delete(self, file_path: str) -> DeleteResult:
        return DeleteResult(error=READ_ONLY)

    async def adelete(self, file_path: str) -> DeleteResult:
        return self.delete(file_path)

    def upload_files(self, files: list[tuple[str, bytes]]) -> list[FileUploadResponse]:
        return [FileUploadResponse(path=path, error="permission_denied") for path, _ in files]

    async def aupload_files(self, files: list[tuple[str, bytes]]) -> list[FileUploadResponse]:
        return self.upload_files(files)


def skills_backend(skills: AgentSkills) -> BackendProtocol:
    """The agent's files: its state, and its skills under `/skills/`."""
    return CompositeBackend(default=StateBackend(), routes={SKILLS_ROOT: SkillsBackend(skills.files)})


class AgentSkillsMiddleware(SkillsMiddleware):
    """Tells the model about the agent's skills: the ones it may choose are listed (name, description, path)
    and read with `read_file`; *Always apply* ones are part of the instructions. The list comes from the
    agent's skills on every run, so a chat sees skills as they are now."""

    def __init__(self, backend: BackendProtocol, skills: AgentSkills) -> None:
        super().__init__(backend=backend, sources=[(SKILLS_ROOT, "Agent")])
        self._listed: list[SkillMetadata] = [
            SkillMetadata(
                path=f"{SKILLS_ROOT}{s.name}/SKILL.md",
                name=s.name,
                description=s.description,
                license=None,
                compatibility=None,
                metadata={},
                allowed_tools=[],
            )
            for s in skills.skills
            if s.model_invocable and s.name not in skills.always
        ]
        self._always = [(name, skills.instructions(name)) for name in skills.always]

    def before_agent(self, state: Any, runtime: Any, config: Any = None) -> Any:  # noqa: ARG002
        return {"skills_metadata": self._listed, "skills_load_errors": []}

    async def abefore_agent(self, state: Any, runtime: Any, config: Any = None) -> Any:  # noqa: ARG002
        return self.before_agent(state, runtime, config)

    def modify_request(self, request: ModelRequest[Any]) -> ModelRequest[Any]:
        if self._listed:
            request = super().modify_request(request)
        if not self._always:
            return request
        applied = "\n\n".join(
            f'<skill name="{name}" path="{SKILLS_ROOT}{name}/SKILL.md">\n{text}\n</skill>'
            for name, text in self._always
        )
        section = (
            "## Skills to apply\n\nFollow these skills in every answer. Read their other files under the "
            f"skill's folder with `read_file` when its instructions mention them.\n\n{applied}"
        )
        return request.override(system_message=_append(request.system_message, section))


def _append(system: SystemMessage | None, text: str) -> SystemMessage:
    if system is None or not system.content:
        return SystemMessage(content=text)
    if isinstance(system.content, str):
        return SystemMessage(content=f"{system.content}\n\n{text}")
    return SystemMessage(content=[*system.content, {"type": "text", "text": f"\n\n{text}"}])
