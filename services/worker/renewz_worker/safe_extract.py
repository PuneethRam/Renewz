"""Unpack a candidate repository tarball as inert data.

Candidate code is never executed. This module only reads bytes and writes regular
files and directories. It rejects symlinks, hard links, devices, FIFOs, absolute
paths and `..` traversal, and enforces byte and file-count limits (zip-bomb guard).
Permissions are normalised so nothing extracted is executable.
"""

from __future__ import annotations

import tarfile
import zlib
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import BinaryIO

SKIP_DIRS = frozenset({"node_modules", "vendor", ".git", "__pycache__", ".venv", "venv", "dist", "build"})
SKIP_SUFFIXES = frozenset({".lock"})
SKIP_NAMES = frozenset({"package-lock.json", "pnpm-lock.yaml", "yarn.lock", "poetry.lock", "Cargo.lock"})


class UnsafeArchive(Exception):
    pass


@dataclass
class ExtractResult:
    root: Path
    files: list[str] = field(default_factory=list)
    bytes: int = 0
    skipped: list[str] = field(default_factory=list)
    rejected: list[str] = field(default_factory=list)
    truncated: bool = False


def _clean_member_path(name: str, strip_top: bool) -> PurePosixPath | None:
    p = PurePosixPath(name)
    if p.is_absolute() or ".." in p.parts or "\\" in name:
        raise UnsafeArchive(f"unsafe path: {name!r}")
    parts = p.parts[1:] if strip_top else p.parts
    return PurePosixPath(*parts) if parts else None


def safe_extract(
    fileobj: BinaryIO,
    dest: Path,
    *,
    max_bytes: int,
    max_files: int,
    strip_top: bool = True,
    partial_ok: bool = False,
) -> ExtractResult:
    """Extract a .tar.gz stream into `dest`. GitHub tarballs wrap content in one top directory.

    `partial_ok`: the stream was cut short on purpose (download size or time limit). Keep
    what was extracted before the cut and mark the result truncated instead of failing.
    """
    dest = dest.resolve()
    dest.mkdir(parents=True, exist_ok=True)
    result = ExtractResult(root=dest)
    try:
        _extract_into(fileobj, dest, result, max_bytes=max_bytes, max_files=max_files, strip_top=strip_top)
    except (tarfile.ReadError, EOFError, zlib.error):
        if not partial_ok:
            raise
        result.truncated = True
    return result


def _extract_into(
    fileobj: BinaryIO, dest: Path, result: ExtractResult, *, max_bytes: int, max_files: int, strip_top: bool
) -> None:
    with tarfile.open(fileobj=fileobj, mode="r|*") as tar:
        for member in tar:
            if member.isdir():
                continue
            if not member.isreg():
                # symlinks, hard links, devices, FIFOs: record and skip, never materialise
                result.rejected.append(member.name)
                continue
            rel = _clean_member_path(member.name, strip_top)
            if rel is None:
                continue
            if (set(rel.parts[:-1]) & SKIP_DIRS) or rel.name in SKIP_NAMES or rel.suffix in SKIP_SUFFIXES:
                result.skipped.append(str(rel))
                continue
            if len(result.files) >= max_files or result.bytes + member.size > max_bytes:
                result.truncated = True
                break
            target = (dest / rel).resolve()
            if not target.is_relative_to(dest):
                raise UnsafeArchive(f"path escapes destination: {member.name!r}")
            src = tar.extractfile(member)
            if src is None:
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            written = 0
            with target.open("wb") as out:
                while chunk := src.read(64 * 1024):
                    written += len(chunk)
                    if result.bytes + written > max_bytes:  # header lied about size
                        result.truncated = True
                        break
                    out.write(chunk)
            target.chmod(0o644)
            result.bytes += written
            result.files.append(str(rel))
            if result.truncated:
                break
