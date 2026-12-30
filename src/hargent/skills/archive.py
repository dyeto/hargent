"""Reading skills from a zip file: one skill (`SKILL.md` at the root or in a single top folder) or several
skill folders."""

from __future__ import annotations

import io
import stat
import tempfile
import zipfile
from pathlib import Path

from hargent.skills.format import MAX_FILE_BYTES, FoundSkill, InvalidSkill, normalize_path, scan_skills

MAX_ZIP_BYTES = 50_000_000  # the archive, and its files once extracted
MAX_ZIP_ENTRIES = 2_000
SKIPPED = ("__MACOSX/",)  # folders some archivers add
SKIPPED_FILES = (".DS_Store",)


def scan_zip(data: bytes) -> list[FoundSkill]:
    """Every skill in the zip file; one that cannot be read is listed with the reason."""
    if len(data) > MAX_ZIP_BYTES:
        raise InvalidSkill(f"The zip file is larger than {MAX_ZIP_BYTES // 1_000_000} MB")
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile:
        raise InvalidSkill("Not a zip file") from None
    with archive, tempfile.TemporaryDirectory(prefix="hargent-zip-") as tmp:
        root = Path(tmp)
        entries = [e for e in archive.infolist() if not e.is_dir()]
        if len(entries) > MAX_ZIP_ENTRIES:
            raise InvalidSkill(f"The zip file has more than {MAX_ZIP_ENTRIES} files")
        total = 0
        for entry in entries:
            if entry.filename.startswith(SKIPPED) or entry.filename.rsplit("/", 1)[-1] in SKIPPED_FILES:
                continue
            path = normalize_path(entry.filename)
            if stat.S_ISLNK(entry.external_attr >> 16):
                raise InvalidSkill(f"'{path}' is a link; skills cannot contain links")
            if entry.file_size > MAX_FILE_BYTES:
                raise InvalidSkill(f"File '{path}' is larger than {MAX_FILE_BYTES // 1_000_000} MB")
            total += entry.file_size
            if total > MAX_ZIP_BYTES:
                raise InvalidSkill(f"The files in the zip are larger than {MAX_ZIP_BYTES // 1_000_000} MB")
            with archive.open(entry) as src:
                content = src.read(MAX_FILE_BYTES + 1)  # the declared size may be wrong
            if len(content) > MAX_FILE_BYTES:
                raise InvalidSkill(f"File '{path}' is larger than {MAX_FILE_BYTES // 1_000_000} MB")
            target = root / path
            try:
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(content)
            except OSError:
                raise InvalidSkill(f"'{path}' is both a file and a folder in the zip file") from None
        found = scan_skills(root, None)
    if not found:
        raise InvalidSkill("The zip file has no SKILL.md")
    return found
