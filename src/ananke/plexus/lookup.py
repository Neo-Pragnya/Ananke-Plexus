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
from bisect import bisect_left, bisect_right
from collections.abc import Collection
from contextvars import ContextVar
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


# (set by a question that reads the same files many times) file → its tree, in place of parsing it each time
KEPT_TREES: ContextVar[dict[str, ast.Module | None] | None] = ContextVar("kept_trees", default=None)


def grep_any(root: Path, words: list[str], *paths: str, names: bool = False) -> list[tuple[str, int, str]]:  # fmt: skip
    """Every line holding one of ``words``, as (path, line, text). One pattern of alternatives: a list of fixed strings
    costs git a pass each. Where git has no such patterns (or finds nothing) the list is asked, and may give more.
    ``names``: a word that is a name is looked for as a whole word."""
    found: list[tuple[str, int, str]] = []
    for start in range(0, len(words), 150):
        some = words[start : start + 150]
        tail = ("--", *(paths or (".",)), ":(exclude).ananke")
        shared = ("grep", "-n", "-I", "--untracked")
        alone = [w for w in some if names and w.isidentifier()]
        any_of = "|".join(map(re.escape, [w for w in some if w not in set(alone)]))
        whole = rf"(?<!\w)(?:{'|'.join(alone)})(?!\w)" if alone else ""
        listed = _git(root, *shared, "-P", "-e", "|".join(p for p in (whole, any_of) if p), *tail)
        listed = listed or _git(root, *shared, "-F", *(x for w in some for x in ("-e", w)), *tail)
        found += _hits(listed)
    return found


def _tree(root: Path, rel: str) -> ast.Module | None:
    kept = KEPT_TREES.get()
    if kept is None:
        return _parsed(root, rel)
    if rel not in kept:
        kept[rel] = _parsed(root, rel)
    return kept[rel]


def _parsed(root: Path, rel: str) -> ast.Module | None:
    try:
        from ananke.plexus.context import source_text

        source = source_text(root, rel)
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


def inner_lines(root: Path, name: str, rel: str | None) -> str:
    """The lines that may hold a ``def`` or ``class`` of ``name``, as ``git grep -n`` lists them. Fixed text and one
    thread: beside the loading of the graph this costs a question the least."""
    short = _split(name)[1]
    asked = [
        "-F",
        "-e",
        f"def {short}",
        "-e",
        f"class {short}",
        "--",
        *([rel] if rel else ["*.py"]),
    ]
    return _git(root, "grep", "--threads=1", "-n", "-I", "--untracked", *asked)


def nested(root: Path, name: str, rel: str | None, graph: GraphSnapshot,
           known: Collection[tuple[str, int]] = (), listed: str | None = None) -> list[Place]:  # fmt: skip
    """Functions, classes and methods of classes defined inside another definition (the graph keeps them as part of
    the outer one). ``Class.method`` and ``outer.inner`` name one by what holds it. ``known``: (path, line) of the
    definitions the graph has already; a file with no other one is not parsed. ``listed``: :func:`inner_lines`, when
    the caller has them."""
    short = _split(name)[1]
    inner = re.compile(rf"\s+(async\s+)?(def|class)\s+{short}\b")
    listed = inner_lines(root, name, rel) if listed is None else listed
    hits = [h for h in _hits(listed) if inner.match(h[2])]
    found: list[Place] = []
    for path in sorted({p for p, line, _ in hits if p.endswith(".py") and (p, line) not in known}):
        if len(found) >= MAX_PLACES:
            break
        tree = _tree(root, path)
        if tree is None:
            continue
        spans = [
            (n.metadata.get("line"), n.metadata.get("end_line"), n.name)
            for n in graph.nodes
            if n.path == path and n.kind in ("function", "method", "class")
        ]
        found += nested_in(tree, path, name, spans, known)
    return found


