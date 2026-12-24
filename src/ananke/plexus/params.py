"""``ananke context params P``: the functions and methods that take a parameter named P, and the calls that pass
``P=`` by keyword.

Read from the source of the Python files whose text has the word P (as ``callers --with`` does), so it is always
current and works at ``--rev``. A call that may pass P through ``**kwargs`` is counted, never guessed at.
"""

from __future__ import annotations

import ast
from pathlib import Path
from typing import Any

from ananke.plexus import shapes

_DEFS = (ast.FunctionDef, ast.AsyncFunctionDef)


def _arguments(
    fn: ast.FunctionDef | ast.AsyncFunctionDef,
) -> list[tuple[ast.arg, ast.expr | None, str]]:
    """(parameter, default, kind) in order: kind is "", "*" or "**"."""
    a = fn.args
    positional = [*a.posonlyargs, *a.args]
    defaults: list[ast.expr | None] = [None] * (len(positional) - len(a.defaults)) + list(
        a.defaults
    )
    out: list[tuple[ast.arg, ast.expr | None, str]] = list(
        zip(positional, defaults, [""] * len(positional), strict=True)
    )
    if a.vararg:
        out.append((a.vararg, None, "*"))
    out += [(arg, d, "") for arg, d in zip(a.kwonlyargs, a.kw_defaults, strict=True)]
    if a.kwarg:
        out.append((a.kwarg, None, "**"))
    return out


def params(root: Path, name: str, *, annotation: str | None = None, default: str | None = None,
           path: str | None = None) -> dict[str, Any]:  # fmt: skip
    """``context params P [--annotation A] [--default D] [--path P]``: definitions taking P (annotation and default
    as written; A and D match a part of them), then the calls passing ``P=``."""
    from ananke.plexus.context import _inside

    root, _, parts = shapes._start(root, None, name, "a parameter name")
    if len(parts) != 1:
        raise shapes._error("INVALID_REQUEST", f"{name!r} isn't a parameter name: try drain")
    scope = _inside(root, path) if path else None
    files, _ = shapes._files(root, [name], None)
    if scope:
        files = [f for f in files if f == scope or f.startswith(scope.rstrip("/") + "/")]
    defs: list[str] = []
    calls: list[str] = []
    spread = 0
    for rel, node, symbol, _, _, line in shapes._nodes(root, files):
        if isinstance(node, _DEFS):
            for arg, given, kind in _arguments(node):
                if arg.arg != name:
                    continue
                note = shapes._one(arg.annotation) if arg.annotation is not None else ""
                value = shapes._one(given) if given is not None else ""
                if annotation is not None and annotation not in note:
                    continue
                if default is not None and default not in value:
                    continue
                label = (
                    symbol
                    if symbol.rsplit(".", 1)[-1] == node.name
                    else f"{symbol} (nested {node.name})"
                )
                text = (
                    f"{kind}{name}"
                    + (f": {note}" if note else "")
                    + (f" = {value}" if value else "")
                )
                defs.append(f"{rel}:{line} {label}({text})")
        elif isinstance(node, ast.Call):
            given = next((k.value for k in node.keywords if k.arg == name), None)
            if given is not None:
                where = f"{rel}:{line} {symbol or '(module level)'}"
                calls.append(f"{where}  {shapes._chain(node.func)}({name}={shapes._one(given)})")
            elif any(k.arg is None for k in node.keywords):
                spread += 1
    defs.sort(key=shapes._place)
    calls.sort(key=shapes._place)
    asked = (
        name
        + (f" annotated {annotation!r}" if annotation else "")
        + (f" defaulting to {default!r}" if default else "")
    )
    lines = [
        f"{shapes._s(len(defs), 'definition')} take{'s' if len(defs) == 1 else ''} a parameter {asked}:"
    ]
    lines += shapes._rows(defs)
    lines.append(
        f"{shapes._s(len(calls), 'call')} pass{'es' if len(calls) == 1 else ''} {name}= by keyword:"
    )
    lines += shapes._rows(calls)
    if spread:
        lines.append(f"{shapes._s(spread, 'other call')} in these files pass{'es' if spread == 1 else ''} **kwargs: "
                     f"cannot tell whether {name} is among them")  # fmt: skip
    if not defs and not calls:
        lines.append(f"(looked at {shapes._s(len(files), 'Python file')} whose text has the word {name}; a parameter "
                     "made at run time is not seen: record a miss with `ananke context miss` if you need it)")  # fmt: skip
    paths = [r.split(":", 1)[0] for r in defs + calls]
    return shapes._done(
        root,
        lines,
        paths,
        {"found": bool(defs or calls), "definitions": len(defs), "calls": len(calls)},
    )
