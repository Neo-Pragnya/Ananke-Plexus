"""Files that change together, mined from git history, extended incrementally.

docs/reference/graph-first.md §1.1 (``co_changes``). Kept in ``<git common dir>/ananke/cache/v1/history/<head>.json``,
shared by every worktree of the repository, merged at query time and never written into ``graph.json``.

How it is mined:

- ``git log --no-merges --name-only`` with a fixed argument list (never a shell), at most :data:`MAX_COMMITS`
  commits and :data:`TIMEOUT_SECONDS` per git call.
- A commit that touches more than :data:`MAX_FILES_PER_COMMIT` files (a formatting sweep, a vendored drop, a
  release squash) is skipped, not weighted down: it says nothing about which files belong together.
- **Incremental:** when an earlier history file's head is an ancestor of ``HEAD``, only ``<that head>..HEAD`` is read
  and added to its counts. A rewritten history (reset, rebase) is mined again from scratch.
- Anything odd (not a repository, no commits, a shallow clone, an unreadable object, git missing or slow) gives
  ``None`` / an empty answer; nothing is raised. A linked cache folder is not followed.

The share reported by :func:`cochange` is the share of ``path``'s mined commits that also changed the other file.
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import stat
import subprocess
from collections.abc import Collection
from pathlib import Path
from typing import Any

_SPEC = "docs/reference/graph-first.md"
FORMAT = 1
MAX_COMMITS = 5000  # newest first; older history counts for less in practice and costs time to read
MAX_FILES_PER_COMMIT = 30  # larger commits are skipped
MAX_HISTORY_FILES = 8  # one per recently mined head; other worktrees may sit at older heads
MAX_HISTORY_BYTES = 256_000_000
TIMEOUT_SECONDS = 30.0
DECAY = 0.97  # recent co-changes count for more: a pair's weight shrinks by this factor per later commit
_HEAD = re.compile(r"[0-9a-f]{40}|[0-9a-f]{64}")
_O_NOFOLLOW = getattr(os, "O_NOFOLLOW", 0)
_O_NONBLOCK = getattr(os, "O_NONBLOCK", 0)
_SEP = "\x1e"  # record separator in the log format: never part of a path git prints with -z off and quoting on


def _git(root: Path, *args: str, timeout: float = TIMEOUT_SECONDS) -> str | None:
    """Run git with a fixed argument list; its output, or ``None`` on any failure (exit status, timeout, no git)."""
    env = {**os.environ, "GIT_OPTIONAL_LOCKS": "0", "LC_ALL": "C"}
    try:
        done = subprocess.run(  # noqa: S603 - fixed argv, no shell
            ["git", "-C", str(root), *args],  # noqa: S607 - git from PATH, like the rest of the harness
            capture_output=True,
            timeout=timeout,
            check=False,
            stdin=subprocess.DEVNULL,
            env=env,
        )
    except (OSError, subprocess.SubprocessError, ValueError):
        return None
    if done.returncode != 0:
        return None
    return done.stdout.decode("utf-8", "replace")


def _head(root: Path) -> str | None:
    out = _git(root, "rev-parse", "--verify", "-q", "HEAD^{commit}")
    head = (out or "").strip()
    return head if _HEAD.fullmatch(head) else None


def _real_dir(path: Path, *, create: bool) -> bool:
    """``path`` is (or, with ``create``, now is) a real folder, not a link."""
    try:
        info = os.lstat(path)
    except FileNotFoundError:
        if not create:
            return False
        try:
            os.mkdir(path, 0o755)
            info = os.lstat(path)
        except OSError:
            return False
    except OSError:
        return False
    return stat.S_ISDIR(info.st_mode) and not stat.S_ISLNK(info.st_mode)


def history_dir(root: Path, *, create: bool = False) -> Path | None:
    """``<common git dir>/ananke/cache/v1/history`` when it can be used (no link anywhere), else ``None``."""
    from ananke.plexus.graph.fragments import locate

    cache, _ = locate(root, create=create)
    if cache is None or not _real_dir(cache, create=create):
        return None
    folder = cache / "history"
    if not _real_dir(folder, create=create) or not os.access(folder, os.R_OK | os.X_OK):
        return None
    return folder


def _load(path: Path) -> dict[str, Any] | None:
    """A history file, checked; ``None`` if missing, a link, damaged or of another format."""
    try:
        fd = os.open(path, os.O_RDONLY | _O_NOFOLLOW | _O_NONBLOCK)
    except OSError:
        return None
    try:
        with os.fdopen(fd, "rb") as handle:
            if not stat.S_ISREG(os.fstat(handle.fileno()).st_mode):
                return None
            data = handle.read(MAX_HISTORY_BYTES + 1)
        if len(data) > MAX_HISTORY_BYTES:
            return None
        obj = json.loads(data)
    except (OSError, ValueError, RecursionError, MemoryError):
        return None
    if not (
        isinstance(obj, dict)
        and obj.get("format") == FORMAT
        and isinstance(obj.get("head"), str)
        and isinstance(obj.get("files"), dict)
        and isinstance(obj.get("pairs"), dict)
        and isinstance(obj.get("commits"), int)
    ):
        return None
    return obj


def _parse_log(text: str) -> tuple[list[tuple[str, list[str]]], int]:
    """Commits (newest first) as (sha, changed paths), and how many were skipped as too large."""
    commits: list[tuple[str, list[str]]] = []
    skipped = 0
    for block in text.split(_SEP)[1:]:
        lines = block.splitlines()
        if not lines:
            continue
        paths = sorted({p for p in (x.strip() for x in lines[1:]) if p})
        if not paths:
            continue
        if len(paths) > MAX_FILES_PER_COMMIT:
            skipped += 1
            continue
        commits.append((lines[0].strip(), paths))
    return commits, skipped


def log_commits(root: Path, max_count: int) -> list[tuple[str, list[str]]] | None:
    """The newest ``max_count`` non-merge commits as (sha, changed paths), commits over the file limit left out;
    ``None`` when git cannot give them. For a replay that needs the history before each commit (the backtest)."""
    if _head(root) is None:
        return None
    log = _git(
        root,
        "log",
        "--no-merges",
        "--name-only",
        "--no-renames",
        f"--format={_SEP}%H",
        f"--max-count={max(1, max_count)}",
        "HEAD",
        "--",
    )
    return None if log is None else _parse_log(log)[0]


def add_counts(files: dict[str, int], pairs: dict[str, dict[str, int]], paths: list[str]) -> None:
    """Count one commit's changed paths into ``files`` and ``pairs``."""
    _add(files, pairs, [paths])


