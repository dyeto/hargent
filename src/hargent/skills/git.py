"""Fetching files from Git: a shallow clone into a temporary folder that is deleted afterwards.

Nothing from the repository runs: hooks are not installed, the server's Git configuration (credential
helpers, filters such as LFS) is ignored, submodules are not fetched, and only `https` (plus local paths
outside production) is allowed. Git never prompts; the access token goes in an HTTP header set through the
environment, never in the URL, and is removed from error messages."""

from __future__ import annotations

import asyncio
import base64
import os
import shutil
import tempfile
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

from hargent.domain.errors import HargentError

CLONE_TIMEOUT_S = 60.0
CLONE_MAX_BYTES = 50_000_000
TEMP_PREFIX = "hargent-git-"


class GitError(HargentError):
    code = "git_failed"


@dataclass
class Checkout:
    root: Path
    sha: str


def check_url(url: str, allow_local: bool) -> str:
    """The URL Git fetches: `https://…`, or outside production a local repository (as `file://`)."""
    url = url.strip()
    parts = urlsplit(url)
    if parts.scheme == "https":
        if not parts.hostname:
            raise GitError(f"'{url}' is not a repository URL", code="invalid_git_url")
        if parts.username or parts.password:
            raise GitError("Put the access token in its own field, not in the URL", code="invalid_git_url")
        return url
    if allow_local and not parts.scheme and Path(url).is_absolute():
        if not Path(url).is_dir():
            raise GitError(f"No repository at '{url}'", code="invalid_git_url")
        return Path(url).as_uri()
    raise GitError("Repository URLs start with https://", code="invalid_git_url")


@asynccontextmanager
async def checkout(
    url: str, ref: str = "", token: str | None = None, *, allow_local: bool
) -> AsyncIterator[Checkout]:
    """The repository's files at `ref` (default: its default branch), in a folder deleted on exit."""
    source = check_url(url, allow_local)
    folder = Path(tempfile.mkdtemp(prefix=TEMP_PREFIX))
    try:
        env = _environment(token, allow_local)
        secrets = [token, _header(token)] if token else []
        try:
            await asyncio.wait_for(_fetch(folder, source, ref, env, secrets), CLONE_TIMEOUT_S)
        except TimeoutError:
            raise GitError(f"Fetching the repository took longer than {CLONE_TIMEOUT_S:g} s") from None
        sha = (await _git(folder, env, secrets, "rev-parse", "HEAD")).strip()
        yield Checkout(root=folder, sha=sha)
    finally:
        shutil.rmtree(folder, ignore_errors=True)


async def _fetch(folder: Path, source: str, ref: str, env: dict[str, str], secrets: list[str]) -> None:
    await _git(folder, env, secrets, "init", "-q", "--template=", ".")
    await _git(folder, env, secrets, "fetch", "-q", "--depth", "1", "--no-tags", source, ref or "HEAD")
    await _git(folder, env, secrets, "checkout", "-q", "--detach", "FETCH_HEAD")


def _header(token: str) -> str:
    return "Authorization: Basic " + base64.b64encode(f"x-access-token:{token}".encode()).decode()


def _environment(token: str | None, allow_local: bool) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(
        GIT_CONFIG_NOSYSTEM="1",
        GIT_CONFIG_GLOBAL=os.devnull,
        GIT_TERMINAL_PROMPT="0",
        GIT_ASKPASS="",
        SSH_ASKPASS="",
        GIT_ALLOW_PROTOCOL="https:file" if allow_local else "https",
        GIT_LFS_SKIP_SMUDGE="1",
    )
    config = {"core.hooksPath": os.devnull, "core.symlinks": "true", "submodule.recurse": "false"}
    if token:
        config["http.extraHeader"] = _header(token)
    env["GIT_CONFIG_COUNT"] = str(len(config))
    for i, (key, value) in enumerate(config.items()):
        env[f"GIT_CONFIG_KEY_{i}"] = key
        env[f"GIT_CONFIG_VALUE_{i}"] = value
    return env


async def _git(folder: Path, env: dict[str, str], secrets: list[str], *args: str) -> str:
    if shutil.which("git") is None:
        raise GitError("The server needs the git command to fetch repositories", code="git_missing")
    proc = await asyncio.create_subprocess_exec(
        "git", *args, cwd=folder, env=env, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
    )
    watch = asyncio.create_task(_watch_size(folder, proc))
    try:
        out, err = await proc.communicate()
    except asyncio.CancelledError:
        with suppress(ProcessLookupError):
            proc.kill()
        await proc.wait()
        raise
    finally:
        watch.cancel()
    if watch.done() and not watch.cancelled() and watch.result():
        raise GitError(f"The repository is larger than {CLONE_MAX_BYTES // 1_000_000} MB")
    if proc.returncode != 0:
        message = err.decode(errors="replace").strip() or f"git {args[0]} failed"
        if "terminal prompts disabled" in message or "Authentication failed" in message:
            raise GitError("The repository was not found, or it needs a valid access token")
        for secret in secrets:
            message = message.replace(secret, "••••")
        raise GitError(f"Git: {message.splitlines()[-1]}")
    return out.decode(errors="replace")


async def _watch_size(folder: Path, proc: asyncio.subprocess.Process) -> bool:
    """Kills `proc` when the folder grows past the limit; True when it did."""
    while proc.returncode is None:
        if _size(folder) > CLONE_MAX_BYTES:
            with suppress(ProcessLookupError):
                proc.kill()
            return True
        await asyncio.sleep(0.2)
    return False


def _size(folder: Path) -> int:
    total = 0
    for root, _, files in os.walk(folder):
        for name in files:
            with suppress(OSError):
                total += os.lstat(os.path.join(root, name)).st_size
    return total
