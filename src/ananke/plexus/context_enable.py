"""``ananke context enable`` and ``disable``: make a project use the graph by default, and undo exactly that.

Moved out of :mod:`ananke.plexus.context`, which re-exports every name here, so ``from ananke.plexus.context import
enable`` keeps working. Shared helpers and constants (``_git``, ``_read``, ``_inside``, ``ContextError``,
``CLIENTS`` ...) stay in :mod:`ananke.plexus.context` and are looked up there **at call time**, so a test or a caller
that patches ``ananke.plexus.context._git`` still reaches the code here.

The flags of docs/reference/graph-first.md §3.2 (``--hooks``, ``--tool-server``, ``--git-hooks``, ``--enforce``,
``--user``) and ``disable --dry-run`` (§3.5) are accepted by the signatures below; without them ``enable`` and
``disable`` do exactly what they did before.
"""

from __future__ import annotations

import json
from contextlib import suppress
from pathlib import Path
from types import ModuleType
from typing import Any

__all__ = [
    "_choose_clients",
    "_detect_clients",
    "_exclude_locally",
    "_exclude_path",
    "_hook_entries",
    "_is_our_hook",
    "_load_settings",
    "_remove_exclude_block",
    "_remove_hook",
    "_tracked",
    "disable",
    "enable",
]

_SPEC = "docs/reference/graph-first.md"


def _context() -> ModuleType:
    """The context module, looked up at call time so helpers patched there are honoured."""
    import ananke.plexus.context as context

    return context


def _hook_entries(settings: dict[str, Any]) -> list[Any]:
    hooks = settings.get("hooks")
    if not isinstance(hooks, dict):
        return []
    entries = hooks.get("SessionStart")
    return entries if isinstance(entries, list) else []


def _load_settings(path: Path) -> dict[str, Any]:
    c = _context()
    if not path.is_file():
        return {}
    try:
        loaded = json.loads(path.read_text(encoding="utf-8"))
    except ValueError as exc:
        # never overwrite a file we can't read: it may hold someone's settings
        raise c.ContextError(
            "SETTINGS_UNREADABLE", f"{path} isn't valid JSON, so it was left alone: {exc}"
        ) from exc
    if not isinstance(loaded, dict):
        raise c.ContextError(
            "SETTINGS_UNREADABLE", f"{path} isn't a JSON object, so it was left alone"
        )
    return loaded


def _detect_clients(root: Path) -> list[str]:
    """Clients this project shows signs of. With none, Claude Code, plus AGENTS.md, which many others read."""
    found = [
        name
        for name, marker in (
            ("claude-code", ".claude"),
            ("claude-code", "CLAUDE.md"),
            ("codex", "AGENTS.md"),
            ("codex", ".codex"),
            ("copilot", ".github/copilot-instructions.md"),
            ("kiro", ".kiro"),
            ("cursor", ".cursor"),
            ("amazon-q", ".amazonq"),
        )
        if (root / marker).exists()
    ]
    return sorted(set(found)) or ["claude-code", "codex"]


def _choose_clients(root: Path, clients: list[str] | None) -> list[str]:
    c = _context()
    if not clients:
        return c._detect_clients(root)  # type: ignore[no-any-return]
    if "all" in clients:
        return sorted(c.CLIENTS)
    unknown = sorted(set(clients) - set(c.CLIENTS))
    if unknown:
        raise c.ContextError(
            "INVALID_REQUEST",
            f"unknown client {', '.join(unknown)}: use {', '.join(sorted(c.CLIENTS))} or all",
        )
    return sorted(set(clients))


def _is_our_hook(entry: object) -> bool:
    inner = entry.get("hooks", []) if isinstance(entry, dict) else []
    return any(isinstance(h, dict) and h.get("command") == _context().SESSION_HOOK for h in inner)


def _tracked(root: Path, relative: str) -> bool:
    return _context()._git(root, "ls-files", "--error-unmatch", "--", relative) is not None


def _exclude_path(root: Path) -> Path:
    c = _context()
    found = c._git(root, "rev-parse", "--git-path", "info/exclude")
    if found is None:
        raise c.ContextError(
            "INVALID_REQUEST", "--local needs a Git repository, to keep the files out of commits"
        )
    return root / str(found).strip()


def _remove_exclude_block(text: str) -> str:
    c = _context()
    start, end = text.find(c.EXCLUDE_START), text.find(c.EXCLUDE_END)
    if start == -1 or end == -1:
        return text
    return (
        text[:start].rstrip("\n")
        + ("\n" if text[:start].strip() else "")
        + text[end + len(c.EXCLUDE_END) :].lstrip("\n")
    )


def _exclude_locally(root: Path, relatives: list[str]) -> None:
    """List files in .git/info/exclude: like .gitignore, but it never leaves this checkout."""
    c = _context()
    path = c._exclude_path(root)
    kept = c._remove_exclude_block(c._read(path))
    existing = c._read(path)
    listed = []
    if c.EXCLUDE_START in existing:
        inside = existing[
            existing.find(c.EXCLUDE_START) + len(c.EXCLUDE_START) : existing.find(c.EXCLUDE_END)
        ]
        listed = [line for line in inside.splitlines() if line.strip()]
    wanted = sorted({*listed, *(f"/{r}" for r in relatives)})
    block = "\n".join([c.EXCLUDE_START, *wanted, c.EXCLUDE_END]) + "\n"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text((kept.rstrip("\n") + "\n" if kept.strip() else "") + block, encoding="utf-8")


def enable(
    root: Path,
    *,
    clients: list[str] | None = None,
    session_map: bool = False,
    local: bool = False,
    dry_run: bool = False,
    hooks: bool = False,
    tool_server: bool = False,
    git_hooks: bool = False,
    enforce: bool = False,
    user: bool = False,
    project_hooks: bool = False,
) -> dict[str, Any]:
    """Make a project use the graph by default: short instructions where each assistant looks for them.

    With ``local``, nothing is shared: files stay out of commits, and a file Git already tracks is left alone.
    ``session_map`` also loads the map at the start of every Claude Code session, which costs its tokens each time.
    ``hooks``, ``tool_server``, ``git_hooks``, ``enforce`` and ``user`` are graph-first.md §3.2: without them this
    writes the files it always did. ``project_hooks`` writes a project hook even when a user-level hook already runs
    the guard. Every run but a dry run records the enable state, so the guard is on here whatever had to be written.
    """
    if project_hooks and not (hooks or enforce):
        raise _context().ContextError(
            "INVALID_REQUEST", "--project-hooks applies to --hooks (or --enforce)"
        )
    if hooks or tool_server or git_hooks or enforce or user:
        result = _enable_graph_first(
            root,
            clients=clients,
            session_map=session_map,
            local=local,
            dry_run=dry_run,
            hooks=hooks,
            tool_server=tool_server,
            git_hooks=git_hooks,
            enforce=enforce,
            user=user,
            project_hooks=project_hooks,
        )
    else:
        result = _enable_today(
            root, clients=clients, session_map=session_map, local=local, dry_run=dry_run
        )
    if not dry_run:
        _switch_on(root.resolve(), result)
    return result


SWITCHED_ON_NOTE = "switched on here: the enable state is recorded (no file needed a change)"
ALREADY_ON_NOTE = "already switched on here: nothing changed"


def _switch_on(root: Path, result: dict[str, Any]) -> None:
    """Record the enable state even when no file had to change (graph-first.md §3.2); say so when nothing did."""
    if not _in_common_dir(root):
        return  # outside git there is no common dir, and no worktree for the guard to switch on
    was = _load_state(root)["found"] == "ok"
    _record_state(root, {}, [], False, always=True)
    if any(not line.endswith("already installed") for line in result["changes"]):
        return  # (the git hooks list a hook that is already there as "... already installed")
    result.setdefault("notes", []).append(ALREADY_ON_NOTE if was else SWITCHED_ON_NOTE)


