"""Calls of Python builtins and file-system operations, read from the source at question time (graph-first.md §2.1).

- :func:`builtin_callers`: ``context callers NAME`` when NAME is a Python builtin (``open``, ``exec``, ``getattr``,
  ``__import__`` ...). A bare ``NAME(...)`` counts where Python's scope rules give the builtin: no definition,
  class, import, assignment, parameter, loop or ``with`` target, except name or match capture of that name in the
  scope or an enclosing function scope (``global`` and ``nonlocal`` followed), and no binding at module level.
  ``builtins.NAME`` and, for ``open``, ``io.open`` (the same function) count too. A module with a star import
  leaves its bare uses not decided, and says so.
- :func:`fileops`: ``context fileops [PATH]``: every call site of the closed table :data:`FILE_OPERATIONS`,
  grouped by kind. Method forms (``.write_text`` ...) are matched by name on any receiver.

Nothing is stored; Python files only; a file with conflict markers is read per side, each row saying its side.
"""

from __future__ import annotations

import ast
import builtins
import re
import warnings
from bisect import bisect_left
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from ananke.plexus.graph.models import GraphSnapshot  # noqa: F401


# The guard imports this module for its refusal lines: the readers below load on first use only.
def _aliases(tree: ast.Module, rel: str) -> dict[str, str]:
    from ananke.plexus.lookup import _aliases as run

    return run(tree, rel)


def _git(root: Path, *args: str) -> str:
    from ananke.plexus.lookup import _git as run

    return run(root, *args)


def _trees(root: Path, rel: str) -> list[tuple[str, ast.Module, list[int] | None]]:
    from ananke.plexus.lookup import _trees as run

    return run(root, rel)


MAX_FILES = 2000  # files parsed for one question; past that the answer names how many were not read
MAX_ROWS = 12  # rows per group in the text

# Callables of the builtins module that a question can be about (constants such as True or None are not).
BUILTIN_NAMES = frozenset(
    n for n in dir(builtins) if callable(getattr(builtins, n)) and n != "__build_class__"
)
# Other dotted names that are the same object as a builtin.
SAME_AS_BUILTIN = {"io.open": "open"}

# ── the closed table of file-system callables (docs/reference/commands.md "context fileops") ──────────────
# kind -> (functions by dotted name after import binding, methods matched by name on any receiver).
# ``test_fileops_table_matches_the_docs`` fails when a callable here is missing from the docs table or back.
FILE_OPERATIONS: dict[str, tuple[tuple[str, ...], tuple[str, ...]]] = {
    "open": (
        (
            "builtins.open",
            "io.open",
            "os.open",
            "os.fdopen",
            "os.mkdir",
            "os.makedirs",
            "os.mkfifo",
            "os.mknod",
            "tempfile.mkstemp",
            "tempfile.mkdtemp",
            "tempfile.mktemp",
            "tempfile.NamedTemporaryFile",
            "tempfile.TemporaryFile",
            "tempfile.SpooledTemporaryFile",
            "tempfile.TemporaryDirectory",
            "sqlite3.connect",
            "gzip.open",
            "bz2.open",
            "lzma.open",
            "tarfile.open",
            "zipfile.ZipFile",
        ),
        ("open", "touch", "write_text", "write_bytes", "mkdir"),
    ),
    "remove": (
        ("os.unlink", "os.remove", "os.rmdir", "os.removedirs", "shutil.rmtree"),
        ("unlink", "rmdir"),
    ),
    "rename": (
        (
            "os.rename",
            "os.renames",
            "os.replace",
            "os.link",
            "os.symlink",
            "shutil.move",
            "shutil.copy",
            "shutil.copy2",
            "shutil.copyfile",
            "shutil.copytree",
        ),
        ("rename", "replace", "symlink_to", "hardlink_to"),
    ),
    "mode": (
        (
            "os.chmod",
            "os.fchmod",
            "os.lchmod",
            "os.chown",
            "os.fchown",
            "os.lchown",
            "os.utime",
            "shutil.chown",
            "shutil.copymode",
            "shutil.copystat",
        ),
        ("chmod", "lchmod"),
    ),
    "truncate": (("os.truncate", "os.ftruncate"), ("truncate",)),
}
KINDS = tuple(FILE_OPERATIONS)
KIND_LABELS = {
    "open": "open/create",
    "remove": "remove",
    "rename": "rename/link/copy",
    "mode": "mode/owner/time",
    "truncate": "truncate",
}
# Opens whose mode can prove a read-only use: dotted name (".open": the method) -> (mode position, default mode).
_MODE_ARGUMENT = {
    "builtins.open": (1, "r"),
    "io.open": (1, "r"),
    "os.fdopen": (1, "r"),
    "gzip.open": (1, "rb"),
    "bz2.open": (1, "rb"),
    "lzma.open": (1, "rb"),
    "tarfile.open": (1, "r"),
    "zipfile.ZipFile": (1, "r"),
    ".open": (0, "r"),
}
_MODE_LETTERS = frozenset("rwxabt+U:*|gzbz2xz")
_WRITE_LETTERS = frozenset("wxa+")
_WRITE_FLAGS = frozenset(
    {"O_WRONLY", "O_RDWR", "O_CREAT", "O_TRUNC", "O_APPEND", "O_EXCL", "O_TMPFILE"}
)
# Methods whose name a str or a data frame method shares: a path form takes exactly one positional argument.
_ONE_ARGUMENT = frozenset({"replace", "rename"})
_TABLE_MODULES = frozenset(f.split(".", 1)[0] for fs, _m in FILE_OPERATIONS.values() for f in fs)
_COMPREHENSIONS = (ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)
_DEFS = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)