class Recency:
    """Recency-weighted co-change counts while replaying commits oldest first, aged lazily (cheap per commit)."""

    def __init__(self) -> None:
        self.order = 0
        self.rows: dict[str, dict[str, tuple[float, int]]] = {}

    def add(self, paths: list[str]) -> None:
        for p in paths:
            row = self.rows.setdefault(p, {})
            for q in paths:
                if q != p:
                    value, at = row.get(q, (0.0, self.order))
                    row[q] = (value * DECAY ** (self.order - at) + 1.0, self.order)
        self.order += 1

    def row(self, path: str) -> dict[str, float]:
        return {
            q: v * DECAY ** (self.order - 1 - at) for q, (v, at) in self.rows.get(path, {}).items()
        }


def _decayed(base: object, commits: list[list[str]]) -> dict[str, dict[str, float]]:
    """The base's recency-weighted pairs aged by the new commits, plus the new commits (newest first) by age."""
    age = DECAY ** len(commits)
    recent: dict[str, dict[str, float]] = {}
    if isinstance(base, dict):
        for p, row in base.items():
            if isinstance(row, dict):
                recent[p] = {
                    q: round(float(v) * age, 6)
                    for q, v in row.items()
                    if isinstance(v, int | float)
                }
    for j, paths in enumerate(commits):
        weight = DECAY**j
        for p in paths:
            row = recent.setdefault(p, {})
            for q in paths:
                if q != p:
                    row[q] = round(row.get(q, 0.0) + weight, 6)
    return recent