def _enable_today(
    root: Path,
    *,
    clients: list[str] | None,
    session_map: bool,
    local: bool,
    dry_run: bool,
) -> dict[str, Any]:
    """``enable`` as it was before graph-first: instruction blocks, the optional session map, local excludes."""
    c = _context()
    root = root.resolve()
    chosen = c._choose_clients(root, clients)
    changes: list[str] = []
    skipped: list[str] = []
    hidden: list[str] = []
    if local:
        c._exclude_path(root)
    for name in chosen:
        relative, header = c.CLIENTS[name]
        if local and name == "claude-code":
            relative = c.LOCAL_CLAUDE
        target = root / c._inside(root, relative)
        current = c._read(target)
        if c.BLOCK_START in current:
            continue
        if local and c._tracked(root, relative):
            skipped.append(
                f"{relative}: Git tracks it, so a change would be shared. Left alone ({name})"
            )
            continue
        changes.append(f"{relative}: add a short block on reading this repository ({name})")
        if local:
            hidden.append(relative)
        if dry_run:
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        if current.strip():
            target.write_text(current.rstrip() + "\n\n" + c.PROJECT_BLOCK, encoding="utf-8")
        else:
            target.write_text(header + c.PROJECT_BLOCK, encoding="utf-8")
    if session_map and "claude-code" in chosen:
        relative = c.LOCAL_SETTINGS if local else c.SHARED_SETTINGS
        settings_path = root / c._inside(root, relative)
        settings = c._load_settings(settings_path)
        if local and c._tracked(root, relative):
            skipped.append(
                f"{relative}: Git tracks it, so a change would be shared. Left alone (claude-code)"
            )
        elif not any(c._is_our_hook(entry) for entry in c._hook_entries(settings)):
            changes.append(f"{relative}: load the map at the start of each session (claude-code)")
            if local:
                hidden.append(relative)
            if not dry_run:
                settings.setdefault("hooks", {}).setdefault("SessionStart", []).append(
                    {"hooks": [{"type": "command", "command": c.SESSION_HOOK}]}
                )
                settings_path.parent.mkdir(parents=True, exist_ok=True)
                settings_path.write_text(json.dumps(settings, indent=2) + "\n", encoding="utf-8")
    if hidden and not dry_run:
        c._exclude_locally(root, hidden)
    return {
        "clients": chosen,
        "changes": changes,
        "skipped": skipped,
        "local": local,
        "dry_run": dry_run,
        "enabled": True,
    }


def _remove_hook(
    path: Path,
    relative: str,
    changes: list[str],
    *,
    dry_run: bool = False,
    gate: _Gate | None = None,
) -> None:
    c = _context()
    if gate is None:  # called on its own: the root is the folder ``relative`` hangs from
        root = Path(*path.parts[: len(path.parts) - len(Path(relative).parts)])
        gate = _Gate(root, False)
    if not gate.allows(path):
        return
    settings = c._load_settings(path)
    entries = c._hook_entries(settings)
    kept_entries = []
    for entry in entries:
        if not c._is_our_hook(entry):
            kept_entries.append(entry)
            continue
        left = [
            h
            for h in entry["hooks"]
            if not (isinstance(h, dict) and h.get("command") == c.SESSION_HOOK)
        ]
        if left:
            kept_entries.append({**entry, "hooks": left})
    if json.dumps(kept_entries) == json.dumps(entries):
        return
    hooks = settings["hooks"]
    if kept_entries:
        hooks["SessionStart"] = kept_entries
    else:
        del hooks["SessionStart"]
        if not hooks:
            del settings["hooks"]
    if dry_run:
        pass
    elif settings:
        gate.put_text(path, json.dumps(settings, indent=2) + "\n")
    else:
        gate.delete(path)
    changes.append(f"{relative}: removed the hook")


def _listed_target(root: Path, relative: str, gate: _Gate, ignored: list[str]) -> Path | None:
    """Where ``relative`` really is, when the gate allows it; a link to another file is reported, not followed.

    A link out of the repository raises PATH_ESCAPE, as disable always has.
    """
    path: Path = root / _context()._inside(root, relative)
    if not path.exists():
        return None
    if not gate.allows(path):
        ignored.append(f"{relative}: {IGNORED_NOTE}")
        return None
    return path


def disable(root: Path, *, dry_run: bool = False, user: bool = False) -> dict[str, Any]:
    """Remove exactly what ``enable`` added, shared or local, for every client, and leave everything else.

    Graph-first entries (§3.5): a file ``enable`` wrote and nobody changed since is put back byte for byte (or removed
    when ``enable`` created it); otherwise only our guard hooks and ``ananke`` tool-server entries are taken out.
    User-level files are touched only when a trusted state (in the common git dir, private to this user) says
    ``enable --user`` wrote them, or with ``user`` (``disable --user``). ``dry_run`` lists and changes nothing.

    Every write, unlink and rmdir goes through one :class:`_Gate`, which allows only the files of
    :func:`_allowed_files`; a state entry naming anything else is reported under ``ignored`` and left alone.
    """
    c = _context()
    root = root.resolve()
    changes: list[str] = []
    ignored: list[str] = []
    state = _load_state(root)
    found = c._git(root, "rev-parse", "--git-path", "info/exclude")
    exclude = root / found.strip() if found is not None else None
    gate = _Gate(root, state["user"] or user, extra=(exclude,) if exclude is not None else ())
    notes = _undo_graph_first(root, state, gate, changes, ignored, dry_run=dry_run)
    # a dry run does not apply what it lists: a file it already puts back (or removes) is not listed twice
    listed = (
        {
            line.split(":", 1)[0]
            for line in changes
            if line.endswith(": put back as it was before enable")
        }
        if dry_run
        else set()
    )
    if state["says_user"] and not (state["user"] or user):
        notes.append(USER_LEFT_NOTE)
    places = {v[0]: v[1] for v in c.CLIENTS.values()} | {c.LOCAL_CLAUDE: ""}
    for relative, header in places.items():
        target = _listed_target(root, relative, gate, ignored)
        if target is None or relative in listed:
            continue
        current = c._read(target)
        start, end = current.find(c.BLOCK_START), current.find(c.BLOCK_END)
        if start == -1 or end == -1:
            continue
        kept = (
            current[:start].rstrip() + "\n\n" + current[end + len(c.BLOCK_END) :].lstrip()
        ).strip()
        if dry_run:
            pass
        elif kept and kept != header.strip():
            gate.put_text(target, kept + "\n")
        else:
            gate.delete(target)
        changes.append(f"{relative}: removed the block")
    for relative in (c.SHARED_SETTINGS, c.LOCAL_SETTINGS):
        settings_path = _listed_target(root, relative, gate, ignored)
        if settings_path is None or relative in listed:
            continue
        if dry_run:
            c._remove_hook(settings_path, relative, changes, dry_run=True, gate=gate)
        else:
            c._remove_hook(settings_path, relative, changes, gate=gate)
    if exclude is not None:
        text = c._read(exclude)
        if c.EXCLUDE_START in text and gate.allows(exclude):
            if not dry_run:
                gate.put_text(exclude, c._remove_exclude_block(text))
            changes.append(".git/info/exclude: removed our lines")
    if not dry_run:
        _finish_undo(root, state, gate, ignored)
    # the claim-check git hooks of `enable --git-hooks` (graph-first.md §3.5): ours removed, a chained original
    # renamed back; they live in the folder git reads hooks from, which the gate's list of client files does not hold
    from ananke.plexus.hooks.manager import uninstall_claim_hooks

    undone = uninstall_claim_hooks(root, dry_run=dry_run)
    changes += [f"git hooks: {line}" for line in undone["changes"]]
    ignored += [f"git hooks: {line}" for line in undone["skipped"]]
    result: dict[str, Any] = (
        {"changes": changes, "enabled": True, "dry_run": True}
        if dry_run
        else {"changes": changes, "enabled": False}
    )
    if ignored:
        result["ignored"] = list(dict.fromkeys(ignored))
    if notes:
        result["notes"] = notes
    return result


# ── graph-first: guard hooks, tool-server entries, the stronger block (graph-first.md §3.2, §3.5) ────────────

