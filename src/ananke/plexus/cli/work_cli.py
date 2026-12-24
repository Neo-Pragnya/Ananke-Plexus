"""``ananke work``: plan parallel tasks and claim files (docs/reference/graph-first.md §2.3).

Frozen in wave 0 (commands and options); built in wave 2 (P5 Work) on :mod:`ananke.plexus.planner` and
:mod:`ananke.plexus.board.store`. Exit 0 done, 1 an outcome a script must detect, 2 usage or unreadable input.
"""

from __future__ import annotations

import json
from pathlib import Path

import typer

work_app = typer.Typer(
    help="Plan parallel tasks, claim the files each one changes, and check a branch"
)
_PROJECT = typer.Option(Path("."), "--project", help="Repository root")
_JSON = typer.Option(False, "--json")
_SPEC = "docs/reference/graph-first.md"


def _todo(what: str) -> NotImplementedError:
    return NotImplementedError(f"{_SPEC} §2.3: {what} (P5 Work)")


@work_app.command("plan")
def plan(
    tasks: Path,
    project: Path = _PROJECT,
    top: int = typer.Option(8, "--top", help="Most predicted edits per task"),
    depth: int = typer.Option(1, "--depth", help="Graph reach, in hops"),
    write: bool = typer.Option(False, "--write", help="Store the plan in the board"),
    as_json: bool = _JSON,
) -> None:
    """Predict each task's files, find conflicts, and group tasks into waves that can run side by side."""
    from ananke.plexus.planner import load_tasks
    from ananke.plexus.planner import plan as run

    result = run(project, load_tasks(tasks), top=top, depth=depth)
    typer.echo(json.dumps(result.to_json(), indent=1))


@work_app.command("claim")
def claim(
    task: str,
    files: list[str] = typer.Option([], "--files", help="Files to claim (repeat)"),
    from_plan: bool = typer.Option(False, "--from-plan", help="Claim the task's planned edits"),
    worktree: Path | None = typer.Option(None, "--worktree", help="Default: this worktree"),
    lease: str = typer.Option("4h", "--lease", help="How long the claim holds unless renewed"),
    add: list[str] = typer.Option([], "--add", help="Add files to an existing claim (repeat)"),
    project: Path = _PROJECT,
) -> None:
    """Claim files for a task, all or nothing, and bind the task to a worktree."""
    raise _todo("work claim")


@work_app.command("release")
def release(
    task: str,
    files: list[str] = typer.Option([], "--files", help="Only these files (repeat)"),
    project: Path = _PROJECT,
) -> None:
    """Free a task's claims, or some of them."""
    raise _todo("work release")


@work_app.command("list")
def list_(project: Path = _PROJECT, as_json: bool = _JSON) -> None:
    """Tasks, worktrees, claimed files, lease ends and watches."""
    raise _todo("work list")


@work_app.command("check")
def check(
    task: str | None = typer.Argument(None, help="Default: the task bound to this worktree"),
    staged: bool = typer.Option(False, "--staged", help="Check the staged files"),
    base: str | None = typer.Option(None, "--base", help="Check REF...HEAD plus uncommitted"),
    project: Path = _PROJECT,
    as_json: bool = _JSON,
) -> None:
    """Compare the real change with the task's claim."""
    raise _todo("work check")


@work_app.command("handover")
def handover(
    task: str,
    to: Path = typer.Option(..., "--to", help="The worktree that takes the task over"),
    project: Path = _PROJECT,
) -> None:
    """Move a task and its claims to another worktree in one step."""
    raise _todo("work handover")
