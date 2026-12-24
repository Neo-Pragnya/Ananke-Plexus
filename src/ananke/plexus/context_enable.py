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
) -> dict[str, Any]:
    """Make a project use the graph by default: short instructions where each assistant looks for them.

    With ``local``, nothing is shared: files stay out of commits, and a file Git already tracks is left alone.
    ``session_map`` also loads the map at the start of every Claude Code session, which costs its tokens each time.
    ``hooks``, ``tool_server``, ``git_hooks``, ``enforce`` and ``user`` are graph-first.md §3.2: without them this
    does exactly what it always did.
    """
    if hooks or tool_server or git_hooks or enforce or user:
        return _enable_graph_first(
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
        )
    return _enable_today(
        root, clients=clients, session_map=session_map, local=local, dry_run=dry_run
    )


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


def _remove_hook(path: Path, relative: str, changes: list[str], *, dry_run: bool = False) -> None:
    c = _context()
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
        path.write_text(json.dumps(settings, indent=2) + "\n", encoding="utf-8")
    else:
        path.unlink()
    changes.append(f"{relative}: removed the hook")


def disable(root: Path, *, dry_run: bool = False) -> dict[str, Any]:
    """Remove exactly what ``enable`` added, shared or local, for every client, and leave everything else.

    Graph-first entries (§3.5): a file ``enable`` wrote and nobody changed since is put back byte for byte (or removed
    when ``enable`` created it); otherwise only our guard hooks and ``ananke`` tool-server entries are taken out.
    User-level files are touched only when ``enable --user`` wrote them. ``dry_run`` lists and changes nothing.
    """
    c = _context()
    root = root.resolve()
    changes: list[str] = []
    state = _load_state(root)
    _undo_graph_first(root, state, changes, dry_run=dry_run)
    places = {v[0]: v[1] for v in c.CLIENTS.values()} | {c.LOCAL_CLAUDE: ""}
    for relative, header in places.items():
        target = root / c._inside(root, relative)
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
            target.write_text(kept + "\n", encoding="utf-8")
        else:
            target.unlink()
        changes.append(f"{relative}: removed the block")
    for relative in (c.SHARED_SETTINGS, c.LOCAL_SETTINGS):
        if dry_run:
            c._remove_hook(root / c._inside(root, relative), relative, changes, dry_run=True)
        else:
            c._remove_hook(root / c._inside(root, relative), relative, changes)
    found = c._git(root, "rev-parse", "--git-path", "info/exclude")
    if found is not None:
        exclude = root / found.strip()
        text = c._read(exclude)
        if c.EXCLUDE_START in text:
            if not dry_run:
                exclude.write_text(c._remove_exclude_block(text), encoding="utf-8")
            changes.append(".git/info/exclude: removed our lines")
    if not dry_run:
        _finish_undo(root, state)
    if dry_run:
        return {"changes": changes, "enabled": True, "dry_run": True}
    return {"changes": changes, "enabled": False}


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
GIT_HOOKS_LATER = "--git-hooks: the pre-commit and pre-push claim checks arrive with the claims work package; nothing written"
RESTART_NOTE = "start new sessions to pick this up"