GUARD_COMMAND = "ananke-guard"
SERVER_ENTRY: dict[str, Any] = {"command": "ananke", "args": ["serve-mcp", "--project", "."]}
STATE_NAME = (
    "enable-{worktree}.json"  # in <common git dir>/ananke/, so it never shows in `git status`
)
TOML_START = "# ananke context enable: tool server (start)"
TOML_END = "# ananke context enable: tool server (end)"
CLAUDE_MATCHER = "Read|Grep|Glob|Bash|Edit|Write|MultiEdit|NotebookEdit|mcp__ananke__.*"
# The tool names Codex sends to PreToolUse hooks are taken from its hook reference as summarised in the build's
# study notes, not checked against a running client: shell, patch/edit tools and our own tool server.
CODEX_MATCHER = "Bash|exec_command|shell|apply_patch|Edit|Write|.*ananke.*"
AMAZON_Q_SKIP = "amazon-q: no first-party deny contract confirmed; skipped"
RESTART_NOTE = "start new sessions to pick this up"
# What the study note (fetched 2026-12-23) does not establish for each client's hook; claude-code is established.
UNVERIFIED_HOOKS = {
    "codex": "hook format not verified against a running client (the field names of the hook input)",
    "copilot": "hook format not verified against a running client (the keys of a hook entry; toolArgs)",
    "kiro": "hook format not verified against a running client (the hook input)",
    "cursor": "hook format not verified against a running client (the fields of the hook input)",
}

ENFORCE_BLOCK_TEMPLATE = """{start}
## Reading this repository

Read code through the graph first: `ananke context outline FILE`, `symbol NAME`, `callers NAME`, and `literal TEXT`, `constant NAME`, `table NAME`, `config KEY`, `tests NAME` for string facts, lists, SQL tables, settings and tests; `changed --base A [--head B]` for a change, before its text diff. Start with `ananke context map` if you haven't seen this repository. They include uncommitted edits.

- A whole read of a source file over {limit} lines is refused until you have run `ananke context outline` on it in this session. Reading a line range is always allowed.
- A text search for a name the graph knows is refused with the `callers`/`symbol` command to run instead. Searching for plain text is never refused.
- When the graph cannot answer, record it, then fall back: `ananke context miss "<your question>" --target FILE_OR_NAME`. The miss unlocks that read or search for this session, and becomes a test case for the graph.
{end}
"""


def _guard_on_path() -> bool:
    """``enable --hooks`` never writes a hook that calls a guard which is not installed."""
    import shutil

    return shutil.which(GUARD_COMMAND) is not None


def _is_guard(value: object) -> bool:
    """Any string in the entry that runs our guard."""
    if isinstance(value, str):
        return value == GUARD_COMMAND or value.startswith(GUARD_COMMAND + " ")
    if isinstance(value, dict):
        return any(_is_guard(v) for v in value.values())
    if isinstance(value, list):
        return any(_is_guard(v) for v in value)
    return False


# "Runs the guard" (graph-first.md §3.2), a CLOSED rule, read-only: a hook entry at the place the project hook would
# take (claude-code/codex ``hooks.PreToolUse[].hooks[]`` of type command; copilot ``hooks.preToolUse[]``; kiro
# ``hooks[]`` with trigger PreToolUse; cursor ``hooks.<event>[]``) whose command's first word is ``ananke-guard`` or a
# path whose last part is ``ananke-guard``, and whose second word is this client. Anything else (another program,
# a wrapper such as ``sh -c`` or ``env``, a key under another name) is not counted. The entries found must cover
# every tool (or category, or event) the project hook covers.
_COVERS: dict[str, tuple[str, ...]] = {
    "claude-code": ("Read", "Grep", "Glob", "Bash", "Edit", "Write", "MultiEdit", "NotebookEdit",
                    "mcp__ananke__context_outline"),
    "codex": ("Bash", "exec_command", "shell", "apply_patch", "Edit", "Write", "mcp__ananke__context_outline"),
    "kiro": ("read", "write", "shell"),
    "cursor": ("preToolUse", "beforeShellExecution", "beforeReadFile"),  # _CURSOR_EVENTS
}  # fmt: skip
_HOOK_FILE_MAX = 1 << 20


def _runs_guard(command: object, client: str) -> bool:
    import shlex

    if not isinstance(command, str):
        return False
    try:
        words = shlex.split(command)
    except ValueError:
        return False
    return (
        len(words) >= 2
        and words[0].replace("\\", "/").rsplit("/", 1)[-1] == GUARD_COMMAND
        and words[1] == client
    )


def _matches(matcher: object, tool: str) -> bool:
    import re

    if matcher in (None, "", "*"):
        return True
    if not isinstance(matcher, str):
        return False
    try:
        return re.fullmatch(matcher, tool) is not None
    except re.error:
        return False


def _covered(data: dict[str, Any], client: str) -> set[str]:
    """The tools (categories, events) of _COVERS that an entry running the guard covers in ``data``."""
    hooks = data.get("hooks")
    wanted = _COVERS.get(client, ("*",))
    found: set[str] = set()
    if client in ("claude-code", "codex") and isinstance(hooks, dict):
        if data.get("disableAllHooks") is True:
            return found
        for entry in hooks.get("PreToolUse") or []:
            inner = entry.get("hooks") if isinstance(entry, dict) else None
            if isinstance(inner, list) and any(
                isinstance(h, dict) and h.get("type", "command") == "command"
                and _runs_guard(h.get("command"), client) for h in inner
            ):  # fmt: skip
                found |= {tool for tool in wanted if _matches(entry.get("matcher"), tool)}
    elif client == "copilot" and isinstance(hooks, dict):
        entries = hooks.get("preToolUse") or []
        if any(isinstance(e, dict) and _runs_guard(e.get("bash"), client) for e in entries):
            found.add("*")
    elif client == "kiro" and isinstance(hooks, list):
        for e in hooks:
            action = e.get("action") if isinstance(e, dict) else None
            if (isinstance(action, dict) and e.get("trigger") == "PreToolUse"
                    and _runs_guard(action.get("command"), client)):  # fmt: skip
                found |= {c for c in wanted if _matches(e.get("matcher"), c)}
    elif client == "cursor" and isinstance(hooks, dict):
        for event in wanted:
            entries = hooks.get(event)
            if isinstance(entries, list) and any(
                isinstance(e, dict) and _runs_guard(e.get("command"), client) for e in entries
            ):
                found.add(event)
    return found


def hook_state(path: Path, client: str) -> str:
    """``covers``, ``partial``, ``none`` or ``unreadable (why)`` for the guard hook of ``client`` in ``path``.

    Read-only and bounded: a missing file is ``none``; a file that is not a regular file, too big, not UTF-8 or not
    a JSON object is ``unreadable``. Never raises.
    """
    import os
    import stat

    try:
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_NONBLOCK", 0))
    except FileNotFoundError:
        return "none"
    except OSError as exc:
        return f"unreadable ({type(exc).__name__})"
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_size > _HOOK_FILE_MAX:
            return "unreadable (not a regular file of at most 1 MiB)"
        data = json.loads(os.read(fd, _HOOK_FILE_MAX + 1).decode("utf-8"))
    except Exception as exc:  # not UTF-8, not JSON, too deep: no usable hook
        return f"unreadable ({type(exc).__name__})"
    finally:
        os.close(fd)
    if not isinstance(data, dict):
        return "unreadable (not a JSON object)"
    try:
        found = _covered(data, client)
    except Exception as exc:  # an odd shape inside: no usable hook
        return f"unreadable ({type(exc).__name__})"
    wanted = set(_COVERS.get(client, ("*",)))
    return "covers" if wanted <= found else "partial" if found else "none"


def _user_hook(client: str) -> str:
    """:func:`hook_state` of the client's user-level hook file (read only, never written here)."""
    return hook_state(Path.home() / _HOOK_FILES[client][1], client)


def _is_our_server(entry: object) -> bool:
    if not isinstance(entry, dict):
        return False
    command = entry.get("command")
    return isinstance(command, str) and command.replace("\\", "/").rsplit("/", 1)[-1] == "ananke"