def builtin_name(name: str) -> str:
    """The builtin a ``callers`` name stands for (``open``, ``builtins.open``, ``io.open``), else ""."""
    if name in BUILTIN_NAMES:
        return name
    if name.startswith("builtins.") and name[len("builtins.") :] in BUILTIN_NAMES:
        return name[len("builtins.") :]
    return SAME_AS_BUILTIN.get(name, "")


# ── scopes ───────────────────────────────────────────────────────────────────────────────────────────


@dataclass
class _Scope:
    kind: str  # module, class, function, comprehension
    bound: dict[str, str] = field(default_factory=dict)  # name -> what binds it
    declared: dict[str, str] = field(default_factory=dict)  # name -> "global" | "nonlocal"
    star: bool = False


def _touches(node: ast.AST, hits: list[int] | None) -> bool:
    """Whether ``node``'s lines hold one of the words looked for (``hits``: their line numbers, None: unknown).
    A use or a binding of a name is written on a line that holds the name, so other nodes need not be read."""
    if hits is None:
        return True
    start = getattr(node, "lineno", None)
    if start is None:
        return True
    index = bisect_left(hits, start)
    return index < len(hits) and hits[index] <= (getattr(node, "end_lineno", None) or start)


def _own(node: ast.AST) -> list[ast.AST]:
    """The parts of a scope's node that run in that scope (a nested scope's decorators and defaults run outside)."""
    if isinstance(node, ast.Lambda):
        return [node.body]
    if isinstance(node, _COMPREHENSIONS):
        parts: list[ast.AST] = []
        for index, gen in enumerate(node.generators):
            parts += [gen.target, *gen.ifs] + ([gen.iter] if index else [])
        return parts + ([node.key, node.value] if isinstance(node, ast.DictComp) else [node.elt])
    return list(getattr(node, "body", []))


def _outer(node: ast.AST) -> list[ast.AST]:
    """The parts of a nested scope's node that run in the enclosing scope."""
    if isinstance(node, _COMPREHENSIONS):
        return [node.generators[0].iter]
    parts: list[ast.AST] = list(getattr(node, "decorator_list", []))
    if isinstance(node, ast.ClassDef):
        return parts + node.bases + [k.value for k in node.keywords]
    args = getattr(node, "args", None)
    if isinstance(args, ast.arguments):
        parts += args.defaults + [d for d in args.kw_defaults if d is not None]
    return parts


def _params(node: ast.AST) -> list[str]:
    args = getattr(node, "args", None)
    if not isinstance(args, ast.arguments):
        return []
    every = [*args.posonlyargs, *args.args, *args.kwonlyargs, args.vararg, args.kwarg]
    return [a.arg for a in every if a is not None]


