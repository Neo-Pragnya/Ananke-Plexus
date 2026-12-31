"""The guard's decision (docs/reference/graph-first.md §3.1). Standard library only.

Frozen in wave 0: :class:`GuardEvent`, :class:`Decision`, :func:`decide`.

How the decision is reached:

- **The repository is found from the target**, not only from the session's folder: the file read or edited, the
  folder searched, the ``--project`` of an ``ananke`` command, else the event's ``cwd``. Outside a git worktree the
  answer is allow and nothing is written.
- Reads, searches and edits are only guarded in a worktree where Ananke is **switched on** (:func:`switched_on`):
  ``context enable`` recorded state for this repository, or the graph has been built in this worktree
  (``.ananke/context/names.txt``), or the settings name an ``enforce`` mode. Anywhere else every such decision is
  allow, with no board created and nothing written. Graph commands and misses are counted (and mark/unlock) in any
  git worktree, so the first ``outline`` in a repository already counts.
- Switched on but no graph here yet (a new worktree): a whole read over the limit is refused as usual (its outline
  builds the graph); a search for a bare name is refused once per agent with the command that builds the graph;
  the claim check of an edit never depends on the graph.
- **Per session and agent.** Unlocks, last refusals and outline marks are keyed by the hook's session id and, for a
  subagent, its agent id. With no agent id the event belongs to the session's main agent (agent ``""``): what a
  subagent unlocked or outlined does not count for the main agent, nor the reverse.
- Refusal texts are those of §3.1, byte for byte, when the session runs in the worktree's top folder. When it runs
  anywhere else, every command named in the text gets ``--project <worktree>`` so it works from there.
- It never builds or loads the graph. It reads ``names.txt``, the settings, the target file (to count lines) and the
  board, and stops its own work at 120 ms from process start (the caller then allows).
"""

from __future__ import annotations

import fnmatch
import glob
import os
import re
import shlex
import time
from collections.abc import Mapping
from contextlib import suppress
from pathlib import Path

from ananke.plexus.records import fresh, record

TYPE_CHECKING = False  # true for a type checker (see ananke.plexus.records)
if TYPE_CHECKING:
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
    "diff",  # git diff, git show with a patch (and nothing else on the line the guard judges)
    "other",
)
# Decision.mode
MODES = ("deny", "advise", "off")

HOOK_BUSY_TIMEOUT_MS = (
    100  # a hook never waits long behind another writer; past this one count is lost
)
# §3.1: the guard stops and allows when its own CPU time (this process, user + system, from the guard package's
# import) passes BUDGET_SECONDS, or when WALL_CAP_SECONDS of wall time pass. Waiting for a busy core is not the
# guard's work; the wall cap still ends a hung disk or lock in an allow, well inside a hook entry's own 10 s timeout.
# Both are constants: no setting or environment variable loosens them.
BUDGET_SECONDS = 0.120
WALL_CAP_SECONDS = 1.5
_deadline: tuple[float, float] | None = (
    None  # (CPU deadline, wall deadline), set by :func:`arm`; a library call has no deadline
)
_alarm: Any = None  # the SIGALRM handler :func:`arm` replaced, while its wall-cap timer is set
NAMES_FILE = Path(".ananke") / "context" / "names.txt"
GRAPH_NEEDED = (
    "graph_needed"  # ledger event: this agent was told once that the worktree has no graph yet
)
# A worktree's first graph build, measured on a 600-file repository: about 1.4 s when another worktree of the
# repository has built one (the shared cache), 5-7 s when none has.
BUILD_TIME = "1-2 s if another worktree of this repository has built one, otherwise several seconds"
MAX_SCAN_ENTRIES = 2000  # a searched folder bigger than this is taken to hold source
MAX_READ_BYTES = (
    8 * 1024 * 1024
)  # a bigger "source" file is not counted line by line: it is allowed
_DEFINITION = re.compile(
    r"^[ \t]*(?:export[ \t]+)?(?:pub(?:\([^)]*\))?[ \t]+)?(?:async[ \t]+)?"
    r"(?:def|class|function|fn|func|interface|struct|enum|trait|impl|type)[ \t]+([A-Za-z_][A-Za-z0-9_]*)",
    re.MULTILINE,
)
_NAME_PATTERN = re.compile(r"(?:(?:async\s+)?def\s+|class\s+)?([A-Za-z_][A-Za-z0-9_]*)(?:\\?\()?")
_CONSTANT = re.compile(r"[A-Z][A-Z0-9_]*")
_DURATION = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*([smhd]?)\s*$")


# A label an agent gives itself, so the ledger can be read per agent. A label only: no decision looks at it.
AGENT_VARIABLE = "ANANKE_AGENT"
_LABEL = re.compile(r"[A-Za-z0-9._-]{1,80}")
_LABEL_GIVEN = re.compile(
    rf"(?:^|[\s;&|(]){AGENT_VARIABLE}=(['\"]?)([A-Za-z0-9._-]{{1,80}})\1(?=$|[\s;&|)])"
)


def agent_label(text: str | None) -> str:
    """``text`` when it is a label (letters, digits, ``- _ .``, at most 80), else ``""``."""
    given = (text or "").strip()
    return given if _LABEL.fullmatch(given) else ""


class GuardTimeout(RuntimeError):
    """The guard passed its own time budget; the caller allows."""