def _hook_entries_for(
    client: str,
) -> tuple[tuple[str, ...], list[dict[str, Any]], dict[str, Any]] | None:
    """Where in the client's hook file our entries go: (key path to a list, entries, defaults of a new file)."""
    command = f"{GUARD_COMMAND} {client}"
    if client in ("claude-code", "codex"):
        matcher = CLAUDE_MATCHER if client == "claude-code" else CODEX_MATCHER
        entry: dict[str, Any] = {
            "matcher": matcher,
            "hooks": [{"type": "command", "command": command}],
        }
        return ("hooks", "PreToolUse"), [entry], {}
    if client == "copilot":
        # The Copilot hook file shape ({"version": 1, "hooks": {"preToolUse": [{"type", "bash", "timeoutSec"}]}}) is
        # recalled from its hook reference, not checked against a running client here.
        entry = {"type": "command", "bash": command, "timeoutSec": 10}
        return ("hooks", "preToolUse"), [entry], {"version": 1}
    if client == "kiro":
        entries = [
            {
                "name": f"ananke guard ({category})",
                "trigger": "PreToolUse",
                "matcher": category,
                "action": {"type": "command", "command": command},
            }
            for category in ("read", "write", "shell")
        ]
        return ("hooks",), entries, {"version": "v1"}
    if client == "cursor":
        return ("hooks", "*"), [{"command": command}], {"version": 1}
    return None


_CURSOR_EVENTS = ("preToolUse", "beforeShellExecution", "beforeReadFile")
_HOOK_FILES = {
    "claude-code": (".claude/settings.json", ".claude/settings.json"),
    "codex": (".codex/hooks.json", ".codex/hooks.json"),
    "copilot": (".github/hooks/ananke.json", ".copilot/hooks/ananke.json"),
    "kiro": (".kiro/hooks/ananke-guard.json", ".kiro/hooks/ananke-guard.json"),
    "cursor": (".cursor/hooks.json", ".cursor/hooks.json"),
}
# (project file, user file under the home folder or None, key holding the servers)
_SERVER_FILES = {
    "claude-code": (".mcp.json", None, "mcpServers"),
    "codex": (".codex/config.toml", ".codex/config.toml", "mcp_servers"),
    "copilot": (".vscode/mcp.json", ".copilot/mcp-config.json", "servers"),
    "kiro": (".kiro/settings/mcp.json", ".kiro/settings/mcp.json", "mcpServers"),
    "cursor": (".cursor/mcp.json", ".cursor/mcp.json", "mcpServers"),
    "amazon-q": (".amazonq/mcp.json", ".aws/amazonq/mcp.json", "mcpServers"),
}


def _unreadable(path: Path, why: str) -> Exception:
    c = _context()
    return c.ContextError(  # type: ignore[no-any-return]
        "SETTINGS_UNREADABLE", f"{path} isn't valid {why}, so it was left alone"
    )


def _read_json(path: Path) -> dict[str, Any]:
    """The JSON object in ``path`` ({} when missing); SETTINGS_UNREADABLE when it is not one, as today."""
    return _context()._load_settings(path)  # type: ignore[no-any-return]


def _read_toml(path: Path) -> str:
    c = _context()
    text: str = c._read(path)
    try:
        import tomllib

        tomllib.loads(text)
    except ValueError as exc:
        raise _unreadable(path, f"TOML ({exc})") from exc
    return text


def _read_json_or_none(path: Path) -> dict[str, Any] | None:
    c = _context()
    try:
        return _read_json(path)
    except c.ContextError:
        return None


def _dump(data: dict[str, Any]) -> str:
    return json.dumps(data, indent=2) + "\n"


def _list_at(data: dict[str, Any], keys: tuple[str, ...]) -> list[Any]:
    node: Any = data
    for key in keys[:-1]:
        node = node.setdefault(key, {})
        if not isinstance(node, dict):
            raise ValueError(f"{'.'.join(keys)} is not an object")
    found = node.setdefault(keys[-1], [])
    if not isinstance(found, list):
        raise ValueError(f"{'.'.join(keys)} is not a list")
    return found


def _add_hooks(client: str, data: dict[str, Any]) -> bool:
    """Add our guard entries; False when they are already there."""
    spec = _hook_entries_for(client)
    if spec is None:
        return False
    keys, entries, defaults = spec
    for key, value in defaults.items():
        data.setdefault(key, value)
    lists = [("hooks", event) for event in _CURSOR_EVENTS] if keys == ("hooks", "*") else [keys]
    changed = False
    for where in lists:
        existing = _list_at(data, where)
        if not any(_is_guard(e) for e in existing):
            existing.extend(json.loads(json.dumps(entries)))
            changed = True
    return changed


def _prune(data: dict[str, Any], keys: tuple[str, ...]) -> None:
    """Drop empty containers left along ``keys`` after a removal."""
    for depth in range(len(keys), 0, -1):
        node: Any = data
        for key in keys[: depth - 1]:
            node = node.get(key) if isinstance(node, dict) else None
        if isinstance(node, dict) and node.get(keys[depth - 1]) in ({}, []):
            del node[keys[depth - 1]]


def _remove_hooks(client: str, data: dict[str, Any]) -> bool:
    spec = _hook_entries_for(client)
    if spec is None:
        return False
    keys = spec[0]
    lists = [("hooks", event) for event in _CURSOR_EVENTS] if keys == ("hooks", "*") else [keys]
    changed = False
    for where in lists:
        node: Any = data
        for key in where:
            node = node.get(key) if isinstance(node, dict) else None
        if not isinstance(node, list):
            continue
        kept = []
        for entry in node:
            inner = entry.get("hooks") if isinstance(entry, dict) else None
            if isinstance(inner, list) and any(_is_guard(h) for h in inner):
                left = [h for h in inner if not _is_guard(h)]
                changed = True
                if left:
                    kept.append({**entry, "hooks": left})
            elif _is_guard(entry):
                changed = True
            else:
                kept.append(entry)
        node[:] = kept
        _prune(data, where)
    return changed


def _empty(data: dict[str, Any], client: str) -> bool:
    spec = _hook_entries_for(client)
    defaults = spec[2] if spec else {}
    return all(key in defaults and data[key] == defaults[key] for key in data)


def _add_server(data: dict[str, Any], key: str, client: str) -> bool | str:
    servers = data.setdefault(key, {})
    if not isinstance(servers, dict):
        return f"{key} is not an object"
    current = servers.get("ananke")
    if current is not None:
        return (
            False
            if _is_our_server(current)
            else "it already has a different `ananke` server; left alone"
        )
    entry = dict(SERVER_ENTRY)
    if client == "copilot":
        entry = {"type": "stdio", **entry}
    servers["ananke"] = entry
    return True


def _remove_server(data: dict[str, Any], key: str) -> bool:
    servers = data.get(key)
    if isinstance(servers, dict) and _is_our_server(servers.get("ananke")):
        del servers["ananke"]
        _prune(data, (key,))
        return True
    return False


def _toml_block() -> str:
    return (
        f"{TOML_START}\n[mcp_servers.ananke]\n"
        f'command = "{SERVER_ENTRY["command"]}"\n'
        f"args = {json.dumps(SERVER_ENTRY['args'])}\n{TOML_END}\n"
    )


def _add_toml_server(text: str) -> str | None:
    """The config with our server table appended; None when an ``ananke`` server is already there."""
    import tomllib

    servers = tomllib.loads(text).get("mcp_servers")
    if isinstance(servers, dict) and "ananke" in servers:
        return None
    if text and not text.endswith("\n"):
        text += "\n"
    new = (text + "\n" if text.strip() else "") + _toml_block()
    tomllib.loads(new)  # still valid: raises ValueError when the file defines mcp_servers inline
    return new