def nested_in(tree: ast.Module, path: str, name: str, spans: list[tuple[Any, Any, str]],
              known: Collection[tuple[str, int]] = ()) -> list[Place]:  # fmt: skip
    """:func:`nested` for one parsed file; ``spans``: (first line, last line, name) of the definitions listed
    already, the last of which that holds a line names what the definition is inside of."""
    module, short = _split(name)
    found: list[Place] = []
    holder = {id(m): item for item in ast.walk(tree) if isinstance(item, (*_DEFS, ast.ClassDef))
              for m in item.body}  # fmt: skip
    top = {id(item) for item in tree.body}
    top |= {id(m) for item in tree.body if isinstance(item, ast.ClassDef) for m in item.body}
    for node in ast.walk(tree):
        if (
            isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
            and node.name == short
            and id(node) not in top
            and (path, node.lineno) not in known
        ):
            held = holder.get(id(node))
            if not (in_module(path, module) or (held is not None and [held.name] == module)):
                continue
            outer = _enclosing(spans, node.lineno)
            kind, label = (
                "nested class" if isinstance(node, ast.ClassDef) else "nested function",
                short,
            )
            if isinstance(held, ast.ClassDef) and isinstance(node, _DEFS):
                kind, label = "nested method", f"{held.name}.{short}"
            end = getattr(node, "end_lineno", None) or node.lineno
            found.append(Place(path, node.lineno, end, kind, label, outer))
    return found


def _enclosing(spans: list[tuple[Any, Any, str]], line: int) -> str:
    best: tuple[int, str] | None = None
    for start, end, name in spans:
        inside = isinstance(start, int) and isinstance(end, int) and start <= line <= end
        if inside and (best is None or start > best[0]):
            best = (start, name)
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


# Attributes: ``self.attr`` and module attributes (``mod.name``, ``mod.func(...)``), from the source


_DEFS = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)
_MUTATORS = frozenset(
    {
        "append",
        "add",
        "update",
        "setdefault",
        "pop",
        "popitem",
        "extend",
        "insert",
        "remove",
        "discard",
    }
)
_EMPTY = frozenset(
    {"dict", "list", "set", "tuple", "frozenset", "OrderedDict", "defaultdict", "deque"}
)
_HOW = ("written", "cleared", "read", "called", "imported")
MAX_ATTRIBUTE_FILES = 200


@dataclass(frozen=True)
class Site:
    """One place a name is used as an attribute or through a module: how, and whether the receiver is known."""

    path: str
    line: int
    symbol: str  # the graph symbol it sits in ("" at module level)
    how: str  # "written" | "cleared" | "read" | "called" | "imported"
    receiver: str  # "self (Class)", "module a.b", or the receiver as written
    certain: bool
    owner: str = ""  # the class or the module the attribute belongs to, when known
    side: str = (
        ""  # in a file with conflict markers: "ours", "theirs", "base" or "outside the conflict"
    )


def walk_named(tree: ast.Module) -> Any:
    """Every node with the graph symbol it sits in (``func``, ``Class.method``; nested definitions count as the
    outer one), its innermost class and its parent node."""
    stack: list[tuple[ast.AST, list[ast.AST]]] = [(tree, [])]
    while stack:
        node, outer = stack.pop()
        for child in ast.iter_child_nodes(node):
            inner = [*outer, child] if isinstance(child, _DEFS) else outer
            symbol = ""
            if inner:
                method = isinstance(inner[0], ast.ClassDef) and len(inner) > 1
                method = method and isinstance(inner[1], (ast.FunctionDef, ast.AsyncFunctionDef))
                symbol = f"{inner[0].name}.{inner[1].name}" if method else inner[0].name  # type: ignore[attr-defined]
            classes = [d.name for d in inner if isinstance(d, ast.ClassDef)]
            yield child, symbol, classes[-1] if classes else "", node
            stack.append((child, inner))