def strength(share: float, recent: float, top_recent: float) -> float:
    """How strongly history ties a file to a seed, 0 to 1: its recency-weighted count against the seed's strongest
    pair (plus one, so a single recent co-change is not certainty), times the square root of its plain share."""
    if share <= 0 or recent <= 0:
        return 0.0
    return float(min(1.0, recent / (top_recent + 1.0) * share**0.5))


def strengths(
    share_row: dict[str, float],
    recent_row: dict[str, float],
    among: Collection[str] | None = None,
) -> dict[str, float]:
    """:func:`strength` for every file in a seed's rows (only those in ``among`` when given: the strongest pair is
    then taken among them, so files that are never predicted, such as a changelog, do not dilute the rest)."""
    if among is not None:
        share_row = {q: v for q, v in share_row.items() if q in among}
        recent_row = {q: v for q, v in recent_row.items() if q in among}
    top = max(recent_row.values(), default=0.0)
    return {q: strength(s, recent_row.get(q, 0.0), top) for q, s in share_row.items()}


def related(root: Path, path: str, among: Collection[str] | None = None) -> dict[str, float]:
    """Every file history ties to ``path`` (relative to ``root``) with its :func:`strength`, only files in ``among``
    (relative to ``root``) when given; ``{}`` when unknown."""
    try:
        found = counts(root)
        mined = mine(root)
        data = _load(mined) if mined is not None else None
        if found is None or data is None:
            return {}
        files, pairs, prefix = found
        key = prefix + path.removeprefix("./").lstrip("/")
        total = files.get(key)
        if not isinstance(total, int) or total < 1:
            return {}
        raw = data.get("recent")
        recent: dict[str, Any] = raw if isinstance(raw, dict) else {}
        recent_row = {
            q: float(v) for q, v in (recent.get(key) or {}).items() if isinstance(v, int | float)
        }
        shares = {q: n / total for q, n in (pairs.get(key) or {}).items() if isinstance(n, int)}
        within = None if among is None else {prefix + a for a in among}
        return {
            q[len(prefix) :]: s
            for q, s in strengths(shares, recent_row, within).items()
            if q.startswith(prefix) and s > 0
        }
    except Exception:
        return {}


def _add(files: dict[str, int], pairs: dict[str, dict[str, int]], commits: list[list[str]]) -> None:
    for paths in commits:
        for p in paths:
            files[p] = files.get(p, 0) + 1
            row = pairs.setdefault(p, {})
            for q in paths:
                if q != p:
                    row[q] = row.get(q, 0) + 1


def _base_for(root: Path, folder: Path, head: str) -> dict[str, Any] | None:
    """The most recent history file whose head is an ancestor of ``head``: mining resumes from there."""
    found = []
    for entry in folder.glob("*.json"):
        if _HEAD.fullmatch(entry.stem) and entry.stem != head:
            with contextlib.suppress(OSError):
                found.append((entry.lstat().st_mtime, entry))
    for _, path in sorted(found, reverse=True)[:MAX_HISTORY_FILES]:
        data = _load(path)
        if data is None or data["head"] != path.stem:
            continue
        if _git(root, "merge-base", "--is-ancestor", data["head"], head) is not None:
            return data
    return None


def _trim(folder: Path, keep: Path) -> None:
    found = []
    for entry in folder.glob("*.json"):
        if entry != keep and _HEAD.fullmatch(entry.stem):
            with contextlib.suppress(OSError):
                found.append((entry.lstat().st_mtime, entry))
    for _, path in sorted(found, reverse=True)[MAX_HISTORY_FILES - 1 :]:
        with contextlib.suppress(OSError):
            path.unlink()


