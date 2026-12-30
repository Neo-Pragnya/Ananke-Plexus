"""SQL writes whose table name is put together at run time (``f"DELETE FROM {table}"``), read from one file's tree.

The facts of a file (:mod:`.facts`) keep which of its functions have one, so ``context table`` and ``context flow
--tables`` read only those functions again; where the name comes from needs their callers, and is read there.
"""

from __future__ import annotations

import ast
import re

from ananke.plexus.intel import data_model

MARK = re.compile(r"__dyn(\d+)__")


def _marked(node: ast.expr, parts: list[ast.expr]) -> str | None:
    """The text of a string, f-string or ``+`` chain with each run-time part as a numbered marker (kept in parts)."""
    if isinstance(node, ast.Constant):
        return node.value if isinstance(node.value, str) else None
    if isinstance(node, ast.JoinedStr):
        text = ""
        for v in node.values:
            if isinstance(v, ast.Constant) and isinstance(v.value, str):
                text += v.value
            else:
                parts.append(v.value if isinstance(v, ast.FormattedValue) else v)
                text += f"__dyn{len(parts) - 1}__"
        return text
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        sides = []
        for side in (node.left, node.right):
            got = _marked(side, parts)
            if got is None:
                parts.append(side)
                got = f"__dyn{len(parts) - 1}__"
            sides.append(got)
        return "".join(sides)
    return None


def run_time_writes(fn: ast.AST) -> list[tuple[str, ast.expr]]:
    """(table name with a marker, the run-time part that names it) for each SQL write whose table is built at run
    time; a table name that the string spells out is in the facts already and is not repeated here."""
    out: list[tuple[str, ast.expr]] = []
    done: set[int] = set()
    for node in ast.walk(fn):
        if id(node) in done or not isinstance(node, (ast.JoinedStr, ast.BinOp)):
            continue
        parts: list[ast.expr] = []
        text = _marked(node, parts)
        if not text or not parts or len(text) > 4096:
            continue
        if data_model._head_of(text) not in data_model.SQL_HEADS:
            continue
        done.update(id(n) for n in ast.walk(node))
        try:
            refs = data_model._read_sql(text, trusted=False).refs
        except Exception:  # noqa: S112 - the SQL reader failing loses this string only
            continue
        for ref in refs:
            marks = MARK.findall(ref.name)
            if ref.access == "write" and len(marks) == 1:
                out.append((ref.name, parts[int(marks[0])]))
    return out


def writers(tree: ast.Module) -> tuple[tuple[str, int], ...]:
    """(name, line of the ``def``) of each function of a module that holds such a write, nested ones too."""
    if not run_time_writes(tree):
        return ()
    return tuple(
        (fn.name, fn.lineno)
        for fn in ast.walk(tree)
        if isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)) and run_time_writes(fn)
    )
