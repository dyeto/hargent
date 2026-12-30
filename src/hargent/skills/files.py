"""Kinds of files in a skill."""

from __future__ import annotations

import mimetypes


def describe(path: str, content: bytes) -> tuple[str, bool]:
    """The MIME type and whether the file is binary (not UTF-8 text)."""
    try:
        content.decode("utf-8")
        binary = b"\x00" in content
    except UnicodeDecodeError:
        binary = True
    guessed = mimetypes.guess_type(path)[0]
    if path.endswith(".md"):
        guessed = "text/markdown"
    return guessed or ("application/octet-stream" if binary else "text/plain"), binary
