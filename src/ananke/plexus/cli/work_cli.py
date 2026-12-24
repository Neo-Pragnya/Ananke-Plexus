"""``ananke work``: plan parallel tasks and claim files (docs/reference/graph-first.md §2.3).

Built on :mod:`ananke.plexus.planner` and :mod:`ananke.plexus.board.store`. Exit 0 done, 1 an outcome a script must
detect, 2 usage or unreadable input. The functions without a command decorator (``claim_files``, ``release_files``,
``board_listing``, ``check_change``, ``handover_task``, ``hook_result``) return plain data; the commands, the
``ananke.work.*`` tools and the git hooks all go through them.

Paths: every path given or found is made repository-relative (POSIX); a path that leaves the repository (``..``,
absolute elsewhere, or through a symbolic link) is refused. File names from git are read with ``-z`` as raw bytes,
never through a shell, and are shown escaped when they hold anything that is not printable.

The claim check run by the git hooks (``check --hook STAGE``) fails **open** on its own errors (a broken board, git
failing, no upstream): it says on stderr that it could not check and exits 0. It fails **closed** (exit 1) only on a
real finding: a changed file outside this worktree's claim.

Light on purpose: no graph and no pydantic at import; the planner is imported only by ``plan``.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import subprocess
import time
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import typer

from ananke.plexus.board.store import Board, BoardError, Claim, common_dir

work_app = typer.Typer(
    help="Plan parallel tasks, claim the files each one changes, and check a branch"
)
_PROJECT = typer.Option(Path("."), "--project", help="Repository root")
_JSON = typer.Option(False, "--json")
_TASK_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/@+-]{0,99}")
_DURATION = re.compile(r"(\d+(?:\.\d+)?)([smhd]?)")
_UNITS = {"": 1, "s": 1, "m": 60, "h": 3600, "d": 86400}
LEAVES = "leaves the repository"


class WorkError(Exception):
    """Usage or unreadable input (exit 2). ``code`` is stable for scripts."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


# ── helpers ─────────────────────────────────────────────────────────────────────────────────────


