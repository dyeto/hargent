"""Reading and checking skills in the Agent Skills format: `SKILL.md` frontmatter, paths and sizes."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any

import yaml

from hargent.domain.errors import HargentError
from hargent.domain.skills import SKILL_NAME, SkillFolder

MAX_FILES = 200
MAX_FILE_BYTES = 1_000_000
MAX_SKILL_BYTES = 10_000_000
MAX_DESCRIPTION = 1024
_FRONTMATTER = re.compile(r"\A---[ \t]*\r?\n(.*?)\r?\n---[ \t]*(?:\r?\n|\Z)", re.DOTALL)


class InvalidSkill(HargentError):
    def __init__(self, message: str) -> None:
        super().__init__(message, code="invalid_skill")


def frontmatter(content: bytes) -> dict[str, Any]:
    """The YAML frontmatter of a `SKILL.md`."""
    try:
        text = content.decode("utf-8")
    except UnicodeDecodeError:
        raise InvalidSkill("SKILL.md is not UTF-8 text") from None
    match = _FRONTMATTER.match(text.lstrip("\ufeff"))
    if match is None:
        raise InvalidSkill("SKILL.md must start with a frontmatter block between --- lines")
    try:
        data = yaml.safe_load(match.group(1)) or {}
    except yaml.YAMLError as exc:
        raise InvalidSkill(f"SKILL.md frontmatter is not valid YAML: {exc}") from None
    if not isinstance(data, dict):
        raise InvalidSkill("SKILL.md frontmatter must be a mapping")
    return data


def instructions(content: bytes) -> str:
    """`SKILL.md` without its frontmatter."""
    text = content.decode("utf-8", errors="replace").lstrip("\ufeff")
    match = _FRONTMATTER.match(text)
    return (text[match.end() :] if match else text).strip()


def normalize_path(path: str) -> str:
    """A relative POSIX path inside the skill; absolute paths, `..` and empty parts are refused."""
    raw = path.replace("\\", "/")
    if not raw or raw.startswith("/") or re.match(r"^[A-Za-z]:", raw):
        raise InvalidSkill(f"File path '{path}' must be relative to the skill folder")
    parts = [p for p in PurePosixPath(raw).parts if p != "."]
    if not parts or any(p == ".." for p in parts):
        raise InvalidSkill(f"File path '{path}' leaves the skill folder")
    return "/".join(parts)


def check(files: dict[str, bytes], folder: str | None = None) -> SkillFolder:
    """A skill from its files (by path relative to the skill folder). `folder`: the folder's name, which must
    be the skill's name."""
    normalized: dict[str, bytes] = {}
    for path, content in files.items():
        clean = normalize_path(path)
        if clean in normalized:
            raise InvalidSkill(f"File '{clean}' appears twice")
        normalized[clean] = content
    if "SKILL.md" not in normalized:
        raise InvalidSkill("A skill needs a SKILL.md at the top of its folder")
    if len(normalized) > MAX_FILES:
        raise InvalidSkill(f"A skill has at most {MAX_FILES} files ({len(normalized)})")
    for path, content in normalized.items():
        if len(content) > MAX_FILE_BYTES:
            raise InvalidSkill(f"File '{path}' is larger than {MAX_FILE_BYTES // 1_000_000} MB")
    if sum(len(c) for c in normalized.values()) > MAX_SKILL_BYTES:
        raise InvalidSkill(f"A skill is at most {MAX_SKILL_BYTES // 1_000_000} MB")

    meta = frontmatter(normalized["SKILL.md"])
    name, description = meta.get("name"), meta.get("description")
    if not isinstance(name, str) or not re.match(SKILL_NAME, name):
        raise InvalidSkill(
            "SKILL.md needs a `name`: lowercase letters, digits and -, starting with a letter or digit, "
            "at most 64 characters"
        )
    if folder is not None and folder != name:
        raise InvalidSkill(f"The skill '{name}' must be in a folder named '{name}', not '{folder}'")
    if not isinstance(description, str) or not description.strip():
        raise InvalidSkill(f"SKILL.md of '{name}' needs a `description`")
    if len(description) > MAX_DESCRIPTION:
        raise InvalidSkill(f"The description of '{name}' is longer than {MAX_DESCRIPTION} characters")
    return SkillFolder(
        name=name,
        description=description.strip(),
        model_invocable=meta.get("disable-model-invocation") is not True,
        user_invocable=meta.get("user-invocable") is not False,
        files=normalized,
    )


