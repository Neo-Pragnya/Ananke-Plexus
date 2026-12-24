"""Names the code graph has no symbol for, and callers it can only call possible (graph-first.md §5).

``symbol`` and ``callers`` answer for functions, methods and classes. Agents also ask them about module constants,
other module-level names (aliases, tables of handlers, type aliases), nested functions, SQL tables, strings and
attributes. This module finds what such a name is, so the commands answer it, or say which command does, instead of
"no symbol named X" — and an unknown is never shown as zero.
"""

from __future__ import annotations

import ast
import re
import warnings
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from ananke.plexus.graph.facts import FileFacts
    from ananke.plexus.graph.models import GraphSnapshot

MAX_PLACES = 20  # files parsed for one name
_SOURCE_SUFFIXES = (".py", ".ts", ".tsx", ".js", ".jsx", ".java", ".go", ".rs", ".sql", ".ipynb")


@dataclass(frozen=True)
class Place:
    """Where a name the graph has no symbol for is defined."""

    path: str
    start: int
    end: int
    kind: str  # "constant" | "module-level name" | "nested function" | "nested class"
    name: str
    outer: str = ""  # the graph symbol a nested definition sits in


def _git(root: Path, *args: str) -> str:
    from ananke.plexus.context import _git as git

    return git(root, *args) or ""


def _hits(listed: str) -> list[tuple[str, int, str]]:
    """``git grep -n`` output as (path, line, text)."""
    found = []
    for row in listed.splitlines():
        path, _, rest = row.partition(":")
        number, _, text = rest.partition(":")
        if number.isdigit():
            found.append((path, int(number), text))
    return found


def _tree(root: Path, rel: str) -> ast.Module | None:
    try:
        source = (root / rel).read_text(encoding="utf-8", errors="replace")
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            return ast.parse(source)
    except (OSError, SyntaxError, ValueError, RecursionError, MemoryError):
        return None


def module_dir(parts: list[str]) -> str:
    """``["pkg", "mod"]`` as the path tail a module file has (``pkg/mod``)."""
    return "/".join(parts)


def in_module(path: str, parts: list[str]) -> bool:
    """Whether a file is the module ``parts`` names, by its path: ``a/b.py`` or ``a/b/__init__.py`` for ``a.b``."""
    if not parts:
        return True
    stem = path[:-3] if path.endswith(".py") else path
    stem = stem[: -len("/__init__")] if stem.endswith("/__init__") else stem
    tail = module_dir(parts)
    return stem == tail or stem.endswith("/" + tail)


def _split(name: str) -> tuple[list[str], str]:
    parts = name.split(".")
    return parts[:-1], parts[-1]


def is_constant_name(name: str) -> bool:
    return name.isidentifier() and name.isupper()


def module_level(root: Path, name: str, rel: str | None) -> list[Place]:
    """Module-level assignments of ``name`` (``mod.NAME`` limits the module), in path order."""
    module, short = _split(name)
    pattern = f"^{short}[[:space:]]*(:[^=]*)?=([^=]|$)"
    scope = [rel] if rel else ["*.py"]
    found: list[Place] = []
    hits = _hits(_git(root, "grep", "-n", "-I", "--untracked", "-E", "-e", pattern, "--", *scope))
    for path in sorted({p for p, _, _ in hits if p.endswith(".py") and in_module(p, module)}):
        if len(found) >= MAX_PLACES:
            break
        tree = _tree(root, path)
        for item in tree.body if tree else []:
            targets = (
                item.targets
                if isinstance(item, ast.Assign)
                else [item.target]
                if isinstance(item, ast.AnnAssign)
                else []
            )
            if any(isinstance(t, ast.Name) and t.id == short for t in targets):
                kind = "constant" if is_constant_name(short) else "module-level name"
                end = getattr(item, "end_lineno", None) or item.lineno
                found.append(Place(path, item.lineno, end, kind, short))
    return found


def nested(root: Path, name: str, rel: str | None, graph: GraphSnapshot) -> list[Place]:
    """Functions and classes defined inside another definition (the graph keeps them as part of the outer one)."""
    module, short = _split(name)
    pattern = f"^[[:space:]]+(async[[:space:]]+)?(def|class)[[:space:]]+{short}[^A-Za-z0-9_]"
    scope = [rel] if rel else ["*.py"]
    hits = _hits(_git(root, "grep", "-n", "-I", "--untracked", "-E", "-e", pattern, "--", *scope))
    found: list[Place] = []
    for path in sorted({p for p, _, _ in hits if p.endswith(".py") and in_module(p, module)}):
        if len(found) >= MAX_PLACES:
            break
        tree = _tree(root, path)
        if tree is None:
            continue
        symbols = [
            n for n in graph.nodes if n.path == path and n.kind in ("function", "method", "class")
        ]
        top = {id(item) for item in tree.body}
        top |= {id(m) for item in tree.body if isinstance(item, ast.ClassDef) for m in item.body}
        for node in ast.walk(tree):
            if (
                isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
                and node.name == short
                and id(node) not in top
            ):
                outer = _enclosing(symbols, node.lineno)
                kind = "nested class" if isinstance(node, ast.ClassDef) else "nested function"
                end = getattr(node, "end_lineno", None) or node.lineno
                found.append(Place(path, node.lineno, end, kind, short, outer))
    return found


def _enclosing(symbols: list[Any], line: int) -> str:
    best: tuple[int, str] | None = None
    for n in symbols:
        start, end = n.metadata.get("line"), n.metadata.get("end_line")
        inside = isinstance(start, int) and isinstance(end, int) and start <= line <= end
        if inside and (best is None or start > best[0]):
            best = (start, n.name)
    return best[1] if best else ""