@record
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
    span: int | None = (
        None  # lines a shell range asks for (``head -n N``), when known; wider than the limit = whole
    )
    raw: Mapping[str, Any] = fresh(dict)  # the client's payload, never stored
    more_paths: tuple[str, ...] = ()  # a shell search's other folders or files, after ``path``
    filters: tuple[str, ...] = ()  # a search's include filters: globs, or ``type:NAME``
    piped_read: bool = (
        False  # a shell search of the whole file ``path`` through a pipe (``cat F | grep``)
    )
    lines: tuple[int, int | None] | None = None  # a ranged read's first and last line, when known
    asked: tuple[str, ...] = ()  # a graph command's names or files
    file: str | None = None  # a graph command's ``--path``
    commit: str = ""  # a graph command's ``--rev``
    slice: str = ""  # of a long definition: ``symbol``'s ``--part N`` or ``--from LINE``
    pair: tuple[str, str] | None = None  # ``changed``: --base and --head ("": the working tree)
    diff: tuple[str, ...] | None = None  # a text diff the line shows (``shell.ShellAction.diff``)


@record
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


# A bare-name search (graph-first.md §3.1, "Bare-name searches"): the CLOSED list of forms one alternative may take,
# after ``\b``, ``\<``, ``\>``, a leading ``^`` and a trailing ``$`` are dropped and whitespace classes (``\s*``,
# ``\s+``, ``[[:space:]]*``, `` *``) read as one space: an optional keyword (_KEYWORDS), an optional receiver
# (``self.``, ``cls.``, ``this.``, ``.``, the dot escaped or not), the name, an optional call ``(`` or ``\(``.
_KEYWORDS = ("async def", "def", "class", "fn", "func", "function", "import")
_BARE = re.compile(
    rf"(?:(?:{'|'.join(_KEYWORDS)}) )?(?:(?:self|cls|this)?\\?\.)?([A-Za-z_][A-Za-z0-9_]*) ?(?:\\?\()?"
)
_SPACE = re.compile(r"\\s[*+]?|\[\[:space:\]\][*+]?| [*+]")


def _bare(text: str) -> str | None:
    for marker in (r"\b", r"\<", r"\>"):
        text = text.replace(marker, "")
    text = text.strip().removeprefix("^").removesuffix("$")
    text = " ".join(_SPACE.sub(" ", text).split())
    found = _BARE.fullmatch(text)
    return found.group(1) if found else None


def _alternatives(text: str) -> list[str]:
    """``A|B`` (also ``A\\|B``), or ``PRE(A|B)POST`` (also ``(?:``, ``\\(…\\)``) as ``[PRE A POST, PRE B POST]``.
    ``|`` is read as alternation in every searcher (in a basic grep it is a literal bar: stated in the docs)."""
    flat = text.replace("\\|", "|")
    if "|" not in flat:
        return [text]
    start = flat.find("(")
    end = flat.find(")", start + 1)
    if start != -1 and end != -1:
        pre, inner, post = flat[:start], flat[start + 1 : end], flat[end + 1 :]
        inner = inner.removeprefix("?:").removesuffix("\\")
        if "|" in inner and "|" not in pre + post:
            return [pre.removesuffix("\\") + alt + post for alt in inner.split("|")]
    return flat.split("|")


def _builtin_lines(name: str, suffix: str) -> str:
    """One line each when a refused name is also a Python builtin or a callable of the file-operation table
    (graph-first.md §3.1); "" otherwise, or when the table cannot be read (the refusal stays as it was)."""
    try:
        from ananke.plexus.filewords import BUILTIN_NAMES, FILE_WORDS
    except Exception:  # fails open: the refusal keeps its other lines
        return ""
    lines = ""
    if name in BUILTIN_NAMES:
        lines += (
            f"{name} is also a Python builtin: `ananke context callers {name}{suffix}` lists its calls by scope, "
            "then the project's definitions.\n"
        )
    if name in FILE_WORDS:
        lines += (
            "Every file operation (open, create, remove, rename, chmod, truncate): "
            f"`ananke context fileops{suffix}` (a PATH after it narrows).\n"
        )
    return lines


def _inherits_line(name: str, pattern: str | None, suffix: str) -> str:
    """The ``inherits`` form for a refused search written as ``class NAME``, ``def NAME`` or ``.NAME``; "" for any
    other form (whose refusal text stays exactly as it was). Only the message changes, never the decision."""
    text = " ".join(_SPACE.sub(" ", (pattern or "").replace("\\.", ".")).split())
    if re.search(rf"(?:\bdef |\.){re.escape(name)}\b", text):
        return f"Every class that defines {name} and what each overrides: `ananke context inherits .{name}{suffix}`.\n"
    if re.search(rf"\bclass {re.escape(name)}\b", text):
        return f"Its bases, subclasses and overrides: `ananke context inherits {name}{suffix}`.\n"
    return ""


def _call_lines(name: str, pattern: str | None, suffix: str) -> str:
    """For a refused search written as a call, ``NAME(`` (not ``def NAME(``): the ``calls`` and ``flow`` forms;
    "" for any other form (whose refusal text stays exactly as it was). Only the message changes."""
    text = " ".join(
        _SPACE.sub(" ", (pattern or "").replace("\\(", "(").replace("\\.", ".")).split()
    )
    if not re.search(rf"\b{re.escape(name)} ?\(", text) or re.search(
        rf"\b(?:def|class|fn|func|function) {re.escape(name)}\b", text
    ):
        return ""
    return (
        f"Which functions call it, yes or no each: `ananke context calls --from A,B --to {name}{suffix}` "
        "(or --from-class C, --from-file F).\n"
        f"Where its result goes at each call: `ananke context flow {name} --returns{suffix}`; where a parameter's "
        f"value comes from: `ananke context flow {name}.PARAM{suffix}`.\n"
    )


