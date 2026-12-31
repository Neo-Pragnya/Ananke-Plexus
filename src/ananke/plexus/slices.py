"""A definition longer than one answer, slice by slice (``symbol --part N``, ``symbol --from LINE``).

The slice asked for travels in ``ASKED``, so every road ``symbol`` takes (the graph, a commit, a nested definition, an
import alias, a file with conflict markers) cuts the same way."""

from __future__ import annotations

import os
import shlex
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from pathlib import Path

MAX_BODY_LINES = 400  # lines of a definition in one answer


@dataclass
class Slice:
    part: int | None = None  # 1-based, MAX_BODY_LINES lines each
    start: int | None = None  # a line of the file
    shown: int = 0  # definitions that had it
    missed: list[str] = field(default_factory=list)  # why the others did not


ASKED: ContextVar[Slice | None] = ContextVar("ananke_symbol_slice", default=None)


@contextmanager
def asking(part: int | None, start: int | None) -> Iterator[Slice | None]:
    """Within it, definitions are cut to this slice; with neither, to their first lines."""
    asked = None if part is None and start is None else Slice(part, start)
    token = ASKED.set(asked)
    try:
        yield asked
    finally:
        ASKED.reset(token)


def _parts(total: int) -> int:
    return max(1, -(-total // MAX_BODY_LINES))


def sliced(root: Path, lines: list[str], first: int, name: str, path: str,
        *, rev: str | None = None, sided: bool = False) -> str:  # fmt: skip
    """``lines`` (a definition starting at line ``first`` of ``path``), whole when it fits, else the slice asked for
    with what is left and the command for the next one. ``sided``: one side of a conflicted file, whose lines on disk
    have gaps, so its slices go by part only."""
    asked, total = ASKED.get(), len(lines)
    last = first + total - 1
    if asked is None:
        at = 0
    elif asked.part is not None:
        at = (asked.part - 1) * MAX_BODY_LINES
        if at >= max(total, 1):
            many = _parts(total)
            parts = f"{many} part{'s' if many > 1 else ''}"
            return _missed(asked, f"{name} in {path} has {parts} ({total} lines)")
    else:
        at = (asked.start or first) - first
        if sided:
            return _missed(asked, f"{path} holds merge conflict markers: use --part N")
        if not 0 <= at < total:
            return _missed(asked, f"{name} in {path} is lines {first}-{last}")
    end = min(at + MAX_BODY_LINES, total)
    body = "\n".join(lines[at:end])
    if asked is not None:
        asked.shown += 1
        where = f"lines {at + 1}-{end} of {total}"
        if not sided:
            where += f", {first + at}-{first + end - 1} of the file"
        body = f"({where})\n{body}"
    if end == total:
        return body if asked is None else f"{body}\n... nothing left: that is the end of {name}"
    if at % MAX_BODY_LINES == 0 and sided:
        next_one = f"--part {at // MAX_BODY_LINES + 2}"
    else:
        next_one = f"--from {first + end}"
    again = f"ananke context symbol {shlex.quote(name)} --path {shlex.quote(path)} {next_one}"
    if rev:
        again += f" --rev {shlex.quote(rev)}"
    if os.path.realpath(os.getcwd()) != os.path.realpath(root):
        again += f" --project {shlex.quote(str(root))}"
    what = f"cut at {MAX_BODY_LINES} lines of {total}" if asked is None else "cut"
    return f"{body}\n... {what}; {total - end} left. The next: `{again}`"


def _missed(asked: Slice, why: str) -> str:
    asked.missed.append(why)
    return f"(no such lines here: {why})"