def walk_near(tree: ast.Module, lines: list[int] | None) -> Any:
    """:func:`walk_named`, going only into what spans one of ``lines`` (sorted; ``None``: everything)."""
    stack: list[tuple[ast.AST, list[ast.AST]]] = [(tree, [])]
    while stack:
        node, outer = stack.pop()
        for child in ast.iter_child_nodes(node):
            first = getattr(child, "lineno", None)
            if lines is not None and first is not None:
                first = min([first, *(d.lineno for d in getattr(child, "decorator_list", ()))])
                at = bisect_left(lines, first)
                if at == len(lines) or lines[at] > (child.end_lineno or first):  # type: ignore[attr-defined]
                    continue
            inner = [*outer, child] if isinstance(child, _DEFS) else outer
            symbol = ""
            if inner:
                symbol = str(inner[0].name)  # type: ignore[attr-defined]
                if len(inner) > 1 and isinstance(inner[0], ast.ClassDef) and not isinstance(inner[1], ast.ClassDef):  # fmt: skip
                    symbol += f".{inner[1].name}"  # type: ignore[attr-defined]
            cls = next((d.name for d in reversed(inner) if isinstance(d, ast.ClassDef)), "")
            yield child, symbol, cls, node
            stack.append((child, inner))


_TOP = re.compile(r"^[^\W\d]|^@")
_GOES_ON = re.compile(r"^(?:else|elif|except|finally)\b")


def trees_near(
    root: Path, rel: str, lines: list[int]
) -> list[tuple[str, ast.Module, list[int] | None]]:
    """:func:`_trees` of the top-level statements that hold ``lines`` alone, with the file's line numbers: a question
    about a few lines of a long file does not parse the rest. The whole file where a piece does not parse alone."""
    from ananke.plexus.context import source_text

    kept = KEPT_TREES.get()
    if kept is not None and kept.get(rel) is not None:
        return _trees(root, rel)
    try:
        rows = source_text(root, rel).split("\n")
    except OSError:
        return []
    starts: list[int] = []
    for n, row in enumerate(rows, 1):
        if _TOP.match(row) and not _GOES_ON.match(row) and not (starts and rows[starts[-1] - 1][0] == "@" and _marked(rows, starts[-1], n)):  # fmt: skip
            starts.append(n)
    if len(rows) < 150 or not starts:
        return _trees(root, rel)
    wanted = sorted({starts[max(0, bisect_right(starts, line) - 1)] for line in lines})
    body: list[ast.stmt] = []
    for start in wanted:
        at = bisect_right(starts, start)
        end = starts[at] - 1 if at < len(starts) else len(rows)
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                body += ast.parse("\n" * (start - 1) + "\n".join(rows[start - 1 : end])).body
        except (SyntaxError, ValueError, RecursionError, MemoryError):
            return _trees(root, rel)
    if lines and lines[0] < starts[0]:  # the module's docstring, before its first statement
        return _trees(root, rel)
    return [(rel, ast.Module(body, []), None)]


def _marked(rows: list[str], start: int, line: int) -> bool:
    """Whether ``line`` is the definition (or a further decorator) under the decorator at ``start``."""
    return not any(re.match(r"^(?:async |def |class )", rows[n - 1]) for n in range(start, line))


def _chain(node: ast.AST) -> str | None:
    parts = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if not isinstance(node, ast.Name):
        return None
    return ".".join([node.id, *reversed(parts)])


def _aliases(tree: ast.Module, rel: str) -> dict[str, str]:
    """Names an import binds in a file, to the dotted name they stand for (relative imports made absolute)."""
    found: dict[str, str] = {}
    package = rel.split("/")[:-1]
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.asname:
                    found[alias.asname] = alias.name
                else:
                    head = alias.name.split(".", 1)[0]
                    found[head] = head
        elif isinstance(node, ast.ImportFrom):
            base = node.module or ""
            if node.level:
                up = (
                    package[: len(package) - (node.level - 1)]
                    if node.level - 1 <= len(package)
                    else []
                )
                base = ".".join([*up, *([base] if base else [])])
            for alias in node.names:
                found[alias.asname or alias.name] = f"{base}.{alias.name}" if base else alias.name
    return found


def _empty(value: ast.AST | None) -> bool:
    if isinstance(value, ast.Constant):
        return value.value is None
    if isinstance(value, ast.Dict):
        return not value.keys
    if isinstance(value, (ast.List, ast.Set, ast.Tuple)):
        return not value.elts
    if isinstance(value, ast.Call) and not value.args and not value.keywords:
        return (_chain(value.func) or "").rsplit(".", 1)[-1] in _EMPTY
    return False