def mine(root: Path) -> Path | None:
    """Mine (or extend from the last mined commit) the co-change counts; the history file, or ``None`` outside git."""
    try:
        return _mine(root.resolve())
    except Exception:  # history only adds a hint: an odd repository must never fail a command
        return None


def _mine(root: Path) -> Path | None:
    head = _head(root)
    if head is None:
        return None
    folder = history_dir(root, create=True)
    if folder is None:
        return None
    target = folder / f"{head}.json"
    current = _load(target)
    if current is not None and current["head"] == head:
        return target
    base = _base_for(root, folder, head)
    span = f"{base['head']}..{head}" if base else head
    log = _git(
        root,
        "log",
        "--no-merges",
        "--name-only",
        "--no-renames",
        f"--format={_SEP}%H",
        f"--max-count={MAX_COMMITS}",
        span,
        "--",
    )
    if log is None:
        return None
    parsed, skipped = _parse_log(log)
    commits = [paths for _, paths in parsed]
    files: dict[str, int] = dict(base["files"]) if base else {}
    pairs: dict[str, dict[str, int]] = (
        {k: dict(v) for k, v in base["pairs"].items()} if base else {}
    )
    _add(files, pairs, commits)
    recent = _decayed(base.get("recent") if base else None, commits)
    data = {
        "format": FORMAT,
        "head": head,
        "resumed_from": base["head"] if base else None,
        "commits": (int(base["commits"]) if base else 0) + len(commits),
        "skipped_large": (int(base.get("skipped_large", 0)) if base else 0) + skipped,
        "max_files_per_commit": MAX_FILES_PER_COMMIT,
        "files": files,
        "pairs": pairs,
        "recent": recent,
    }
    from ananke.plexus.graph.fragments import write_atomic

    payload = json.dumps(data, separators=(",", ":"), sort_keys=True).encode("utf-8")
    if not write_atomic(folder, target.name, payload):
        return None
    _trim(folder, target)
    return target


def _prefix(root: Path) -> str:
    """The project's folder inside its repository (``''`` at the top): history paths are repository-relative."""
    out = _git(root, "rev-parse", "--show-prefix")
    return (out or "").strip()


def cochange(root: Path, path: str, top: int) -> list[tuple[str, float]]:
    """The ``top`` files most often changed with ``path``: (path, share of ``path``'s commits that also changed it),
    highest share first. Paths are relative to ``root``; files outside it are left out."""
    try:
        return _cochange(root.resolve(), path, top)
    except Exception:
        return []


def counts(root: Path) -> tuple[dict[str, int], dict[str, dict[str, int]], str] | None:
    """The mined counts (commits per file, commits per pair) and the project's prefix, or ``None``."""
    mined = mine(root)
    if mined is None:
        return None
    data = _load(mined)
    if data is None:
        return None
    return data["files"], data["pairs"], _prefix(root)


def _cochange(root: Path, path: str, top: int) -> list[tuple[str, float]]:
    if top < 1:
        return []
    found = counts(root)
    if found is None:
        return []
    files, pairs, prefix = found
    key = prefix + path.removeprefix("./").lstrip("/")
    total = files.get(key)
    if not isinstance(total, int) or total < 1:
        return []
    row = pairs.get(key) or {}
    out = [
        (other[len(prefix) :], round(n / total, 4))
        for other, n in row.items()
        if isinstance(n, int) and other.startswith(prefix)
    ]
    out.sort(key=lambda x: (-x[1], x[0]))
    return out[:top]


__all__ = [
    "MAX_COMMITS",
    "MAX_FILES_PER_COMMIT",
    "Recency",
    "add_counts",
    "cochange",
    "counts",
    "history_dir",
    "log_commits",
    "mine",
    "related",
    "strength",
    "strengths",
]