def _import_target(node: ast.Import | ast.ImportFrom, alias: ast.alias) -> str:
    if isinstance(node, ast.Import):
        return alias.name if alias.asname else alias.name.split(".", 1)[0]
    if node.level:
        return "." * node.level + (f"{node.module}." if node.module else "") + alias.name
    return f"{node.module}.{alias.name}"


def _scope(node: ast.AST, hits: list[int] | None) -> _Scope:
    """What ``node`` (a module, class, function, lambda or comprehension) binds in its own scope, read on the
    lines in ``hits`` only."""
    kind = (
        "module" if isinstance(node, ast.Module) else
        "class" if isinstance(node, ast.ClassDef) else
        "comprehension" if isinstance(node, _COMPREHENSIONS) else "function"
    )  # fmt: skip
    scope = _Scope(kind, {p: "a parameter" for p in _params(node)})
    stack = [n for n in _own(node) if _touches(n, hits)]
    while stack:
        each = stack.pop()
        if isinstance(each, (*_DEFS, ast.Lambda, *_COMPREHENSIONS)):
            if isinstance(each, _DEFS):
                scope.bound.setdefault(
                    each.name, "a class" if isinstance(each, ast.ClassDef) else "a def"
                )
            stack += [n for n in _outer(each) if _touches(n, hits)]
            continue
        if isinstance(each, ast.Name) and isinstance(each.ctx, (ast.Store, ast.Del)):
            scope.bound.setdefault(each.id, "an assignment")
        elif isinstance(each, (ast.Import, ast.ImportFrom)):
            for alias in each.names:
                if alias.name == "*":
                    scope.star = True
                    continue
                local = alias.asname or alias.name.split(".", 1)[0]
                scope.bound[local] = f"import:{_import_target(each, alias)}"
        elif isinstance(each, (ast.Global, ast.Nonlocal)):
            for name in each.names:
                scope.declared[name] = "global" if isinstance(each, ast.Global) else "nonlocal"
        elif isinstance(each, ast.ExceptHandler) and each.name:
            scope.bound.setdefault(each.name, "an except name")
        elif isinstance(each, (ast.MatchAs, ast.MatchStar)) and each.name:
            scope.bound.setdefault(each.name, "a match capture")
        elif isinstance(each, ast.MatchMapping) and each.rest:
            scope.bound.setdefault(each.rest, "a match capture")
        stack += [n for n in ast.iter_child_nodes(each) if _touches(n, hits)]
    for name in scope.declared:
        scope.bound.pop(name, None)
    return scope


class _Source:
    """One parsed file: its tree, the disk line of each tree line (conflict sides), the lines holding the words
    looked for, and the scopes read so far."""

    def __init__(self, rel: str, tree: ast.Module, where: list[int] | None, hits: list[int] | None,
                 star: bool | None) -> None:  # fmt: skip
        self.rel, self.tree, self.where, self.hits = rel, tree, where, hits
        self._scopes: dict[int, _Scope] = {}
        self._star = star

    def scope(self, node: ast.AST) -> _Scope:
        found = self._scopes.get(id(node))
        if found is None:
            found = self._scopes[id(node)] = _scope(node, self.hits)
            if isinstance(node, ast.Module) and self._star:
                found.star = True
        return found

    def line(self, node: ast.AST) -> int:
        line = getattr(node, "lineno", 0)
        return self.where[line - 1] if self.where and line else line

    def verdict(self, name: str, chain: list[ast.AST]) -> tuple[str, str]:
        """("builtin" | "shadowed" | "undecided", why) for a bare ``name`` read in the innermost scope of ``chain``."""
        index = len(chain) - 1
        first = True
        while index >= 0:
            scope = self.scope(chain[index])
            if (
                scope.kind == "class" and not first
            ):  # a class body's names are not seen from its methods
                index -= 1
                continue
            first = False
            if scope.declared.get(name) == "global":
                index = 0
                continue
            how = scope.bound.get(name)
            if how is not None:
                if how.startswith("import:"):
                    target = how[len("import:") :]
                    if builtin_name(target) == name:
                        return "builtin", ""
                    return "shadowed", f"imported as {target}"
                where = "at module level" if scope.kind == "module" else f"in its {scope.kind}"
                return "shadowed", f"{how} {where}"
            if scope.kind == "module" and scope.star:
                return "undecided", "a star import in this module may bind it"
            index -= 1
        return "builtin", ""

    def walk(self) -> Any:
        """Every node on the hit lines with its parent, the scope nodes it is read in, and the graph symbol it
        sits in (``func``, ``Class.method``; nested definitions count as the outer one, as
        ``lookup.walk_named`` names them)."""
        hits = self.hits
        stack: list[tuple[ast.AST, ast.AST, list[ast.AST], list[ast.AST]]] = [
            (c, self.tree, [self.tree], []) for c in self.tree.body if _touches(c, hits)
        ]
        while stack:
            node, parent, chain, inner = stack.pop()
            symbol = ""
            if inner:
                method = (
                    isinstance(inner[0], ast.ClassDef)
                    and len(inner) > 1
                    and isinstance(inner[1], _DEFS)
                )
                symbol = f"{inner[0].name}.{inner[1].name}" if method else inner[0].name  # type: ignore[attr-defined]
            yield node, parent, chain, symbol
            if isinstance(node, (*_DEFS, ast.Lambda, *_COMPREHENSIONS)):
                here = [*inner, node] if isinstance(node, _DEFS) else inner
                stack += [(c, node, chain, inner) for c in _outer(node) if _touches(c, hits)]
                stack += [(c, node, [*chain, node], here) for c in _own(node) if _touches(c, hits)]
                continue
            stack += [
                (c, node, chain, inner) for c in ast.iter_child_nodes(node) if _touches(c, hits)
            ]