def outer_span(graph: GraphSnapshot, place: Place) -> tuple[int, int]:
    for n in graph.nodes:
        if n.path == place.path and n.name == place.outer:
            start, end = n.metadata.get("line"), n.metadata.get("end_line")
            if isinstance(start, int) and isinstance(end, int) and start <= place.start <= end:
                return start, end
    return place.start, place.end


def heading(place: Place) -> str:
    inside = f" (inside {place.outer})" if place.outer else ""
    return f"{place.path}:{place.start}-{place.end} {place.kind} {place.name}{inside}"


def outline_rows(text: str) -> list[tuple[int, int, str]]:
    """Upper-case module-level assignments of a Python file as outline rows (line, end, label)."""
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            tree = ast.parse(text)
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return []
    rows = []
    for item in tree.body:
        targets = (
            item.targets
            if isinstance(item, ast.Assign)
            else [item.target]
            if isinstance(item, ast.AnnAssign)
            else []
        )
        for target in targets:
            if isinstance(target, ast.Name) and is_constant_name(target.id):
                rows.append(
                    (item.lineno, getattr(item, "end_lineno", None) or item.lineno, target.id)
                )
    return rows


# ── callers: certain, possible, other ───────────────────────────────────────────────────────────


def split_mentions(
    root: Path, short: str, seen: set[str], *, methods: bool
) -> tuple[list[str], list[str]]:
    """Text mentions of ``short`` the graph did not resolve: (possible calls in code, every other mention, code
    files before the rest). A possible call is ``.short(`` in a code file when the target is a method, a bare
    ``short(`` when it is a function; a definition of another ``short`` is neither."""
    call = re.compile((r"\." if methods else r"(?<![\w.])") + re.escape(short) + r"\s*\(")
    define = re.compile(r"^\s*(?:async\s+)?(?:def|class)\s")
    listed = _git(root, "grep", "-n", "-w", "-I", "--untracked", "--", short, ":(exclude).ananke")
    possible: list[str] = []
    code: list[str] = []
    rest: list[str] = []
    for path, number, text in _hits(listed):
        where = f"{path}:{number}"
        if where in seen:
            continue
        if path.endswith(_SOURCE_SUFFIXES):
            if call.search(text) and not define.match(text):
                possible.append(where)
            else:
                code.append(where)
        else:
            rest.append(where)
    return possible, code + rest


def facts_index(root: Path) -> dict[str, FileFacts]:
    from ananke.plexus.questions import facts_index as index

    return index(root)


def registrations(root: Path, short: str) -> list[str]:
    """Rows for each place the facts record ``short`` as registered: a decorator call, the call applied by hand,
    a dict table."""
    rows = []
    for rel, facts in sorted(facts_index(root).items()):
        for reg in facts.registrations:
            if reg.target.rsplit(".", 1)[-1] != short:
                continue
            key = f"[{reg.key!r}]" if reg.kind == "dict" else f"({reg.key!r})"
            how = "listed in" if reg.kind == "dict" else "registered by"
            rows.append(f"{rel}:{reg.line} {how} {reg.registry or 'a table'}{key}")
    return rows


def _string_value(value: str) -> str | None:
    if not value.startswith("str "):
        return None
    try:
        text = ast.literal_eval(value[4:])
    except (ValueError, SyntaxError):
        return None
    return text if isinstance(text, str) else None


def held_by_constants(facts: dict[str, FileFacts], text: str) -> list[tuple[str, str, int, str]]:
    """Constants that hold ``text`` as their value or list it as a member: (how, name, line, path)."""
    found = []
    for rel, items in sorted(facts.items()):
        for const in items.constants:
            value = _string_value(const.value)
            if value is not None and (
                value == text or (value.endswith("...") and text.startswith(value[:-3]))
            ):
                found.append(("value", const.name, const.line, rel))
            elif text in const.members:
                found.append(("member", const.name, const.line, rel))
    return found


def hint(root: Path, name: str, graph: GraphSnapshot | None = None) -> str:
    """Why ``name`` is not a symbol, and the command that answers it; with how many unresolved mentions it has."""
    module, short = _split(name)
    facts = facts_index(root)
    listed = _git(root, "grep", "-n", "-w", "-I", "--untracked", "--", short, ":(exclude).ananke")
    hits = _hits(listed)
    files = len({p for p, _, _ in hits})
    count = (
        f"{len(hits)} unresolved mention{'' if len(hits) == 1 else 's'} in {files} file"
        f"{'' if files == 1 else 's'}: git grep -n -w {short}"
        if hits
        else f"no mention of {short} in the repository's text"
    )
    if module:
        owner = ".".join(module)
        classes = [
            n for n in (graph.nodes if graph else []) if n.kind == "class" and n.name == module[-1]
        ]
        if classes:
            return (
                f"class {owner} defines no {short} (inherited, or set at run time?): "
                f"`ananke context symbol {short}` lists every {short}; {count}"
            )
        if not any(in_module(p, module) for p in facts):
            return f"{name} is not defined in this repository (a name from outside it?); {count}"
    if short.lower() in {t.name.lower() for f in facts.values() for t in f.tables}:
        return f"it is a SQL table: run `ananke context table {short}`"
    if any(use.text == short for f in facts.values() for use in f.literals) or held_by_constants(
        facts, short
    ):
        return f"it is a string in the code: run `ananke context literal {short}`; {count}"
    if not hits:
        return count
    return (
        "not a function, method, class or module-level name the graph knows (an attribute, a parameter, "
        f"a key?); {count}"
    )
