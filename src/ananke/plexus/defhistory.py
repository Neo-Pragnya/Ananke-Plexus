"""``symbol NAME --history`` and ``table NAME --history``: the commits where a definition's own text changed.

From git alone: the file's commits (newest first, at most ``MAX_SCANNED``), the definition cut out of the file at
each one (a function, method, class or module-level assignment by its name; a table's ``CREATE TABLE`` statement
to its closing bracket) and compared with the commit before. Renames of the file are not followed; a table whose
statement is built at run time is not seen.
"""

from __future__ import annotations

import ast
import difflib
import re
import warnings
from pathlib import Path
from typing import Any

MAX_SCANNED = 200
MAX_LISTED = 20
MAX_FILES = 3


def _symbol_text(text: str | None, parts: list[str]) -> str | None:
    if text is None:
        return None
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            tree = ast.parse(text)
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return None
    body: list[ast.stmt] = tree.body
    node: ast.stmt | None = None
    for i, part in enumerate(parts):
        node = next((n for n in body if _named(n, part)), None)
        if (
            node is None and i == 0 and len(parts) == 1
        ):  # a nested definition: the first one of that name
            node = next(
                (n for n in ast.walk(tree) if isinstance(n, ast.stmt) and _named(n, part)), None
            )
        if node is None:
            return None
        body = getattr(node, "body", [])
    if node is None:
        return None
    lines = text.splitlines()
    start = min([node.lineno, *(d.lineno for d in getattr(node, "decorator_list", []))])
    return "\n".join(line.rstrip() for line in lines[start - 1 : node.end_lineno or node.lineno])


def _named(node: ast.AST, name: str) -> bool:
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
        return node.name == name
    if isinstance(node, ast.Assign):
        return any(isinstance(t, ast.Name) and t.id == name for t in node.targets)
    return (
        isinstance(node, ast.AnnAssign)
        and isinstance(node.target, ast.Name)
        and node.target.id == name
    )


def _table_text(text: str | None, name: str) -> str | None:
    """The ``CREATE TABLE name (...)`` statement, whitespace collapsed, or None."""
    if text is None:
        return None
    pattern = rf"create\s+(?:temp\w*\s+)?table\s+(?:if\s+not\s+exists\s+)?[\"`\[]?{re.escape(name)}[\"`\]]?\s*\("
    found = re.search(pattern, text, re.IGNORECASE)
    if found is None:
        return None
    depth, end = 0, len(text)
    for i in range(found.end() - 1, len(text)):
        depth += {"(": 1, ")": -1}.get(text[i], 0)
        if depth == 0:
            end = i + 1
            break
    return "\n".join(
        " ".join(row.split()) for row in text[found.start() : end].splitlines() if row.strip()
    )


def _history(root: Path, head: str, path: str, cut: Any) -> list[str]:
    """Rows, newest first: ``<sha> <date> first seen | changed (+a -b lines) | removed  <subject>``."""
    from ananke.plexus.context import _git

    log = _git(root, "log", f"--max-count={MAX_SCANNED}", "--format=%H%x09%h%x09%ad%x09%s", "--date=short",
               head, "--", path) or ""  # fmt: skip
    commits = [row.split("\t", 3) for row in log.splitlines() if row.count("\t") >= 3]
    seen: dict[str, Any] = {}

    def at(ref: str) -> Any:  # the definition's text at a commit, each commit read once
        sha = _git(root, "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}")
        if sha is None:
            return None
        sha = sha.strip()
        if sha not in seen:
            seen[sha] = cut(_git(root, "show", f"{sha}:{path}"))
        return seen[sha]

    rows = []
    for (
        sha,
        short,
        day,
        subject,
    ) in commits:  # each commit against its first parent (merges included)
        now, before = at(sha), at(f"{sha}^")
        if now == before:
            continue
        if before is None:
            kind = "first seen"
        elif now is None:
            kind = "removed"
        else:
            diff = list(
                difflib.unified_diff(before.splitlines(), now.splitlines(), lineterm="", n=0)
            )
            plus = sum(1 for d in diff if d.startswith("+") and not d.startswith("+++"))
            minus = sum(1 for d in diff if d.startswith("-") and not d.startswith("---"))
            kind = f"changed (+{plus} -{minus} lines)"
        title = subject if len(subject) <= 60 else subject[:57] + "..."
        rows.append(f"{short} {day} {kind}  {title}")
    if len(commits) >= MAX_SCANNED:
        rows.append(f"(only the newest {MAX_SCANNED} commits of {path} were read)")
    return rows


def _head(root: Path, rev: str | None) -> str:
    from ananke.plexus.context import ContextError, _git

    head = rev or "HEAD"
    if _git(root, "rev-parse", "--verify", "--quiet", f"{head}^{{commit}}") is None:
        raise ContextError("INVALID_REQUEST", f"{head} is not a commit here")
    return head