_STAR = re.compile(r"^[ \t]*from[ \t]+\S+[ \t]+import[ \t(]*\*", re.MULTILINE)


def _sources(root: Path, rel: str, words: list[str]) -> list[_Source]:
    """The file parsed once (a file with conflict markers: each side, read whole); [] when it does not parse."""
    from ananke.plexus.context import source_text

    try:
        text = source_text(root, rel)
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            tree = ast.parse(text)
    except (OSError, SyntaxError, ValueError, RecursionError, MemoryError):
        return [_Source(path, tree, where, None, None) for path, tree, where in _trees(root, rel)]
    pattern = re.compile(r"\b(?:" + "|".join(re.escape(w) for w in words) + r")\b")
    hits: list[int] = []
    line, at = 1, 0
    for match in pattern.finditer(text):
        line += text.count("\n", at, match.start())
        at = match.start()
        if not hits or hits[-1] != line:
            hits.append(line)
    return [_Source(rel, tree, None, hits, bool(_STAR.search(text)))]


def _dotted(node: ast.AST) -> str:
    parts = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if not isinstance(node, ast.Name):
        return ""
    parts.append(node.id)
    return ".".join(reversed(parts))


def _full(written: str, aliases: dict[str, str]) -> str:
    """The dotted name a written name stands for through the file's imports, else ""."""
    head, _, rest = written.partition(".")
    if head not in aliases:
        return ""
    return aliases[head] + ("." + rest if rest else "")


# ── builtins ─────────────────────────────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class Use:
    path: str
    line: int
    symbol: str
    how: str  # called, used, imported, shadowed, undecided
    written: str
    why: str = ""


def _builtin_uses(source: _Source, name: str) -> list[Use]:
    aliases: dict[str, str] | None = None
    found: list[Use] = []
    rel = source.rel
    for node, parent, chain, symbol in source.walk():
        if isinstance(node, ast.ImportFrom):
            for alias in node.names:
                if not node.level and builtin_name(f"{node.module}.{alias.name}") == name:
                    found.append(
                        Use(rel, source.line(node), symbol, "imported", ast.unparse(node)[:100])
                    )
            continue
        if isinstance(parent, ast.Attribute):
            continue
        if isinstance(node, ast.Name) and node.id == name and isinstance(node.ctx, ast.Load):
            verdict, why = source.verdict(name, chain)
        elif (
            isinstance(node, ast.Attribute) and isinstance(node.ctx, ast.Load) and node.attr == name
        ):
            aliases = _aliases(source.tree, rel) if aliases is None else aliases
            if builtin_name(_full(_dotted(node), aliases)) != name:
                continue
            verdict, why = "builtin", ""
        else:
            continue
        how = "called" if isinstance(parent, ast.Call) and parent.func is node else "used"
        if verdict != "builtin":
            how = verdict
        found.append(Use(rel, source.line(node), symbol, how, _dotted(node), why))
    return found


