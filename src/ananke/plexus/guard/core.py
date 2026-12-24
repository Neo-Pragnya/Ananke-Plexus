"""The guard's decision (docs/reference/graph-first.md §3.1). Standard library only.

Frozen in wave 0: :class:`GuardEvent`, :class:`Decision`, :func:`decide`.

How the decision is reached:

- **The repository is found from the target**, not only from the session's folder: the file read or edited, the
  folder searched, the ``--project`` of an ``ananke`` command, else the event's ``cwd``. Outside a git worktree the
  answer is allow and nothing is written.
- Reads, searches and edits are only guarded in a worktree whose graph has been built
  (``.ananke/context/names.txt`` exists). Graph commands and misses are counted (and mark/unlock) in any git worktree,
  so the first ``outline`` in a repository already counts.
- **Per session and agent.** Unlocks, last refusals and outline marks are keyed by the hook's session id and, for a
  subagent, its agent id. With no agent id the event belongs to the session's main agent (agent ``""``): what a
  subagent unlocked or outlined does not count for the main agent, nor the reverse. The ``outlined`` table has no
  agent column, so its session key is ``session`` for the main agent and ``session<US>agent`` for a subagent.
- Refusal texts are those of §3.1, byte for byte, when the session runs in the worktree's top folder. When it runs
  anywhere else, every command named in the text gets ``--project <worktree>`` so it works from there.
- It never builds or loads the graph. It reads ``names.txt``, the settings, the target file (to count lines) and the
  board, and stops its own work at 120 ms from process start (the caller then allows).
"""

from __future__ import annotations

import fnmatch
import os
import re
import shlex
import time
from collections.abc import Mapping
from contextlib import suppress
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

_SPEC = "docs/reference/graph-first.md"

# GuardEvent.action, after the client adapter and the shell classifier have run:
ACTIONS = (
    "read",  # whole-file read (Read without a range, cat, less, bat)
    "ranged_read",  # Read with a range, head, tail, sed -n a,bp, awk 'NR>=..'
    "search",  # Grep tool, grep, rg, git grep, ag
    "edit",  # Edit, Write, MultiEdit, NotebookEdit, apply_patch, create
    "graph",  # ananke context outline|symbol|callers|literal|... (shell or tool server)
    "miss",  # ananke context miss ...
    "other",
)
# Decision.mode
MODES = ("deny", "advise", "off")

BUDGET_SECONDS = 0.120  # §3.1: the guard aborts its own work at 120 ms and allows
_deadline: float | None = (
    None  # set by :func:`arm` (the console script); a library call has no deadline
)
NAMES_FILE = Path(".ananke") / "context" / "names.txt"
MAX_READ_BYTES = (
    8 * 1024 * 1024
)  # a bigger "source" file is not counted line by line: it is allowed
_LAST = "\x1flast-refusal\x1f"  # unlock-row prefix that remembers an agent's last refusal (never a real target)
_SEP = "\x1f"
_DEFINITION = re.compile(
    r"^[ \t]*(?:export[ \t]+)?(?:pub(?:\([^)]*\))?[ \t]+)?(?:async[ \t]+)?"
    r"(?:def|class|function|fn|func|interface|struct|enum|trait|impl|type)[ \t]+([A-Za-z_][A-Za-z0-9_]*)",
    re.MULTILINE,
)
_NAME_PATTERN = re.compile(r"(?:(?:async\s+)?def\s+|class\s+)?([A-Za-z_][A-Za-z0-9_]*)(?:\\?\()?")
_CONSTANT = re.compile(r"[A-Z][A-Z0-9_]*")
_DURATION = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*([smhd]?)\s*$")


class GuardTimeout(RuntimeError):
    """The guard passed its own time budget; the caller allows."""


@dataclass(frozen=True)
class GuardEvent:
    """One hook call, normalised across clients."""

    client: str  # claude-code, codex, copilot, kiro, cursor
    tool: str  # the client's tool name as sent ("Read", "Bash", "mcp__ananke__...")
    action: str  # one of ACTIONS
    cwd: str  # where the client runs; the worktree is found from the target first, then from here
    session: str = ""
    agent: str = ""
    path: str | None = None  # target file as given (made repository-relative by decide)
    pattern: str | None = None  # search pattern
    command: str | None = None  # the shell command line, for shell tools
    graph_command: str | None = None  # "outline", "symbol", ... for action "graph"
    target: str | None = None  # ``--target`` of a miss
    raw: Mapping[str, Any] = field(default_factory=dict)  # the client's payload, never stored