def _remove_toml_server(text: str) -> str:
    start, end = text.find(TOML_START), text.find(TOML_END)
    if start == -1 or end == -1:
        return text
    before, after = text[:start], text[end + len(TOML_END) :].removeprefix("\n")
    if before.endswith("\n\n"):
        before = before[:-1]
    return before + after


def _sha(data: bytes | None) -> str | None:
    import hashlib

    return None if data is None else hashlib.sha256(data).hexdigest()


def _read_bytes(path: Path) -> bytes | None:
    try:
        return path.read_bytes()
    except OSError:
        return None


def _state_path(root: Path) -> Path:
    """Where ``enable`` remembers what it wrote for this worktree (``.ananke/`` outside git)."""
    from ananke.plexus.board.store import common_dir
    from ananke.plexus.guard.core import worktree_id

    common = common_dir(root)
    if common is None or not common.is_dir():
        return root / ".ananke" / "enable.json"
    return common / "ananke" / STATE_NAME.format(worktree=worktree_id(root))


STATE_VERSION = 2
_STATE_MAX_BYTES = 1 << 20
_RESTORE_KINDS = ("remove", "splice", "copy", "structural")
# Something only enable writes: a byte-for-byte undo must take out a part that holds one of these.
_OUR_MARKS = (TOML_START, GUARD_COMMAND, '"ananke"', "ananke context map")
STRUCTURAL_NOTE = (
    "no earlier content is kept outside a Git repository: disable takes out only ananke's entries, and a file enable "
    "rewrote keeps its new layout"
)
IGNORED_NOTE = "ignored: not a file enable writes"
USER_LEFT_NOTE = (
    "user-level entries were left: this state is not trusted to name files in the home folder; run "
    "`ananke context disable --user` to remove ananke's entries from them"
)


def _in_common_dir(root: Path) -> bool:
    """True when the state file lives in ``<common git dir>/ananke/`` (outside every checkout and archive)."""
    from ananke.plexus.board.store import common_dir

    common = common_dir(root)
    return common is not None and common.is_dir()


def _empty_state() -> dict[str, Any]:
    return {
        "version": STATE_VERSION,
        "user": False,
        "says_user": False,
        "files": {},
        "dirs": [],
        "trusted": False,
        "found": "absent",
    }


def _hex64(value: object) -> bool:
    return (
        isinstance(value, str)
        and len(value) == 64
        and all(ch in "0123456789abcdef" for ch in value)
    )


def _clean_record(record: object, trusted: bool) -> dict[str, Any] | None:
    """A state entry of the expected shape, or None. A copy of earlier text is accepted only from a trusted file."""
    if not isinstance(record, dict) or not _hex64(record.get("written")):
        return None
    before = record.get("before")
    if before is not None and not _hex64(before):
        return None
    restore = record.get("restore")
    if not isinstance(restore, dict) or restore.get("kind") not in _RESTORE_KINDS:
        return None
    kind = restore["kind"]
    clean: dict[str, Any] = {"kind": kind}
    if kind == "remove" and before is not None:
        return None
    if kind == "splice":
        head, tail, gap = restore.get("head"), restore.get("tail"), restore.get("gap")
        if not all(type(n) is int and 0 <= n <= _STATE_MAX_BYTES for n in (head, tail)):
            return None
        if not isinstance(gap, str) or len(gap) > 4096 or gap.strip() or before is None:
            return None
        clean |= {"head": head, "tail": tail, "gap": gap}
    if kind == "copy":
        text = restore.get("text")
        if not trusted or not isinstance(text, str) or before is None:
            return None
        clean["text"] = text
    return {"written": record["written"], "before": before, "restore": clean}


def _load_state(root: Path, path: Path | None = None) -> dict[str, Any]:
    """What enable recorded for this worktree (or in the state file ``path``), never raising: a missing, linked,
    huge or odd file reads as empty. ``state["found"]`` says which: ``absent`` (no file), ``unreadable`` (a file
    that is not a state of this version) or ``ok``.

    The file may sit inside the project (outside Git) and so be planted: nothing here trusts it beyond its shape,
    and disable acts only on the files of :func:`_allowed_files`.
    """
    import os
    import stat

    state = _empty_state()
    path = _state_path(root) if path is None else path
    try:
        fd = os.open(
            path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
        )
    except FileNotFoundError:
        return state
    except OSError:  # there but not opened (a link, no permission): not known to be absent
        return {**state, "found": "unreadable"}
    state["found"] = "unreadable"
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_size > _STATE_MAX_BYTES:
            return state
        chunks, size = [], 0
        while size <= _STATE_MAX_BYTES:
            chunk = os.read(fd, 65536)
            if not chunk:
                break
            chunks.append(chunk)
            size += len(chunk)
        if size > _STATE_MAX_BYTES:
            return state
        loaded = json.loads(b"".join(chunks).decode("utf-8"))
    except Exception:  # unreadable, not JSON, too deep (RecursionError), not UTF-8: as if absent
        return state
    finally:
        os.close(fd)
    if not isinstance(loaded, dict) or loaded.get("version") != STATE_VERSION:
        return state
    state["found"] = "ok"
    # a copy of earlier text is honoured only from the common git dir, in a private file of this user
    trusted = (
        _in_common_dir(root)
        and info.st_uid == os.geteuid()
        and not info.st_mode & (stat.S_IRWXG | stat.S_IRWXO)
    )
    state["trusted"] = trusted
    # an untrusted state (in the project, or not a private file of this user) never widens the list to home files
    state["says_user"] = loaded.get("user") is True
    state["user"] = trusted and state["says_user"]
    files = loaded.get("files")
    if isinstance(files, dict):
        for key, record in files.items():
            if isinstance(key, str) and len(key) <= 4096:
                clean = _clean_record(record, trusted)
                state["files"][key] = clean if clean is not None else {"invalid": True}
    folders = loaded.get("dirs")
    if isinstance(folders, list):
        state["dirs"] = [d for d in folders if isinstance(d, str) and len(d) <= 4096]
    return state


def enable_status(root: Path) -> str:
    """Whether ``enable`` switched this repository on: ``on`` when a state it recorded can be read, for this
    worktree or any other worktree of the repository (``<common git dir>/ananke/enable-*.json``); ``unknown`` when a
    state file is there but none could be read; ``off`` when there is none. Read with :func:`_load_state` only.
    """
    import os
    import re

    from ananke.plexus.board.store import common_dir

    found = {_load_state(root)["found"]}
    if "ok" not in found:
        common = common_dir(root)
        folder = None if common is None else common / "ananke"
        pattern = re.compile(re.escape(STATE_NAME).replace(re.escape("{worktree}"), r"[^/]+"))
        try:
            names = (
                sorted(os.listdir(folder)) if folder is not None and not folder.is_symlink() else []
            )
        except OSError:
            names = []
        for name in names:
            if pattern.fullmatch(name) and folder is not None:
                found.add(_load_state(root, folder / name)["found"])
                if "ok" in found:
                    break
    if "ok" in found:
        return "on"
    return "unknown" if "unreadable" in found else "off"


def _timeouts_line(top: Path) -> str:
    """The guard's time-outs (allowed) and their share of the calls the board counted; empty when there is no board.
    Opens an existing board only (``create=False``), as ``context usage`` does."""
    try:
        from ananke.plexus.board.store import Board
        from ananke.plexus.usage import guard_totals, totals_line

        board = Board.open(top, create=False)
        if board is None:
            return ""
        with board:
            return totals_line(guard_totals(board.counters()))
    except Exception as exc:  # status must answer even with a broken board
        return f"guard calls: the board can't be read ({type(exc).__name__})"