def _python_files(root: Path, words: list[str], rel: str | None) -> tuple[list[str], int]:
    """The Python files under ``rel`` (a file or folder; everything when None) whose text has one of the words,
    and how many other files mention one of them."""
    pattern = [a for w in words for a in ("-e", w)]
    listed = _git(
        root,
        "grep",
        "-l",
        "-w",
        "-I",
        "--untracked",
        *pattern,
        "--",
        rel or ".",
        ":(exclude).ananke",
    )
    paths = sorted(p for p in listed.splitlines() if p)
    python = [p for p in paths if p.endswith(".py")]
    return python, len(paths) - len(python)


def _left_out(path: str, outside: str | None) -> bool:
    return bool(outside) and (path == outside or path.startswith(str(outside).rstrip("/") + "/"))


def _s(n: int, word: str) -> str:
    return f"{n} {word}" + ("" if n == 1 else "s")


def _row(use: Use, root: Path | None = None) -> str:
    return f"{_at(root, use.path, use.line)} {use.symbol or '(module level)'}  {use.written}"


def _at(root: Path | None, path: str, line: int) -> str:
    """``path:line``, and in a file holding merge conflict markers the side the line stands on."""
    from ananke.plexus.sides import label_at

    side = label_at(root, path, line) if root is not None else ""
    return f"{path}:{line} [{side}]" if side else f"{path}:{line}"


def builtin_callers(root: Path, name: str, rel: str | None, *, outside: str | None = None,
                    limit: int = MAX_ROWS) -> dict[str, Any]:  # fmt: skip
    """``callers NAME`` for a Python builtin: its calls, other uses and import lines, by file order; the bare uses
    bound to something else and the ones not decided are counted and shown, never dropped."""
    short = builtin_name(name)
    if rel and not rel.endswith(".py") and (root / rel).is_file():
        text = (f"{short} is a Python builtin; calls are read for Python files only and {rel} is not one, so its "
                f"uses there are not resolved (not supported for this language yet): git grep -n -w {short} -- {rel}\n")  # fmt: skip
        return {"name": name, "builtin": f"builtins.{short}", "resolved": 0, "source_uses": 0,
                "other_mentions": 0, "possible_calls": 0, "undecided": 0, "outside_applied": True,
                "text": text}  # fmt: skip
    files, _other = _python_files(root, [short], rel)
    files = [f for f in files if not _left_out(f, outside)]
    unparsed: list[str] = []
    uses: list[Use] = []
    for each in files[:MAX_FILES]:
        sources = _sources(root, each, [short])
        if not sources:
            unparsed.append(each)
        for source in sources:
            uses += _builtin_uses(source, short)
    groups = {how: sorted({u for u in uses if u.how == how}, key=lambda u: (u.path, u.line, u.written))
              for how in ("called", "used", "imported", "shadowed", "undecided")}  # fmt: skip
    counted = groups["called"] + groups["used"] + groups["imported"]
    in_files = len({u.path for u in counted})
    same = f"builtins.{short}" + (" and io.open" if short == "open" else "")
    lines = [
        f"builtins.{short} is a builtin, defined outside this project: {short} is a Python builtin; "
        f"{_s(len(groups['called']), 'call')}, {len(groups['used'])} other uses and "
        f"{_s(len(groups['imported']), 'import line')} in {_s(in_files, 'file')}"
        + (f" in {rel}" if rel else ""),
        f"(rule: a bare {short} counts where Python's scope rules give the builtin, decided per scope: no def, "
        f"class, import, assignment, parameter or other binding of {short} in that scope, an enclosing function "
        f"or the module, with global and nonlocal followed; {same} {'count' if short == 'open' else 'counts'} too; a call through another name bound "
        f"to it, such as f = {short}, is not followed: such assignments are listed under used)",
    ]
    for how in ("called", "used", "imported"):
        group = groups[how]
        if group:
            lines.append(f"{how} at ({len(group)}):")
            lines += [_row(u, root) for u in group[:limit]]
            if len(group) > limit:
                lines.append(f"... and {len(group) - limit} more")
    if groups["shadowed"]:
        group = groups["shadowed"]
        lines.append(
            f"{_s(len(group), 'bare use')} of {short} bound to something else, not counted:"
        )
        lines += [f"{_row(u)}  ({u.why})" for u in group[:limit]]
        if len(group) > limit:
            lines.append(f"... and {len(group) - limit} more")
    undecided = len(groups["undecided"]) + len(unparsed) + max(0, len(files) - MAX_FILES)
    if undecided:
        lines.append(f"{undecided} sites not decided:")
        lines += [f"{_row(u)}  ({u.why})" for u in groups["undecided"][:limit]]
        if unparsed:
            lines.append(
                f"{_s(len(unparsed), 'file')} not parsed (syntax error): {', '.join(unparsed[:4])}"
            )
        if len(files) > MAX_FILES:
            lines.append(f"{len(files) - MAX_FILES} more files not read: git grep -n -w {short}")
    if not counted and not undecided:
        lines.append(f"no use of the builtin {short} found")
    read = min(len(files), MAX_FILES)
    looked = rel or "the repository"
    lines.append(f"(looked at: {_s(read, 'Python file')} in {looked} whose text has the word {short}; text in "
                 "strings and comments is not counted)")  # fmt: skip
    return {
        "name": name,
        "builtin": f"builtins.{short}",
        "resolved": 0,
        "source_uses": len(counted),
        "shadowed": len(groups["shadowed"]),
        "undecided": undecided,
        "other_mentions": 0,
        "possible_calls": 0,
        "found": bool(counted),
        "files": sorted({u.path for u in counted}),
        "outside_applied": True,
        "text": "\n".join(lines) + "\n",
    }