def read_folder(root: Path) -> dict[str, bytes]:
    """Every file under `root`, by relative path. Links are refused; `.git` folders are skipped."""
    files: dict[str, bytes] = {}
    total = 0
    for path in sorted(root.rglob("*")):
        rel = path.relative_to(root)
        if ".git" in rel.parts:
            continue
        if path.is_symlink():
            raise InvalidSkill(f"'{rel.as_posix()}' is a link; skills cannot contain links")
        if not path.is_file():
            continue
        size = path.stat().st_size
        if size > MAX_FILE_BYTES:
            raise InvalidSkill(f"File '{rel.as_posix()}' is larger than {MAX_FILE_BYTES // 1_000_000} MB")
        total += size
        if total > MAX_SKILL_BYTES or len(files) >= MAX_FILES:
            raise InvalidSkill(f"'{root.name}' is too large for a skill")
        files[rel.as_posix()] = path.read_bytes()
    return files


def find_skills(root: Path) -> list[SkillFolder]:
    """The skills in a folder: the folder itself when it has a `SKILL.md`, otherwise each sub-folder that has
    one (searched at any depth)."""
    return [skill for _, skill in locate_skills(root, root.name)]


def locate_skills(root: Path, name: str | None) -> list[tuple[str, SkillFolder]]:
    """`find_skills` with each skill's folder relative to `root` (`""` for `root` itself). `name`: the name
    `root` stands for, which a skill at the root must have (None: any name). Fails when one skill does."""
    found = scan_skills(root, name)
    if failed := next((f for f in found if f.error), None):
        raise InvalidSkill(failed.error or "")
    return [(f.path, f.folder) for f in found if f.folder]


@dataclass
class FoundSkill:
    """A skill found in a folder: read (`folder`), or not, with the reason (`error`)."""

    path: str  # its folder, relative to the folder searched
    name: str
    description: str
    folder: SkillFolder | None = None
    error: str | None = None


def scan_skills(root: Path, name: str | None) -> list[FoundSkill]:
    """Every skill in `root`, as `locate_skills` finds them; one that cannot be read is listed with the
    reason instead of failing the others."""
    if root.is_symlink():
        raise InvalidSkill(f"'{root.name}' is a link; skills cannot contain links")
    if not root.is_dir():
        raise InvalidSkill(f"'{name or root.name}' is not a folder")
    if (root / "SKILL.md").is_file():
        return [_read_found(root, "", name)]
    found: list[FoundSkill] = []
    for skill_md in sorted(root.rglob("SKILL.md")):
        rel = skill_md.parent.relative_to(root)
        if ".git" in rel.parts:
            continue
        if any((root.joinpath(*rel.parts[:i]) / "SKILL.md").is_file() for i in range(1, len(rel.parts))):
            continue  # a file of another skill
        if any(root.joinpath(*rel.parts[:i]).is_symlink() for i in range(1, len(rel.parts) + 1)):
            error = f"'{rel.as_posix()}' is inside a link; skills cannot contain links"
            found.append(FoundSkill(rel.as_posix(), skill_md.parent.name, "", error=error))
            continue
        found.append(_read_found(skill_md.parent, rel.as_posix(), skill_md.parent.name))
    names = [f.name for f in found]
    for f in found:
        if names.count(f.name) > 1:
            f.folder, f.error = None, f"Two skills are named '{f.name}'"
    return found


def _read_found(folder: Path, path: str, name: str | None) -> FoundSkill:
    try:
        skill = check(read_folder(folder), name)
        return FoundSkill(path, skill.name, skill.description, folder=skill)
    except InvalidSkill as exc:
        meta: dict[str, Any] = {}
        try:
            meta = frontmatter((folder / "SKILL.md").read_bytes())
        except (InvalidSkill, OSError):
            pass
        found_name = meta.get("name") if isinstance(meta.get("name"), str) else (name or folder.name)
        description = meta.get("description") if isinstance(meta.get("description"), str) else ""
        return FoundSkill(path, str(found_name), str(description), error=exc.message)