def _asks_context(raw: Mapping[str, Any]) -> bool:
    """Whether a search asks for the lines around each match (``-A``/``-B``/``-C``): after a constant's name, those
    are its entries."""
    data = raw.get("tool_input", raw)
    if not isinstance(data, Mapping):
        return False
    if any(data.get(k) for k in ("-A", "-B", "-C", "context")):
        return True
    command = data.get("command")
    return isinstance(command, str) and bool(_CONTEXT_FLAG.search(command))


_CONTEXT_FLAG = re.compile(r"(?:^|\s)(?:-[ABC] ?[1-9]|--(?:after-|before-)?context[= ]?[1-9])")


def symbol_names(pattern: str | None) -> tuple[str, ...] | None:
    """The names a search looks for when every one of its patterns (one per line: several ``-e``) and every
    alternative in them is a bare-name form; ``None`` when any part is something else (prose, a wider regex)."""
    if not pattern or not pattern.strip():
        return None
    names: list[str] = []
    for part in pattern.split("\n"):
        for alt in _alternatives(part.strip()):
            name = _bare(alt)
            if name is None:
                return None
            names.append(name)
    return tuple(dict.fromkeys(names))


# A search filter (``--include``, ``-g``, ``--glob``, ``-t``/``--type``, the Grep tool's ``glob``/``type``) that
# keeps a search to documents. A CLOSED rule: a glob ``[DIR/]*.EXT`` or ``[DIR/]NAME.EXT`` (no braces or other
# wildcards in the last part) whose ``.EXT`` is not a source suffix, or a type named in _DOC_TYPES.
_DOC_TYPES = {"md": ".md", "markdown": ".md", "txt": ".txt", "rst": ".rst", "adoc": ".adoc", "asciidoc": ".adoc",
              "org": ".org", "tex": ".tex"}  # fmt: skip
_DOC_GLOB = re.compile(r"(?:\*|[A-Za-z0-9_\-]+)(\.[A-Za-z0-9]+)")


def documents_only(filters: tuple[str, ...], suffixes: tuple[str, ...]) -> bool:
    """True when a search has include filters and every one of them keeps it to non-source files."""
    if not filters:
        return False
    for item in filters:
        if item.startswith("type:"):
            suffix = _DOC_TYPES.get(item[5:])
        else:
            found = _DOC_GLOB.fullmatch(item.rsplit("/", 1)[-1])
            suffix = found.group(1) if found else None
        if suffix is None or suffix in suffixes:
            return False
    return True


def _on_alarm(signum: int, frame: Any) -> None:
    if _deadline is not None:  # disarmed in the meantime: nothing to stop
        raise GuardTimeout("guard wall-clock cap passed")


def arm(started: float, started_cpu: float | None = None) -> None:
    """Give this process its deadlines: :data:`BUDGET_SECONDS` of CPU time after ``started_cpu`` (a
    ``time.process_time()`` value, default now) and :data:`WALL_CAP_SECONDS` of wall time after ``started`` (a
    ``time.monotonic()`` value). :func:`check_budget` checks both; on the main thread of a POSIX process a timer
    also raises :class:`GuardTimeout` at the wall cap inside a wait (a sleep, a read), not only at a check."""
    global _deadline, _alarm
    disarm()
    cpu = time.process_time() if started_cpu is None else started_cpu
    _deadline = (cpu + BUDGET_SECONDS, started + WALL_CAP_SECONDS)
    left = _deadline[1] - time.monotonic()
    try:
        import signal

        previous = signal.signal(signal.SIGALRM, _on_alarm)  # ValueError off the main thread
        _alarm = previous if previous is not None else signal.SIG_DFL
        signal.setitimer(signal.ITIMER_REAL, max(left, 0.001))
    except (ImportError, AttributeError, ValueError, OSError):
        pass  # no timer here (Windows, a thread): the checks alone bound the guard's work


def disarm() -> None:
    global _deadline, _alarm
    _deadline = None
    if _alarm is not None:
        import signal

        previous, _alarm = _alarm, None
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, previous)


def check_budget() -> None:
    if _deadline is None:
        return
    if time.process_time() > _deadline[0]:
        raise GuardTimeout("guard CPU budget passed")
    if time.monotonic() > _deadline[1]:
        raise GuardTimeout("guard wall-clock cap passed")


# ── the decision ────────────────────────────────────────────────────────────────────────────────


def decide(event: GuardEvent) -> Decision:
    """Apply the decision order of §3.1. Never raises to the caller's harm: the caller allows on any exception."""
    cwd = Path(os.path.abspath(event.cwd or os.getcwd()))
    if event.diff is not None:
        shown = _text_diff(event, cwd)
        if event.action == "diff" or not shown.allow:
            return shown  # else the rest of the line (a read, a search, an edit) is judged as without the diff
    path = _absolute(cwd, event.path)
    if event.action == "edit" and event.more_paths:
        # a write through a shell variable: the first file it may be that lies in the repository of the session
        here = find_root(cwd)
        given = [p for p in (path, *(_absolute(cwd, m) for m in event.more_paths)) if p is not None]
        path = next((p for p in given if here is not None and find_root(p) == here), path)
    target_path: Path | None = None
    if event.action == "miss" and event.target and _looks_like_path(event.target, path or cwd):
        target_path = _absolute(path or cwd, event.target)
    export: Any = None
    if event.action in ("read", "ranged_read", "search"):
        from ananke.plexus.guard.reads import find_export

        export = find_export(path or cwd)
    root = export.repository if export is not None else find_root(target_path or path or cwd)
    if root is None:
        return ALLOW
    from ananke.plexus.guard.settings import load

    settings = load(root)
    if settings.enforce == "off":
        return ALLOW
    rel = _relative(root if export is None else export.folder, path)
    if rel is not None and any(fnmatch.fnmatchcase(rel, glob) for glob in settings.exempt):
        return ALLOW
    check_budget()
    run = _Run(event, root, cwd, settings, export.commit if export is not None else "")
    try:
        return _decide(run, rel, path, target_path)
    except BaseException:
        # a board left open would keep the next connection (the one that counts this failure) waiting
        with suppress(Exception):
            run.close()
        raise