def guard_status(root: Path) -> dict[str, Any]:
    """Is the guard on here, and why; which hooks would run it. Read-only (``ananke context status --guard``).

    The sources are those of ``guard.core.switched_on`` in its order (graph, settings, enable state), read without
    its side effect (it counts an unreadable state on the board); the hooks are judged by :func:`hook_state`.
    """
    from ananke.plexus.guard.core import NAMES_FILE, find_root
    from ananke.plexus.guard.settings import load

    c = _context()
    top = find_root(root.resolve())
    if top is None:
        return {"on": False, "by": None, "hooks": [], "text": "not in a git worktree: the guard allows everything here\n"}  # fmt: skip
    settings = load(top)
    sources = {"graph": (top / NAMES_FILE).is_file(), "settings": settings.explicit,
               "enable": enable_status(top)}  # fmt: skip
    by = next((k for k in ("graph", "settings") if sources[k]), None)
    by = by or ("enable" if sources["enable"] == "on" else None)
    on = by is not None and settings.enforce != "off"
    hooks: list[dict[str, str]] = []
    for client, (project_rel, user_rel) in _HOOK_FILES.items():
        places = [
            ("user", f"~/{user_rel}", Path.home() / user_rel),
            ("project", project_rel, top / project_rel),
        ]
        if client == "claude-code":
            places.append(("project", c.LOCAL_SETTINGS, top / c.LOCAL_SETTINGS))
        for level, label, path in places:
            state = hook_state(path, client)
            if state != "none":
                hooks.append({"client": client, "level": level, "file": label, "state": state})
    why = {"graph": "its graph was built here", "settings": "the settings name enforce",
           "enable": "ananke context enable ran in this repository"}  # fmt: skip
    lines = [f"switched on: {'yes' if on else 'no'}"
             + (f" ({why[by]})" if by else "") + (f"; enforce = {settings.enforce}" if by else "")]  # fmt: skip
    lines.append(f"sources: graph {'yes' if sources['graph'] else 'no'}, settings "
                 f"{'yes' if sources['settings'] else 'no'}, enable state {sources['enable']}")  # fmt: skip
    running = [h for h in hooks if h["state"] in ("covers", "partial")]
    for h in hooks:
        what = {
            "covers": "runs ananke-guard",
            "partial": "runs ananke-guard for some tools only",
        }.get(h["state"], h["state"])
        lines.append(f"hook: {h['client']}, {h['level']} level, {h['file']}: {what}")
    if not running:
        lines.append("hooks: none runs ananke-guard, so nothing is checked even when switched on")
    timeouts = _timeouts_line(top)
    if timeouts:
        lines.append(timeouts)
    for client in sorted({h["client"] for h in running}):
        count = sum(h["client"] == client for h in running)
        if count > 1:
            lines.append(
                f"note: {client} runs ananke-guard from {count} hook files: {count} times per tool call"
            )
    return {"on": on, "by": by, "sources": sources, "hooks": hooks, "text": "\n".join(lines) + "\n"}


def _write_private(target: Path, text: str) -> None:
    """Write ``target`` as a new 0600 file: a random temp file created exclusively, then renamed over.

    Never through a link, never truncating an existing file; the folder is created 0700 (as the board's is).
    """
    import os
    import secrets
    import stat

    folder = target.parent
    with suppress(FileExistsError):
        os.mkdir(folder, 0o700)
    info = os.lstat(folder)
    if stat.S_ISLNK(info.st_mode) or not stat.S_ISDIR(info.st_mode):
        raise OSError(f"{folder} is not a plain folder")
    if os.path.islink(target):
        raise OSError(f"{target} is a symbolic link")
    temp = folder / f".{target.name}.{secrets.token_hex(8)}.tmp"
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(temp, flags, 0o600)
    try:
        try:
            os.write(fd, text.encode("utf-8"))
            os.fsync(fd)
        finally:
            os.close(fd)
        os.replace(temp, target)
    except BaseException:
        with suppress(OSError):
            os.unlink(temp)
        raise


def _allowed_files(root: Path, user: bool) -> dict[str, Path]:
    """The closed list of files enable writes for ``root``, by label: the only files disable touches.

    Project files are relative labels; user-level files (``~/...``) are in the list only when ``user`` (the state
    says enable ran with ``--user``).
    """
    c = _context()
    rels = {project for project, _user in _HOOK_FILES.values()}
    rels |= {project for project, _user, _key in _SERVER_FILES.values()}
    rels |= {c.SHARED_SETTINGS, c.LOCAL_SETTINGS, c.LOCAL_CLAUDE}
    rels |= {relative for relative, _header in c.CLIENTS.values()}
    allowed = {rel: root / rel for rel in sorted(rels)}
    if user:
        home = Path.home()
        users = {u for _p, u in _HOOK_FILES.values()}
        users |= {u for _p, u, _k in _SERVER_FILES.values() if u}
        allowed |= {f"~/{u}": home / u for u in sorted(users)}
    return allowed


def _label_of(root: Path, path: Path) -> str:
    try:
        return path.relative_to(root).as_posix()
    except ValueError:
        return "~/" + path.relative_to(Path.home()).as_posix()


class _Refused(Exception):
    """A disable step that would touch something outside the closed list."""


class _Gate:
    """Every write, unlink and rmdir of ``disable`` goes through here, checked against :func:`_allowed_files`."""

    def __init__(self, root: Path, user: bool, extra: tuple[Path, ...] = ()) -> None:
        import os

        self.root = root
        self.home = Path.home()
        self.files = _allowed_files(root, user)
        self._paths = {os.path.normpath(p) for p in self.files.values()}
        self._extra = {os.path.normpath(p) for p in extra}
        self.dirs: set[str] = set()
        for path in self.files.values():
            base = root if path.is_relative_to(root) else self.home
            folder = path.parent
            while folder != base and folder.is_relative_to(base):
                self.dirs.add(os.path.normpath(folder))
                folder = folder.parent

    def _through_link(self, path: Path) -> bool:
        import os

        for base in (self.root, self.home):
            if path.is_relative_to(base) and path != base:
                current = base
                for part in path.relative_to(base).parts:
                    current = current / part
                    if os.path.islink(current):
                        return True
                return False
        return os.path.islink(path)

    def allows(self, path: Path) -> bool:
        import os

        norm = os.path.normpath(path)
        return (norm in self._paths or norm in self._extra) and not self._through_link(path)

    def _check(self, path: Path) -> None:
        if not self.allows(path):
            raise _Refused(str(path))

    def put_text(self, path: Path, text: str) -> None:
        self._check(path)
        path.write_text(text, encoding="utf-8")

    def put_bytes(self, path: Path, data: bytes) -> None:
        self._check(path)
        path.write_bytes(data)

    def delete(self, path: Path) -> None:
        self._check(path)
        path.unlink()

    def remove_dir(self, folder: Path) -> bool:
        """Remove an empty folder that is a parent of a listed file, inside root or home, and not a link."""
        import os

        norm = os.path.normpath(folder)
        if norm not in self.dirs or os.path.islink(folder) or self._through_link(folder):
            return False
        try:
            folder.rmdir()
        except OSError:  # not empty, or already gone: keep it
            return False
        return True

    def forget_state(self, root: Path) -> None:
        """Remove this worktree's state file (only that path, never through a link)."""
        import os

        target = _state_path(root)
        if os.path.isfile(target) and not os.path.islink(target):
            target.unlink()


class _Plan:
    """The files a graph-first ``enable`` writes, computed in memory first so nothing is written on a bad file."""

    def __init__(self, root: Path, user: bool) -> None:
        self.root = root
        self.base = Path.home() if user else root
        self.user = user
        self.texts: dict[Path, str] = {}
        self.changes: list[str] = []
        self.skipped: list[str] = []
        self.hidden: list[str] = []
        self.notes: list[str] = []

    def label(self, path: Path) -> str:
        try:
            return path.relative_to(self.root).as_posix()
        except ValueError:
            return "~/" + path.relative_to(Path.home()).as_posix()

    def current(self, path: Path) -> str:
        return self.texts[path] if path in self.texts else _context()._read(path)


