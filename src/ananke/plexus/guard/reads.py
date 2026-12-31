"""What a ranged read, a text diff or an export path stands for (docs/reference/graph-first.md §3.1).

Used by :mod:`.core` only when a hook call needs it. Standard library only; no graph is built or loaded here: a
definition's lines come from the text on disk, a diff's size from ``git diff --numstat``, an export's repository and
commit from the marker file ``ananke context export`` wrote.
"""

from __future__ import annotations

import os
import re
from collections.abc import Callable
from pathlib import Path

from ananke.plexus.records import record

_SPEC = "docs/reference/graph-first.md"

MARKER = ".ananke-export.json"
MAX_MARKER_BYTES = 4096
MAX_BODY_LINES = 400  # as ananke.plexus.slices, which a hook does not import
GIT_SECONDS = 0.6  # a git question of the hook that takes longer is dropped: the call is allowed
WORKTREE = "worktree"  # the head of a pair that ends at the working tree
_HEAD = re.compile(r"\s*(?:async\s+def|def|class)\s+(\w+)")
_CLOSERS = (")", "]", "}")
_COMMIT = re.compile(r"[0-9a-f]{40}|[0-9a-f]{64}")
# options of a diff that change which lines it shows and are safe to repeat for the count
_KEPT = re.compile(
    r"-w|-b|-M\d*%?|-C\d*%?|--ignore-[a-z-]+|--find-renames(=.*)?|--no-renames|--diff-filter=\w+"
)
_VALUED = frozenset({"--inter-hunk-context", "-l", "-O", "--color", "--word-diff-regex"})


# --- one definition --------------------------------------------------------------------------------------------


@record
class Inside:
    name: str  # ``function`` or ``Class.method``
    first: int  # its decorators included
    last: int
    # it and the classes around it, the outermost first: (name, first line with decorators, line of its header)
    around: tuple[tuple[str, int, int], ...] = ()


def _indent(line: str) -> int:
    return len(line) - len(line.lstrip())


def inside(text: str, first: int, last: int | None) -> Inside | None:
    """The one Python definition holding every non-blank line from ``first`` to ``last`` (1-based), by indentation:
    a function or method (never one nested in it), or a class without methods. None when the lines reach module
    level, a class body with methods, or a second definition, and whenever the text leaves a doubt."""
    lines = text.split("\n")
    low, high = max(first, 1) - 1, min(len(lines), last if last is not None else len(lines)) - 1
    while low <= high and not lines[low].strip():
        low += 1
    while high >= low and not lines[high].strip():
        high -= 1
    if low > high:
        return None
    at = low
    while at < len(lines) and lines[at].lstrip().startswith("@"):
        at += 1
    chain: list[int] = []  # headers around ``low``, the innermost first
    start = at if at < len(lines) and _HEAD.match(lines[at]) else low
    if start == at and _HEAD.match(lines[start]):
        chain.append(start)
    level = _indent(lines[start])
    for i in range(start - 1, -1, -1):
        if level == 0:
            break
        line = lines[i]
        text_of = line.strip()
        if not text_of or text_of.startswith(("#", *_CLOSERS)) or _indent(line) >= level:
            continue
        level = _indent(line)
        if _HEAD.match(line):
            chain.append(i)
    names: list[str] = []
    around: list[tuple[str, int, int]] = []
    for i in reversed(chain):
        found = _HEAD.match(lines[i])
        if found is None:
            return None
        names.append(found.group(1))
        top = i
        while top > 0 and lines[top - 1].lstrip().startswith("@"):
            top -= 1
        around.append((names[-1], top + 1, i + 1))
        is_class = lines[i].lstrip().startswith("class")
        if is_class and i != chain[0]:
            continue
        end = _end(lines, i)
        if is_class and any(_HEAD.match(line) for line in lines[i + 1 : end + 1]):
            return None
        if top <= low and high <= end:
            return Inside(".".join(names), top + 1, end + 1, tuple(around))
        return None
    return None


def first_unseen(
    found: Inside, first: int, last: int | None, asked: Callable[[str], list[str]]
) -> int | None:
    """The first of these lines of ``found`` that no ``symbol`` answer asked for showed; None when all were shown.

    ``asked``: a name's answers so far, "" for its first lines, ``--part N`` or ``--from LINE`` for a slice. An answer
    shows ``MAX_BODY_LINES`` lines, so for a shorter definition any answer is the whole."""
    seen: list[tuple[int, int]] = []
    places = [*found.around, (found.name, *found.around[-1][1:])]
    for name, top, header in places:
        for slice_ in asked(name):
            word, _, number = slice_.partition(" ")
            if not word:
                seen.append((top, header + MAX_BODY_LINES - 1))
                continue
            at = int(number) if word == "--from" else header + (int(number) - 1) * MAX_BODY_LINES
            seen.append((top if at == header else at, at + MAX_BODY_LINES - 1))
    line, end = max(first, found.first), min(last or found.last, found.last)
    for start, stop in sorted(seen):
        if start <= line <= stop:
            line = stop + 1
    return line if line <= end else None


def _end(lines: list[str], head: int) -> int:
    level, end = _indent(lines[head]), head
    for i in range(head + 1, len(lines)):
        text = lines[i].strip()
        if not text:
            continue
        if _indent(lines[i]) <= level and not text.startswith(_CLOSERS):
            break
        end = i
    return end