def _how(node: ast.AST, parent: ast.AST, parents: dict[int, ast.AST], symbol: str = "") -> str:
    ctx = getattr(node, "ctx", None)
    if isinstance(ctx, ast.Del):
        return "cleared"
    if isinstance(ctx, ast.Store):
        value = (
            getattr(parent, "value", None)
            if isinstance(parent, (ast.Assign, ast.AnnAssign))
            else None
        )
        first = symbol.endswith(
            (".__init__", ".__post_init__", ".setUp")
        )  # an empty start is a write there
        return "cleared" if value is not None and _empty(value) and not first else "written"
    if isinstance(parent, ast.Call) and parent.func is node:
        return "called"
    if isinstance(parent, ast.Attribute) and isinstance(parents.get(id(parent)), ast.Call):
        if parent.attr == "clear":
            return "cleared"
        if parent.attr in _MUTATORS:
            return "written"
    if isinstance(parent, ast.Subscript) and not isinstance(parent.ctx, ast.Load):
        return "written"
    return "read"


def _trees(root: Path, rel: str) -> list[tuple[str, ast.Module, list[int] | None]]:
    """A file's tree; for a file with merge conflict markers, the tree of each side with its lines on disk."""
    tree = _tree(root, rel)
    if tree is not None:
        return [(rel, tree, None)]
    from ananke.plexus import sides
    from ananke.plexus.context import source_text

    try:
        text = source_text(root, rel)
    except OSError:
        return []
    found = sides.conflicted(text, rel)
    out: list[tuple[str, ast.Module, list[int] | None]] = []
    for which in sides.present_sides(found) if found else ():
        side_text, where = sides.side(text, found, which)
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                out.append((rel, ast.parse(side_text), where))
        except (SyntaxError, ValueError, RecursionError, MemoryError):
            continue
    return out


