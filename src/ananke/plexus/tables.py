"""The whole value of a module-level constant, or one row of it (docs/reference/graph-first.md §2.1, ``constant``).

The facts keep a constant's entries on one short line each. A registry table or a table of answers is needed as it is
written: this module cuts it out of the source, whole rows only, within a token budget. Nothing is evaluated.
"""

from __future__ import annotations

import ast
import warnings
from dataclasses import dataclass
from pathlib import Path

_SPEC = "docs/reference/graph-first.md"

DEFAULT_BUDGET = 2500  # tokens of source shown


@dataclass(frozen=True)
class Row:
    key: str  # the dict key, or the first element (of the row itself, or of the call that makes it)
    first: int
    last: int
    text: str  # as written, with the comments above it


@dataclass(frozen=True)
class Table:
    first: int
    last: int
    rows: tuple[Row, ...]  # empty when the value is not a dict, list, tuple or set
    lines: tuple[str, ...]  # the whole statement


def _key(node: ast.expr | None) -> str:
    from ananke.plexus.graph.facts import _key_text

    if node is None:
        return "**"
    if isinstance(node, (ast.Tuple, ast.List)) and node.elts:
        return _key(node.elts[0])
    if isinstance(node, ast.Call):
        if node.args:
            return _key(node.args[0])
        if node.keywords:
            return _key(node.keywords[0].value)
    return _key_text(node)


def read(root: Path, rel: str, name: str, line: int) -> Table | None:
    """The statement that gives ``name`` its value at ``line`` of ``rel``; ``None`` when it cannot be read there."""
    from ananke.plexus.context import source_text
    from ananke.plexus.graph.facts import _dotted, _unwrap

    try:
        text = source_text(root, rel)
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            tree = ast.parse(text)
    except (OSError, SyntaxError, ValueError, RecursionError, MemoryError):
        return None
    node = next(
        (
            n
            for n in ast.walk(tree)
            if isinstance(n, (ast.Assign, ast.AnnAssign))
            and n.lineno == line
            and n.value is not None
        ),
        None,
    )
    if node is None or node.value is None:
        return None
    source = text.splitlines()
    last = node.end_lineno or node.lineno
    inner = _unwrap(node.value)
    items: list[tuple[str, ast.AST, ast.AST]] = []
    if isinstance(inner, ast.Dict):
        items = [(_key(k), k or v, v) for k, v in zip(inner.keys, inner.values, strict=True)]
    elif isinstance(inner, (ast.List, ast.Tuple, ast.Set)):
        items = [(_key(e), e, e) for e in inner.elts]
    elif isinstance(inner, ast.Call) and _dotted(inner.func) == "dict" and not inner.args:
        items = [(kw.arg or "**", kw, kw.value) for kw in inner.keywords]
    rows: list[Row] = []
    taken = inner.lineno  # the line of the opening bracket, unless a row starts on it
    for key, start, end in items:
        begin, stop = start.lineno, end.end_lineno or end.lineno  # type: ignore[attr-defined]
        above = begin
        while above - 1 > taken and source[above - 2].lstrip().startswith("#"):
            above -= 1  # the comments that belong to it
        rows.append(Row(key, begin, stop, "\n".join(source[above - 1 : stop])))
        taken = stop
    return Table(node.lineno, last, tuple(rows), tuple(source[node.lineno - 1 : last]))


def _tokens(text: str) -> int:
    from ananke.plexus.context import estimate_tokens

    return int(estimate_tokens(text))


def whole(table: Table, budget: int, start: int, again: str) -> tuple[list[str], int]:
    """The source from row (or, without rows, line) ``start`` on, whole rows, within ``budget`` tokens and at least
    one; then the count of what was cut with the command for the rest. Also how many rows or lines were left out."""
    unit = "row" if table.rows else "line"
    pieces = [(r.text, r.first, r.last) for r in table.rows] or [
        (text, table.first + n, table.first + n) for n, text in enumerate(table.lines)
    ]
    total = len(pieces)
    if start > total:
        return [f"  there are only {total} {unit}s"], 0
    out: list[str] = []
    spent, shown, end = 0, start - 1, 0
    for text, _, last in pieces[start - 1 :]:
        cost = _tokens(text)
        if out and spent + cost > budget:
            break
        if last > end:  # several rows on one line are that line, once
            out.append(text)
            spent += cost
        end = max(end, last)
        shown += 1
    head = f"  {unit}s {start}-{shown} of {total} (lines {pieces[start - 1][1]}-{end}):"
    if shown < total:
        out.append(f"  ... {total - shown} more {unit}s: {again} --from {shown + 1}")
    return [head, *out], total - shown


def rows_of(table: Table, key: str) -> list[Row]:
    bare = key.strip("'\"")
    return [r for r in table.rows if r.key.strip("'\"") == bare]