# --- a text diff ----------------------------------------------------------------------------------------------


@record
class TextDiff:
    base: str  # as the command names it, or what stands for it (``HEAD``, ``C^``)
    head: str  # "": the working tree
    files: int  # source files with changed lines
    lines: int  # changed lines in them
    known: int  # of those, in files ``changed`` reads (Python)


def _git(folder: Path, *args: str) -> str | None:
    import subprocess  # only for a text diff or a ``changed`` answer: keeps hook start-up light

    try:
        done = subprocess.run(  # noqa: S603 - fixed argv; revisions never start with "-"
            ["git", "-C", str(folder), "--no-optional-locks", *args],  # noqa: S607 - git from PATH
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=GIT_SECONDS,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return done.stdout.decode("utf-8", "replace") if done.returncode == 0 else None


def text_diff(
    folder: Path, command: str, args: tuple[str, ...], suffixes: tuple[str, ...]
) -> TextDiff | None:
    """What ``git diff ARGS`` or ``git show ARGS`` shows of source, counted by git; None when it is not a change
    between two commits (or a commit and the working tree), or holds an option not known here."""
    options: list[str] = []
    revs: list[str] = []
    paths: list[str] = []
    cached = False
    rest = list(args)
    while rest:
        word = rest.pop(0)
        if word == "--":
            paths += rest
            break
        if word in ("--cached", "--staged"):
            cached = True
        elif word in ("--no-index", "-R") or word.startswith(
            ("-S", "-G", "--relative", "--output")
        ):
            return None
        elif word in _VALUED:
            rest = rest[1:]
        elif word.startswith("-"):
            if _KEPT.fullmatch(word):
                options.append(word)
        elif not paths and (".." in word and "/.." not in word and not word.startswith("..")):
            revs.append(word)
        elif paths or os.path.lexists(folder / word):
            paths.append(word)
        else:
            revs.append(word)
    if any(":" in r or r.endswith(("^!", "^@", "^-")) or r.startswith("^") for r in revs):
        return None  # a file at a commit, or a form ``changed`` does not take
    pair = _pair(command, revs)
    if pair is None:
        return None
    counted = (
        ["diff", *(["--cached"] if cached else [])] if command == "diff" else ["show", "--format="]
    )
    out = _git(folder, *counted, "--numstat", "--no-ext-diff", "--no-textconv", *options, *revs, "--", *paths)  # fmt: skip
    if out is None:
        return None
    files = lines = known = 0
    for row in out.splitlines():
        added, _, more = row.partition("\t")
        removed, _, name = more.partition("\t")
        name = name.rstrip('"}')
        if not (added.isdigit() and removed.isdigit() and name.endswith(suffixes)):
            continue
        n = int(added) + int(removed)
        files, lines = files + (n > 0), lines + n
        known += n if name.endswith(".py") else 0
    return TextDiff(pair[0], pair[1], files, lines, known)


def _pair(command: str, revs: list[str]) -> tuple[str, str] | None:
    if len(revs) > 2 or (command == "show" and len(revs) > 1):
        return None
    if len(revs) == 1 and ".." in revs[0]:
        base, _, head = revs[0].partition("..")
        return (base or "HEAD", head.lstrip(".") or "HEAD")
    if command == "show":
        commit = revs[0] if revs else "HEAD"
        return (commit + "^", commit)
    if any(".." in r for r in revs):
        return None
    return (revs[0] if revs else "HEAD", revs[1] if len(revs) == 2 else "")


def pair_key(folder: Path, base: str, head: str) -> str | None:
    """``BASE..HEAD`` as short commit ids (``worktree`` for the working tree), the same for every spelling of the
    two commits; None when git does not know them."""
    names = [base] if not head else [base, head]
    if any(n.startswith("-") for n in names):
        return None
    out = _git(folder, "rev-parse", *(n + "^{commit}" for n in names))
    ids = out.split() if out else []
    if len(ids) != len(names) or not all(_COMMIT.fullmatch(i) for i in ids):
        return None
    return f"{ids[0][:12]}..{ids[1][:12] if head else WORKTREE}"


# --- an export ------------------------------------------------------------------------------------------------


@record
class Export:
    folder: Path
    repository: Path
    commit: str


def find_export(start: Path) -> Export | None:
    """The export ``start`` lies in: the nearest folder upwards holding the marker, unless a repository of its own
    (``.git``) comes first. None as well when the marker is not one, or its repository is no longer there."""
    for folder in (start, *start.parents):
        marker = folder / MARKER
        if os.path.isfile(marker):
            return _marker(folder, marker)
        if os.path.lexists(folder / ".git"):
            return None
    return None


def _marker(folder: Path, marker: Path) -> Export | None:
    import json

    try:
        if marker.stat().st_size > MAX_MARKER_BYTES:
            return None
        data = json.loads(marker.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    commit = data.get("commit") if isinstance(data, dict) else None
    if not isinstance(commit, str) or not _COMMIT.fullmatch(commit):
        return None
    for key in ("repository", "main"):
        given = data.get(key)
        if (
            isinstance(given, str)
            and os.path.isabs(given)
            and os.path.lexists(Path(given) / ".git")
        ):
            return Export(folder, Path(given), commit)
    return None
