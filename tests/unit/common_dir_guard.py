"""A guard for tests that must write nothing under the checkout's shared ``<common git dir>/ananke/``.

It watches what this test process itself does (Python audit events: an open for writing, mkdir, rename and replace,
remove, a SQLite connection) instead of listing the folder before and after the test. Every worktree of the clone
shares that folder, and an ``ananke`` run in any of them (a hand check, another session's graph read) adds parse
fragments there at any moment: a listing blamed those on whichever test was running (the teardown errors of a full
run while other worktrees were busy). A write made by a subprocess the test starts is not seen; such tests point
their subprocesses at ``tmp_path``.
"""

from __future__ import annotations

import os
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

_WATCHED: list[str] = []
_SEEN: list[str] = []
_WRITES = os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_APPEND | os.O_TRUNC
_PATH_EVENTS = {"os.mkdir": 0, "os.rename": 1, "os.remove": 0, "os.rmdir": 0, "shutil.copyfile": 1,
                "os.symlink": 1, "os.link": 1, "sqlite3.connect": 0}  # fmt: skip


def _note(path: object) -> None:
    if isinstance(path, bytes):
        path = os.fsdecode(path)
    if not isinstance(path, (str, os.PathLike)):
        return
    full = os.path.abspath(os.fspath(path))
    for prefix in _WATCHED:
        if full == prefix or full.startswith(prefix + os.sep):
            _SEEN.append(full)


def _hook(event: str, args: tuple[Any, ...]) -> None:
    if not _WATCHED:
        return
    if event == "open" and len(args) == 3:
        path, mode, flags = args
        writing = (isinstance(flags, int) and flags & _WRITES) or (
            isinstance(mode, str) and any(c in mode for c in "wax+")
        )
        if writing:
            _note(path)
    elif event in _PATH_EVENTS and len(args) > _PATH_EVENTS[event]:
        _note(args[_PATH_EVENTS[event]])


sys.addaudithook(_hook)


@contextmanager
def nothing_written_into(repo: Path, sub: str = "ananke") -> Iterator[None]:
    """Fail the test when this process wrote under ``<common git dir of repo>/<sub>`` while it ran."""
    from ananke.plexus.board.store import common_dir

    common = common_dir(repo)
    if common is None:
        yield
        return
    prefixes = {os.path.abspath(common / sub), os.path.realpath(common / sub)}
    start = len(_SEEN)
    _WATCHED.extend(prefixes)
    try:
        yield
    finally:
        for prefix in prefixes:
            _WATCHED.remove(prefix)
        added = sorted(set(_SEEN[start:]))
        del _SEEN[start:]
    assert not added, f"a test wrote into the checkout's common git dir: {added[:5]}"
