"""Discover the documented flat, numbered SQLDelight SQLite migration layout.

This module never parses Gradle, executes SQL, traverses a source tree, or reads
Kotlin callbacks. The manifest loader remains responsible for reading and
budgeting included script bytes, exactly once.
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from .errors import ConfigError


@dataclass(frozen=True)
class Discovery:
    files: tuple[tuple[int, Path], ...]
    excluded_older: tuple[str, ...]


def discover(root: Path, local: PurePosixPath, *, first: int, target: int,
             max_entries: int, max_version: int) -> Discovery:
    """Return existing in-range script paths, in numeric order, or refuse gaps.

    Callers validate the project-relative directory syntax and bound the
    requested version interval before calling.
    """
    directory = root
    names: dict[int, str] = {}
    try:
        for part in local.parts:
            candidate = directory / part
            if candidate.is_symlink() or candidate.resolve() != candidate:
                raise ConfigError("layout.directory cannot contain symbolic links or redirected paths")
            directory = candidate
        if not directory.is_dir():
            raise ConfigError(f"layout.directory {local.as_posix()!r} does not exist as a directory")
        with os.scandir(directory) as stream:
            entries = []
            for entry in stream:
                if len(entries) >= max_entries:
                    raise ConfigError(f"layout.directory exceeds {max_entries} entries")
                entries.append(entry)
            for entry in sorted(entries, key=lambda e: e.name):
                name = entry.name
                if entry.is_symlink() or not entry.is_file(follow_symlinks=False):
                    raise ConfigError(f"layout entry {name!r} must be a regular file, not a link or directory")
                if not name.lower().endswith(".sqm"):
                    continue  # An adjacent README is not a migration; don't open it.
                if re.fullmatch(r"[1-9][0-9]{0,9}\.sqm", name) is None:
                    raise ConfigError(f"layout entry {name!r}: expected canonical lowercase N.sqm")
                version = int(name[:-4])
                if version > max_version:
                    raise ConfigError(f"layout entry {name!r} version must be an integer from 1 to {max_version}")
                if version >= target:
                    raise ConfigError(f"layout entry {name!r} is at or beyond target {target}; "
                                      "raise project.target or nominate a separate migration directory")
                names[version] = name
    except (OSError, RuntimeError) as exc:
        raise ConfigError(f"could not inspect layout.directory {local.as_posix()!r}") from exc

    picked = []
    for version in range(first, target):
        if version not in names:
            raise ConfigError(f"layout is missing {version}.sqm for migration {version} -> {version + 1}")
        picked.append((version, directory / names[version]))
    older = tuple((local / names[v]).as_posix() for v in sorted(names) if v < first)
    return Discovery(tuple(picked), older)