# ── file operations ──────────────────────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class Site:
    path: str
    line: int
    symbol: str
    kind: str  # a key of FILE_OPERATIONS, or "undecided"
    callable: str  # the table entry: "os.unlink", ".write_text"
    written: str  # the callee as written
    write: bool  # False only for an open whose literal mode proves it read-only
    mode: str  # the literal mode or flags, "" when not literal or not taken
    note: str  # "", "mode not literal", "method, by name", or why it was not decided


_FUNCTION_KIND = {f: kind for kind, (fs, _m) in FILE_OPERATIONS.items() for f in fs}
_METHOD_KIND = {m: kind for kind, (_f, ms) in FILE_OPERATIONS.items() for m in ms}
_WORDS = sorted({f.rsplit(".", 1)[-1] for f in _FUNCTION_KIND} | set(_METHOD_KIND))
FILE_WORDS = frozenset(
    _WORDS
)  # the last name of every callable in the table (the guard's refusal hint)


def _literal(node: ast.AST | None) -> str | None:
    return node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) else None


def _argument(call: ast.Call, position: int, keyword: str) -> tuple[bool, ast.AST | None]:
    """(given, node) for an argument passed by position or keyword; a ``*args``/``**kw`` makes it unknown."""
    for k in call.keywords:
        if k.arg == keyword:
            return True, k.value
    if position < len(call.args) and not any(
        isinstance(a, ast.Starred) for a in call.args[: position + 1]
    ):
        return True, call.args[position]
    unknown = any(isinstance(a, ast.Starred) for a in call.args) or any(
        k.arg is None for k in call.keywords
    )
    return unknown, None


def _flags(node: ast.AST) -> list[str] | None:
    """The ``os.O_*`` names of an ``os.open`` flags expression (``a | b``), None when one part is not such a name."""
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.BitOr):
        left, right = _flags(node.left), _flags(node.right)
        return None if left is None or right is None else left + right
    name = (
        node.attr
        if isinstance(node, ast.Attribute)
        else node.id
        if isinstance(node, ast.Name)
        else ""
    )
    return [name] if name.startswith("O_") else None


def _mode(entry: str, call: ast.Call) -> tuple[bool, str, str]:
    """(write, mode as written, note) for a call of a table entry."""
    if entry == "os.open":
        given, node = _argument(call, 1, "flags")
        names = _flags(node) if node is not None else None
        if names is None:
            return True, "", "mode not literal"
        return bool(_WRITE_FLAGS & set(names)), "|".join(names), ""
    if entry not in _MODE_ARGUMENT:
        return True, "", ""
    position, default = _MODE_ARGUMENT[entry]
    given, node = _argument(call, position, "mode")
    if entry == ".open" and node is not None and not any(k.arg == "mode" for k in call.keywords):
        text = _literal(node)
        if text is None or not text or not set(text) <= _MODE_LETTERS:
            return (
                True,
                "",
                "mode not literal",
            )  # a first argument that is no mode: a member name, say
    if not given:
        return False, default, "the default mode"
    text = _literal(node)
    if text is None:
        return True, "", "mode not literal"
    return bool(_WRITE_LETTERS & set(text)), text, ""