def _text_diff(event: GuardEvent, cwd: Path) -> Decision:
    """The answer to a text diff of source (step 6 of §3.1); ``ALLOW``, not counted, when it shows no source."""
    from ananke.plexus.guard.reads import text_diff
    from ananke.plexus.guard.settings import load

    where, command, shown, *args = event.diff or ("", "", "")
    folder = _absolute(cwd, where) if where else cwd
    root = find_root(folder) if folder is not None and folder.is_dir() else None
    if folder is None or root is None:
        return ALLOW
    settings = load(root)
    if settings.enforce == "off" or switched_on(root, settings) is None:
        return ALLOW
    found = text_diff(folder, command, tuple(args), tuple(settings.source_suffixes))
    check_budget()
    if found is None or not found.lines:
        return ALLOW
    run = _Run(event, root, cwd, settings)
    try:
        return run.text_diff(found, int(shown) if shown else None)
    except BaseException:
        with suppress(Exception):
            run.close()
        raise


def _decide(run: _Run, rel: str | None, path: Path | None, target_path: Path | None) -> Decision:
    event, root, settings = run.event, run.root, run.settings
    if event.action == "graph":
        return run.graph(rel)
    if event.action == "miss":
        return run.miss(_relative(root, target_path) if target_path else event.target)
    if event.action not in ("read", "ranged_read", "search", "edit"):
        if run.given and switched_on(root, settings) is not None:  # export ANANKE_AGENT=NAME, alone
            return run.named()
        return ALLOW
    why = switched_on(root, settings)
    if why is None:
        return ALLOW  # Ananke is not switched on here: nothing is refused, nothing is written
    if event.action == "ranged_read" and not whole_range(event, settings):
        return run.ranged(rel, path, graph=why == "graph")
    if event.action in ("read", "ranged_read"):
        return run.read(rel, path)
    if event.action == "search":
        return run.search() if why == "graph" else run.search_without_graph()
    return run.edit(rel)


def switched_on(root: Path, settings: Any) -> str | None:
    """Why reads, searches and edits are guarded in the worktree ``root``, or ``None`` when they are not.

    ``"graph"``: the graph was built here (``names.txt``); ``"settings"``: ``enforce`` is named in
    ``pyproject.toml`` or ``.ananke/config.toml``; ``"enable"``: ``ananke context enable`` recorded state for this
    worktree or another worktree of the repository. Enable state that is there but cannot be read is not "on": it
    is counted as a hook failure on a board that already exists (none is created for it).
    """
    if (root / NAMES_FILE).is_file():
        return "graph"
    if settings.explicit:
        return "settings"
    from ananke.plexus.context_enable import enable_status

    status = enable_status(root)
    if status == "on":
        return "enable"
    if status == "unknown":
        _count_unreadable_state(root)
    return None


def _count_unreadable_state(root: Path) -> None:
    with suppress(Exception):  # fails open: nothing to record it in is no reason to stop
        from ananke.plexus.board.store import Board

        board = Board.open(root, create=False, busy_timeout_ms=HOOK_BUSY_TIMEOUT_MS)
        if board is None:
            return
        with board:
            board.count(day=time.strftime("%Y-%m-%d"), session="", agent="", worktree=worktree_id(root),
                        event="hook_failure", name="EnableStateUnreadable")  # fmt: skip


