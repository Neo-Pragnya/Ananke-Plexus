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
    ``hooks``, ``tool_server``, ``git_hooks``, ``enforce`` and ``user`` are graph-first.md §3.2 (not built yet).
    """
    if hooks or tool_server or git_hooks or enforce or user:
        raise NotImplementedError(
            f"{_SPEC} §3.2: enable --hooks/--tool-server/--git-hooks/--enforce/--user"
        )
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


def _remove_hook(path: Path, relative: str, changes: list[str]) -> None:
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
    if settings:
        path.write_text(json.dumps(settings, indent=2) + "\n", encoding="utf-8")
    else:
        path.unlink()
    changes.append(f"{relative}: removed the hook")


def disable(root: Path, *, dry_run: bool = False) -> dict[str, Any]:
    """Remove exactly what ``enable`` added, shared or local, for every client, and leave everything else.

    ``dry_run`` (list what would be removed) is graph-first.md §3.5 (not built yet).
    """
    if dry_run:
        raise NotImplementedError(f"{_SPEC} §3.5: disable --dry-run")
    c = _context()
    root = root.resolve()
    changes: list[str] = []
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
        if kept and kept != header.strip():
            target.write_text(kept + "\n", encoding="utf-8")
        else:
            target.unlink()
        changes.append(f"{relative}: removed the block")
    for relative in (c.SHARED_SETTINGS, c.LOCAL_SETTINGS):
        c._remove_hook(root / c._inside(root, relative), relative, changes)
    found = c._git(root, "rev-parse", "--git-path", "info/exclude")
    if found is not None:
        exclude = root / found.strip()
        text = c._read(exclude)
        if c.EXCLUDE_START in text:
            exclude.write_text(c._remove_exclude_block(text), encoding="utf-8")
            changes.append(".git/info/exclude: removed our lines")
    return {"changes": changes, "enabled": False}