def _plan_entries(
    plan: _Plan,
    chosen: list[str],
    *,
    hooks: bool,
    tool_server: bool,
    local: bool,
    project_hooks: bool = False,
) -> None:
    c = _context()
    guard_ok = _guard_on_path()
    for name in chosen:
        if hooks:
            if name == "amazon-q":
                plan.skipped.append(AMAZON_Q_SKIP)
            elif name in _HOOK_FILES:
                project_rel, user_rel = _HOOK_FILES[name]
                if name == "claude-code" and local and not plan.user:
                    project_rel = c.LOCAL_SETTINGS
                rel = user_rel if plan.user else project_rel
                found = "" if plan.user or project_hooks else _user_hook(name)
                if not guard_ok:
                    plan.skipped.append(
                        f"{name}: {GUARD_COMMAND} is not on PATH, so no hook was written "
                        "(install ananke-plexus where the assistant runs, then enable again)"
                    )
                elif found == "covers":
                    plan.skipped.append(
                        f"{name}: ~/{user_rel} already runs {GUARD_COMMAND} for these tools, so no project hook "
                        "was written (--project-hooks writes one anyway)"
                    )
                else:
                    if found.startswith("unreadable"):
                        plan.notes.append(
                            f"{name}: ~/{user_rel} {found}; no usable user-level hook was found"
                        )
                    _plan_json(plan, name, rel, local, hooks=True)
        if tool_server:
            server_rel, server_user, key = _SERVER_FILES[name]
            if plan.user and server_user is None:
                plan.skipped.append(
                    f"{name}: user-level tool servers are kept by the client itself; not written (add one with "
                    "the client's own command, e.g. `claude mcp add --scope user ananke -- ananke serve-mcp "
                    "--project .`)"
                )
                continue
            rel = str(server_user) if plan.user else server_rel
            if rel.endswith(".toml"):
                _plan_toml(plan, name, rel, local)
            else:
                _plan_json(plan, name, rel, local, hooks=False, key=key)


def _local_ok(plan: _Plan, rel: str, name: str, local: bool) -> bool:
    if not local or plan.user:
        return True
    if _context()._tracked(plan.root, rel):
        plan.skipped.append(
            f"{rel}: Git tracks it, so a change would be shared. Left alone ({name})"
        )
        return False
    plan.hidden.append(rel)
    return True


def _plan_json(
    plan: _Plan, name: str, rel: str, local: bool, *, hooks: bool, key: str = ""
) -> None:
    path = plan.base / rel
    data = json.loads(plan.texts[path]) if path in plan.texts else _read_json(path)
    try:
        changed = _add_hooks(name, data) if hooks else _add_server(data, key, name)
    except ValueError as exc:
        raise _unreadable(path, f"for this ({exc})") from exc
    label = plan.label(path)
    if isinstance(changed, str):
        plan.skipped.append(f"{label}: {changed} ({name})")
        return
    if not changed or not _local_ok(plan, rel, name, local):
        return
    plan.texts[path] = _dump(data)
    what = (
        f"run {GUARD_COMMAND} before reads, searches and edits"
        if hooks
        else "add the ananke tool server"
    )
    plan.changes.append(f"{label}: {what} ({name})")


def _plan_toml(plan: _Plan, name: str, rel: str, local: bool) -> None:
    path = plan.base / rel
    text = plan.texts[path] if path in plan.texts else _read_toml(path)
    try:
        new = _add_toml_server(text)
    except ValueError:
        plan.skipped.append(
            f"{plan.label(path)}: mcp_servers is written inline; left alone ({name})"
        )
        return
    if new is None or not _local_ok(plan, rel, name, local):
        return
    plan.texts[path] = new
    plan.changes.append(f"{plan.label(path)}: add the ananke tool server ({name})")


def _enforce_block(root: Path) -> str:
    from ananke.plexus.guard.settings import load

    c = _context()
    return ENFORCE_BLOCK_TEMPLATE.format(
        start=c.BLOCK_START, end=c.BLOCK_END, limit=load(root).read_limit
    )


def _candidate_files(root: Path, chosen: list[str], local: bool, plan: _Plan) -> list[Path]:
    c = _context()
    files = [
        root / (c.LOCAL_CLAUDE if local and n == "claude-code" else c.CLIENTS[n][0]) for n in chosen
    ]
    files += [root / c.SHARED_SETTINGS, root / c.LOCAL_SETTINGS, *plan.texts]
    return list(dict.fromkeys(files))


def _missing_dirs(files: list[Path], stops: tuple[Path, ...]) -> list[Path]:
    missing: list[Path] = []
    for file in files:
        folder = file.parent
        while folder not in stops and folder != folder.parent and not folder.exists():
            missing.append(folder)
            folder = folder.parent
    return list(dict.fromkeys(missing))


def _enable_graph_first(
    root: Path,
    *,
    clients: list[str] | None,
    session_map: bool,
    local: bool,
    dry_run: bool,
    hooks: bool,
    tool_server: bool,
    git_hooks: bool,
    enforce: bool,
    user: bool,
    project_hooks: bool = False,
) -> dict[str, Any]:
    """``enable`` with any of the graph-first flags: today's instructions, then hooks and tool-server entries."""
    c = _context()
    root = root.resolve()
    if enforce:
        hooks = tool_server = git_hooks = True
    if user and not (hooks or tool_server):
        raise c.ContextError(
            "INVALID_REQUEST", "--user applies to --hooks and --tool-server (or --enforce)"
        )
    chosen = c._choose_clients(root, clients)
    if local:
        c._exclude_path(root)
    # 1. every entry computed in memory: an unreadable file stops here, before anything is written
    plan = _Plan(root, user)
    _plan_entries(plan, chosen, hooks=hooks, tool_server=tool_server, local=local,
                  project_hooks=project_hooks)  # fmt: skip
    candidates = _candidate_files(root, chosen, local, plan)
    originals = {path: _read_bytes(path) for path in candidates}
    stops = (root, Path.home()) if user else (root,)
    created = _missing_dirs(candidates, stops)
    # 2. today's instruction blocks (and the session map), unchanged
    result = _enable_today(
        root, clients=chosen, session_map=session_map, local=local, dry_run=dry_run
    )
    # 3. the stronger block
    if enforce:
        block = _enforce_block(root)
        for name in chosen:
            relative = c.LOCAL_CLAUDE if local and name == "claude-code" else c.CLIENTS[name][0]
            target = root / c._inside(root, relative)
            current = c._read(target)
            start, end = current.find(c.BLOCK_START), current.find(c.BLOCK_END)
            if start == -1 or end == -1:
                if dry_run and not any(ch.startswith(f"{relative}:") for ch in result["skipped"]):
                    result["changes"].append(
                        f"{relative}: name the read rule and the miss command ({name})"
                    )
                continue
            new = current[:start] + block.rstrip("\n") + current[end + len(c.BLOCK_END) :]
            if new != current:
                result["changes"].append(
                    f"{relative}: name the read rule and the miss command ({name})"
                )
                if not dry_run:
                    target.write_text(new, encoding="utf-8")
    # 4. hooks and tool-server entries (recomputed: step 2 may have changed a settings file)
    if not dry_run:
        plan = _Plan(root, user)
        _plan_entries(plan, chosen, hooks=hooks, tool_server=tool_server, local=local,
                      project_hooks=project_hooks)  # fmt: skip
        for path, text in plan.texts.items():
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
        if plan.hidden:
            c._exclude_locally(root, plan.hidden)
        kept_notes = _record_state(root, originals, [d for d in created if d.exists()], user)
    else:
        kept_notes = []
    result["changes"] += plan.changes
    result["skipped"] += plan.skipped
    if git_hooks:
        from ananke.plexus.hooks.manager import install_claim_hooks

        installed = install_claim_hooks(root, dry_run=dry_run)
        result["changes"] += [f"git hooks: {line}" for line in installed["changes"]]
        result["skipped"] += [f"git hooks: {line}" for line in installed["skipped"]]
    notes = []
    if plan.changes:
        notes.append(RESTART_NOTE)
    if "codex" in chosen and (hooks or tool_server):
        notes.append("codex: project hooks and .codex/config.toml apply to trusted projects only")
    if "cursor" in chosen and hooks:
        notes.append("cursor: no hook runs before an edit, so claims rely on git hooks there")
    if hooks:
        notes += [
            f"{name}: {UNVERIFIED_HOOKS[name]}" for name in chosen if name in UNVERIFIED_HOOKS
        ]
    notes += plan.notes + kept_notes
    result.update({"hooks": hooks, "tool_server": tool_server, "user": user, "notes": notes})
    return result