ENFORCE_BLOCK_TEMPLATE = """{start}
## Reading this repository

Read code through the graph first: `ananke context outline FILE`, `symbol NAME`, `callers NAME`, and `literal TEXT`, `constant NAME`, `table NAME`, `config KEY`, `tests NAME` for string facts, lists, SQL tables, settings and tests. Start with `ananke context map` if you haven't seen this repository. They include uncommitted edits.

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


def _load_state(root: Path) -> dict[str, Any]:
    try:
        loaded = json.loads(_state_path(root).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"files": {}, "dirs": []}
    if not isinstance(loaded, dict):
        return {"files": {}, "dirs": []}
    loaded.setdefault("files", {})
    loaded.setdefault("dirs", [])
    return loaded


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

    def label(self, path: Path) -> str:
        try:
            return path.relative_to(self.root).as_posix()
        except ValueError:
            return "~/" + path.relative_to(Path.home()).as_posix()

    def current(self, path: Path) -> str:
        return self.texts[path] if path in self.texts else _context()._read(path)


def _plan_entries(
    plan: _Plan, chosen: list[str], *, hooks: bool, tool_server: bool, local: bool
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
                if not guard_ok:
                    plan.skipped.append(
                        f"{name}: {GUARD_COMMAND} is not on PATH, so no hook was written "
                        "(install ananke-plexus where the assistant runs, then enable again)"
                    )
                else:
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
    _plan_entries(plan, chosen, hooks=hooks, tool_server=tool_server, local=local)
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
        _plan_entries(plan, chosen, hooks=hooks, tool_server=tool_server, local=local)
        for path, text in plan.texts.items():
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
        if plan.hidden:
            c._exclude_locally(root, plan.hidden)
        _record_state(root, originals, [d for d in created if d.exists()])
    result["changes"] += plan.changes
    result["skipped"] += plan.skipped
    if git_hooks:
        result["skipped"].append(GIT_HOOKS_LATER)
    notes = []
    if plan.changes:
        notes.append(RESTART_NOTE)
    if "codex" in chosen and (hooks or tool_server):
        notes.append("codex: project hooks and .codex/config.toml apply to trusted projects only")
    if "cursor" in chosen and hooks:
        notes.append("cursor: no hook runs before an edit, so claims rely on git hooks there")
    result.update({"hooks": hooks, "tool_server": tool_server, "user": user, "notes": notes})
    return result


def _record_state(root: Path, originals: dict[Path, bytes | None], created: list[Path]) -> None:
    """Remember, per file this run changed, its bytes before and a hash of what was written."""
    state = _load_state(root)
    for path, before in originals.items():
        after = _read_bytes(path)
        if after == before:
            continue
        key = str(path)
        record = state["files"].get(key)
        original = (
            record["original"] if record else (None if before is None else before.decode("utf-8"))
        )
        state["files"][key] = {"original": original, "written": _sha(after)}
    state["dirs"] = sorted({*state["dirs"], *(str(d) for d in created)})
    if not state["files"] and not state["dirs"]:
        return
    target = _state_path(root)
    if target.parent.is_symlink() or target.is_symlink():
        return  # never write through a link (as the board refuses to)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(state, indent=1) + "\n", encoding="utf-8")


def _structural_files(root: Path, state: dict[str, Any]) -> list[tuple[Path, str]]:
    """Every file graph-first entries may live in, with its client: the project's, and user files enable wrote."""
    c = _context()
    home = Path.home()
    found: list[tuple[Path, str]] = []
    for name, (project_rel, user_rel) in _HOOK_FILES.items():
        found.append((root / project_rel, name))
        if name == "claude-code":
            found.append((root / c.LOCAL_SETTINGS, name))
        if str(home / user_rel) in state["files"]:
            found.append((home / user_rel, name))
    for name, (project_rel, user_server, _key) in _SERVER_FILES.items():
        found.append((root / project_rel, name))
        if user_server is not None and str(home / user_server) in state["files"]:
            found.append((home / user_server, name))
    return found


def _undo_graph_first(
    root: Path, state: dict[str, Any], changes: list[str], *, dry_run: bool
) -> None:
    plan = _Plan(root, False)
    done: set[str] = set()
    for key, record in state["files"].items():
        path = Path(key)
        current = _read_bytes(path)
        if current is None or _sha(current) != record.get("written"):
            continue  # changed since enable: only our entries come out, below
        done.add(key)
        original = record.get("original")
        if not dry_run:
            if original is None:
                path.unlink()
            else:
                path.write_bytes(original.encode("utf-8"))
        changes.append(f"{plan.label(path)}: put back as it was before enable")
    servers = {project_rel: key for project_rel, _u, key in _SERVER_FILES.values()}
    servers |= {user_rel: key for _p, user_rel, key in _SERVER_FILES.values() if user_rel}
    for path, name in _structural_files(root, state):
        if str(path) in done or not path.is_file():
            continue
        label = plan.label(path)
        rel = label.removeprefix("~/")
        if path.suffix == ".toml":
            text = _context()._read(path)
            new = _remove_toml_server(text)
            if new != text:
                if not dry_run:
                    path.write_text(new, encoding="utf-8") if new.strip() else path.unlink()
                changes.append(f"{label}: removed the ananke tool server")
            continue
        data = _read_json_or_none(path)
        if data is None:
            continue  # an unreadable file is left alone, as everywhere here
        removed = (
            _remove_server(data, servers[rel]) if rel in servers else _remove_hooks(name, data)
        )
        if not removed:
            continue
        if not dry_run:
            if _empty(data, name):
                path.unlink()
            else:
                path.write_text(_dump(data), encoding="utf-8")
        what = (
            "removed the ananke tool server"
            if rel in servers
            else f"removed the {GUARD_COMMAND} hook"
        )
        changes.append(f"{label}: {what}")


def _finish_undo(root: Path, state: dict[str, Any]) -> None:
    """Remove the state file and the folders enable created, when they are empty now."""
    target = _state_path(root)
    if target.is_file():
        target.unlink()
    for folder in sorted(
        (Path(d) for d in state["dirs"]), key=lambda p: len(p.parts), reverse=True
    ):
        with suppress(OSError):  # not empty, or already gone: keep it
            folder.rmdir()