def whole_range(event: GuardEvent, settings: Any) -> bool:
    """A ranged read wider than the read limit (``head -n 5000``) reads the whole file as far as the rule goes."""
    return event.span is not None and event.span > settings.read_limit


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

    def __init__(
        self, event: GuardEvent, root: Path, cwd: Path, settings: Any, export: str = ""
    ) -> None:
        self.event = event
        self.root = root
        self.settings = settings
        self.session = event.session
        self.agent = event.agent
        self.now = time.time()
        self._board: Any = None
        self._opened = False
        found = _LABEL_GIVEN.search(event.command) if event.command else None
        self.given = found.group(2) if found else ""  # ANANKE_AGENT=NAME in the shell line
        self._label: str | None = None
        self.board_error: str | None = None  # why a board that is there could not be opened
        here = os.path.realpath(cwd)
        self.project = (
            "" if here == os.path.realpath(root) else f" --project {shlex.quote(str(root))}"
        )
        self.export = export  # the commit of the export the path lies in, else ""
        self.suffix = (f" --rev {export[:12]}" if export else "") + self.project

    # board access (fails open: no board means no state, and every check below then allows)

    @property
    def board(self) -> Any:
        if not self._opened:
            self._opened = True
            try:
                from ananke.plexus.board.store import Board

                self._board = Board.open(
                    self.root, create=True, busy_timeout_ms=HOOK_BUSY_TIMEOUT_MS
                )
            except Exception as exc:  # fails open: no board, no state, and every check allows
                self._board = None
                self.board_error = f"{type(exc).__name__}: {exc}"
            check_budget()
        return self._board

    def close(self) -> None:
        if self._board is not None:
            self._board.close()

    @property
    def label(self) -> str:
        """Who the ledger counts this for: the label given in this line, the one given in an earlier line of the
        same agent, the hook's own ``ANANKE_AGENT``, or the client's agent id. Marks, unlocks and refusals keep the
        client's id: the label decides nothing."""
        if self._label is None:
            known, ids = "", bool(self.session or self.agent)
            with suppress(Exception):  # fails open: the agent id then
                known = self.board.label(self.session, self.agent) if ids else ""
                if ids and self.given and self.given != known:
                    self.board.set_label(self.session, self.agent, self.given)
            self._label = (
                self.given or known or agent_label(os.environ.get(AGENT_VARIABLE)) or self.agent
            )
        return self._label

    def named(self) -> Decision:
        if self.board is not None and self.label:
            self.close()
        return ALLOW

    def _add(self, event: str, name: str, path: str | None) -> None:
        if self.board is not None:
            with suppress(Exception):  # fails open: a busy board loses one write
                self.board.count(
                    day=time.strftime("%Y-%m-%d", time.localtime(self.now)),
                    session=self.session,
                    agent=self.label,
                    worktree=worktree_id(self.root),
                    event=event,
                    name=name,
                    path=path,
                )

    def count(self, decision: Decision, path: str | None = None) -> Decision:
        if decision.count:
            event, name = decision.count, decision.count_name
            if event in ("graph_call", "miss") and self.event.command is not None:
                # a shell line: the ananke processes it starts count themselves (ananke.plexus.calls)
                event = "graph_line" if event == "graph_call" else "miss_line"
                with suppress(Exception):  # fails open: a busy board loses one write
                    self.board.mark_line(
                        self.session, self.agent, worktree_id(self.root), now=self.now
                    )
            if (
                self.export
            ):  # beside the repository's own counts: export_read or export_search, by result
                kind = "export_search" if "search" in event else "export_read"
                event, name = kind, event
            self._add(event, name, path)
            if decision.allow:
                self._around(event if not self.export else name, path)
        self._renew()
        with suppress(Exception):  # the decision is made: a wait while closing does not undo it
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

    def _refuse(
        self,
        message: str,
        event: str,
        target: str,
        path: str | None = None,
        span: tuple[int, int] = (0, 0),
    ) -> Decision:
        if self.settings.enforce == "advise":
            return self.count(
                Decision(
                    True, message, event.replace("_refused", "_advised"), self.event.tool, "advise"
                ),
                path,
            )
        if self.board is not None:
            with suppress(Exception):  # fails open: a busy board loses one write
                self.board.set_last_refusal(self.session, target, agent=self.agent, now=self.now)
                self.board.open_followup(
                    session=self.session, agent=self.agent, worktree=worktree_id(self.root), target=target,
                    kind=event.replace("_refused", ""), path=path or "", tool=self.event.tool, span=span, now=self.now,
                )  # fmt: skip
        return self.count(Decision(False, message, event, self.event.tool, "deny"), path)

    def _unlocked(self, target: str) -> bool:
        board = self.board
        return board is not None and bool(
            board.unlocked(self.session, target, agent=self.agent, now=self.now)
        )

    # what followed a refusal (``context misses --unrecorded``)

    def _open_refusals(self) -> list[dict[str, Any]]:
        if self.board is None:
            return []
        with suppress(Exception):  # fails open: a list for a report, never the answer
            return list(self.board.followups(session=self.session, agent=self.agent, state="open"))
        return []

    def _settle(self, target: str, state: str, way: str = "") -> None:
        with suppress(Exception):  # fails open: a busy board loses one write
            self.board.settle_followup(
                self.session, self.agent, target, state, way=way, now=self.now
            )

    def _around(self, event: str, path: str | None) -> None:
        """An allowed read, search or diff of something refused before, with no miss: the refusal was worked
        around. A file's outline and a definition's or a change's answer settle theirs; a refused name stays open
        after a graph answer, because searching for it again says the answer did not serve."""
        if event not in ("ranged_read", "read_allowed", "text_search", "text_diff"):
            return
        here = worktree_id(self.root)
        for row in self._open_refusals():
            kind, target = row["kind"], row["target"]
            if row["worktree"] != here:
                continue
            if event == "text_search":
                hit = (
                    kind == "search"
                    and re.search(rf"(?<!\w){re.escape(target)}(?!\w)", self.event.pattern or "")
                    and not self._outside_source()
                )
            elif event == "text_diff":
                hit = kind == "diff" and path == target
            else:
                hit = kind in ("read", "range") and path is not None and row["path"] == path
                if hit and kind == "range" and event == "ranged_read":  # lines of that definition
                    first, last = self.event.lines or (0, 0)
                    hit = first <= row["last"] and (last is None or last >= row["first"])
            if hit:
                self._settle(
                    target, "around", event + (" after a graph answer" if row["way"] else "")
                )
                self._add("worked_around", kind, row["path"] or None)

    # the steps of §3.1

    def _key(self, kind: str, name: str) -> str:
        """The mark of a graph answer: an outline is its bare path, as before; the rest cannot be a path."""
        at = "rev:" if self.export or self.event.commit else ""
        return name if kind == "outline" and not at else f"{at}{kind}:{name}"

    def _answered(self, rel: str | None) -> None:
        """Mark what this graph command answers, and settle the refusals it answers."""
        event, command = self.event, self.event.graph_command or ""
        here = Path(os.path.abspath(event.cwd or os.getcwd()))
        marks: list[str] = []
        asked = event.asked if command != "outline" else ()  # an outline's is a file
        names = {n for a in asked for n in (a, a.rpartition(".")[2]) if n}
        file = rel if command == "outline" else None
        if command == "outline" and event.commit and event.asked:
            file = _relative(
                self.root, _absolute(_absolute(here, event.path) or here, event.asked[0])
            )
        if file:
            marks.append(self._key("outline", file))
        if command == "symbol":
            piece = f" {event.slice}" if event.slice else ""
            marks += [self._key("symbol", n) + piece for n in names]
            if event.file:
                file = os.path.normpath(event.file)
        if command == "changed" and event.pair:
            from ananke.plexus.guard.reads import pair_key

            pair = pair_key(self.root, *event.pair)
            if pair:
                marks.append(f"changed:{pair}")
                names.add(pair)
        for mark in marks:
            with suppress(Exception):  # fails open: a busy board loses one write
                self.board.mark_outlined(self.session, mark, agent=self.agent, now=self.now)
        for row in self._open_refusals():
            target, kind = row["target"], row["kind"]
            if kind == "search":
                if target in names and not row["way"]:
                    self._settle(target, "open", "answered")
            elif (
                target in names
                or (kind == "range" and command == "symbol" and target.rpartition(".")[2] in names)
                or (kind == "read" and file and row["path"] == file)
            ):
                self._settle(target, "graph", command)

    def graph(self, rel: str | None) -> Decision:
        command = self.event.graph_command or ""
        if self.board is not None:
            self._answered(rel)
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
            for state in ("open", "around"):
                with suppress(Exception):  # fails open: a list for a report
                    for row in self.board.followups(
                        session=self.session, agent=self.agent, state=state
                    ):
                        if target in (row["target"], row["path"]):
                            self._settle(row["target"], "miss")
        return self.count(Decision(True, "", "miss", name))

    def _last_refusal(self) -> str | None:
        board = self.board
        if board is None:
            return None
        found = board.last_refusal(self.session, agent=self.agent)
        return None if found is None else str(found)

    def ranged(self, rel: str | None, path: Path | None, *, graph: bool) -> Decision:
        """A range of lines: refused (or nudged) when it lies inside one definition the graph knows, until ``symbol``
        was asked for the slice of it that holds them (a definition of up to 400 lines is one slice)."""
        event, tool = self.event, self.event.tool
        allowed = Decision(True, "", "ranged_read", tool)
        mode = self.settings.range_reads
        if not graph or mode == "off" or event.lines is None or rel is None or path is None:
            return self.count(allowed, rel)
        if not rel.endswith((".py", ".pyi")) or not rel.endswith(self.settings.source_suffixes):
            return self.count(allowed, rel)
        from ananke.plexus.guard.reads import MAX_BODY_LINES, first_unseen, inside

        try:
            if not path.is_file() or path.stat().st_size > MAX_READ_BYTES:
                return self.count(allowed, rel)
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return self.count(allowed, rel)
        found = inside(text, *event.lines)
        check_budget()
        if found is None or not self._listed({found.name.rpartition(".")[2]}) or self.board is None:
            return self.count(allowed, rel)
        board = self.board

        def asked(name: str) -> list[str]:
            return board.slices(self.session, self._key("symbol", name), agent=self.agent)  # type: ignore[no-any-return]

        line = first_unseen(found, *event.lines, asked)
        if line is None or any(self._unlocked(t) for t in (found.name, found.around[-1][0], rel)):
            return self.count(allowed, rel)
        past = line >= found.around[-1][2] + MAX_BODY_LINES  # what its first answer shows
        piece = f" --from {line}" if past else ""
        what = f"at most {MAX_BODY_LINES} lines" if past else "its whole source"
        message = (
            f"ananke: these lines of {rel} lie inside {found.name} (lines {found.first}-{found.last}). Run "
            f"`ananke context symbol {found.name} --path {shlex.quote(rel)}{piece}{self.suffix}` ({what}, always current); a "
            f"ranged read of {'those lines' if past else 'it'} is allowed after that.\n"
            f'If that does not answer: ananke context miss "<what you need>" --target {found.name}{self.project}'
            "   — then read it."
        )
        if mode == "advise":
            return self.count(Decision(True, message, "range_advised", tool, "advise"), rel)
        return self._refuse(message, "range_refused", found.name, rel, (found.first, found.last))

    def text_diff(self, found: Any, shown: int | None) -> Decision:
        """A text diff of source; ``shown``: the lines a ``head``/``tail`` after it lets through."""
        from ananke.plexus.guard.reads import pair_key

        limit = self.settings.diff_limit
        tool = self.event.tool
        small = not limit or found.known <= limit or (shown is not None and shown <= limit)
        if small and not any(r["kind"] == "diff" for r in self._open_refusals()):
            return self.count(Decision(True, "", "text_diff", tool))
        key = pair_key(self.root, found.base, found.head)
        check_budget()
        if small or key is None or self.board is None:
            return self.count(Decision(True, "", "text_diff", tool), key)
        if self.board.outlined(self.session, f"changed:{key}", agent=self.agent):
            return self.count(Decision(True, "", "diff_after_changed", tool), key)
        if self._unlocked(key):
            return self.count(Decision(True, "", "diff_unlocked", tool), key)
        ends = f"--base {shlex.quote(found.base)}" + (
            f" --head {shlex.quote(found.head)}" if found.head else ""
        )
        message = (
            f"ananke: this diff has {found.lines} changed lines in {found.files} source file"
            f"{'' if found.files == 1 else 's'}. Run `ananke context changed {ends}{self.project}` first: each changed "
            "definition with what it does now and no longer does, its callers, new refusals and tests, in about 2,500 "
            "tokens (one file or definition: `--only X`). The text diff is allowed after that.\n"
            f'If that does not answer: ananke context miss "<your question>" --target {key}{self.project}   — then diff.'
        )
        return self._refuse(message, "diff_refused", key, key)

    def _listed(self, names: set[str]) -> set[str]:
        """Those of ``names`` the graph of this worktree knows (``names.txt``)."""
        try:
            with (self.root / NAMES_FILE).open(encoding="utf-8", errors="replace") as handle:
                return {line.rstrip("\n") for line in handle} & names
        except OSError:
            return set()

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
        if self.board.outlined(self.session, self._key("outline", rel), agent=self.agent):
            return self.count(Decision(True, "", "read_after_outline", tool), rel)
        if self._unlocked(rel):
            return self.count(Decision(True, "", "read_unlocked", tool), rel)
        check_budget()
        # named whatever the folder: the command is often run from another one than the hook saw
        project = f" --project {shlex.quote(str(self.root))}"
        at = (f" --rev {self.export[:12]}" if self.export else "") + project
        again = ""
        if self._last_refusal() == rel:  # refused already: the outline may not be what is wanted
            again = (
                "If the question is where a value comes from or where a result goes: `ananke context flow "
                f"FUNCTION.PARAM{self.suffix}` or `ananke context flow FUNCTION --returns{self.suffix}`; which "
                f"functions call X: `ananke context calls --from A,B --to X{self.suffix}`.\n"
            )
        message = (
            f"ananke: {rel} has {lines} lines. Run `ananke context outline {shlex.quote(rel)}{at}` first "
            f"(about {outline_tokens(rel, text)} tokens instead of {(len(text) + 3) // 4}), then read the lines you "
            "need with a range: a ranged read is allowed after the outline (lines inside one function: after "
            f"`ananke context symbol NAME{at}`).\n{again}"
            f'If the outline does not help: ananke context miss "<what you need>" --target {shlex.quote(rel)}{project}'
            "   — then read it."
        )
        return self._refuse(message, "read_refused", rel, rel)

    def search(self) -> Decision:
        tool = self.event.tool
        names = symbol_names(self.event.pattern)
        text_search = Decision(True, "", "text_search", tool)
        if names is None:
            return self.count(text_search)
        listed = self._listed(set(names))
        known = [n for n in names if n in listed]
        if not known or self._outside_source():
            return self.count(text_search)
        if self.board is None:
            return text_search
        name = known[0]
        if any(self._unlocked(n) for n in known):
            return self.count(Decision(True, "", "search_unlocked", tool))
        if (
            self.event.piped_read
        ):  # ``cat F | grep NAME`` shows no more than ``cat F``: the read rule decides
            path = _absolute(Path(os.path.abspath(self.event.cwd or os.getcwd())), self.event.path)
            top = self.root
            if self.export and path is not None:
                from ananke.plexus.guard.reads import find_export

                found = find_export(path)
                top = found.folder if found is not None else top
            return self.read(_relative(top, path), path)
        miss = f'If that does not answer: ananke context miss "<your question>" --target {name}{self.project}   — then search.'
        if _CONSTANT.fullmatch(name) and any(ch.isalpha() for ch in name):
            message = (
                f"ananke: {name} is a constant here. Run `ananke context constant {name}{self.suffix}` (where it is "
                f"defined, its members and who uses it).\n{miss}"
            )
            if _asks_context(self.event.raw):  # the lines after the name: its entries
                message = message.replace(miss, f"Its entries are in that answer; the keys alone: `ananke context constant {name} "
                                          f"--keys{self.suffix}` (one: --key K; by value: --value V), as written: --full.\n{miss}")  # fmt: skip
        else:
            message = (
                f"ananke: {name} is a symbol here. Run `ananke context callers {name}{self.suffix}` (who uses it) or "
                f"`ananke context symbol {name}{self.suffix}` (its source).\n{_builtin_lines(name, self.suffix)}"
                f"{_inherits_line(name, self.event.pattern, self.suffix)}"
                f"{_call_lines(name, self.event.pattern, self.suffix)}{miss}"
            )
        hint = self._documents_hint()
        if (
            hint
        ):  # a folder of documents that also holds a source file: the form that is not refused
            head, _, last = message.rpartition(miss)
            message = f"{head}{hint}{miss}{last}"
        return self._refuse(message, "search_refused", name)

    def _documents_hint(self) -> str:
        """For a search refused in a named folder that holds more documents than source files (a stray example
        script among the notes): the include filter that keeps it to the documents, which is not refused. ''
        when no folder was named, or the folders are mostly source."""
        suffixes = tuple(self.settings.source_suffixes)
        cwd = Path(os.path.abspath(self.event.cwd or os.getcwd()))
        counts: dict[str, int] = {}
        sources = seen = 0
        for item in (self.event.path, *self.event.more_paths):
            target = _absolute(cwd, item) if item else None
            if target is None or not target.is_dir():
                continue
            for _folder, dirs, files in os.walk(target):
                dirs[:] = [d for d in dirs if not d.startswith(".")]
                seen += len(files) + len(dirs)
                if seen > MAX_SCAN_ENTRIES:
                    return ""
                for f in files:
                    ext = os.path.splitext(f)[1]
                    if f.endswith(suffixes):
                        sources += 1
                    elif ext in _DOC_TYPES.values():
                        counts[ext] = counts.get(ext, 0) + 1
        documents = sum(counts.values())
        if not documents or documents <= sources:
            return ""
        ext = max(counts, key=lambda e: (counts[e], e == ".md"))
        return (
            f"To search only the documents there: add --include '*{ext}' (a search kept to documents is not "
            "refused).\n"
        )

    def _outside_source(self) -> bool:
        """A search whose every named path is a non-source file, or a folder holding no source file (documents,
        notes): a code name there is text, so the search is not refused. No path named: the whole tree. A glob
        that names no existing path is judged by the paths it matches."""
        suffixes = tuple(self.settings.source_suffixes)
        if documents_only(self.event.filters, suffixes):
            return True  # --include '*.md', -g '*.md', -t md, the Grep tool's glob/type: documents only
        given = [p for p in (self.event.path, *self.event.more_paths) if p]
        if not given:
            return False
        cwd = Path(os.path.abspath(self.event.cwd or os.getcwd()))
        seen = 0
        targets: list[Path] = []
        for item in given:
            target = _absolute(cwd, item)
            if target is not None and not target.exists() and any(c in item for c in "*?["):
                # a glob the shell expands (docs/plan/*.md): judged by what it matches, nothing when it matches none
                matched = sorted(glob.glob(str(target)))[: MAX_SCAN_ENTRIES + 1]
                if not matched or len(matched) > MAX_SCAN_ENTRIES:
                    return False
                targets += [Path(m) for m in matched]
                continue
            if target is None or not target.exists():
                return False
            targets.append(target)
        for target in targets:
            if target.is_file():
                if target.name.endswith(suffixes):
                    return False
                continue
            for _folder, dirs, files in os.walk(target):
                dirs[:] = [d for d in dirs if not d.startswith(".")]
                seen += len(files) + len(dirs)
                if seen > MAX_SCAN_ENTRIES or any(f.endswith(suffixes) for f in files):
                    return False
        return True

    def search_without_graph(self) -> Decision:
        """Switched on, but no graph in this worktree yet, so a bare name may be a symbol or plain text: the first
        such search of this agent is refused with the command that builds the graph; later ones are allowed."""
        tool = self.event.tool
        names = symbol_names(self.event.pattern)
        text_search = Decision(True, "", "text_search", tool)
        if names is None or self.board is None:
            return self.count(text_search)
        name = names[0]
        if any(self._unlocked(n) for n in names):
            return self.count(Decision(True, "", "search_unlocked", tool))
        told = self.board.counters(
            session=self.session,
            agent=self.agent,
            worktree=worktree_id(self.root),
            event=GRAPH_NEEDED,
        )
        if told:
            return self.count(text_search)  # asked once already: never locked
        with suppress(Exception):  # fails open: a busy board loses one write
            self.board.count(day=time.strftime("%Y-%m-%d", time.localtime(self.now)), session=self.session,
                             agent=self.agent, worktree=worktree_id(self.root), event=GRAPH_NEEDED, name=tool)  # fmt: skip
        message = (
            f"ananke: this worktree has no code graph yet, so {name} may be a symbol. Run "
            f"`ananke context symbol {name}{self.suffix}` first: the first time it builds this worktree's graph "
            f"({BUILD_TIME}) and shows {name}'s source; `ananke context callers {name}{self.suffix}` then shows who "
            "uses it.\n"
            f'If it is plain text, search again (this is asked once), or: ananke context miss "<your question>" '
            f"--target {name}{self.project}   — then search."
        )
        return self._refuse(message, "search_refused", name)

    def edit(self, rel: str | None) -> Decision:
        from ananke.plexus.guard.claims import held_by, judge, ways_out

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
        if not paths:
            return self.count(allowed, rel)
        if board is None:
            if self.board_error is None:
                return self.count(allowed, rel)
            # unknown is not free: say the claims could not be checked, and go ahead
            return Decision(
                True,
                f"ananke: could not check the claims on {paths[0]} ({self.board_error}); going ahead.",
                "edit",
                tool,
            )
        here = os.path.realpath(self.root)
        verdict = judge(board, paths, worktree=here, now=self.now)
        if verdict.ok:
            return self.count(allowed, rel)
        finding = verdict.findings[0]
        mine, holder, path = verdict.task, finding.holder, finding.path
        if holder is not None and mine is None:  # judge reports a free file only to a task
            message = f"ananke: {held_by(holder)}. {ways_out(holder.task_id, here, self.project)}"
        elif holder is not None:
            owned = list(verdict.owned)
            listed = ", ".join(owned[:5]) + (", ..." if len(owned) > 5 else "")
            message = (
                f"ananke: {held_by(holder)}. Your task {mine} owns: {listed}\n"
                f"Ask the coordinator to hand it over, or plan the change for after {holder.task_id}."
            )
        else:
            message = (
                f"ananke: {path} is not in {mine}'s claim. If it belongs to this task: ananke work claim {mine} "
                f"--add {shlex.quote(path)}{self.project}   — then edit."
            )
        return self._refuse(message, "edit_refused", path, path)