@dataclass(frozen=True)
class Decision:
    """What the guard answers. ``message`` is the exact refusal text of §3.1, or a hint on an allow."""

    allow: bool
    message: str = ""
    count: str = ""  # ledger event, e.g. "graph_call", "read_refused", "hook_failure"
    count_name: str = ""  # ledger name, e.g. the graph command or the tool
    mode: str = "deny"  # MODES: in "advise" a refusal is recorded and shown but ``allow`` is True


ALLOW = Decision(True)


# ── small helpers, shared with ananke.plexus.usage ──────────────────────────────────────────────


def find_root(start: str | os.PathLike[str]) -> Path | None:
    """The top folder of the git worktree holding ``start`` (a file or folder, which need not exist)."""
    here = Path(os.path.abspath(start))
    while not here.exists() and here != here.parent:
        here = here.parent
    if here.is_file():
        here = here.parent
    for folder in (here, *here.parents):
        if (folder / ".git").exists():
            return folder
    return None


def worktree_id(root: Path) -> str:
    """A short id for the ledger, not a path: ``main`` for the main worktree, else git's own worktree name."""
    marker = root / ".git"
    if marker.is_dir():
        return "main"
    try:
        first = marker.read_text(encoding="utf-8").splitlines()[0]
    except (OSError, IndexError, UnicodeDecodeError):
        return "unknown"
    return os.path.basename(first.removeprefix("gitdir:").strip().rstrip("/\\")) or "unknown"


def actor_key(session: str, agent: str) -> str:
    """The ``outlined`` table's session key: the session for the main agent, ``session<US>agent`` for a subagent."""
    return f"{session}{_SEP}{agent}" if agent else session


def outline_tokens(rel: str, text: str) -> int:
    """About what ``ananke context outline`` of this file costs, estimated from its definition lines alone."""
    names = _DEFINITION.findall(text)
    lines = text.count("\n") + 1
    header = f"{rel} (about {(len(text) + 3) // 4} tokens to read)\n"
    rows = sum(len(f"{lines}-{lines} function {name}\n") for name in names)
    return (len(header) + rows + 3) // 4


def clock_text(timestamp: float) -> str:
    """``HH:MM`` in local time, as the claim refusal shows a lease end."""
    return time.strftime("%H:%M", time.localtime(timestamp))


def seconds(text: str, default: float) -> float:
    """``"4h"``, ``"30m"``, ``"90s"``, ``"1d"`` or a bare number of seconds."""
    found = _DURATION.match(text or "")
    if not found:
        return default
    return float(found.group(1)) * {"": 1, "s": 1, "m": 60, "h": 3600, "d": 86400}[found.group(2)]


def symbol_name(pattern: str | None) -> str | None:
    """The bare name a search pattern looks for, when it is only a name (optionally ``def``/``class`` or ``(``)."""
    if not pattern:
        return None
    text = pattern.strip()
    for marker in (r"\b", r"\<", r"\>"):
        text = text.replace(marker, "")
    text = text.replace(r"\s+", " ").replace(r"\s*", " ").strip()
    found = _NAME_PATTERN.fullmatch(text)
    return found.group(1) if found else None


def arm(started: float, budget: float = BUDGET_SECONDS) -> None:
    """Give this process a deadline ``budget`` seconds after ``started`` (a ``time.monotonic()`` value)."""
    global _deadline
    _deadline = started + budget


def disarm() -> None:
    global _deadline
    _deadline = None


def check_budget() -> None:
    if _deadline is not None and time.monotonic() > _deadline:
        raise GuardTimeout("guard time budget passed")


# ── the decision ────────────────────────────────────────────────────────────────────────────────


def decide(event: GuardEvent) -> Decision:
    """Apply the decision order of §3.1. Never raises to the caller's harm: the caller allows on any exception."""
    cwd = Path(os.path.abspath(event.cwd or os.getcwd()))
    path = _absolute(cwd, event.path)
    target_path: Path | None = None
    if event.action == "miss" and event.target and _looks_like_path(event.target, path or cwd):
        target_path = _absolute(path or cwd, event.target)
    root = find_root(target_path or path or cwd)
    if root is None:
        return ALLOW
    from ananke.plexus.guard.settings import load

    settings = load(root)
    if settings.enforce == "off":
        return ALLOW
    rel = _relative(root, path)
    if rel is not None and any(fnmatch.fnmatchcase(rel, glob) for glob in settings.exempt):
        return ALLOW
    check_budget()
    run = _Run(event, root, cwd, settings)
    if event.action == "graph":
        return run.graph(rel)
    if event.action == "miss":
        return run.miss(_relative(root, target_path) if target_path else event.target)
    if event.action not in ("read", "ranged_read", "search", "edit"):
        return ALLOW
    if not (root / NAMES_FILE).is_file():
        return ALLOW  # the graph was never built here: nothing to send the agent to
    if event.action == "ranged_read":
        return run.count(Decision(True, "", "ranged_read", event.tool), rel)
    if event.action == "read":
        return run.read(rel, path)
    if event.action == "search":
        return run.search()
    return run.edit(rel)


