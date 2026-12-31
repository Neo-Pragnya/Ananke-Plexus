"""Who may change a file, by the claims board (docs/reference/graph-first.md §2.3, §3.1). Standard library only.

One rule, used by the guard's edit decision and by ``ananke work check`` (plain, and as the pre-commit and
pre-push hooks):

- a file with a live claim of another task is refused for everyone but that task, whether or not the worktree
  asking has a task of its own;
- a worktree with a task may change only the files its task claims;
- a worktree without a task may change every file no live claim holds, so a person committing in a repository that
  uses no claims is never blocked.

An expired lease is not a claim. Reading the board is the caller's business: a board that cannot be read is
"could not check", never "free".
"""

from __future__ import annotations

import shlex
from collections.abc import Iterable

from ananke.plexus.records import record

TYPE_CHECKING = False  # true for a type checker (see ananke.plexus.records)
if TYPE_CHECKING:
    from typing import Any


@record
class Finding:
    """A path the asker may not change. ``holder`` is the live claim of another task, or ``None`` when the path is
    free but outside the asker's own task's claim."""

    path: str
    holder: Any | None  # ananke.plexus.board.store.Claim


@record
class Verdict:
    task: str | None  # the asker's task, if it has one
    owned: tuple[str, ...]  # the paths that task claims (live)
    findings: tuple[Finding, ...]

    @property
    def ok(self) -> bool:
        return not self.findings


def judge(
    board: Any,
    paths: Iterable[str],
    *,
    worktree: str | None = None,
    task: str | None = None,
    now: float | None = None,
) -> Verdict:
    """The rule above for ``paths`` (repository-relative), asked by ``task`` or else by the live task bound to
    ``worktree`` (a real path), or by nobody. ``board`` is an open :class:`~ananke.plexus.board.store.Board`."""
    if task is None and worktree is not None:
        row = board.task_for_worktree(worktree)
        task = None if row is None else str(row["task_id"])
    owned = tuple(c.path for c in board.claims(task_id=task, now=now)) if task is not None else ()
    findings: list[Finding] = []
    for path in paths:
        if path in owned:
            continue
        holder = board.holder(path, now=now)
        if holder is not None and holder.task_id != task:
            findings.append(Finding(path, holder))
        elif task is not None:
            findings.append(Finding(path, None))
    return Verdict(task, owned, tuple(findings))


def ways_out(holder_task: str, worktree: str, project: str = "") -> str:
    """The two ways out for a worktree without a task that wants a held file."""
    return (
        "This worktree has no task. Claim your own files under a task id "
        f"(ananke work claim <task-id> --files <file>{project}), or ask for a handover "
        f"(ananke work handover {holder_task} --to {shlex.quote(worktree)}{project})."
    )


def held_by(holder: Any, shown: str | None = None) -> str:
    """``P is claimed by T (worktree W, until HH:MM)``."""
    from ananke.plexus.guard.core import clock_text

    return (
        f"{shown if shown is not None else holder.path} is claimed by {holder.task_id} "
        f"(worktree {holder.worktree or 'unknown'}, until {clock_text(holder.lease_until)})"
    )