def _git(root: Path, *args: str) -> subprocess.CompletedProcess[bytes]:
    try:
        return subprocess.run(  # noqa: S603 - fixed argv, never a shell
            ["git", "-C", str(root), *args],  # noqa: S607
            capture_output=True,
            timeout=60,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise WorkError("GIT_FAILED", f"git could not run: {exc}") from exc


def _git_out(root: Path, *args: str) -> bytes:
    done = _git(root, *args)
    if done.returncode != 0:
        detail = done.stderr.decode("utf-8", "replace").strip().splitlines()
        last = detail[-1] if detail else str(done.returncode)
        raise WorkError("GIT_FAILED", f"git {args[0]} failed: {last}")
    return done.stdout


def worktree_root(project: Path) -> Path:
    """The top folder of the worktree holding ``project`` (real path), the key a task is bound to."""
    done = _git(Path(project), "rev-parse", "--show-toplevel")
    text = done.stdout.decode("utf-8", "surrogateescape").strip()
    if done.returncode != 0 or not text:
        raise WorkError("NOT_A_REPOSITORY", f"{project} is not inside a git worktree")
    return Path(os.path.realpath(text))


def _same_repository(a: Path, b: Path) -> bool:
    ca, cb = common_dir(a), common_dir(b)
    return ca is not None and cb is not None and os.path.realpath(ca) == os.path.realpath(cb)


def _split_z(data: bytes) -> list[str]:
    """``git ... -z`` output: NUL-separated raw names, decoded so that any byte survives (surrogate escapes)."""
    return [os.fsdecode(part) for part in data.split(b"\0") if part]


def _show(path: str) -> str:
    """A path as one safe line: unchanged when printable, else quoted with C-style escapes (``\\n``, ``\\xe9``)."""
    out: list[str] = []
    changed = False
    for ch in path:
        code = ord(ch)
        if 0xDC80 <= code <= 0xDCFF:  # a byte that is not UTF-8
            out.append(f"\\x{code - 0xDC00:02x}")
        elif ch in '\\"':
            out.append("\\" + ch)
        elif ch == "\n":
            out.append("\\n")
        elif ch == "\t":
            out.append("\\t")
        elif ch == "\r":
            out.append("\\r")
        elif not ch.isprintable():
            out.append(f"\\x{code:02x}" if code < 0x100 else f"\\u{code:04x}")
        else:
            out.append(ch)
            continue
        changed = True
    return f'"{"".join(out)}"' if changed else path


def _leaves(root: Path, rel: str) -> bool:
    """True when ``rel`` (as git or a caller gave it) is not a plain path inside the worktree ``root``."""
    if not rel or os.path.isabs(rel) or rel.startswith("\\"):
        return True
    parts = rel.replace("\\", "/").split("/")
    if any(p == ".." for p in parts):
        return True
    parent = os.path.realpath(os.path.join(root, *parts[:-1])) if len(parts) > 1 else str(root)
    return not (parent == str(root) or parent.startswith(str(root) + os.sep))


def relative_path(root: Path, given: str) -> str:
    """``given`` (relative to ``root`` or absolute inside it) as a repository-relative POSIX path; a path that
    leaves the repository, also through a symbolic link, raises ``PATH_ESCAPE``."""
    if not given or "\0" in given:
        raise WorkError("INVALID_REQUEST", "an empty path can't be claimed")
    absolute = os.path.normpath(given if os.path.isabs(given) else os.path.join(root, given))
    base = str(root)
    if absolute == base or not absolute.startswith(base + os.sep):
        # an absolute path reaching this worktree through a link (for example /tmp on macOS) still counts
        real_parent = os.path.realpath(os.path.dirname(absolute))
        if real_parent != base and not real_parent.startswith(base + os.sep):
            raise WorkError("PATH_ESCAPE", f"{_show(given)} is outside the repository")
        absolute = os.path.join(real_parent, os.path.basename(absolute))
    rel = os.path.relpath(absolute, base).replace(os.sep, "/")
    if rel == "." or _leaves(root, rel):
        raise WorkError("PATH_ESCAPE", f"{_show(given)} is outside the repository")
    return rel


def check_task_id(task: str) -> str:
    if not isinstance(task, str) or not _TASK_ID.fullmatch(task):
        raise WorkError(
            "INVALID_REQUEST",
            "a task id is one word of letters, digits and ._:/@+- (at most 100 characters)",
        )
    return task


def lease_seconds(text: str) -> float:
    found = _DURATION.fullmatch((text or "").strip())
    if not found or float(found.group(1)) <= 0:
        raise WorkError("INVALID_REQUEST", f"--lease takes 90s, 30m, 4h or 2d, not {text!r}")
    return float(found.group(1)) * _UNITS[found.group(2)]


def _clock(timestamp: float) -> str:
    return time.strftime("%H:%M", time.localtime(timestamp))


def _held_text(claim: Claim) -> str:
    return (
        f"{_show(claim.path)} is claimed by {claim.task_id} "
        f"(worktree {claim.worktree or 'unknown'}, until {_clock(claim.lease_until)})"
    )


def _open(root: Path, *, create: bool) -> Board | None:
    try:
        return Board.open(root, create=create)
    except BoardError as exc:
        raise WorkError(exc.code, exc.message) from exc
    except sqlite3.DatabaseError as exc:
        raise WorkError("BOARD_UNREADABLE", f"the board can't be read: {exc}") from exc


def _bound_worktree(root: Path, worktree: Path | None) -> Path:
    if worktree is None:
        return root
    other = worktree_root(worktree)
    if not _same_repository(root, other):
        raise WorkError("WRONG_REPOSITORY", f"{worktree} is not a worktree of this repository")
    return other


# ── claims ──────────────────────────────────────────────────────────────────────────────────────


def _planned_edits(board: Board, task: str) -> list[str]:
    row = board.task(task)
    stored = board.plan(str(row["plan_id"])) if row and row.get("plan_id") else None
    if stored is None:
        raise WorkError(
            "NO_PLAN", f"no stored plan holds {task}: run `ananke work plan TASKS --write` first"
        )
    data = json.loads(stored["json"])
    for item in data.get("tasks", []):
        if item.get("id") == task:
            return [str(p) for p in item.get("edits", [])]
    raise WorkError("NO_PLAN", f"the stored plan has no task {task}")


def claim_files(
    project: Path,
    task: str,
    files: Sequence[str],
    *,
    worktree: Path | None = None,
    lease: str = "4h",
    from_plan: bool = False,
    now: float | None = None,
) -> dict[str, Any]:
    """Claim ``files`` (all or none) for ``task`` and bind it to ``worktree`` (default: the one holding
    ``project``). ``ok`` is false when another live claim holds a file, or the worktree already has another task."""
    check_task_id(task)
    root = worktree_root(project)
    bound = _bound_worktree(root, worktree)
    seconds = lease_seconds(lease)
    paths = sorted({relative_path(root, f) for f in files})
    board = _open(root, create=True)
    if board is None:
        raise WorkError("NOT_A_REPOSITORY", f"{project} has no git common dir for a board")
    with board:
        if from_plan:
            planned = {relative_path(root, p) for p in _planned_edits(board, task)}
            paths = sorted(set(paths) | planned)
        if not paths:
            raise WorkError(
                "INVALID_REQUEST", "name the files to claim (--files, --add or --from-plan)"
            )
        other = board.task_for_worktree(str(bound))
        if other is not None and other["task_id"] != task:
            text = (
                f"worktree {bound} already has task {other['task_id']}; release it (ananke work release "
                f"{other['task_id']}) or hand it over first"
            )
            return {
                "ok": False,
                "task": task,
                "worktree": str(bound),
                "claimed": [],
                "conflicts": [],
                "text": text,
            }
        result = board.claim(task, paths, worktree=str(bound), lease_seconds=seconds, now=now)
    until = (time.time() if now is None else now) + seconds
    conflicts = [
        {"path": c.path, "task": c.task_id, "worktree": c.worktree, "until": c.lease_until}
        for c in result.conflicts
    ]
    if result.ok:
        count = len(result.claimed)
        text = (
            f"claimed {count} file{'s' if count != 1 else ''} for {task} "
            f"(worktree {bound}, until {_clock(until)}): {', '.join(_show(p) for p in result.claimed)}"
        )
    else:
        text = "\n".join(_held_text(c) for c in result.conflicts)
    return {
        "ok": result.ok,
        "task": task,
        "worktree": str(bound),
        "claimed": list(result.claimed),
        "lease_until": until if result.ok else None,
        "conflicts": conflicts,
        "text": text,
    }


def release_files(project: Path, task: str, files: Sequence[str] | None = None) -> dict[str, Any]:
    check_task_id(task)
    root = worktree_root(project)
    paths = None if not files else sorted({relative_path(root, f) for f in files})
    board = _open(root, create=False)
    freed = 0
    if board is not None:
        with board:
            freed = board.release(task, paths)
    return {
        "ok": True,
        "task": task,
        "released": freed,
        "text": f"released {freed} claim(s) of {task}",
    }


def handover_task(project: Path, task: str, to: Path) -> dict[str, Any]:
    """Bind ``task`` and its claims to the worktree ``to`` in one transaction."""
    check_task_id(task)
    root = worktree_root(project)
    target = _bound_worktree(root, to)
    board = _open(root, create=False)
    if board is None:
        raise WorkError("NO_SUCH_TASK", f"no task {task} on the board")
    with board:
        if board.task(task) is None:
            raise WorkError("NO_SUCH_TASK", f"no task {task} on the board")
        other = board.task_for_worktree(str(target))
        if other is not None and other["task_id"] != task:
            text = f"worktree {target} already has task {other['task_id']}; release or hand that over first"
            return {"ok": False, "task": task, "to": str(target), "moved": 0, "text": text}
        try:
            moved = board.handover(task, str(target))
        except BoardError as exc:
            raise WorkError(exc.code, exc.message) from exc
    text = f"{task} and its {moved} claim(s) now belong to worktree {target}"
    return {"ok": True, "task": task, "to": str(target), "moved": moved, "text": text}


def board_listing(project: Path, *, now: float | None = None) -> dict[str, Any]:
    root = worktree_root(project)
    board = _open(root, create=False)
    if board is None:
        return {"tasks": [], "text": "no board in this repository yet"}
    with board:
        tasks = []
        for row in board.tasks():
            claims = board.claims(task_id=row["task_id"], now=now)
            tasks.append(
                {
                    **row,
                    "claims": [{"path": c.path, "lease_until": c.lease_until} for c in claims],
                    "watches": [p for p, _ in board.watches(task_id=row["task_id"])],
                }
            )
    lines = []
    for t in tasks:
        lines.append(f"{t['task_id']}  {t['state']}  {t['worktree'] or '-'}")
        lines += [f"  {_show(c['path'])}  until {_clock(c['lease_until'])}" for c in t["claims"]]
        if t["watches"]:
            lines.append(f"  watches {len(t['watches'])} file(s)")
    return {"tasks": tasks, "text": "\n".join(lines) or "no tasks on the board"}


# ── the change against the claim ────────────────────────────────────────────────────────────────


def _staged(root: Path) -> list[str]:
    return _split_z(_git_out(root, "diff", "--cached", "--name-only", "-z", "--no-renames"))


def _uncommitted(root: Path) -> list[str]:
    done = _git(root, "diff", "HEAD", "--name-only", "-z", "--no-renames")
    tracked = done.stdout
    if done.returncode != 0:  # no commit yet: what is staged is all there is
        tracked = _git_out(root, "diff", "--cached", "--name-only", "-z", "--no-renames")
    untracked = _git_out(root, "ls-files", "--others", "--exclude-standard", "-z")
    return _split_z(tracked) + _split_z(untracked)


def _against(root: Path, base: str) -> list[str]:
    known = _git(root, "rev-parse", "--verify", "--quiet", f"{base}^{{commit}}")
    if base.startswith("-") or known.returncode != 0:
        raise WorkError("BAD_REF", f"{base!r} is not a commit here")
    branch = _split_z(_git_out(root, "diff", "--name-only", "-z", "--no-renames", f"{base}...HEAD"))
    return branch + _uncommitted(root)


def check_change(
    project: Path,
    task: str | None = None,
    *,
    staged: bool = False,
    base: str | None = None,
    now: float | None = None,
) -> dict[str, Any]:
    """The real change (staged files; ``base...HEAD`` plus uncommitted; or everything uncommitted) against the
    claims, by the one rule of :func:`ananke.plexus.guard.claims.judge`: a file another task holds is outside for
    everyone; with a task (default: the one bound to this worktree) so is every file it does not claim. ``ok`` is
    false when a changed file is outside. No board means no claims; a board that can't be read raises."""
    from ananke.plexus.guard.claims import judge

    root = worktree_root(project)
    if task is not None:
        check_task_id(task)
    board = _open(root, create=False)
    if board is None:
        if task is not None:
            raise WorkError("NO_SUCH_TASK", f"no task {task} on the board")
        return {
            "ok": True,
            "claim": False,
            "task": None,
            "checked": 0,
            "outside": [],
            "text": "no claim for this worktree",
        }
    try:
        with board:
            if task is not None and board.task(task) is None:
                raise WorkError("NO_SUCH_TASK", f"no task {task} on the board")
            if staged:
                changed = _staged(root)
            elif base:
                changed = _against(root, base)
            else:
                changed = _uncommitted(root)
            paths = sorted(set(changed))
            leaving = [p for p in paths if _leaves(root, p)]
            verdict = judge(
                board,
                [p for p in paths if p not in leaving],
                worktree=None if task is not None else str(root),
                task=task,
                now=now,
            )
    except sqlite3.DatabaseError as exc:
        raise WorkError("BOARD_UNREADABLE", f"the board can't be read: {exc}") from exc
    mine = verdict.task
    outside: list[dict[str, Any]] = [{"path": p, "holder": None, "reason": LEAVES} for p in leaving]
    for finding in verdict.findings:
        holder = finding.holder
        if holder is None:
            outside.append({"path": finding.path, "holder": None, "reason": "free"})
        else:
            outside.append(
                {
                    "path": finding.path,
                    "holder": holder.task_id,
                    "reason": f"held by {holder.task_id}",
                    "until": holder.lease_until,
                }
            )
    outside.sort(key=lambda o: o["path"])
    kind = "staged files" if staged else "changed files"
    undo = "unstage them" if staged else "take them out of the change"
    if (
        mine is None
    ):  # no task: only files another task holds count; free and odd paths are not this check's
        outside = [o for o in outside if o["holder"] is not None]
        text = _no_task_text(root, outside, len(paths), kind, undo)
    elif not outside:
        text = f"all {len(paths)} {kind} are in {mine}'s claim"
    else:
        listed = ", ".join(f"{_show(o['path'])} ({o['reason']})" for o in outside)
        free = [o["path"] for o in outside if o["reason"] == "free"]
        if free:
            adds = " ".join(f"--add {_show(p)}" for p in free)
            advice = f"Claim them (ananke work claim {mine} {adds}) or {undo}."
        else:
            advice = f"Ask for them to be handed over, or {undo}."
        text = f"ananke: these {kind} are outside {mine}'s claim: {listed}. {advice}"
    return {
        "ok": not outside,
        "claim": mine is not None,
        "task": mine,
        "checked": len(paths),
        "outside": outside,
        "text": text,
    }


def _no_task_text(
    root: Path, held: list[dict[str, Any]], checked: int, kind: str, undo: str
) -> str:
    """A worktree without a task: free files are its own business; files another task holds are not."""
    from ananke.plexus.guard.claims import ways_out

    if not held:
        return (
            f"no claim for this worktree; none of the {checked} {kind} is claimed by another task"
        )
    listed = ", ".join(
        f"{_show(o['path'])} (held by {o['holder']} until {_clock(o['until'])})" for o in held
    )
    return (
        f"ananke: these {kind} are claimed by another task: {listed}. "
        f"{ways_out(held[0]['holder'], str(root))} Or {undo}."
    )


def _push_base(root: Path) -> str | None:
    done = _git(root, "rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{upstream}")
    if done.returncode == 0 and done.stdout.strip():
        return done.stdout.decode("utf-8", "surrogateescape").strip()
    if _git(root, "rev-parse", "--verify", "--quiet", "origin/HEAD^{commit}").returncode == 0:
        return "origin/HEAD"
    return None


def hook_result(project: Path, stage: str) -> tuple[bool | None, str]:
    """The git hooks' claim check: ``(True, "")`` passes, ``(False, text)`` is a finding (the hook fails closed),
    ``(None, text)`` means it could not check (the hook fails open and prints ``text``)."""
    try:
        if stage == "pre-push":
            root = worktree_root(project)
            base = _push_base(root)
            if base is None:
                return (
                    None,
                    "ananke: could not check the claim (no upstream to compare with); going ahead",
                )
            result = check_change(root, base=base)
        else:
            result = check_change(project, staged=True)
    except Exception as exc:  # fails open: a broken board or git must not stop every commit
        detail = getattr(exc, "message", None) or str(exc) or type(exc).__name__
        return (
            None,
            f"ananke: could not check the claim ({type(exc).__name__}: {detail}); going ahead",
        )
    return (True, "") if result["ok"] else (False, str(result["text"]))


# ── commands ────────────────────────────────────────────────────────────────────────────────────


def _fail(exc: WorkError | BoardError) -> typer.Exit:
    typer.echo(f"error: {exc.message} ({exc.code})", err=True)
    return typer.Exit(code=2)


def _emit(result: dict[str, Any], as_json: bool) -> None:
    if as_json:
        typer.echo(json.dumps({k: v for k, v in result.items() if k != "text"}, indent=1))
    else:
        typer.echo(result["text"])


@work_app.command("plan")
def plan(
    tasks: Path,
    project: Path = _PROJECT,
    top: int = typer.Option(8, "--top", help="Most predicted edits per task"),
    depth: int = typer.Option(1, "--depth", help="Graph reach, in hops"),
    write: bool = typer.Option(False, "--write", help="Store the plan in the board"),
    w_hist: float | None = typer.Option(
        None,
        "--w-hist",
        help="Weight of co-change history (default: from a stored backtest, else 1.0)",
    ),
    as_json: bool = _JSON,
) -> None:
    """Predict each task's likely files, find conflicts, and group tasks into waves that can run side by side."""
    from ananke.plexus.context import ContextError
    from ananke.plexus.planner import load_tasks, plan_text
    from ananke.plexus.planner import plan as run

    try:
        specs = load_tasks(tasks)
        result = run(project, specs, top=top, depth=depth, w_hist=w_hist)
        data = result.to_json()
        if write:
            _store_plan(project, tasks, data)
    except ContextError as exc:
        typer.echo(f"error: {exc.message} ({exc.code})", err=True)
        raise typer.Exit(code=2) from exc
    except (WorkError, BoardError) as exc:
        raise _fail(exc) from exc
    typer.echo(json.dumps(data, indent=1) if as_json else plan_text(result))
    if any(c.declared for c in result.conflicts):
        raise typer.Exit(code=1)


def _store_plan(project: Path, source: Path, data: dict[str, Any]) -> str:
    root = worktree_root(project)
    text = json.dumps(data, sort_keys=True)
    plan_id = "plan-" + hashlib.sha256(text.encode("utf-8")).hexdigest()[:12]
    board = _open(root, create=True)
    if board is None:
        raise WorkError("NOT_A_REPOSITORY", f"{project} has no git common dir for a board")
    with board:
        board.add_plan(plan_id, source=str(source), plan_json=text)
        for item in data.get("tasks", []):
            row = board.task(item["id"])
            if row is None:
                board.add_task(item["id"], plan_id=plan_id, title=item.get("title", ""))
            else:  # keep its state and worktree: a new plan never undoes a claim
                board.add_task(
                    item["id"],
                    plan_id=plan_id,
                    title=item.get("title", "") or row["title"],
                    branch=row["branch"],
                    worktree=row["worktree"],
                    state=row["state"],
                )
            if item.get("watch"):
                board.watch(item["id"], item["watch"])
    return plan_id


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
    try:
        result = claim_files(
            project, task, [*files, *add], worktree=worktree, lease=lease, from_plan=from_plan
        )
    except (WorkError, BoardError) as exc:
        raise _fail(exc) from exc
    typer.echo(result["text"])
    if not result["ok"]:
        raise typer.Exit(code=1)


@work_app.command("release")
def release(
    task: str,
    files: list[str] = typer.Option([], "--files", help="Only these files (repeat)"),
    project: Path = _PROJECT,
) -> None:
    """Free a task's claims, or some of them."""
    try:
        result = release_files(project, task, files or None)
    except (WorkError, BoardError) as exc:
        raise _fail(exc) from exc
    typer.echo(result["text"])


@work_app.command("list")
def list_(project: Path = _PROJECT, as_json: bool = _JSON) -> None:
    """Tasks, worktrees, claimed files, lease ends and watches."""
    try:
        result = board_listing(project)
    except (WorkError, BoardError) as exc:
        raise _fail(exc) from exc
    _emit(result, as_json)


@work_app.command("check")
def check(
    task: str | None = typer.Argument(None, help="Default: the task bound to this worktree"),
    staged: bool = typer.Option(False, "--staged", help="Check the staged files"),
    base: str | None = typer.Option(None, "--base", help="Check REF...HEAD plus uncommitted"),
    project: Path = _PROJECT,
    as_json: bool = _JSON,
    hook: str | None = typer.Option(
        None, "--hook", hidden=True, help="Run as the pre-commit or pre-push git hook (fails open)"
    ),
) -> None:
    """Compare the real change with the task's claim."""
    if hook is not None:
        ok, text = hook_result(project, hook)
        if text:
            typer.echo(text, err=True)
        if ok is False:
            raise typer.Exit(code=1)
        return
    try:
        result = check_change(project, task, staged=staged, base=base)
    except (WorkError, BoardError) as exc:
        raise _fail(exc) from exc
    _emit(result, as_json)
    if not result["ok"]:
        raise typer.Exit(code=1)


@work_app.command("handover")
def handover(
    task: str,
    to: Path = typer.Option(..., "--to", help="The worktree that takes the task over"),
    project: Path = _PROJECT,
) -> None:
    """Move a task and its claims to another worktree in one step."""
    try:
        result = handover_task(project, task, to)
    except (WorkError, BoardError) as exc:
        raise _fail(exc) from exc
    typer.echo(result["text"])
    if not result["ok"]:
        raise typer.Exit(code=1)


if __name__ == "__main__":
    work_app(prog_name="ananke work")