def _has_mark(data: bytes) -> bool:
    marks = (*_OUR_MARKS, _context().BLOCK_START)
    return any(mark.encode("utf-8") in data for mark in marks)


def _restore_for(original: bytes | None, after: bytes, private: bool) -> dict[str, Any]:
    """How disable puts ``original`` back from ``after``, keeping as little of the earlier text as possible.

    ``remove`` (enable created the file) and ``splice`` (enable only inserted: kept are the lengths of the unchanged
    head and tail and the whitespace enable dropped between them) hold no earlier content. Only when enable rewrote
    the file is the earlier text kept (``copy``), and only in the private state file in the common git dir;
    elsewhere the undo is ``structural``.
    """
    if original is None:
        return {"kind": "remove"}
    limit = min(len(original), len(after))
    head = 0
    while head < limit and original[head] == after[head]:
        head += 1
    tail = 0
    while tail < limit - head and original[-1 - tail] == after[-1 - tail]:
        tail += 1
    gap = original[head : len(original) - tail]
    if not gap.strip():
        return {"kind": "splice", "head": head, "tail": tail, "gap": gap.decode("ascii")}
    if private:
        with suppress(UnicodeDecodeError):
            return {"kind": "copy", "text": original.decode("utf-8")}
    return {"kind": "structural"}


def _original_from(record: dict[str, Any], current: bytes) -> tuple[bool, bytes | None]:
    """(ok, the bytes before enable) rebuilt from ``current`` and a clean record; ok is False when it cannot be."""
    if record.get("invalid") or _sha(current) != record["written"]:
        return False, None
    restore = record["restore"]
    kind = restore["kind"]
    if kind == "remove":
        return _has_mark(current), None
    if kind == "splice":
        head, tail = restore["head"], restore["tail"]
        if head + tail > len(current) or not _has_mark(current[head : len(current) - tail]):
            return False, None
        rebuilt = current[:head] + restore["gap"].encode("ascii") + current[len(current) - tail :]
    elif kind == "copy":
        rebuilt = restore["text"].encode("utf-8")
    else:
        return False, None
    return _sha(rebuilt) == record["before"], rebuilt


def _record_state(
    root: Path,
    originals: dict[Path, bytes | None],
    created: list[Path],
    user: bool,
    *,
    always: bool = False,
) -> list[str]:
    """Remember, per file this run changed, how to put it back; returns notes for the output.

    Never a copy of earlier content in the project or anywhere another user can read it: see :func:`_restore_for`.
    With ``always`` a state is written even when it names no file (it then says only "enable ran here"). A state
    whose bytes would not change is not written again.
    """
    private = _in_common_dir(root)
    state = _load_state(root)
    state["user"] = (
        state["user"] or state["says_user"] or user
    )  # only recorded: read back, it is trusted or not
    labels = {path: label for label, path in _allowed_files(root, state["user"]).items()}
    files: dict[str, Any] = {k: v for k, v in state["files"].items() if not v.get("invalid")}
    structural = False
    for path, before in originals.items():
        after = _read_bytes(path)
        label = labels.get(path)
        if after == before or after is None or label is None:
            continue
        original: bytes | None = before
        known = files.get(label)
        if known is not None and before is not None:
            ok, rebuilt = _original_from(known, before)
            if ok:
                original = (
                    rebuilt  # a second enable: still undo to the file as it was before the first
                )
        restore = _restore_for(original, after, private)
        structural |= restore["kind"] == "structural"
        files[label] = {
            "written": _sha(after),
            "before": None if restore["kind"] == "structural" else _sha(original),
            "restore": restore,
        }
    folders = {*state["dirs"], *(_label_of(root, d) for d in created)}
    if not files and not folders and not always:
        return []
    record = {
        "version": STATE_VERSION,
        "user": state["user"],
        "files": files,
        "dirs": sorted(folders),
    }
    text = json.dumps(record, indent=1) + "\n"
    target = _state_path(root)
    with suppress(
        OSError
    ):  # never through a link, never over a file of someone else: then nothing is kept
        if state["found"] != "ok" or _read_bytes(target) != text.encode("utf-8"):
            _write_private(target, text)
    return [STRUCTURAL_NOTE] if structural else []


def _structural_files(gate: _Gate) -> list[tuple[Path, str, str | None]]:
    """Every listed file graph-first entries may live in: (path, client, the key of its servers or None)."""
    c = _context()
    found: list[tuple[Path, str, str | None]] = []
    for name, (project_rel, user_rel) in _HOOK_FILES.items():
        rels = [project_rel, f"~/{user_rel}"]
        if name == "claude-code":
            rels.append(c.LOCAL_SETTINGS)
        found += [(gate.files[r], name, None) for r in rels if r in gate.files]
    for name, (project_rel, user_server, key) in _SERVER_FILES.items():
        rels = [project_rel] + ([f"~/{user_server}"] if user_server else [])
        found += [(gate.files[r], name, key) for r in rels if r in gate.files]
    return found


def _undo_graph_first(
    root: Path,
    state: dict[str, Any],
    gate: _Gate,
    changes: list[str],
    ignored: list[str],
    *,
    dry_run: bool,
) -> list[str]:
    """Put back the files enable wrote, byte for byte where the state allows it, else take out only our entries.

    Returns notes. Every change goes through ``gate``; a state entry naming another file is reported and skipped.
    """
    notes: list[str] = []
    done: set[Path] = set()
    for label, record in state["files"].items():
        path = gate.files.get(label)
        if path is None or not gate.allows(path):
            ignored.append(f"{label}: {IGNORED_NOTE}")
            continue
        if record.get("invalid") or record["restore"]["kind"] == "structural":
            if STRUCTURAL_NOTE not in notes and not record.get("invalid"):
                notes.append(STRUCTURAL_NOTE)
            continue
        current = _read_bytes(path)
        if current is None:
            continue
        ok, original = _original_from(record, current)
        if not ok:
            continue  # changed since enable: only our entries come out, below
        done.add(path)
        if not dry_run:
            if original is None:
                gate.delete(path)
            else:
                gate.put_bytes(path, original)
        changes.append(f"{label}: put back as it was before enable")
    for path, name, key in _structural_files(gate):
        if path in done or not path.is_file() or not gate.allows(path):
            continue
        label = _label_of(root, path)
        if path.suffix == ".toml":
            text = _context()._read(path)
            new = _remove_toml_server(text)
            if new != text:
                if not dry_run:
                    if new.strip():
                        gate.put_text(path, new)
                    else:
                        gate.delete(path)
                changes.append(f"{label}: removed the ananke tool server")
            continue
        data = _read_json_or_none(path)
        if data is None:
            continue  # an unreadable file is left alone, as everywhere here
        removed = _remove_server(data, key) if key else _remove_hooks(name, data)
        if not removed:
            continue
        if not dry_run:
            if _empty(data, name):
                gate.delete(path)
            else:
                gate.put_text(path, _dump(data))
        what = "removed the ananke tool server" if key else f"removed the {GUARD_COMMAND} hook"
        changes.append(f"{label}: {what}")
    return notes


def _finish_undo(root: Path, state: dict[str, Any], gate: _Gate, ignored: list[str]) -> None:
    """Remove the state file and the folders enable created, when they are empty now and on the list."""
    gate.forget_state(root)
    folders = []
    for label in state["dirs"]:
        folder = Path.home() / label[2:] if label.startswith("~/") else root / label
        if label.startswith(("/", "..")) or ".." in Path(label).parts:
            ignored.append(f"{label}: {IGNORED_NOTE}")
            continue
        folders.append((label, folder))
    for label, folder in sorted(folders, key=lambda f: len(f[1].parts), reverse=True):
        import os

        if os.path.normpath(folder) not in gate.dirs:
            ignored.append(f"{label}: {IGNORED_NOTE}")
            continue
        gate.remove_dir(folder)