def _label(root: Path, head: str) -> str:
    """``REV (sha12)``: the revision a history ends at, as asked and as the commit it names."""
    from ananke.plexus.context import _git

    sha = (_git(root, "rev-parse", "--verify", "--quiet", f"{head}^{{commit}}") or "").strip()
    return f"{head} ({sha[:12]})" if sha and not sha.startswith(head) else head


def _section(root: Path, head: str, path: str, what: str, cut: Any) -> list[str]:
    rows = _history(root, head, path, cut)
    changes = [r for r in rows if not r.startswith("(")]
    lines = [f"{what} in {path}: {len(changes)} commit{'' if len(changes) == 1 else 's'} changed its text "
             f"(newest first, from {head}):"]  # fmt: skip
    lines += rows[:MAX_LISTED] + (
        [f"... and {len(rows) - MAX_LISTED} more"] if len(rows) > MAX_LISTED else []
    )
    if changes:
        lines.append(f"last changed {changes[0].split(' ', 2)[1]} ({changes[0].split(' ', 1)[0]}); first seen "
                     + (changes[-1].split(" ", 2)[1] if "first seen" in changes[-1] else "before the commits read"))  # fmt: skip
    return lines


def symbol_history(
    root: Path, name: str, *, path: str | None = None, rev: str | None = None
) -> dict[str, Any]:
    """``context symbol NAME --history [--path P] [--rev R]``."""
    from ananke.plexus.context import ContextError, _inside, _matches, fresh_graph
    from ananke.plexus.questions import _finish
    from ananke.plexus.revs import Tree

    root = root.resolve()
    head = _head(root, rev)
    parts = name.split(".")
    if not all(p.isidentifier() for p in parts):
        raise ContextError(
            "INVALID_REQUEST", f"{name!r} isn't a symbol name: try add or Cart.total"
        )
    if path:
        places = [(_inside(root, path), tuple(parts))]
    else:  # resolved where the history ends: at --rev from that commit's own files, not the working tree
        graph = fresh_graph(root) if rev is None else Tree(root, head).graph()
        found = _matches(graph, name, None)
        places = list(
            dict.fromkeys(
                (n.path, tuple(n.name.split("."))) for n in found if n.path.endswith(".py")
            ).keys()
        )
        if not places:
            where = "in the working tree" if rev is None else f"at {_label(root, head)}"
            raise ContextError(
                "NOT_FOUND", f"no symbol named {name} {where}; give its file with --path"
            )
    lines: list[str] = []
    for rel, names in places[:MAX_FILES]:
        lines += _section(
            root, head, rel, ".".join(names), lambda t, n=names: _symbol_text(t, list(n))
        )
    if len(places) > MAX_FILES:
        lines.append(
            f"... and {len(places) - MAX_FILES} more definitions named {name} (narrow with --path)"
        )
    if rev is not None:  # the history stops there, whatever the working tree holds
        lines.append(f"history ends at {_label(root, head)}, not the working tree")
    found_any = any(
        "changed its text" in ln and not ln.split(": ", 1)[1].startswith("0 ") for ln in lines
    )
    return _finish(root, lines, [], {"found": found_any, "definitions": len(places)})


def table_history(root: Path, name: str, *, rev: str | None = None) -> dict[str, Any]:
    """``context table NAME --history [--rev R]``: commits where its ``CREATE TABLE`` statement (the column
    definitions) changed, per file that holds one at the revision."""
    from ananke.plexus.context import ContextError, _git
    from ananke.plexus.questions import _finish

    root = root.resolve()
    head = _head(root, rev)
    if not re.fullmatch(r"[A-Za-z_][\w.]*", name):
        raise ContextError("INVALID_REQUEST", f"{name!r} isn't a table name")
    listed = _git(root, "grep", "-l", "-i", "-I", "-w", "-F", "-e", name, head, "--", ".") or ""
    files = [row.split(":", 1)[1] for row in listed.splitlines() if ":" in row]
    holding = [f for f in files if _table_text(_git(root, "show", f"{head}:{f}"), name) is not None]
    holding.sort(
        key=lambda f: (f.startswith(("tests/", "test/")) or "/tests/" in f, f)
    )  # code before tests
    if not holding:
        at = _label(root, head) if rev else head
        lines = [f"no file at {at} holds a CREATE TABLE {name} statement written out (one built at run time is not "
                 "seen); `ananke context literal --history` counts lines holding a text instead"]  # fmt: skip
        return _finish(root, lines, [], {"found": False})
    lines = []
    for rel in holding[:MAX_FILES]:
        lines += _section(root, head, rel, f"CREATE TABLE {name}", lambda t: _table_text(t, name))
    if len(holding) > MAX_FILES:
        lines.append(
            f"... and {len(holding) - MAX_FILES} more files hold it: {', '.join(holding[MAX_FILES:6])}"
        )
    if rev is not None:
        lines.append(f"history ends at {_label(root, head)}, not the working tree")
    return _finish(root, lines, [], {"found": True, "files": len(holding)})
