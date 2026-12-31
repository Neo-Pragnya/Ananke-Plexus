"""Tests that mention a text (docs/reference/graph-first.md §2.1, ``tests --mentions``).

"Which tests name this function, this refusal word, this page?" A test may hold it as a name, an attribute, a string, or
in the values and ids of its parameters. Read from the syntax trees of the test files a text search selects.
"""

from __future__ import annotations

import ast
import re
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Any

_SPEC = "docs/reference/graph-first.md"
MAX_TEST_FILES = 200  # read for one question

HOWS = (
    "name",
    "attribute",
    "import",
    "parametrised id",
    "parameter",
    "string",
    "docstring",
    "text",
)


def _parameters(node: ast.AST) -> dict[int, str]:
    """Nodes inside a function's or class's decorators: ``parametrised id`` under ``id=``/``ids=``, else
    ``parameter``."""
    marks: dict[int, str] = {}
    for decorator in getattr(node, "decorator_list", ()):
        for inner in ast.walk(decorator):
            marks.setdefault(id(inner), "parameter")
        for inner in ast.walk(decorator):
            if isinstance(inner, ast.keyword) and inner.arg in ("id", "ids"):
                for held in ast.walk(inner.value):
                    marks[id(held)] = "parametrised id"
    return marks


def in_file(root: Path, rel: str, named: Callable[[str], bool], held: Callable[[str], bool]) -> list[dict[str, Any]] | None:  # fmt: skip
    """Where ``rel`` holds it: ``named`` judges identifiers, ``held`` strings. ``None``: the file does not parse."""
    from ananke.plexus.lookup import _trees, walk_named

    trees = _trees(root, rel)
    if not trees:
        return None
    rows: dict[tuple[str, str], dict[str, Any]] = {}
    for _, tree, where in trees:
        marks: dict[int, str] = {}
        for node, symbol, _cls, parent in walk_named(tree):
            marks.update(_parameters(node))
            how = text = ""
            if isinstance(node, ast.Name) and named(node.id):
                how, text = "name", node.id
            elif isinstance(node, ast.Attribute) and named(node.attr):
                how, text = "attribute", node.attr
            elif isinstance(node, ast.arg) and named(node.arg):
                how, text = "name", node.arg
            elif isinstance(node, ast.alias) and any(named(p) for p in node.name.split(".")):
                how, text = "import", node.name
            elif (
                isinstance(node, ast.Constant) and isinstance(node.value, str) and held(node.value)
            ):
                how, text = ("docstring" if isinstance(parent, ast.Expr) else "string"), node.value
            if not how:
                continue
            if how in ("name", "attribute", "string"):
                how = marks.get(id(node), how)
            line = int(getattr(node, "lineno", 0) or getattr(parent, "lineno", 1))
            line = where[line - 1] if where else line
            rows.setdefault((symbol, how), {"path": rel, "line": line, "symbol": symbol, "how": how,
                                            "text": " ".join(text.split())[:80]})  # fmt: skip
    return sorted(rows.values(), key=lambda r: (r["line"], HOWS.index(r["how"])))