def attribute_sites(root: Path, name: str, graph: GraphSnapshot | None, *, defined: list[str] | None = None,
                    files: list[str] | None = None, bare: bool = False) -> list[Site]:  # fmt: skip
    """Where ``name`` (``attr``, ``self.attr``, ``Class.attr``, ``mod.attr``) is written, cleared, read, called or
    imported as an attribute or through a module object, from the source of the files that mention it.

    ``defined``: the files that define it (a function, a module-level name), so ``mod.name`` counts only when
    ``mod`` is one of them and ``from mod import name`` is an import site. A receiver of unknown type gives an
    uncertain site, never a dropped one. ``bare``: a plain ``name`` with no import of it counts as possible."""
    module, short = _split(name)
    classes = {n.name for n in (graph.nodes if graph else []) if n.kind == "class"}
    owner = (
        module[-1] if module and module[0] not in ("self", "cls") and module[-1] in classes else ""
    )
    wanted_module = [] if owner or (module and module[0] in ("self", "cls")) else module
    if (
        files is None
    ):  # files whose lines use the name after a dot, in an import or in getattr/setattr
        listed = _git(
            root,
            "grep",
            "-n",
            "-w",
            "-I",
            "--untracked",
            "-e",
            short,
            "--",
            "*.py",
            ":(exclude).ananke",
        )
        marks = (f".{short}", "import", "attr(")
        found = {p for p, _, text in _hits(listed) if any(m in text for m in marks)}
        files = sorted(found | {d for d in defined or [] if d.endswith(".py")})[
            :MAX_ATTRIBUTE_FILES
        ]
    if wanted_module and defined is None:
        defined = [p for p in files if in_module(p, wanted_module)]
    sites: list[Site] = []
    conflicts: dict[str, list[Any]] = {}
    for rel, tree, where in (t for f in files for t in _trees(root, f)):
        if where is not None and rel not in conflicts:
            from ananke.plexus import sides
            from ananke.plexus.context import source_text

            conflicts[rel] = sides.regions(source_text(root, rel))
        aliases = _aliases(tree, rel)
        home = defined is not None and rel in defined
        nodes = list(walk_named(tree))
        parents = {id(child): parent for child, _, _, parent in nodes}
        imported = {
            a.asname or a.name
            for n in ast.walk(tree)
            if isinstance(n, ast.ImportFrom)
            for a in n.names
            if a.name == short
            and defined is not None
            and any(
                in_module(d, aliases.get(a.asname or a.name, "").split(".")[:-1]) for d in defined
            )
        }

        def add(
            node: ast.AST, symbol: str, how: str, receiver: str, certain: bool, owner_: str
        ) -> None:
            line = getattr(node, "lineno", 0)
            line = where[line - 1] if where and 0 < line <= len(where) else line  # noqa: B023
            side = sides.side_of(conflicts[rel], line) if where is not None else ""  # noqa: B023
            sites.append(Site(rel, line, symbol, how, receiver, certain, owner_, side))  # noqa: B023

        for node, symbol, cls, parent in nodes:
            if isinstance(node, ast.ImportFrom) and imported & {
                a.asname or a.name for a in node.names
            }:
                add(node, symbol, "imported", f"from {node.module or '.'}", True, "")
                continue
            if isinstance(node, ast.Name) and ((node.id == short and home) or node.id in imported):
                if not (home and isinstance(node.ctx, ast.Store) and symbol):
                    add(node, symbol, _how(node, parent, parents, symbol), "by name", True, "")
                continue
            if isinstance(node, ast.Name) and node.id == short and bare:
                add(
                    node,
                    symbol,
                    _how(node, parent, parents, symbol),
                    "by name, not imported here",
                    False,
                    "",
                )
                continue
            target: ast.AST | None = None
            how = ""
            if isinstance(node, ast.Attribute) and node.attr == short:
                target, how = node.value, _how(node, parent, parents, symbol)
            elif isinstance(node, ast.Call) and len(node.args) >= 2:
                func = (_chain(node.func) or "").rsplit(".", 1)[-1]
                key = node.args[1]
                if (
                    isinstance(key, ast.Constant)
                    and key.value == short
                    and func in ("getattr", "hasattr", "setattr", "delattr")
                ):
                    target = node.args[0]
                    how = {"setattr": "written", "delattr": "cleared"}.get(func, "read")
            if target is None:
                continue
            chain = _chain(target)
            head = (chain or "").split(".", 1)[0]
            if chain in ("self", "cls") and cls:
                if not wanted_module and (not owner or owner == cls):
                    add(node, symbol, how, f"self ({cls})", True, cls)
                elif owner and owner != cls:
                    add(node, symbol, how, f"self ({cls})", False, cls)
            elif chain and head in aliases:
                dotted = aliases[head] + chain[len(head) :]
                parts = dotted.split(".")
                if defined is not None:
                    if any(in_module(d, parts) for d in defined):
                        add(node, symbol, how, f"module {dotted}", True, dotted)
                elif not owner and (
                    not wanted_module or parts[-len(wanted_module) :] == wanted_module
                ):
                    add(node, symbol, how, f"module {dotted}", True, dotted)
            elif chain in classes and not wanted_module:
                add(node, symbol, how, f"class {chain}", owner in ("", chain), chain)
            else:
                add(node, symbol, how, chain or "an expression", False, "")
    return sorted(set(sites), key=lambda s: (not s.certain, _HOW.index(s.how), s.path, s.line))


def _side(site: Site) -> str:
    return f"  [{site.side}]" if site.side else ""


def attribute_rows(sites: list[Site], short: str, limit: int) -> list[str]:
    """Sites grouped by how they use the name, certain ones first, then the uncertain ones as "possible"."""
    rows: list[str] = []
    certain = [s for s in sites if s.certain]
    for how in _HOW:
        group = [s for s in certain if s.how == how]
        if group:
            rows.append(f"{how} at ({len(group)}):")
            rows += [
                f"{s.path}:{s.line} {s.symbol or '(module level)'}  {s.receiver}{_side(s)}"
                for s in group[:limit]
            ]
            if len(group) > limit:
                rows.append(f"... and {len(group) - limit} more")
    possible = [s for s in sites if not s.certain]
    if possible:
        rows.append(
            f"possible ({len(possible)}, not resolved: receiver of unknown type, or no import of it):"
        )
        rows += [
            f"{s.path}:{s.line} {s.symbol or '(module level)'}  {s.how} through {s.receiver}{_side(s)}"
            for s in possible[:limit]
        ]
        if len(possible) > limit:
            rows.append(f"... and {len(possible) - limit} more: git grep -n -w {short}")
    return rows