def _absolute(base: Path, given: str | None) -> Path | None:
    if not given:
        return None
    return Path(os.path.normpath(os.path.join(base, os.path.expanduser(given))))


def _relative(root: Path, path: Path | None) -> str | None:
    if path is None:
        return None
    try:
        rel = Path(os.path.realpath(path)).relative_to(os.path.realpath(root))
    except ValueError:
        return None
    text = rel.as_posix()
    return None if text in ("", ".") else text


def _looks_like_path(target: str, base: Path) -> bool:
    if "/" in target or os.sep in target or target.startswith("."):
        return True
    return os.path.isfile(os.path.join(base, target))


class _Run:
    """One decision with its worktree, settings and (lazily) its board."""

    def __init__(self, event: GuardEvent, root: Path, cwd: Path, settings: Any) -> None:
        self.event = event
        self.root = root
        self.settings = settings
        self.session = event.session
        self.agent = event.agent
        self.now = time.time()
        self._board: Any = None
        self._opened = False
        here = os.path.realpath(cwd)
        self.suffix = (
            "" if here == os.path.realpath(root) else f" --project {shlex.quote(str(root))}"
        )

    # board access (fails open: no board means no state, and every check below then allows)

    @property
    def board(self) -> Any:
        if not self._opened:
            self._opened = True
            try:
                from ananke.plexus.board.store import Board

                self._board = Board.open(self.root, create=True)
                if self._board is not None:
                    # a hook must not wait 2 s behind another writer; past this the write is skipped
                    self._board._conn.execute("PRAGMA busy_timeout = 100")
            except Exception:
                self._board = None
            check_budget()
        return self._board

    def close(self) -> None:
        if self._board is not None:
            self._board.close()

    def count(self, decision: Decision, path: str | None = None) -> Decision:
        if decision.count and self.board is not None:
            with suppress(Exception):  # fails open: a busy board loses one write
                self.board.count(
                    day=time.strftime("%Y-%m-%d", time.localtime(self.now)),
                    session=self.session,
                    agent=self.agent,
                    worktree=worktree_id(self.root),
                    event=decision.count,
                    name=decision.count_name,
                    path=path,
                )
        self._renew()
        self.close()
        return decision

    def _renew(self) -> None:
        board = self.board
        if board is None:
            return
        with suppress(Exception):  # fails open: a busy board loses one write
            task = board.task_for_worktree(os.path.realpath(self.root))
            if task is not None:
                lease = seconds(self.settings.claim_lease, 4 * 3600)
                board.renew(task_id=task["task_id"], lease_seconds=lease, now=self.now)

    def _refuse(self, message: str, event: str, target: str, path: str | None = None) -> Decision:
        if self.settings.enforce == "advise":
            return self.count(
                Decision(
                    True, message, event.replace("_refused", "_advised"), self.event.tool, "advise"
                ),
                path,
            )
        if self.board is not None:
            with suppress(Exception):  # fails open: a busy board loses one write
                self.board.add_unlock(
                    session=self.session, agent=self.agent, target=_LAST + target, until=self.now
                )
        return self.count(Decision(False, message, event, self.event.tool, "deny"), path)

    def _unlocked(self, target: str) -> bool:
        board = self.board
        return board is not None and bool(
            board.unlocked(self.session, target, agent=self.agent, now=self.now)
        )

    # the steps of §3.1

    def graph(self, rel: str | None) -> Decision:
        command = self.event.graph_command or ""
        if command == "outline" and rel is not None and self.board is not None:
            with suppress(Exception):  # fails open: a busy board loses one write
                self.board.mark_outlined(actor_key(self.session, self.agent), rel, now=self.now)
        return self.count(Decision(True, "", "graph_call", command))

    def miss(self, target: str | None) -> Decision:
        name = "target"
        if target is None:
            name = "last_refusal"
            target = self._last_refusal()
        elif not ("/" in target or "." in target):
            target = symbol_name(target) or target
        if target is not None and self.board is not None:
            with suppress(Exception):  # fails open: a busy board loses one write
                self.board.add_unlock(
                    session=self.session, agent=self.agent, target=target, now=self.now
                )
        return self.count(Decision(True, "", "miss", name))

    def _last_refusal(self) -> str | None:
        board = self.board
        if board is None:
            return None
        row = board._conn.execute(
            "SELECT target FROM unlocks WHERE session = ? AND agent = ? AND substr(target, 1, ?) = ? "
            "ORDER BY until DESC LIMIT 1",
            (self.session, self.agent, len(_LAST), _LAST),
        ).fetchone()
        return str(row[0])[len(_LAST) :] if row else None

    def read(self, rel: str | None, path: Path | None) -> Decision:
        tool = self.event.tool
        allowed = Decision(True, "", "read_allowed", tool)
        if rel is None or path is None or not rel.endswith(self.settings.source_suffixes):
            return self.count(allowed, rel)
        try:
            if not path.is_file() or path.stat().st_size > MAX_READ_BYTES:
                return self.count(allowed, rel)
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return self.count(allowed, rel)
        lines = text.count("\n") + (0 if text.endswith("\n") or not text else 1)
        if lines <= self.settings.read_limit or not _DEFINITION.search(text):
            return self.count(allowed, rel)  # small, or nothing an outline could show
        if self.board is None:
            return allowed
        if self.board.outlined(actor_key(self.session, self.agent), rel):
            return self.count(Decision(True, "", "read_after_outline", tool), rel)
        if self._unlocked(rel):
            return self.count(Decision(True, "", "read_unlocked", tool), rel)
        check_budget()
        message = (
            f"ananke: {rel} has {lines} lines. Run `ananke context outline {rel}{self.suffix}` first "
            f"(about {outline_tokens(rel, text)} tokens instead of {(len(text) + 3) // 4}), then read the lines you "
            "need with a range.\n"
            f'If the outline does not help: ananke context miss "<what you need>" --target {rel}{self.suffix}'
            "   — then read it."
        )
        return self._refuse(message, "read_refused", rel, rel)

    def search(self) -> Decision:
        tool = self.event.tool
        name = symbol_name(self.event.pattern)
        text_search = Decision(True, "", "text_search", tool)
        if name is None:
            return self.count(text_search)
        try:
            with (self.root / NAMES_FILE).open(encoding="utf-8", errors="replace") as handle:
                known = any(line.rstrip("\n") == name for line in handle)
        except OSError:
            known = False
        if not known:
            return self.count(text_search)
        if self.board is None:
            return text_search
        if self._unlocked(name):
            return self.count(Decision(True, "", "search_unlocked", tool))
        miss = f'If that does not answer: ananke context miss "<your question>" --target {name}{self.suffix}   — then search.'
        if _CONSTANT.fullmatch(name) and any(ch.isalpha() for ch in name):
            message = (
                f"ananke: {name} is a constant here. Run `ananke context constant {name}{self.suffix}` (where it is "
                f"defined, its members and who uses it).\n{miss}"
            )
        else:
            message = (
                f"ananke: {name} is a symbol here. Run `ananke context callers {name}{self.suffix}` (who uses it) or "
                f"`ananke context symbol {name}{self.suffix}` (its source).\n{miss}"
            )
        return self._refuse(message, "search_refused", name)

    def edit(self, rel: str | None) -> Decision:
        tool = self.event.tool
        allowed = Decision(True, "", "edit", tool)
        paths = [rel] if rel else []
        if self.event.command and "*** " in self.event.command:
            from ananke.plexus.guard.shell import patch_paths

            for given in patch_paths(self.event.command):
                found = _relative(self.root, _absolute(Path(self.event.cwd or "."), given))
                if found and found not in paths:
                    paths.append(found)
        board = self.board
        if not paths or board is None:
            return self.count(allowed, rel)
        task = board.task_for_worktree(os.path.realpath(self.root))
        if task is None:
            return self.count(allowed, rel)
        mine = task["task_id"]
        owned = [c.path for c in board.claims(task_id=mine, now=self.now)]
        for path in paths:
            if path in owned:
                continue
            holder = board.holder(path, now=self.now)
            if holder is not None and holder.task_id != mine:
                listed = ", ".join(owned[:5]) + (", ..." if len(owned) > 5 else "")
                message = (
                    f"ananke: {path} is claimed by {holder.task_id} (worktree {holder.worktree or 'unknown'}, until "
                    f"{clock_text(holder.lease_until)}). Your task {mine} owns: {listed}\n"
                    f"Ask the coordinator to hand it over, or plan the change for after {holder.task_id}."
                )
            else:
                message = (
                    f"ananke: {path} is not in {mine}'s claim. If it belongs to this task: ananke work claim {mine} "
                    f"--add {path}{self.suffix}   — then edit."
                )
            return self._refuse(message, "edit_refused", path, path)
        return self.count(allowed, rel)