def _imports(source: _Source) -> dict[str, str]:
    """The file's import bindings, from the import statements on its hit lines (the word ``import`` is one)."""
    nodes: list[ast.stmt] = [
        n for n, *_ in source.walk() if isinstance(n, (ast.Import, ast.ImportFrom))
    ]
    return _aliases(ast.Module(body=nodes, type_ignores=[]), source.rel)


def _file_sites(source: _Source, kinds: set[str]) -> list[Site]:
    aliases = _imports(source)
    found: list[Site] = []
    for node, _parent, chain, symbol in source.walk():
        if not isinstance(node, ast.Call):
            continue
        func, entry, note = node.func, "", ""
        written = _dotted(func)
        if isinstance(func, ast.Name):
            verdict, why = source.verdict(func.id, chain)
            if verdict == "builtin" and func.id == "open":
                entry = "builtins.open"
            elif verdict == "shadowed" and why.startswith("imported as "):
                entry = why[len("imported as ") :]
                entry = entry if entry in _FUNCTION_KIND else ""
            elif verdict == "undecided" and func.id in _WORDS:
                found.append(Site(source.rel, source.line(node), symbol, "undecided", func.id, written, True,
                                  "", why))  # fmt: skip
                continue
        elif isinstance(func, ast.Attribute):
            full = _full(written, aliases) if written else ""
            if builtin_name(full) == "open":
                full = "builtins.open" if full.startswith("builtins.") else full
            if full in _FUNCTION_KIND:
                entry = full
            elif full and full.split(".", 1)[0] in _TABLE_MODULES:
                entry = ""  # another function of a table module: os.path.exists, shutil.which
            elif written and written.split(".", 1)[0] in aliases:
                entry = ""  # through an imported name: judged by the function table only
            elif func.attr in _METHOD_KIND:
                one = (
                    len(node.args) == 1
                    and not node.keywords
                    and not isinstance(node.args[0], ast.Starred)
                )
                if func.attr not in _ONE_ARGUMENT or one:
                    entry, note = "." + func.attr, "method, by name"
            if entry and not written:
                written = ast.unparse(func)
                written = written if len(written) <= 60 else f"(…).{func.attr}"
        if not entry:
            continue
        kind = _FUNCTION_KIND.get(entry) or _METHOD_KIND.get(entry[1:], "")
        if kind not in kinds:
            continue
        write, mode, why = _mode(entry, node)
        found.append(Site(source.rel, source.line(node), symbol, kind, entry, written or entry, write, mode,
                          ", ".join(x for x in (note, why) if x)))  # fmt: skip
    return found


def _site_row(site: Site, root: Path | None = None) -> str:
    extra = []
    if site.mode:
        extra.append(f"mode {site.mode!r}" if site.callable != "os.open" else f"flags {site.mode}")
    if site.note:
        extra.append(site.note)
    if site.kind == "open" and not site.write:
        extra.append("read-only")
    tail = f"  ({'; '.join(extra)})" if extra else ""
    return (
        f"{_at(root, site.path, site.line)} {site.symbol or '(module level)'}  {site.written}{tail}"
    )