def mentioning_tests(root: Path, text: str, *, path: str | None = None) -> dict[str, Any]:
    """``context tests --mentions TEXT``: test files and test functions whose source holds TEXT as a name, an
    attribute, a string or a parametrised id. A path is also looked for by its last part, and says so."""
    from ananke.plexus import questions as q
    from ananke.plexus.graph.facts import is_test_path

    root = q._root(root)
    query = q._query(text, "name, word or path")
    scope = q._under(root, path)
    last = (
        query.rstrip("/").rpartition("/")[2] if "/" in query and not re.search(r"\s", query) else ""
    )
    names = {query.rpartition(".")[2]} if q._IDENT.fullmatch(query) else set()
    wanted = [query, *([last] if last else []), *names]
    hits: dict[str, list[int]] = {}
    for word in dict.fromkeys(wanted):
        for rel, line in q._grep(root, "-F", "-e", word):
            if is_test_path(rel) and q._within(rel, scope):
                hits.setdefault(rel, []).append(line)
    files = sorted(hits)
    rows: list[dict[str, Any]] = []
    broken: list[str] = []
    for rel in files[:MAX_TEST_FILES]:
        found = (
            in_file(root, rel, names.__contains__, lambda s: query in s or bool(last and last in s))
            if rel.endswith((".py", ".pyi"))
            else None
        )
        if found is None:
            if rel.endswith((".py", ".pyi")):
                broken.append(rel)
            found = [{"path": rel, "line": min(hits[rel]), "symbol": "", "how": "text", "text": ""}]
        rows += found
    held_in = sorted({r["path"] for r in rows})
    lines = [f'tests mentioning "{query}": {len(held_in)} file{"" if len(held_in) == 1 else "s"}']
    by_file: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        by_file.setdefault(row["path"], []).append(row)
    for rel in held_in[: q.MAX_ROWS * 2]:
        lines.append(rel)
        for row in by_file[rel][:6]:
            part = f' "{last}" only' if last and row["text"] and query not in row["text"] else ""
            lines.append(f"  {row['line']} {row['symbol'] or '(module level)'}  {row['how']}{part}")
        if len(by_file[rel]) > 6:
            lines.append(f"  ... and {len(by_file[rel]) - 6} more")
    if len(held_in) > q.MAX_ROWS * 2:
        lines.append(f"... and {len(held_in) - q.MAX_ROWS * 2} more files (narrow with --path)")
    if len(files) > MAX_TEST_FILES:
        lines.append(
            f"cannot tell: {len(files) - MAX_TEST_FILES} more test files hold it and were not read"
        )
    if broken:
        lines.append(f"cannot tell where in: {', '.join(broken[:5])} (not readable as Python)")
    if not rows:
        lines.append("looked for as a name, an attribute, a string and a parametrised id in test files; not seen: a "
                     "text a test puts together at run time")  # fmt: skip
    return q._finish(
        root, lines, held_in, {"found": bool(rows), "query": query, "rows": rows, "files": held_in}
    )


def telling(name: str) -> bool:
    """A name a string can only mean one thing by: with an underscore or a capital inside, five letters at least."""
    return len(name) >= 5 and ("_" in name.strip("_") or not name[1:].islower())


def files_naming(root: Path, test_files: Iterable[str], names: Iterable[str]) -> dict[str, str]:
    """Test files that hold one of the (dotted) ``names`` in a string or a parametrised id → the reason. A plain word
    counts only as the whole string or as its last dotted part (``"shop.kiln.heat"``)."""
    from ananke.plexus import questions as q

    shorts = {n.rpartition(".")[2] for n in names}
    shorts = {n for n in shorts if len(n) > 2 and not n.startswith("__")}
    if not shorts:
        return {}
    known, found = set(test_files), {}
    chosen: dict[str, set[str]] = {}
    for name in sorted(shorts):
        for rel, _ in q._grep(root, "-w", "-F", "-e", name):
            if rel in known and rel.endswith(".py"):
                chosen.setdefault(rel, set()).add(name)
    for rel in sorted(chosen)[:MAX_TEST_FILES]:
        here = chosen[rel]

        def held(text: str, here: set[str] = here) -> bool:
            words = set(re.findall(r"\w+", text))
            return any(
                n in words and (telling(n) or re.split(r"[.:]", text.strip())[-1] == n)
                for n in here
            )

        rows = in_file(root, rel, lambda _: False, held) or []
        for row in rows:
            if row["how"] in ("string", "parameter", "parametrised id"):
                words = set(re.findall(r"\w+", row["text"]))
                name = min(here & words or here)
                kind = "a parametrised id" if row["how"] == "parametrised id" else "a string"
                found[rel] = f"names {name} in {kind}, line {row['line']}"
                break
    return found
