"""Strings a search line by line cannot see (docs/reference/graph-first.md §2.1, ``literal``).

``git grep`` finds a text that stands on one line of the source. A string joined from adjacent literals, one written
with escapes or wrapped in a docstring, and a string whose middle is only known at run time do not. This module reads
them from the syntax tree: every string as its fixed parts, with a gap where a run-time value goes.
"""

from __future__ import annotations

import ast
import re
from collections.abc import Sequence
from pathlib import Path
from typing import Any

_SPEC = "docs/reference/graph-first.md"

MAX_FILES = 60  # parsed for one question, those holding most of its words first
MAX_WORDS = 4  # of the question looked up to choose the files: the longest
GAP = "\0"  # a run-time value between two fixed parts
_WORD = re.compile(r"[^\W_]\w*")
_PLACE = re.compile(r"\{[^{}]*\}|%(?:\(\w+\))?[-#0 +]*\d*(?:\.\d+)?[srdifgxeoXEG]")

Parts = list[str]


def _plain(text: str) -> str:
    """Whitespace as one space: a wrapped docstring reads as its sentence."""
    return re.sub(r"\s+", " ", text)


def _template(text: str) -> str:
    return _PLACE.sub(GAP, text).replace("{{", "{").replace("}}", "}")


def rendered(node: ast.AST) -> tuple[str, str] | None:
    """(how the string is made, its text with :data:`GAP` for each run-time value); ``None``: no string here."""
    if isinstance(node, ast.Constant):
        return ("string", node.value) if isinstance(node.value, str) else None
    if isinstance(node, ast.JoinedStr):
        text = "".join(
            v.value if isinstance(v, ast.Constant) and isinstance(v.value, str) else GAP
            for v in node.values
        )
        return "f-string part", text
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        operands: list[ast.AST] = []
        stack: list[ast.AST] = [node]
        while stack:
            item = stack.pop()
            if isinstance(item, ast.BinOp) and isinstance(item.op, ast.Add):
                stack += [item.right, item.left]
            else:
                operands.append(item)
        found = [rendered(item) for item in operands]
        if not any(found):
            return None
        return "concatenation part", "".join(f[1] if f else GAP for f in found)
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Mod):
        left = rendered(node.left)
        return ("%-format template", _template(left[1])) if left else None
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
        held = rendered(node.func.value)
        if held is None:
            return None
        if node.func.attr == "format":
            return "format template", _template(held[1])
        if node.func.attr == "join" and len(node.args) == 1:
            items = node.args[0]
            if isinstance(items, (ast.List, ast.Tuple)) and items.elts:
                pieces = [rendered(item) for item in items.elts]
                return "joined list", held[1].join(p[1] if p else GAP for p in pieces)
    return None


def spans(query: str, text: str) -> bool:
    """Whether ``query`` can be (part of) ``text`` with something in its gaps: ``"kiln k1 is hot"`` in
    ``"kiln GAP is hot"``. At least half of the question must stand in the fixed parts, two words of it at least."""
    asked = _PLACE.sub(GAP, query)
    if GAP in asked and asked in text:
        return True
    parts = text.split(GAP)
    if len(parts) < 2:
        return False
    for first in range(len(parts)):
        starts = [0] if first else []  # the question may begin inside the value before this part
        head = parts[first]
        begins = (
            [n for n in range(len(head)) if query.startswith(head[n:])]
            if first < len(parts) - 1
            else []
        )
        for at, held in [(len(head) - n, head[n:]) for n in begins] + [(n, "") for n in starts]:
            fixed, place, whole = held, at, True
            for number in range(first if not held else first + 1, len(parts)):
                part = parts[number]
                if not part:
                    place = len(query) if number == len(parts) - 1 else place
                    continue
                found = query.find(part, place)
                if found >= 0:
                    fixed += part
                    place = found + len(part)
                    continue
                tail = next((n for n in range(len(part), 0, -1) if query.endswith(part[:n])
                             and len(query) - n >= place), 0)  # fmt: skip
                fixed += part[:tail]
                place = len(query)
                break
            whole = place >= len(query)
            if whole and len(fixed.strip()) * 2 >= len(query) and len(_WORD.findall(fixed)) >= 2:
                return True
    return False


def candidate_files(root: Path, query: str, scope: str | None) -> tuple[list[str], int]:
    """Python files holding the question's longest words (half of them at least), and how many more there were."""
    from ananke.plexus.questions import _grep, _within

    words = sorted({w for w in _WORD.findall(_PLACE.sub(" ", query))}, key=lambda w: (-len(w), w))
    counts: dict[str, int] = {}
    for word in words[:MAX_WORDS]:
        for rel in {p for p, _ in _grep(root, "-F", "-e", word)}:
            if rel.endswith((".py", ".pyi")) and _within(rel, scope):
                counts[rel] = counts.get(rel, 0) + 1
    enough = (min(len(words), MAX_WORDS) + 1) // 2
    ordered = sorted((r for r, n in counts.items() if n >= enough), key=lambda r: (-counts[r], r))
    return ordered[:MAX_FILES], max(0, len(ordered) - MAX_FILES)


def search(
    root: Path, query: str, match: str, scope: str | None, known: Sequence[tuple[str, int]]
) -> dict[str, Any]:
    """Strings holding ``query`` that the line search did not give: ``rows`` (code), ``docstrings`` (``path:line`` to
    the definition), ``files`` read, and what could not be read (``unread``: past the limit; ``broken``: no tree)."""
    from ananke.plexus.graph.facts import is_test_path
    from ananke.plexus.lookup import _trees, walk_named

    files, unread = candidate_files(root, query, scope)
    seen = set(known)
    rows: list[dict[str, Any]] = []
    docstrings: dict[str, str] = {}
    broken: list[str] = []
    flat = _plain(query)
    for rel in files:
        trees = _trees(root, rel)
        if not trees:
            broken.append(rel)
        for _, tree, where in trees:
            inside: set[int] = set()
            for node, symbol, _cls, parent in walk_named(tree):
                if id(parent) in inside:
                    inside.add(id(node))
                    continue
                made = rendered(node)
                if made is None:
                    continue
                inside.add(id(node))
                how, text = made
                line = where[node.lineno - 1] if where else node.lineno
                last = node.end_lineno or node.lineno
                last = where[last - 1] if where else last
                if any((rel, n) in seen for n in range(line, last + 1)):
                    continue
                if isinstance(parent, ast.Expr):
                    if flat in _plain(text):
                        docstrings[f"{rel}:{line}"] = symbol
                        seen.add((rel, line))
                    continue
                fixed = GAP not in text
                if match == "exact":
                    hit = fixed and text == query
                elif match == "prefix":
                    hit = text.startswith(query)
                else:
                    hit = query in text or flat in _plain(text) or spans(query, text)
                if hit:
                    seen.add((rel, line))
                    rows.append(
                        {
                            "symbol": symbol,
                            "path": rel,
                            "line": line,
                            "role": "joined string" if fixed else how,
                            "text": _plain(text).replace(GAP, "{...}").strip()[:80],
                            "test": is_test_path(rel),
                            "partial": not fixed,
                            "_last": last,
                        }
                    )
    rows.sort(key=lambda r: (r["test"], not r["symbol"], r["path"], r["line"]))
    return {
        "rows": rows,
        "docstrings": docstrings,
        "files": len(files),
        "unread": unread,
        "broken": broken,
    }