def fileops(root: Path, path: str | None = None, *, kinds: list[str] | None = None, writes: bool = False,
            limit: int = 40) -> dict[str, Any]:  # fmt: skip
    """``context fileops [PATH]``: every call site in scope of the closed table :data:`FILE_OPERATIONS`, grouped
    by kind; ``writes`` leaves out opens whose literal mode proves them read-only. Sites that could not be decided
    are counted and shown, never dropped."""
    from ananke.plexus.context import ContextError, _inside
    from ananke.plexus.questions import _finish

    root = root.resolve()
    unknown = [k for k in kinds or [] if k not in FILE_OPERATIONS]
    if unknown:
        raise ContextError(
            "INVALID_REQUEST", f"--kind takes {', '.join(KINDS)}, not {', '.join(unknown)}"
        )
    wanted = set(kinds or KINDS)
    rel = _inside(root, path) if path not in (None, "", ".") else None
    if rel and rel.endswith(tuple(f".{x}" for x in ("js", "ts", "tsx", "jsx", "rs", "go", "java"))):
        line = f"{rel}: file operations are read in Python files only (not supported for this language yet)"
        return _finish(root, [line], [], {"found": False, "sites": [], "undecided": 0})
    words = [*_WORDS, "import"]  # import lines are read too: the bindings of the calls
    files, other = _python_files(root, list(_WORDS), rel)
    unparsed: list[str] = []
    sites: list[Site] = []
    for each in files[:MAX_FILES]:
        sources = _sources(root, each, words)
        if not sources:
            unparsed.append(each)
        for source in sources:
            extra = _renamed(source)
            if extra:  # from os import unlink as drop: its calls are written as drop
                source = _sources(root, each, words + extra)[0]
            sites += [
                s for s in _file_sites(source, wanted) if s not in sites
            ]  # outside a conflict: once
    decided = [s for s in sites if s.kind != "undecided"]
    left = [s for s in decided if writes and not s.write]
    shown = [s for s in decided if not (writes and not s.write)]
    open_ = [s for s in sites if s.kind == "undecided"]
    undecided = len(open_) + len(unparsed) + max(0, len(files) - MAX_FILES)
    where = rel or "the repository"
    counts = {k: sum(s.kind == k for s in shown) for k in KINDS if k in wanted}
    summary = ", ".join(f"{KIND_LABELS[k]} {n}" for k, n in counts.items())
    read = min(len(files), MAX_FILES)
    lines = [
        f"file operations in {where}: {_s(len(shown), 'call site')} in {_s(len({s.path for s in shown}), 'file')}"
        f" ({summary})" + (f"; writes only: {_s(len(left), 'read-only open')} with a literal mode left out" if writes else ""),
        f"(the closed table of `ananke context fileops`; functions resolved by import binding and the builtin open by "
        f"Python's scope rules; method forms such as .write_text are matched by name on any receiver that is not an "
        f"imported name: receiver types are not checked; looked at {_s(read, 'Python file')} whose text has a name "
        "from the table)",
    ]  # fmt: skip
    for kind in KINDS:
        group = sorted(
            (s for s in shown if s.kind == kind), key=lambda s: (s.path, s.line, s.written)
        )
        if not group:
            continue
        lines.append(f"{KIND_LABELS[kind]} ({len(group)}):")
        lines += [_site_row(s, root) for s in group[:limit]]
        if len(group) > limit:
            lines.append(f"... and {len(group) - limit} more: narrow with a PATH, --kind or --json")
    if undecided:
        lines.append(f"{undecided} sites not decided:")
        lines += [_site_row(s, root) for s in sorted(open_, key=lambda s: (s.path, s.line))[:limit]]
        if unparsed:
            lines.append(
                f"{_s(len(unparsed), 'file')} not parsed (syntax error): {', '.join(unparsed[:4])}"
            )
        if len(files) > MAX_FILES:
            lines.append(f"{len(files) - MAX_FILES} more files not read: narrow with a PATH")
    if not shown and not undecided:
        lines.append("none of the table's callables is called here")
    if other:
        lines.append(f"{_s(other, 'non-Python file')} mention a name from the table (not read)")
    result = {
        "found": bool(shown),
        "path": rel,
        "kinds": sorted(wanted, key=KINDS.index),
        "writes": writes,
        "counts": counts,
        "undecided": undecided,
        "read_opens_left_out": len(left),
        "sites": [asdict(s) for s in shown],
        "not_decided": [asdict(s) for s in open_],
        "files": sorted({s.path for s in shown}),
    }
    return _finish(root, lines, sorted({s.path for s in shown}), result)


def _renamed(source: _Source) -> list[str]:
    """Local names that ``from M import f as g`` gives a table function in this file."""
    out = []
    for node, *_ in source.walk():
        if isinstance(node, ast.ImportFrom) and not node.level:
            out += [
                a.asname
                for a in node.names
                if a.asname and f"{node.module}.{a.name}" in _FUNCTION_KIND
            ]
    return out
