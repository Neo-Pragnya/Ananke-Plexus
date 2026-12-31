"""``ananke context changed --base A [--head B]``: a change between two commits read through the graph.

Each side (the base commit, and the head commit or the working tree) is one :class:`_Side`: its graph, its facts and
its files as they are there, read from the object store; nothing is checked out. The definitions of the changed
Python files are cut out by :mod:`.deltas` and compared; what the graph and the facts know of the head side is joined
to each: callers, tests that reach it, readers of what it changed, lists that name it, and the writes that may come
before a new refusal. What cannot be told (another language, a call of an unknown object) is said, never left out.
"""

from __future__ import annotations

import ast
import re
import sys
from collections import Counter
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from functools import cached_property
from pathlib import Path
from typing import Any

from ananke.plexus import deltas, fileops, lookup
from ananke.plexus import questions as q
from ananke.plexus.context import REV_TREE, ContextError, _inside, estimate_tokens
from ananke.plexus.deltas import DEFS, Unit, chain, one
from ananke.plexus.graph.facts import is_test_path
from ananke.plexus.revs import Tree, _run

DEFAULT_BUDGET = 2500
MIN_BUDGET, MAX_BUDGET = 300, 50_000
TEST_DEPTH = 2
FIXTURE_DEPTH = 4  # for --tests-to-run: a fixture stands between more often than not
WRITE_DEPTH = 3  # calls followed from a function to a write
MAX_UNITS = 400  # definitions compared in full; past that the rest is counted
_CONTAINER = frozenset(
    name
    for kind in (str, bytes, list, dict, set, frozenset, tuple, int, float, re.Pattern, re.Match, Path)
    for name in dir(kind)
    if not name.startswith("_")
)  # fmt: skip
_PLAIN_ROOTS = frozenset(sys.stdlib_module_names) - {"subprocess", "socket", "multiprocessing"}
_OPENERS = {
    "transaction",
    "begin",
    "atomic",
    "savepoint",
}  # they open what a refusal inside them undoes
_SQL_CALLS = {
    "execute",
    "executemany",
    "executescript",
    "fetchone",
    "fetchall",
    "fetchmany",
    "cursor",
}


# What fills a file that is open already (the closed table of file operations has the opening, not the writing).
_CONTENT = {"os.write", "os.pwrite", "os.writev", "json.dump", "pickle.dump", "shutil.copyfileobj"}
_DOUBT = " (its mode is not told)"


def _s(n: int, word: str) -> str:
    return f"{n} {word}" + ("" if n == 1 else "s")


@dataclass
class _Ref:
    """One use of a name: a call, or any other mention in code."""

    path: str
    line: int
    symbol: str
    cls: str
    how: str  # "call" | "use" | "import"
    written: str
    call: ast.Call | None = None

    @property
    def at(self) -> str:
        return f"{self.path}:{self.line}"


@dataclass
class _Names:
    """What one pass over the files of the head side finds for the names asked about."""

    refs: dict[str, list[_Ref]] = field(default_factory=dict)
    attr_reads: dict[str, list[_Ref]] = field(default_factory=dict)
    key_reads: dict[str, list[_Ref]] = field(default_factory=dict)
    lists: list[tuple[str, int, str, frozenset[str]]] = field(default_factory=list)


class _Side:
    """The repository at one commit, or as it is on disk (``tree`` None)."""

    def __init__(self, root: Path, tree: Tree | None) -> None:
        self.root, self.tree = root, tree
        self._modules: dict[str, ast.Module | None] = {}
        self._units: dict[str, dict[str, Unit]] = {}
        self._aliases: dict[str, dict[str, str]] = {}
        self._files: dict[str, dict[str, list[deltas.Event]]] = {}
        self._writes: dict[str, list[str]] = {}

    @contextmanager
    def here(self) -> Iterator[None]:
        token, kept = REV_TREE.set(self.tree), lookup.KEPT_TREES.set(self._modules)
        try:
            yield
        finally:
            lookup.KEPT_TREES.reset(kept)
            REV_TREE.reset(token)

    def fetch(self, rels: list[str]) -> None:
        """Read these files of a commit in one call of git."""
        if self.tree is not None:
            self.tree.read_many(rels)

    @property
    def label(self) -> str:
        return self.tree.label if self.tree else "the working tree"

    @cached_property
    def index(self) -> q._Index:
        with self.here():
            index = q._index(self.root)
            index.graph()
            return index

    @cached_property
    def nodes(self) -> dict[tuple[str, str], str]:
        return {(n.path, n.name): n.node_id for n in self.index.graph().nodes
                if n.kind in q._SYMBOL_KINDS}  # fmt: skip

    @cached_property
    def names(self) -> dict[str, tuple[str, str]]:
        return {node_id: place for place, node_id in self.nodes.items()}

    @cached_property
    def by_short(self) -> dict[str, list[str]]:
        out: dict[str, list[str]] = {}
        for (_, name), node_id in self.nodes.items():
            out.setdefault(name.rsplit(".", 1)[-1], []).append(node_id)
        return out

    @cached_property
    def edges_from(self) -> dict[str, list[str]]:
        out: dict[str, list[str]] = {}
        for e in self.index.graph().edges:
            if e.kind == "calls":
                out.setdefault(e.source, []).append(e.target)
        return out

    @cached_property
    def edges_to(self) -> dict[str, list[tuple[str, str, str]]]:
        out: dict[str, list[tuple[str, str, str]]] = {}
        for e in self.index.graph().edges:
            if e.kind in ("calls", "inherits"):
                out.setdefault(e.target, []).append((e.source, e.source_location, e.kind))
        return out

    @cached_property
    def tables(self) -> dict[tuple[str, str], list[Any]]:
        """(path, symbol) → the table uses of its SQL, SQL held in a constant counted for its user."""
        out: dict[tuple[str, str], list[Any]] = {}
        with self.here():
            for rel, use, _ in q._table_uses(self.index, None):
                out.setdefault((rel, use.symbol), []).append(use)
        return out

    @cached_property
    def readers(self) -> dict[str, list[tuple[str, str, int]]]:
        """Table → the code that reads it."""
        out: dict[str, list[tuple[str, str, int]]] = {}
        for (rel, symbol), uses in self.tables.items():
            for use in uses:
                if use.mode == "reads":
                    out.setdefault(use.name.lower(), []).append((rel, symbol, use.line))
        return out

    def module(self, rel: str) -> ast.Module | None:
        with self.here():
            return lookup._tree(self.root, rel)

    def units(self, rel: str) -> dict[str, Unit]:
        if rel not in self._units:
            tree = self.module(rel)
            self._units[rel] = deltas.units(tree, rel) if tree is not None else {}
        return self._units[rel]

    def aliases(self, rel: str) -> dict[str, str]:
        if rel not in self._aliases:
            tree = self.module(rel)
            self._aliases[rel] = lookup._aliases(tree, rel) if tree is not None else {}
        return self._aliases[rel]

    def file_sites(self, rel: str) -> dict[str, list[tuple[int, str, bool]]]:
        """Symbol → (line, the operation as written, whether it writes) of a file's file-system calls."""
        if rel not in self._files:
            found: dict[str, list[Any]] = {}
            tree = self.module(rel)
            if tree is not None:
                star = any(isinstance(n, ast.ImportFrom) and n.names[0].name == "*" for n in tree.body)  # fmt: skip
                source = fileops._Source(rel, tree, None, None, star)
                for site in fileops._file_sites(source, set(fileops.KINDS)):
                    write = site.write and not site.callable.endswith(".connect")
                    doubt = _DOUBT if write and "mode not literal" in site.note else ""
                    found.setdefault(site.symbol, []).append(
                        (site.line, site.written + doubt, write)
                    )
            self._files[rel] = found
        return self._files[rel]  # type: ignore[return-value]

    def direct(self, node_id: str) -> list[str]:
        """The writes in a function's own body: tables, files, commits."""
        if node_id not in self._writes:
            rel, name = self.names[node_id]
            out = [f"{use.verb or _verb(use.evidence)} {use.name}" for use in self.tables.get((rel, name), [])
                   if use.mode == "writes"]  # fmt: skip
            unit = self.units(rel).get(name)
            facts = self.index.files.get(rel)
            if unit is not None and facts is not None and any(
                line == getattr(unit.node, "lineno", 0) for _, line in facts.writers):  # fmt: skip
                out.append("a table named at run time")
            out += [written for _, written, write in self.file_sites(rel).get(name, []) if write]
            if unit is not None and unit.fn is not None:
                aliases = self.aliases(rel)
                out += [w for n in ast.walk(unit.fn) if isinstance(n, ast.Call) and (w := _undeniable(n, aliases))]  # fmt: skip
            self._writes[node_id] = list(dict.fromkeys(out))
        return self._writes[node_id]

    def reaches_write(self, node_id: str) -> str:
        """The nearest write a call of this function leads to, "" when none within WRITE_DEPTH calls; an open whose
        mode cannot be told only when there is nothing surer."""
        doubt = ""
        seen = {node_id}
        frontier: list[tuple[str, tuple[str, ...]]] = [(node_id, ())]
        for _ in range(WRITE_DEPTH):
            following: list[tuple[str, tuple[str, ...]]] = []
            for each, way in frontier:
                if each not in self.names:
                    continue
                rel, name = self.names[each]
                every = self.direct(each)
                found = [w for w in every if not w.endswith(_DOUBT)]
                if every and not found:
                    doubt = doubt or " -> ".join([*way, every[0]])
                if found:
                    more = f" (+{len(found) - 1})" if len(found) > 1 else ""
                    return " -> ".join([*way, found[0]]) + more
                onward = [t for t in self.edges_from.get(each, []) if t not in seen]
                if each.startswith("class:"):
                    onward += [n for m in ("__init__", "__post_init__") if (n := self.nodes.get((rel, f"{name}.{m}")))]  # fmt: skip
                for target in onward:
                    seen.add(target)
                    short = self.names[target][1] if target in self.names else target
                    following.append((target, (*way, short)))
            frontier = following
        return doubt


def _undeniable(node: ast.Call, aliases: dict[str, str]) -> str:
    """The call as written when it commits, or writes into an open file, whatever its object is; else ""."""
    name = chain(node.func) or ""
    last = _last(node.func)
    if last == "commit" and isinstance(node.func, ast.Attribute):
        return f"{name or '(...).commit'}()"
    if deltas.resolved(name, aliases) in _CONTENT:
        return name
    if last in ("write", "writelines") and isinstance(node.func, ast.Attribute):
        return "" if deltas.resolved(name, aliases).startswith("sys.") else name or f"(...).{last}"
    return ""


def _verb(evidence: str) -> str:
    return evidence.split(" ", 1)[0].upper() if evidence else "writes"


# ── one definition's writes, for the walk over its statements ────────────────────────────────────────────────


class _Events:
    """The writes in a node of one function: its SQL, its file operations, ``commit()`` and the calls that lead to a
    write; and the calls it cannot tell about (:attr:`unknown`)."""

    def __init__(self, side: _Side, unit: Unit) -> None:
        self.side, self.unit = side, unit
        self.aliases = side.aliases(unit.path)
        node_id = side.nodes.get((unit.path, unit.name), "")
        self.targets: dict[str, list[str]] = {}
        for target in side.edges_from.get(node_id, []):
            if target in side.names:
                self.targets.setdefault(side.names[target][1].rsplit(".", 1)[-1], []).append(target)
        self.lines: dict[int, list[str]] = {}
        for use in side.tables.get((unit.path, unit.name), []):
            if use.mode == "writes":
                self.lines.setdefault(use.line, []).append(f"{use.verb or _verb(use.evidence)} {use.name}")  # fmt: skip
        self.files = {line: written for line, written, write in side.file_sites(unit.path).get(unit.name, []) if write}  # fmt: skip
        self.held: dict[str, list[str]] = {}  # SQL kept in a local name: written where it is used
        self.asking: set[str] = set()
        self._memo: dict[int, set[deltas.Event]] = {}
        self._keep: list[ast.AST] = []
        nodes = list(ast.walk(unit.fn)) if unit.fn is not None else []
        self.inner = {n.name: n for n in nodes if isinstance(n, DEFS) and n is not unit.fn}
        self.plain: set[str] = set()  # local names bound to a list, a dict, a set or a string
        for node in nodes:
            if not isinstance(node, (ast.Assign, ast.AnnAssign)) or node.value is None:
                continue
            to = node.targets[0] if isinstance(node, ast.Assign) else node.target
            if isinstance(to, ast.Name) and _plain(node.value):
                self.plain.add(to.id)
            span = range(node.lineno, (node.end_lineno or node.lineno) + 1)
            rows = [r for n in span for r in self.lines.get(n, [])]
            if not rows or not isinstance(to, ast.Name) or any(isinstance(n, ast.Call) for n in ast.walk(node.value)):  # fmt: skip
                continue
            self.held.setdefault(to.id, []).extend(rows)
            for n in span:
                self.lines.pop(n, None)

    def __call__(self, node: ast.AST) -> set[deltas.Event]:
        if id(node) not in self._memo:
            self._keep.append(node)  # an id is unique only while its node lives
            self._memo[id(node)] = self._read(node)
        return self._memo[id(node)]

    def _read(self, node: ast.AST) -> set[deltas.Event]:
        out: set[deltas.Event] = set()
        for each in deltas.outside_lambdas(node):
            if isinstance(each, ast.Call):
                out |= self.call(each)
            elif isinstance(each, (ast.Constant, ast.JoinedStr, ast.Name)):
                for text in self.lines.get(each.lineno, []):
                    out.add((each.lineno, text))
        return out

    def call(self, node: ast.Call) -> set[deltas.Event]:
        out: set[deltas.Event] = set()
        line = node.lineno
        for arg in [*node.args, *(k.value for k in node.keywords)]:
            for each in ast.walk(arg):
                if isinstance(each, ast.Name) and each.id in self.held:
                    out |= {(line, text) for text in self.held[each.id]}
        if self.file_site(node):
            return out if self.files[line].endswith(_DOUBT) else out | {(line, self.files[line])}
        what, _ = self.judge(node)
        return out | ({(line, what)} if what else set())

    def file_site(self, node: ast.Call) -> bool:
        written = self.files.get(node.lineno, "").removesuffix(_DOUBT)
        return bool(written) and written.rsplit(".", 1)[-1] == _last(node.func)

    def judge(self, node: ast.Call) -> tuple[str, str]:
        """(the write this call leads to, "") or ("", why it cannot be told); ("", "") when it writes nothing."""
        func = node.func
        short = _last(func)
        name = chain(func)
        if self.file_site(node):
            written = self.files[node.lineno]
            return ("", written) if written.endswith(_DOUBT) else (written, "")
        full = deltas.resolved(name, self.aliases) if name else ""
        if (sure := _undeniable(node, self.aliases)) and short not in self.targets:
            return sure, ""
        if short in _OPENERS:
            return "", ""
        shown = name or f"(...).{short or 'call'}"
        real = full.rsplit(".", 1)[-1] if full else short
        side = self.side
        for word in dict.fromkeys((short, real)):
            if word in self.targets:
                for target in self.targets[word]:
                    if way := side.reaches_write(target):
                        text = f"{shown}() -> {way}"
                        return ("", text) if way.endswith(_DOUBT) else (text, "")
                return "", ""
        head = full.split(".", 1)[0]
        known = [n for n in side.by_short.get(real, []) if not is_test_path(side.names[n][0])]
        if isinstance(func, ast.Name):
            if func.id in self.aliases:
                return self.outside(head, real, shown)
            if func.id in deltas._BUILTINS:
                return "", ""
            if func.id in self.inner:
                if func.id in self.asking:  # it calls itself
                    return "", ""
                self.asking.add(func.id)
                found = sorted(e for item in self.inner[func.id].body for e in self(item))
                self.asking.discard(func.id)
                return (f"{shown}() -> {found[0][1]}", "") if found else ("", "")
            return ("", "") if short[:1].isupper() else ("", shown)
        if name and name.split(".", 1)[0] in self.aliases:
            return self.outside(head, real, shown)
        writing = [w for n in known if n.startswith("method:") and (w := side.reaches_write(n))]
        if writing:
            text = f"{shown}() (by name) -> {writing[0]}"
            if short in _CONTAINER:  # list.append, or a journal's: not told apart by the name
                return "", "" if name and name.split(".", 1)[0] in self.plain else text
            return ("", text) if text.endswith(_DOUBT) else (text, "")
        if any(n.startswith("method:") for n in known) or short in _CONTAINER or short[:1].isupper():  # fmt: skip
            return "", ""
        return "", shown

    def outside(self, head: str, real: str, shown: str) -> tuple[str, str]:
        """A call through an imported name the graph did not link: the standard library writes only by the closed
        table of file operations; another package cannot be told."""
        if head in _PLAIN_ROOTS or real[:1].isupper():
            return "", ""
        return "", shown

    def unknown(self, before: int) -> list[str]:
        """Calls above line ``before`` whose effect cannot be told."""
        fn = self.unit.fn
        if fn is None:
            return []
        out: dict[str, None] = {}
        for node in ast.walk(fn):
            if isinstance(node, ast.Call) and node.lineno < before:
                what, why = self.judge(node)
                if not what and why:
                    out[why] = None
        return list(out)


def _plain(value: ast.expr) -> bool:
    if isinstance(value, ast.Call):
        return chain(value.func) in ("list", "dict", "set", "str", "sorted", "bytearray", "tuple")
    kinds = (ast.List, ast.Dict, ast.Set, ast.Tuple, ast.ListComp, ast.DictComp, ast.SetComp, ast.JoinedStr)  # fmt: skip
    return isinstance(value, kinds) or (isinstance(value, ast.Constant) and value.value is not None)


def _last(func: ast.AST) -> str:
    return func.attr if isinstance(func, ast.Attribute) else func.id if isinstance(func, ast.Name) else ""  # fmt: skip


# ── the change ──────────────────────────────────────────────────────────────────────────────────────────────


@dataclass
class _File:
    path: str
    status: str  # "A" | "D" | "M" | "T" ...
    plus: int = 0
    minus: int = 0


@dataclass
class _Def:
    """One definition that was added, removed or changed."""

    status: str  # "added" | "removed" | "changed" | "moved"
    unit: Unit  # at the head; at the base when it was removed
    old: Unit | None = None
    fits: list[str] = field(default_factory=list)
    lines: list[str] = field(default_factory=list)
    data: dict[str, Any] = field(default_factory=dict)
    weight: int = 0

    @property
    def label(self) -> str:
        return self.unit.name or "(module level)"


def _files_of(root: Path, base: str, head: str | None) -> list[_File]:
    argv = ["-c", "core.quotepath=off", "diff", "--no-ext-diff", "--no-textconv", "--no-renames", "--numstat", "-z",
            base, *([head] if head else []), "--"]  # fmt: skip
    out = _run(root, argv)
    if out is None:
        raise ContextError("NOT_FOUND", "git could not compare the two commits")
    found: dict[str, _File] = {}
    for row in out.decode("utf-8", "replace").split("\0"):
        plus, _, rest = row.partition("\t")
        minus, tab, path = rest.partition("\t")
        if tab:
            found[path] = _File(path, "M", int(plus) if plus.isdigit() else 0, int(minus) if minus.isdigit() else 0)  # fmt: skip
    names = _run(root, ["diff", "--no-ext-diff", "--no-renames", "--name-status", "-z", base, *([head] if head else []), "--"])  # fmt: skip
    parts = (names or b"").decode("utf-8", "replace").split("\0")
    for status, path in zip(parts[::2], parts[1::2], strict=False):
        if path in found:
            found[path].status = status[:1]
    if head is None:
        listed = _run(root, ["ls-files", "--others", "--exclude-standard", "-z"]) or b""
        for path in listed.decode("utf-8", "replace").split("\0"):
            if path and not path.startswith(".ananke/") and (root / path).is_file():
                try:
                    lines = (root / path).read_bytes().count(b"\n")
                except OSError:
                    continue
                found[path] = _File(path, "A", lines, 0)
    return sorted((f for f in found.values() if not f.path.startswith(".ananke/")), key=lambda f: f.path)  # fmt: skip


def _diff_tokens(root: Path, base: str, head: str | None, files: list[_File]) -> int:
    """About what the text diff of these files costs to read; an untracked file counts whole."""
    paths = [f.path for f in files]
    if not paths:
        return 0
    out = _run(root, ["--literal-pathspecs", "diff", "--no-ext-diff", "--no-textconv", base, *([head] if head else []), "--", *paths]) or b""  # fmt: skip
    size = len(out)
    if head is None:
        shown = set(re.findall(rb"^diff --git a/(.*) b/", out, re.M))
        for f in files:
            if f.status == "A" and f.path.encode() not in shown and (root / f.path).is_file():
                size += (root / f.path).stat().st_size
    return (size + 3) // 4


class _Change:
    def __init__(self, root: Path, base: str, head: str | None) -> None:
        self.root = root
        self.base = _Side(root, Tree(root, base))
        self.head = _Side(root, Tree(root, head) if head else None)
        assert self.base.tree is not None  # noqa: S101 - set above
        self.base_sha = self.base.tree.sha
        self.head_sha = self.head.tree.sha if self.head.tree else None
        self.files = _files_of(root, self.base_sha, self.head_sha)
        self.python = [f for f in self.files if f.path.endswith(".py")]
        self.unread: list[tuple[str, str]] = []
        self.defs: list[_Def] = []
        self.tests: list[_Def] = []
        self.quiet = 0  # definitions whose text changed only in comments, layout or docstrings
        self.imports: list[str] = []
        self._compare()

    def _compare(self) -> None:
        self.head.index  # noqa: B018 - the graph of the head first: a refusal comes before the comparison
        gone: list[Unit] = []
        new: list[Unit] = []
        for f in self.python:
            old = self.base.units(f.path) if f.status != "A" else {}
            now = self.head.units(f.path) if f.status != "D" else {}
            for side, found, wanted in ((self.base, old, f.status != "A"), (self.head, now, f.status != "D")):  # fmt: skip
                if wanted and not found:
                    self.unread.append((f.path, f"does not parse at {side.label}"))
            if (f.status != "A" and not old) or (f.status != "D" and not now):
                continue
            if old and now and deltas.import_key(old[""]) != deltas.import_key(now[""]):
                self.imports.append(f.path)
            for name, unit in now.items():
                was = old.get(name)
                if was is None or was.kind != unit.kind:
                    if unit.kind != "module" or unit.body:
                        new.append(unit)
                elif deltas.body_key(was) != deltas.body_key(unit):
                    self._add(_Def("changed", unit, was))
                elif self._text(self.base, was) != self._text(self.head, unit):
                    self.quiet += 1
            gone += [u for n, u in old.items() if (n not in now or now[n].kind != u.kind) and (u.kind != "module" or u.body)]  # fmt: skip
        self._pair(gone, new)

    def _text(self, side: _Side, unit: Unit) -> str:
        if unit.kind in ("module", "class"):
            return ""
        return deltas.whole_text(unit.node)

    def _pair(self, gone: list[Unit], new: list[Unit]) -> None:
        """Removed and added definitions with one body are one that moved (or was renamed)."""
        by_key: dict[tuple[str, str], list[Unit]] = {}
        for unit in gone:
            by_key.setdefault((unit.kind if unit.kind == "class" else "def", deltas.body_key(unit)), []).append(unit)  # fmt: skip
        left: list[Unit] = []
        for unit in new:
            key = deltas.body_key(unit)
            twins = by_key.get((unit.kind if unit.kind == "class" else "def", key), [])
            twin = next((t for t in twins if t.short == unit.short), None)
            if twin is None and deltas.movable(key):
                twin = twins[0] if twins else None
            if twin is not None and unit.kind != "module":
                twins.remove(twin)
                self._add(_Def("moved", unit, twin))
            else:
                left.append(unit)
        away: dict[tuple[str, str], list[Unit]] = {}
        for unit in (u for rest in by_key.values() for u in rest):
            away.setdefault((unit.kind, unit.name), []).append(unit)
        for unit in left:  # the same name gone elsewhere, once: moved and changed on the way
            old = away.get((unit.kind, unit.name), []) if unit.name else []
            if len(old) == 1 and old[0].path != unit.path:
                self._add(_Def("changed", unit, old.pop()))
            else:
                self._add(_Def("added", unit))
        for rest in away.values():
            for unit in rest:
                self._add(_Def("removed", unit))

    def _add(self, d: _Def) -> None:
        (self.tests if is_test_path(d.unit.path) else self.defs).append(d)

    # ── the names of the change, looked up once over the head's files ──

    def look(self, chosen: list[_Def]) -> None:
        """One pass over the head's Python files for every name the chosen definitions need."""
        self.bodies: dict[int, tuple[deltas.Facts, deltas.Facts]] = {}
        shorts: set[str] = set()
        attrs: set[str] = set()
        keys: set[str] = set()
        modules: set[str] = set()
        for d in chosen:
            old_unit, new_unit = self._pair_of(d)
            old = deltas.facts_of(old_unit, self.base.aliases(old_unit.path)) if old_unit else deltas.Facts()  # fmt: skip
            new = deltas.facts_of(new_unit, self.head.aliases(new_unit.path)) if new_unit else deltas.Facts()  # fmt: skip
            self.bodies[id(d)] = (old, new)
            if d.unit.name:
                shorts.add(d.unit.short)
                if d.unit.short == "__init__":  # called through its class
                    shorts.add(d.unit.name.split(".")[0])
            if d.old and d.old.name:
                shorts.add(d.old.short)
            if d.unit.kind == "module":
                shorts |= set(_fields(old_unit, new_unit))
            if d.status == "added":
                continue
            attrs |= {a.rsplit(".", 1)[-1] for a in _differ(old.attrs, new.attrs)}
            if d.unit.kind == "class":
                attrs |= set(_fields(old_unit, new_unit))
            keys |= _differ(old.keys, new.keys)
        for d in chosen:
            f = next((f for f in self.python if f.path == d.unit.path), None)
            if f is not None and f.status in "AD":
                modules.add(f.path)
        for path in {d.unit.path for d in chosen if d.status == "added"}:
            shorts |= {u.short for u in self.head.units(path).values() if u.kind == "function"}
        self.modules = {m: _module_words(m) for m in modules}
        self.asked = shorts
        self.names = self._scan(shorts, attrs, keys, {w for ws in self.modules.values() for w in ws})  # fmt: skip

    def _pair_of(self, d: _Def) -> tuple[Unit | None, Unit | None]:
        return (d.unit, None) if d.status == "removed" else (d.old, d.unit)

    def _scan(self, shorts: set[str], attrs: set[str], keys: set[str], modules: set[str]) -> _Names:
        out = _Names()
        words = sorted({w for w in shorts | attrs | keys | {m.rsplit("/", 1)[-1].rsplit(".", 1)[-1] if not m.endswith(".py") else m.rsplit("/", 1)[-1][:-3] for m in modules} if w})  # fmt: skip
        if not words:
            return out
        files: set[str] = set()
        with self.head.here():
            for i in range(0, len(words), 200):
                patterns = [x for w in words[i : i + 200] for x in ("-e", w)]
                listed = lookup._git(self.root, "grep", "-l", "-w", "-F", "-I", "--untracked", *patterns, "--", "*.py", ":(exclude).ananke")  # fmt: skip
                files |= set(listed.splitlines())
        names = shorts | modules
        self.head.fetch(sorted(files))
        for rel in sorted(files):
            tree = self.head.module(rel)
            if tree is None:
                self.unread.append((rel, "mentions a changed name, does not parse"))
                continue
            _collect(rel, tree, shorts, attrs, keys, names, out)
        return out


def _module_words(rel: str) -> set[str]:
    dotted = q._module_of(rel)
    parts = dotted.split(".")
    out = {rel, rel.rsplit("/", 1)[-1], *(".".join(parts[i:]) for i in range(len(parts)))}
    if parts[0] == "src":
        out.add("/".join(rel.split("/")[1:]))
    return {w for w in out if w and w != "__init__.py"}


def _differ(old: dict[str, Counter[str]], new: dict[str, Counter[str]]) -> set[str]:
    return {k for k in old.keys() | new.keys() if set(old.get(k, ())) != set(new.get(k, ()))}


def _fields(old: Unit | None, new: Unit | None) -> dict[str, tuple[str | None, str | None]]:
    """A class body's (or module's) names whose value or annotation differs: name → (before, after)."""

    def read(unit: Unit | None) -> dict[str, str]:
        out: dict[str, str] = {}
        for item in unit.body if unit else ():
            if isinstance(item, ast.AnnAssign) and isinstance(item.target, ast.Name):
                value = f" = {one(item.value)}" if item.value is not None else ""
                out[item.target.id] = f": {one(item.annotation, 50)}{value}"
            elif isinstance(item, ast.Assign):
                for target in item.targets:
                    if isinstance(target, ast.Name):
                        out[target.id] = f" = {one(item.value)}"
        return out

    def whole(unit: Unit | None) -> dict[str, str]:
        out: dict[str, str] = {}
        for item in unit.body if unit else ():
            targets = item.targets if isinstance(item, ast.Assign) else [item.target] if isinstance(item, (ast.AnnAssign, ast.AugAssign)) else []  # fmt: skip
            for target in targets:
                if isinstance(target, ast.Name):
                    out[target.id] = out.get(target.id, "") + deltas._dump([item])
        return out

    a, b, wa, wb = read(old), read(new), whole(old), whole(new)
    return {n: (a.get(n), b.get(n)) for n in [*b, *(x for x in a if x not in b)] if wa.get(n) != wb.get(n)}  # fmt: skip


_COLLECT = (ast.Name, ast.Attribute, ast.Call, ast.Subscript, ast.Compare, ast.ImportFrom, ast.List,
            ast.Tuple, ast.Set, ast.Dict)  # fmt: skip


def _collect(rel: str, tree: ast.Module, shorts: set[str], attrs: set[str], keys: set[str], names: set[str],
             out: _Names) -> None:  # fmt: skip
    called: dict[int, ast.Call] = {}
    owner: dict[int, str] = {}
    for node, symbol, cls, parent in _named(tree):
        if isinstance(parent, (ast.Assign, ast.AnnAssign)) and node is parent.value:
            target = parent.targets[0] if isinstance(parent, ast.Assign) else parent.target
            owner[id(node)] = one(target, 40)
        elif id(parent) in owner and isinstance(parent, ast.Call):
            owner[id(node)] = owner[id(parent)]
        if not isinstance(node, _COLLECT):
            continue
        if isinstance(node, ast.Call):
            called[id(node.func)] = node
            func = _last(node.func)
            if func == "get" and node.args and _text(node.args[0]) in keys:
                out.key_reads.setdefault(_text(node.args[0]), []).append(_Ref(rel, node.lineno, symbol, cls, "use", ""))  # fmt: skip
            elif func in ("getattr", "hasattr") and len(node.args) > 1 and _text(node.args[1]) in attrs:  # fmt: skip
                out.attr_reads.setdefault(_text(node.args[1]), []).append(_Ref(rel, node.lineno, symbol, cls, "use", one(node.args[0], 30)))  # fmt: skip
        elif isinstance(node, ast.Name):
            if node.id in shorts and isinstance(node.ctx, ast.Load):
                call = called.get(id(node))
                out.refs.setdefault(node.id, []).append(_Ref(rel, node.lineno, symbol, cls, "call" if call else "use", node.id, call))  # fmt: skip
        elif isinstance(node, ast.Attribute):
            if not isinstance(node.ctx, ast.Load):
                continue
            call = called.get(id(node))
            if node.attr in shorts:
                written = chain(node) or f"(...).{node.attr}"
                out.refs.setdefault(node.attr, []).append(_Ref(rel, node.lineno, symbol, cls, "call" if call else "use", written, call))  # fmt: skip
            if node.attr in attrs and call is None:
                out.attr_reads.setdefault(node.attr, []).append(_Ref(rel, node.lineno, symbol, cls, "use", chain(node.value) or "(...)"))  # fmt: skip
        elif isinstance(node, ast.Subscript):
            if isinstance(node.ctx, ast.Load) and _text(node.slice) in keys:
                out.key_reads.setdefault(_text(node.slice), []).append(_Ref(rel, node.lineno, symbol, cls, "use", ""))  # fmt: skip
        elif isinstance(node, ast.Compare):
            if _text(node.left) in keys and any(isinstance(o, (ast.In, ast.NotIn)) for o in node.ops):  # fmt: skip
                out.key_reads.setdefault(_text(node.left), []).append(_Ref(rel, node.lineno, symbol, cls, "use", ""))  # fmt: skip
        elif isinstance(node, ast.ImportFrom):
            for alias in node.names:
                if alias.name in shorts:
                    out.refs.setdefault(alias.name, []).append(_Ref(rel, node.lineno, symbol, cls, "import", f"from {'.' * node.level}{node.module or ''}"))  # fmt: skip
        else:
            items = node.keys if isinstance(node, ast.Dict) else node.elts
            held = {t for i in items if (t := _text(i))}
            if held and any(t in names or re.split(r"[.:]", t)[-1] in shorts for t in held):
                label = owner.get(id(node), "")
                out.lists.append((rel, node.lineno, f"{label or 'a literal'}{f' in {symbol}' if symbol else ''}", frozenset(held)))  # fmt: skip


def _text(node: ast.AST | None) -> str:
    return node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) else ""


def _named(tree: ast.Module) -> Iterator[tuple[ast.AST, str, str, ast.AST]]:
    """Every node before its children, with the graph symbol it sits in, its class and its parent."""
    stack: list[tuple[ast.AST, str, str, int, ast.AST]] = [(c, "", "", 0, tree) for c in reversed(tree.body)]  # fmt: skip
    while stack:
        node, symbol, cls, depth, parent = stack.pop()
        if isinstance(node, (*DEFS, ast.ClassDef)):
            if depth == 0:
                symbol, depth = node.name, 1 if isinstance(node, ast.ClassDef) else 2
            elif depth == 1:
                symbol, depth = (f"{symbol}.{node.name}", 2) if isinstance(node, DEFS) else (symbol, 2)  # fmt: skip
            if isinstance(node, ast.ClassDef):
                cls = node.name
        yield node, symbol, cls, parent
        for child in reversed(list(ast.iter_child_nodes(node))):
            stack.append((child, symbol, cls, depth, node))


# ── the reach of tests ──────────────────────────────────────────────────────────────────────────────────────


class _Reach(q._Tests):
    """The walk ``context tests`` makes, with the words of the test files read once for every target."""

    @cached_property
    def words(self) -> dict[str, list[tuple[str, int]]]:
        out: dict[str, list[tuple[str, int]]] = {}
        word = re.compile(r"\w+")
        for rel in self.test_files:
            for number, text in enumerate(self.lines_of(rel), start=1):
                if text.lstrip().startswith(("import ", "from ", "#")):
                    continue
                for found in set(word.findall(text)):
                    out.setdefault(found, []).append((rel, number))
        return out

    def by_name(self, names: dict[str, str]) -> list[tuple[str, int, str]]:
        return sorted((rel, line, n) for n in names if len(n) > 2 for rel, line in self.words.get(n, []))  # fmt: skip


# ── what is said of each definition ─────────────────────────────────────────────────────────────────────────

_KEEPS_SIGNATURE = {"staticmethod", "classmethod", "contextmanager", "asynccontextmanager", "abstractmethod",
                    "override", "final", "cache", "lru_cache", "wraps", "overload"}  # fmt: skip


class _Read:
    """The lines of one definition, the most important first; ``rows`` bounds each list."""

    def __init__(self, change: _Change, rows: int) -> None:
        self.change, self.rows = change, rows
        change.head.fetch([rel for rel in change.head.index.files if is_test_path(rel)])
        with change.head.here():
            self.reach = _Reach(change.head.index)
        self.edited = {(d.unit.path, d.unit.name): "new" if d.status == "added" else "changed"
                       for d in change.tests if d.status != "removed"}  # fmt: skip

    def few(self, items: list[str], limit: int | None = None) -> str:
        limit = limit or self.rows
        return ", ".join(items[:limit]) + (f", ... +{len(items) - limit}" if len(items) > limit else "")  # fmt: skip

    def places(self, items: list[str], limit: int | None = None) -> str:
        """As :meth:`few` for ``path:line symbol`` rows, a path written once for the rows that follow it."""
        limit = limit or self.rows + 2
        out: list[str] = []
        last = ""
        for item in items[:limit]:
            path, _, rest = item.partition(":")
            out.append(f":{rest}" if path == last else item)
            last = path
        return ", ".join(out) + (f", ... +{len(items) - limit}" if len(items) > limit else "")

    def read(self, d: _Def) -> None:
        old_unit, new_unit = self.change._pair_of(d)
        lines = d.lines
        old_fn, new_fn = old_unit.fn if old_unit else None, new_unit.fn if new_unit else None
        if old_fn is not None and new_fn is not None:
            a, b = deltas.signature(old_fn), deltas.signature(new_fn)
            if a != b:
                d.data["signature"] = {"before": a, "after": b}
                what = deltas.signature_changes(old_fn, new_fn)
                lines.append(f"signature: {_cut(a, 160)}  ->  {_cut(b, 200)}" + (f"  [{'; '.join(what)}]" if what else ""))  # fmt: skip
                d.weight += 2
        elif new_fn is not None and d.status == "added":
            lines.append(f"signature: {_cut(deltas.signature(new_fn), 200)}")
        if d.status == "removed":
            self.leftovers(d)
        elif d.unit.kind == "module":
            self.values(d)
        else:
            self.callers(d)
        if d.unit.kind == "class" and d.status == "changed":
            self.class_body(d)
        if d.old is not None and d.old.path != d.unit.path and (d.old.path, d.old.name) not in self.change.head.nodes:  # fmt: skip
            self.old_place(d, d.old)
        if d.status == "moved":
            return self.tests(d)
        self.does(d)
        if new_unit is not None and new_fn is not None:
            self.exits(d)
        if d.status == "changed":
            self.readers(d)
        if d.unit.kind != "module" and d.status != "removed":
            self.tests(d)
        self.lists(d)
        if d.status == "changed" and not any(k in d.data for k in ("signature", "does", "exits", "fields", "values")):  # fmt: skip
            where = f" --rev {self.change.head_sha[:12]}" if self.change.head_sha else ""
            name = d.unit.name or d.unit.path
            command = f"symbol {name} --path {d.unit.path}" if d.unit.name else f"outline {name}"
            lines.append("changed in ways not listed here (no other call, table, file, attribute, condition or "
                         f"refusal): ananke context {command}{where}")  # fmt: skip
        return None

    # ── who uses it ──

    def binds(self, ref: _Ref, unit: Unit, short: str) -> bool | None:
        """True: the source binds this use to the definition; False: to another; None: not known."""
        aliases = self.change.head.aliases(ref.path)
        head, dot, rest = ref.written.partition(".")
        if unit.kind == "method" and short == unit.short:
            cls = unit.name.split(".")[0]
            if head in ("self", "cls") and rest == short:
                if ref.cls != cls:
                    return None
                return ref.path == unit.path or cls not in self.change.head.units(ref.path)
            return True if ref.written.split(".")[-2:] == [cls, short] else None
        if ref.how == "import":
            full = aliases.get(short, "")
        elif head in aliases:
            full = deltas.resolved(ref.written, aliases)
        elif not dot:
            return ref.path == unit.path
        else:
            return False
        parts = full.split(".")[:-1]
        if not parts:
            return None
        return lookup.in_module(unit.path, parts) or (None if parts[0] in unit.path.split("/") else False)  # fmt: skip

    def uses(self, unit: Unit, short: str = "") -> tuple[list[_Ref], list[_Ref]]:
        """(uses the graph or the source binds to the definition, calls by its name on something unknown)."""
        head = self.change.head
        node_id = head.nodes.get((unit.path, unit.name), "")
        name = short or unit.short
        ids = [node_id] if node_id else []
        if unit.short == "__init__":
            name = unit.name.split(".")[0]
            ids += [i for i in [head.nodes.get((unit.path, name))] if i]
            unit = Unit(unit.path, name, "class", unit.node, unit.line, unit.end, unit.body)
        edges = [e for i in ids for e in head.edges_to.get(i, [])]
        places = {where for _, where, _ in edges}
        callers = {head.names[s] for s, _, _ in edges if s in head.names}
        others = {where for i in head.by_short.get(name, []) if i not in ids
                  for _, where, _ in head.edges_to.get(i, [])}  # fmt: skip
        sure: dict[str, _Ref] = {}
        maybe: dict[str, _Ref] = {}
        for ref in self.change.names.refs.get(name, []):
            if ref.path == unit.path and ref.symbol == unit.name and unit.name and unit.kind != "class":  # fmt: skip
                continue
            how = self.binds(ref, unit, name)
            if ref.how == "import":
                if how:
                    sure.setdefault(f"import {ref.at}", ref)
            elif ref.at in places or how or ((ref.path, ref.symbol) in callers and "." not in ref.written):  # fmt: skip
                sure.setdefault(ref.at, ref)
            elif how is None and ref.how == "call" and ref.at not in others:
                maybe.setdefault(ref.at, ref)
        for source, where, kind in edges:
            if where not in sure and ":" in where:
                path, _, line = where.rpartition(":")
                symbol = head.names.get(source, ("", ""))[1]
                sure[where] = _Ref(path, int(line) if line.isdigit() else 0, symbol, "", "call" if kind == "calls" else "subclass", name)  # fmt: skip
                maybe.pop(where, None)
        order = lambda r: (is_test_path(r.path), r.path != unit.path, r.path, r.line)  # noqa: E731
        return sorted(sure.values(), key=order), sorted(maybe.values(), key=order)

    def show(self, ref: _Ref) -> str:
        mark = "" if ref.how == "call" else f" ({ref.how})"
        return f"{ref.at} {ref.symbol or '(module level)'}{mark}"

    def callers(self, d: _Def) -> None:
        sure, maybe = self.uses(d.unit)
        calls = [r for r in sure if r.how != "import"]
        code = [r for r in calls if not is_test_path(r.path)]
        in_tests = len(calls) - len(code)
        possible = [r for r in maybe if not is_test_path(r.path)]
        d.data["callers"] = [self.show(r) for r in code]
        d.data["callers_in_tests"] = in_tests
        d.data["possible_callers"] = [self.show(r) for r in possible]
        text = f"callers {len(code)}" + (f": {self.places([self.show(r) for r in code])}" if code else "")  # fmt: skip
        text += f"; in tests {in_tests}" if in_tests else ""
        if possible:
            text += f"; {len(possible)} by name on an unknown object: {self.places([self.show(r) for r in possible], None if self.rows > 3 else 3)}"  # fmt: skip
        d.lines.append(text)
        old_fn, fn = d.old.fn if d.old else None, d.unit.fn
        if fn is None or old_fn is None or deltas.signature(old_fn) == deltas.signature(fn):
            return
        marks = {(chain(x.func if isinstance(x, ast.Call) else x) or "").rsplit(".", 1)[-1] for x in fn.decorator_list}  # fmt: skip
        if marks - _KEEPS_SIGNATURE - {"property", "setter"}:
            d.lines.insert(1, "whether the callers fit: cannot tell (a decorator may change the signature)")  # fmt: skip
            return
        for ref in [*sure, *maybe]:
            if ref.call is None:
                continue
            explicit = d.unit.kind == "method" and ref.written.split(".")[-2:-1] == [d.unit.name.split(".")[0]]  # fmt: skip
            bound = d.unit.kind == "method" and "staticmethod" not in marks and not (explicit and "classmethod" not in marks)  # fmt: skip
            why = deltas.misfit(ref.call, fn, bound)
            if why and not (ref in maybe and deltas.misfit(ref.call, old_fn, bound)):
                d.fits.append(f"{self.show(ref)}{' (by name)' if ref in maybe else ''} {why}")
        if d.fits:
            d.data["does_not_fit"] = d.fits
            d.weight += 8
            d.lines.insert(1, f"DOES NOT FIT the new signature ({len(d.fits)}): {self.places(d.fits)}")  # fmt: skip

    def old_place(self, d: _Def, old: Unit) -> None:
        rows = [self.show(r) for r in self.uses(old)[0] if r.at not in {x.at for x in self.uses(d.unit)[0]}]  # fmt: skip
        if rows:
            d.data["still_used"] = rows
            d.weight += 8
            d.lines.insert(0, f"STILL USED from the old place ({len(rows)}): {self.places(rows)}")

    def leftovers(self, d: _Def) -> None:
        sure, maybe = self.uses(d.unit)
        rows = [self.show(r) for r in sure]
        d.data["still_used"] = rows
        d.data["possible_callers"] = [self.show(r) for r in maybe]
        if rows:
            d.weight += 8
            d.lines.append(f"STILL USED at the head ({len(rows)}): {self.places(rows)}")
        else:
            d.lines.append("no use left that is bound to it")
        if maybe:
            d.lines.append(f"{len(maybe)} by name on an unknown object: {self.places([self.show(r) for r in maybe])}")  # fmt: skip

    # ── what it does ──

    def does(self, d: _Def) -> None:
        change = self.change
        old, new = change.bodies[id(d)]
        old_unit, new_unit = change._pair_of(d)
        plus: list[str] = []
        minus: list[str] = []

        def both(word: str, a: Any, b: Any, keep: Callable[[str], bool] = lambda _x: True) -> None:
            gained, lost = [x for x in b if x not in a and keep(x)], [x for x in a if x not in b and keep(x)]  # fmt: skip
            if gained:
                plus.append(f"{word} {self.few(sorted(gained), self.rows * 2)}")
            if lost:
                minus.append(f"{word} {self.few(sorted(lost), self.rows * 2)}")

        was = self.table_rows(change.base, old_unit)
        now = self.table_rows(change.head, new_unit)
        both("table", was, now)
        d.data["tables"] = {"before": sorted(was), "after": sorted(now)}
        for key in sorted(was.keys() & now.keys()):
            gained, lost = now[key] - was[key], was[key] - now[key]
            if gained or lost:
                plus.append(f"statement of {key} differs: " + " ".join([*(f"+{w}" for w in sorted(gained)[:8]), *(f"-{w}" for w in sorted(lost)[:8])]))  # fmt: skip
        both("file", self.files(change.base, old_unit), self.files(change.head, new_unit))
        both("raises", old.raises, new.raises)
        both("catches", old.catches, new.catches)
        both("calls", _short(old.calls), _short(new.calls), _telling)
        gone = {a for a in old.attrs if a not in new.attrs}
        for name in sorted(_differ(old.attrs, new.attrs) - gone):
            values = [v for v in new.attrs.get(name, ()) if v not in old.attrs.get(name, ())]
            if values:
                plus.append(f"{name} = {self.few([_cut(v, 60) for v in values], 2)}")
        if gone:
            minus.append(f"assigns {self.few(sorted(gone))}")
        both("constant", {c.rsplit(".", 1)[-1] for c in old.constants}, {c.rsplit(".", 1)[-1] for c in new.constants})  # fmt: skip
        if d.status == "changed":
            both("reads", old.reads, new.reads)
            keys = _differ(old.keys, new.keys)
            if keys and d.unit.kind != "module":
                plus.append(f"dict keys given other values: {self.few(sorted(keys), self.rows * 2)}")  # fmt: skip
            both("condition", old.conditions, new.conditions)
        if d.status == "removed":
            plus = []
        if d.status == "added":
            plus = [p for p in plus if p.startswith(("table", "file", "raises", "calls"))]
        if plus or minus:
            d.data["does"] = {"now": plus, "no_longer": minus}
        if plus:
            d.lines.append("does: " if d.status == "added" else "now: ")
            d.lines[-1] += "; ".join(plus)
        if minus:
            d.lines.append(("did: " if d.status == "removed" else "no longer: ") + "; ".join(minus))

    def table_rows(self, side: _Side, unit: Unit | None) -> dict[str, set[str]]:
        out: dict[str, set[str]] = {}
        for use in side.tables.get((unit.path, unit.name), []) if unit and unit.name else ():
            words = set(re.findall(r"[\w.]+|[<>=!?:%]+", f"{use.evidence.removesuffix('...')} {use.rest}")) - {"..."}  # fmt: skip
            out.setdefault(f"{use.verb or _verb(use.evidence)} {use.name}", set()).update(words)
        return out

    def files(self, side: _Side, unit: Unit | None) -> list[str]:
        rows = side.file_sites(unit.path).get(unit.name, []) if unit and unit.name else []
        return list(dict.fromkeys(f"{written}{'' if write else ' (read)'}" for _, written, write in rows))  # fmt: skip

    def exits(self, d: _Def) -> None:
        old_unit, new_unit = self.change._pair_of(d)
        assert new_unit is not None and new_unit.fn is not None  # noqa: S101 - asked for by the caller
        events = _Events(self.change.head, new_unit)
        now = deltas.exits(new_unit.fn, events)
        was: list[deltas.Exit] = []
        if old_unit is not None and old_unit.fn is not None:
            was = deltas.exits(old_unit.fn, _Events(self.change.base, old_unit))
        left = Counter(e.key for e in was)
        gone_texts = {(e.kind, e.scope, e.text) for e in was if e.key not in {n.key for n in now}}
        earlier: dict[Any, set[str]] = {}
        for e in was:
            earlier.setdefault(e.key, set()).update(text for _, text in e.before)
        rows: list[tuple[int, str]] = []
        data = []
        for e in now:
            if left[e.key] > 0:
                left[e.key] -= 1
                more = {t for _, t in e.before} - earlier[e.key]
                if more and e.kind != "return":
                    rows.append((1, f":{e.line} {e.text}{self.when(e)} (not new) now comes after {self.few(sorted(more))}"))  # fmt: skip
                    data.append({"line": e.line, "text": e.text, "new": False, "after": sorted(more)})  # fmt: skip
                continue
            if e.last and e.kind == "return":
                continue
            before = sorted(e.before)
            unknown = events.unknown(e.line)
            data.append({"line": e.line, "text": e.text, "when": e.when, "new": True,
                         "writes_before": [f":{n} {t}" for n, t in before], "cannot_tell": unknown})  # fmt: skip
            if d.status == "added" and not before:
                continue
            told = f"after {self.few([f':{n} {t}' for n, t in before], self.rows + 1)}" if before else "no write before it"  # fmt: skip
            if e.own:
                told += f"; writes itself: {self.few([t for _, t in sorted(e.own)])}"
            if unknown and not before:
                told += f" (cannot tell: {self.few([f'{u}()' for u in unknown])})"
            changed = " (other condition than before)" if (e.kind, e.scope, e.text) in gone_texts else ""  # fmt: skip
            inside = f" inside with {e.inside[-1]}" if e.inside else ""
            scope = f" in {e.scope}()" if e.scope else ""
            rows.append((0 if before and e.kind != "return" else 2, f":{e.line} {e.text}{self.when(e)}{scope}{inside}{changed} | {told}"))  # fmt: skip
            if before and e.kind != "return":
                d.weight += 4 if d.status == "changed" else 1
        gone = [f"{e.text}{self.when(e)}" for e in was if left[e.key] > 0 and e.kind != "return" and (e.kind, e.scope, e.text) not in {(n.kind, n.scope, n.text) for n in now}]  # fmt: skip
        if data:
            d.data["exits"] = data
        if rows:
            d.weight += 1
            rows.sort(key=lambda r: r[0])
            d.lines.append("new refusals and returns:" if d.status != "added" else "leaves after a write:")  # fmt: skip
            limit = self.rows + 1
            d.lines += [f"  {text}" for _, text in rows[:limit]]
            if len(rows) > limit:
                d.lines.append(f"  ... +{len(rows) - limit}")
        if gone:
            d.data["refusals_gone"] = gone
            d.lines.append(f"refusals gone: {self.few(gone)}")

    def when(self, e: deltas.Exit) -> str:
        return f" [{e.when}]" if e.when else ""

    # ── who reads what it changed ──

    def readers(self, d: _Def) -> None:
        old, new = self.change.bodies[id(d)]
        names = self.change.names
        out = []
        cls = d.unit.name.split(".")[0] if "." in d.unit.name else ""
        here = (d.unit.path, d.unit.name)
        for name in sorted(_differ(old.attrs, new.attrs)):
            attr = name.rsplit(".", 1)[-1]
            refs = [r for r in names.attr_reads.get(attr, []) if (r.path, r.symbol) != here]
            mine = [r for r in refs if name.startswith(("self.", "cls.")) and r.cls == cls and r.written in ("self", "cls")]  # fmt: skip
            rest = [r for r in refs if r not in mine and not is_test_path(r.path)]
            shown = list(dict.fromkeys(f"{r.at} {r.symbol or '(module level)'}" for r in mine))
            by_name = list(dict.fromkeys(f"{r.at} {r.symbol or '(module level)'}" for r in rest))
            if shown or by_name:
                text = self.places(shown)
                if by_name:
                    text += f"{'; ' if text else ''}{len(by_name)} on other objects, by name" + (f": {self.places(by_name, 2 if self.rows <= 3 else 12)}" if len(by_name) <= 12 or self.rows > 3 else "")  # fmt: skip
                out.append(f"{name}: {text}")
        for key in sorted(_differ(old.keys, new.keys)):
            refs = [r for r in names.key_reads.get(key, []) if (r.path, r.symbol) != here and not is_test_path(r.path)]  # fmt: skip
            rows = list(dict.fromkeys(f"{r.at} {r.symbol or '(module level)'}" for r in refs))
            if rows and len(rows) <= 12:
                out.append(f'key "{key}": {self.places(rows)}')
            elif rows:  # a common word: the places say little
                out.append(f'key "{key}": {len(rows)} places by name')
        tables = self.table_rows(self.change.base, d.old), self.table_rows(self.change.head, d.unit)
        touched = {k for k in tables[0].keys() | tables[1].keys() if tables[0].get(k) != tables[1].get(k) and not k.startswith("SELECT ")}  # fmt: skip
        for table in sorted({k.split(" ", 1)[1] for k in touched}):
            rows = [f"{rel}:{line} {symbol}" for rel, symbol, line in self.change.head.readers.get(table.lower(), [])
                    if (rel, symbol) != here and not is_test_path(rel)]  # fmt: skip
            out.append(
                f"table {table}: {self.places(rows)}" if rows else f"table {table}: no reader"
            )
        if out:
            d.data["readers"] = out
            limit = self.rows + 2
            d.lines.append("readers of what it changed: " + " | ".join(out[:limit]) + (f" | ... +{len(out) - limit}" if len(out) > limit else ""))  # fmt: skip

    def values(self, d: _Def) -> None:
        """Module-level names whose value differs, each with the code that uses it."""
        old_unit, new_unit = self.change._pair_of(d)
        found = _fields(old_unit, new_unit)
        held = [{c.name: {**dict.fromkeys(c.members, ""), **dict(c.entries)} for c in (s.index.files[d.unit.path].constants if d.unit.path in s.index.files else ())}
                for s in (self.change.base, self.change.head)]  # fmt: skip
        for name, (a, b) in found.items():
            before, after = held[0].get(name, {}), held[1].get(name, {})
            if before and after and before != after:
                what = [*(f"+{k}" for k in after if k not in before), *(f"-{k}" for k in before if k not in after)]  # fmt: skip
                what += [f"{k}: {_contrast(before[k], after[k])}" for k in after if k in before and before[k] != after[k]]  # fmt: skip
                text = self.few(what, self.rows * 2)
            elif a is None or b is None:
                text = f"added{_cut(b or '', 80)}" if a is None else "removed"
            else:
                text = _contrast(*self.whole(a, b, old_unit, new_unit, name))
            unit = Unit(d.unit.path, "", "module", d.unit.node, 1, 1, [])
            sure, _ = self.uses(unit, name)
            rows = list(dict.fromkeys(f"{r.at} {r.symbol or '(module level)'}" for r in sure if r.how != "import" and not is_test_path(r.path)))  # fmt: skip
            text = f"{name}: {text}" + (f" | used by {self.places(rows)}" if rows else " | no use found")  # fmt: skip
            d.lines.append(text)
            d.data.setdefault("values", {})[name] = {"before": a, "after": b, "used_by": rows}

    def whole(self, a: str, b: str, old: Unit | None, new: Unit | None, name: str) -> tuple[str, str]:  # fmt: skip
        """The two values in full where the short forms are cut at the same text."""
        if a != b and not a.endswith("..."):
            return a, b
        out = []
        for unit in (old, new):
            found = [one(s.value, 100_000) for s in unit.body if isinstance(s, (ast.Assign, ast.AnnAssign)) and s.value is not None
                     and any(isinstance(t, ast.Name) and t.id == name for t in (s.targets if isinstance(s, ast.Assign) else [s.target]))] if unit else []  # fmt: skip
            out.append(found[-1] if found else "")
        return out[0], out[1]

    def class_body(self, d: _Def) -> None:
        old_unit, new_unit = self.change._pair_of(d)
        found = _fields(old_unit, new_unit)
        if found:
            d.data["fields"] = {n: {"before": a, "after": b} for n, (a, b) in found.items()}
            rows = []
            for name, (a, b) in found.items():
                refs = [r for r in self.change.names.attr_reads.get(name, []) if not is_test_path(r.path)]  # fmt: skip
                read = f" (read by name at {_s(len(refs), 'place')}{': ' + refs[0].at if refs else ''})"  # fmt: skip
                what = f"added {name}{b}" if a is None else f"removed {name}" if b is None else f"{name}{a} -> {b}"  # fmt: skip
                rows.append(what + read)
            d.lines.append(f"fields: {self.few(rows, self.rows + 2)}")
        a_node, b_node = old_unit.node if old_unit else None, new_unit.node if new_unit else None
        if isinstance(a_node, ast.ClassDef) and isinstance(b_node, ast.ClassDef):
            before, after = [one(b) for b in a_node.bases], [one(b) for b in b_node.bases]
            if before != after:
                d.data.setdefault("fields", {})
                d.lines.append(f"bases: {', '.join(before) or 'none'} -> {', '.join(after) or 'none'}")  # fmt: skip

    # ── tests and closed lists ──

    def reaching(self, unit: Unit) -> list[tuple[int, str, int, str]]:
        """(depth, path, line, name) of the test functions that reach a definition, nearest first."""
        node_id = self.change.head.nodes.get((unit.path, unit.name))
        if node_id is None:
            return []
        ids = [node_id]
        if unit.short == "__init__":  # a test constructs the class
            ids += [i for i in [self.change.head.nodes.get((unit.path, unit.name.split(".")[0]))] if i]  # fmt: skip
        with self.change.head.here():
            seen = self.reach.walk(ids, {}, TEST_DEPTH)
        out = []
        for each, reach in seen.items():
            node = self.reach.nodes.get(each)
            if node is None or node.kind == "file" or not is_test_path(node.path):
                continue
            if node.name.rsplit(".", 1)[-1].startswith("test"):
                out.append((reach.depth, node.path, q._int(node.metadata.get("line")), node.name))
        return sorted(out)

    def through_fixtures(self, unit: Unit) -> dict[str, str]:
        """Test files past TEST_DEPTH that a fixture leads to: path → the reason."""
        node_id = self.change.head.nodes.get((unit.path, unit.name))
        if node_id is None:
            return {}
        with self.change.head.here():
            seen = self.reach.walk([node_id], {}, FIXTURE_DEPTH)
        out: dict[str, str] = {}
        for each, reach in seen.items():
            node = self.reach.nodes.get(each)
            if node is None or reach.depth <= TEST_DEPTH or not is_test_path(node.path) or not node.name.rsplit(".", 1)[-1].startswith("test"):  # fmt: skip
                continue
            step = reach
            while step.parent and step.role not in ("fixture", "autouse"):
                step = seen[step.parent]
            if step.role in ("fixture", "autouse"):
                out.setdefault(node.path, f"through the fixture {self.reach.short(step.parent)}")
        return out

    def tests(self, d: _Def) -> None:
        found = self.reaching(d.unit)
        marks = [self.edited.get((path, name), "") for _, path, _, name in found]
        rows = [f"{path}:{line} {name}{f' ({mark})' if mark else ''}" for (_, path, line, name), mark in zip(found, marks, strict=True)]  # fmt: skip
        d.data["tests"] = rows
        edited = sum(1 for m in marks if m)
        if rows:
            d.lines.append(f"tests {len(rows)}{f' ({edited} new or changed here)' if edited else ''}: {self.by_file(found, marks)}")  # fmt: skip
        else:
            d.lines.append(f"NO TEST reaches it (depth {TEST_DEPTH})")

    def by_file(self, found: list[tuple[int, str, int, str]], marks: list[str]) -> str:
        """The test files, those with new or changed tests first, each with some of its tests."""
        files: dict[str, list[str]] = {}
        for (_, path, _, name), mark in sorted(
            zip(found, marks, strict=True), key=lambda x: not x[1]
        ):
            files.setdefault(path, []).append(f"{name.rsplit('.', 1)[-1]}{f' ({mark})' if mark else ''}")  # fmt: skip
        out = []
        limit = self.rows if self.rows > 3 else 2
        for path, names in list(files.items())[: self.rows]:
            more = f", +{len(names) - limit}" if len(names) > limit else ""
            out.append(f"{path} {', '.join(names[:limit])}{more}")
        return "; ".join(out) + (f"; +{_s(len(files) - self.rows, 'more file')}" if len(files) > self.rows else "")  # fmt: skip

    def lists(self, d: _Def) -> None:
        names = {d.unit.short, d.unit.name, *((d.old.short, d.old.name) if d.old else ())} - {""}
        names -= {n for n in names if n.startswith("__")}
        out = []
        for rel, line, label, held in self.change.names.lists:
            words = {re.split(r"[.:]", t)[-1] for t in held}
            if names & held or (len(d.unit.short) > 3 and d.unit.short in names & words):
                out.append(f"{rel}:{line} {label}")
        if out:
            d.data["named_in"] = out
            d.lines.append(f"{'still ' if d.status == 'removed' else ''}named in lists: {self.places(out, 3 if self.rows <= 3 else 12)}")  # fmt: skip
        if d.status != "added" or d.unit.kind != "function":
            return
        kin = {u.short for u in self.change.head.units(d.unit.path).values() if u.kind == "function"} - names  # fmt: skip
        without = []
        for rel, line, label, held in self.change.names.lists:
            words = {*held, *(re.split(r"[.:]", t)[-1] for t in held)}
            share = len(kin & words)
            if share >= 2 and share * 2 >= len(held) and not names & words:
                without.append(f"{rel}:{line} {label} ({share} of its neighbours)")
        if without:
            d.data["not_named_in"] = without
            d.weight += 1
            d.lines.append(f"lists naming its neighbours NOT it: {self.places(without)}")


def _cut(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[: limit - 3] + "..."


def _short(calls: Counter[str]) -> set[str]:
    return {".".join(name.split(".")[-2:]) for name in calls}


def _telling(name: str) -> bool:
    """Whether a call is worth a word: not a builtin, nor a method every container has."""
    if "." not in name:
        return name not in deltas._BUILTINS
    last = name.rsplit(".", 1)[-1]
    return last not in _CONTAINER and last not in _SQL_CALLS


def _contrast(old: str, new: str, limit: int = 60) -> str:
    """Two long texts from shortly before the place where they part."""
    if len(old) > limit or len(new) > limit:
        same = next((i for i, (a, b) in enumerate(zip(old, new, strict=False)) if a != b), min(len(old), len(new)))  # fmt: skip
        start = max(0, same - 20)
        if start:
            old, new = f"...{old[start:]}", f"...{new[start:]}"
    return f"{_cut(old, limit)}  ->  {_cut(new, limit)}"


# ── the answer ──────────────────────────────────────────────────────────────────────────────────────────────


def _chosen(change: _Change, only: str | None, root: Path) -> list[_Def]:
    if only is None:
        return list(change.defs)
    if "/" in only or only.endswith(".py"):
        rel = _inside(root, only)
        return [d for d in [*change.defs, *change.tests]
                if d.unit.path == rel or d.unit.path.startswith(rel.rstrip("/") + "/")
                or (d.old is not None and d.old.path == rel)]  # fmt: skip
    return [d for d in [*change.defs, *change.tests] if any(
        u is not None and (u.name == only or u.name.endswith("." + only) or (u.kind == "module" and only in _fields(*change._pair_of(d))))
        for u in (d.unit, d.old))]  # fmt: skip


def _from(d: _Def) -> str:
    return f"{d.old.path}:{d.old.line}" + (f" {d.old.name}" if d.old.name != d.unit.name else "") if d.old else ""  # fmt: skip


def _heading(d: _Def) -> str:
    if d.unit.kind == "module":
        return f"{d.unit.path} (module level)  {d.status}"
    elsewhere = d.old is not None and (d.status == "moved" or d.old.path != d.unit.path)
    text = f"{d.unit.path}:{d.unit.line}-{d.unit.end} {d.unit.kind} {d.label}  {d.status}"
    return text + (f"{'' if d.status == 'moved' else ', moved'} from {_from(d)}" if elsewhere else "")  # fmt: skip


def _brief(d: _Def) -> str:
    """One line for a definition whose block did not fit the budget."""
    parts = [f"{d.unit.path}:{d.unit.line} {d.label} {d.status}"]
    if "callers" in d.data:
        parts.append(f"callers {len(d.data['callers'])}")
    if d.data.get("still_used"):
        parts.append(f"STILL USED {len(d.data['still_used'])}")
    if "tests" in d.data:
        parts.append(f"tests {len(d.data['tests'])}")
    news = [e for e in d.data.get("exits", []) if e["new"]]
    after = sum(1 for e in news if e["writes_before"])
    if news and d.status == "changed":
        parts.append(f"new exits {len(news)}" + (f" ({after} after a write)" if after else ""))
    if "values" in d.data:
        parts.append(f"values {', '.join(list(d.data['values'])[:6])}")
    return ", ".join(parts)


def changed(root: Path, base: str, head: str | None = None, *, only: str | None = None,
            budget: int | None = None, tests_to_run: bool = False) -> dict[str, Any]:  # fmt: skip
    """``context changed``: see the module's text. ``budget`` bounds the answer (about, in tokens); ``only`` asks for
    one definition or file, with longer lists; ``tests_to_run`` gives the test files alone."""
    root = root.resolve()
    size = DEFAULT_BUDGET if budget is None else budget
    if not MIN_BUDGET <= size <= MAX_BUDGET:
        raise ContextError("INVALID_REQUEST", f"budget must be {MIN_BUDGET} to {MAX_BUDGET}, not {size}")  # fmt: skip
    change = _Change(root, base, head)
    if not change.files:
        text = f"no file differs between {change.base.label} and {change.head.label}\n"
        return {"found": False, "base": change.base_sha, "head": change.head_sha, "rows": [], "text": text}  # fmt: skip
    chosen = _chosen(change, only, root)
    if only is not None and not chosen:
        named = _s(len(change.defs) + len(change.tests), "definition")
        text = f"{only}: not added, removed or changed between {change.base.label} and {change.head.label} ({named} did)\n"  # fmt: skip
        return {"found": False, "base": change.base_sha, "head": change.head_sha, "rows": [], "text": text}  # fmt: skip
    if tests_to_run:
        return _to_run(change, chosen)
    past = chosen[MAX_UNITS:]
    chosen = chosen[:MAX_UNITS]
    change.look(chosen)
    reader = _Read(change, 3 if only is None else 25)
    for d in chosen:
        reader.read(d)
    return _render(change, chosen, past, only, size)


def _to_run(change: _Change, chosen: list[_Def]) -> dict[str, Any]:
    """The test files that reach the change, and those changed themselves."""
    change.look(chosen)
    reader = _Read(change, 3)
    files = {f.path for f in change.python if f.status != "D" and is_test_path(f.path)
             and f.path.rsplit("/", 1)[-1].startswith("test")}  # fmt: skip
    for d in chosen:
        if d.status == "removed":
            uses = [r for part in reader.uses(d.unit) for r in part]
        elif d.unit.kind == "module":
            unit = Unit(d.unit.path, "", "module", d.unit.node, 1, 1, [])
            uses = [r for name in _fields(*change._pair_of(d)) for r in reader.uses(unit, name)[0]]
        else:
            files |= {path for _, path, _, _ in reader.reaching(d.unit)}
            continue
        for ref in uses:  # the code around a value, or around what is left of a removed definition
            files |= {ref.path} if is_test_path(ref.path) else set()
            place = Unit(ref.path, ref.symbol, "function", d.unit.node, 1, 1, [])
            files |= {path for _, path, _, _ in reader.reaching(place)} if ref.symbol else set()
    from ananke.plexus.mentions import files_naming

    why: dict[str, str] = {}
    for d in chosen:
        if d.status != "removed" and d.unit.kind != "module":
            why = reader.through_fixtures(d.unit) | why
    names = [d.unit.name for d in chosen if d.unit.name and d.unit.kind != "module"]
    with change.head.here():
        why |= {p: r for p, r in files_naming(change.root, reader.reach.test_files, names).items() if p not in why}  # fmt: skip
    why = {p: r for p, r in why.items() if p not in files}
    rows = sorted(files | set(why))
    return {"found": bool(rows), "base": change.base_sha, "head": change.head_sha, "rows": rows, "reasons": why,
            "text": "".join(f"{r}\t# {why[r]}\n" if r in why else f"{r}\n" for r in rows)}  # fmt: skip


def _render(change: _Change, chosen: list[_Def], past: list[_Def], only: str | None, size: int) -> dict[str, Any]:  # fmt: skip
    root = change.root
    base_id = change.base_sha[:12]
    head_id = change.head_sha[:12] if change.head_sha else None
    command = f"ananke context changed --base {base_id}" + (f" --head {head_id}" if head_id else "")
    source = [f for f in change.python if not is_test_path(f.path)]
    tests = [f for f in change.files if is_test_path(f.path)]
    other = [f for f in change.files if f not in source and f not in tests]
    lines = [f"changed {base_id} -> {head_id or 'the working tree'}: {_s(len(change.files), 'file')} "
             f"({len(source)} Python source, {len(tests)} tests, {len(other)} other)"]  # fmt: skip
    count = Counter(d.status for d in change.defs)
    signed = sum(1 for d in chosen if "signature" in d.data)
    named = [f"{count[k]} {k}" for k in ("added", "removed", "changed", "moved") if count[k]]
    if named or change.quiet:
        lines.append(f"definitions: {', '.join(named) or 'none'}" + (f" ({signed} with another signature)" if signed else "")
                     + (f"; {change.quiet} more in comments, layout or docstrings only" if change.quiet else ""))  # fmt: skip
    edited = Counter(d.status for d in change.tests if d.unit.short.startswith("test"))
    if edited:
        gone = [d.unit.name for d in change.tests if d.status == "removed" and d.unit.short.startswith("test")]  # fmt: skip
        lines.append("tests: " + ", ".join(f"{edited[k]} {k}" for k in ("added", "removed", "changed", "moved") if edited[k])
                     + (f" (removed: {', '.join(gone[:6])}{' ...' if len(gone) > 6 else ''})" if gone else ""))  # fmt: skip
    if note := _fork_note(change, base_id):
        lines.append(note)
    code = [f for f in other if Path(f.path).suffix in lookup._SOURCE_SUFFIXES or f.path.endswith(".sql")]  # fmt: skip
    foreign = [f"{f.path} +{f.plus} -{f.minus} (not Python)" for f in code]
    foreign += [f"{f.path} +{f.plus} -{f.minus} (not Python)" for f in tests if not f.path.endswith(".py")]  # fmt: skip
    unread = [f"{path} ({why})" for path, why in dict.fromkeys(change.unread)]
    if foreign or unread:
        lines.append(f"cannot tell what these change ({len(foreign) + len(unread)}): {', '.join([*unread, *foreign][:8])}"
                     + (" ..." if len(foreign) + len(unread) > 8 else ""))  # fmt: skip
    plain = [f.path for f in other if f not in code]
    if plain and only is None:
        lines.append(f"other files: {', '.join(plain[:6])}" + (f", ... +{len(plain) - 6}" if len(plain) > 6 else ""))  # fmt: skip
    untested = [
        d
        for d in chosen
        if d.status != "moved" and d.data.get("tests") == [] and not is_test_path(d.unit.path)
    ]
    if untested and only is None:
        lines.append(f"no test reaches ({len(untested)}): " + ", ".join(f"{d.label} {d.unit.path}:{d.unit.line}" for d in untested[:8])
                     + (f", ... +{len(untested) - 8}" if len(untested) > 8 else ""))  # fmt: skip
    order = {"removed": 1, "changed": 2, "added": 3, "moved": 5}

    def rank(d: _Def) -> tuple[int, int, int, str, int]:
        bare = d.data.get("tests") == [] and d.status != "moved"
        rank_kind = 4 if d.unit.kind == "module" else order[d.status]
        return 0 if d.weight >= 4 else 1, 0 if bare else 1, rank_kind, d.unit.path, d.unit.line

    ranked = sorted(chosen, key=rank)
    moved = [d for d in ranked if d.status == "moved" and not d.weight and only is None]
    if moved:  # nothing to read in them: one line for all
        ranked = [d for d in ranked if d not in moved]
        lines.append(f"moved, same body ({len(moved)}): " + ", ".join(f"{d.label} {_from(d)} -> {d.unit.path}:{d.unit.line}" for d in moved[:8])
                     + (f", ... +{len(moved) - 8}" if len(moved) > 8 else ""))  # fmt: skip
    if only is None:  # the modules' lists of added or removed files, once
        for path, words in change.modules.items():
            rows = [f"{rel}:{line} {label}" for rel, line, label, held in change.names.lists if held & words]  # fmt: skip
            if rows:
                lines.append(f"{path} is named in lists: {', '.join(rows[:4])}{' ...' if len(rows) > 4 else ''}")  # fmt: skip
    room = size - estimate_tokens("\n".join(lines)) - 90
    blocks = ["\n".join([_heading(d), *(f"  {line}" for line in d.lines)]) for d in ranked]
    briefs = [_brief(d) for d in ranked]
    costs = [estimate_tokens(b) + 1 for b in briefs]
    whole = sum(costs) <= size // 4  # every definition can have at least its line
    spare = sum(costs) if whole else size // 4
    picked: set[int] = set()
    for i, block in enumerate(blocks):
        if i == 0 and estimate_tokens(block) + 1 > room - spare:  # one long block: what fits of it
            block = blocks[0] = _fit(block, room if only is not None and len(blocks) == 1 else room - spare)  # fmt: skip
        cost = estimate_tokens(block) + 1
        back = costs[i] if whole else 0  # its own line is not needed then
        if cost - back <= room - spare or i == 0:
            picked.add(i)
            room -= cost
            spare -= back
        elif not whole:
            break  # the order says what matters: small blocks of the end do not take the room
    shown = [blocks[i] for i in sorted(picked)]
    rest = [i for i in range(len(blocks)) if i not in picked]
    kept: list[str] = []
    for i in rest:
        if costs[i] > room:
            break
        kept.append(briefs[i])
        room -= costs[i]
    lines += shown
    if kept:
        lines += ["in short (their blocks: --only NAME, or a larger --budget):", *kept]
    cut = len(rest) - len(kept) + len(past)
    if cut:
        paths = Counter(ranked[i].unit.path for i in rest[len(kept) :]) + Counter(d.unit.path for d in past)  # fmt: skip
        lines.append(f"... {_s(cut, 'more definition')} cut, in {', '.join(p for p, _ in paths.most_common(4))}"
                     f"{' ...' if len(paths) > 4 else ''}: {command} --only FILE")  # fmt: skip
    body = "\n".join(lines) + "\n"
    asked = {d.unit.path for d in chosen} | {d.old.path for d in chosen if d.old}
    stands = [f for f in change.python if only is None or f.path in asked]
    cost = _diff_tokens(root, change.base_sha, change.head_sha, stands)
    body += f"(~{estimate_tokens(body) + 20} tokens; the text diff of {_s(len(stands), 'Python file')} would be ~{cost})\n"  # fmt: skip
    data = [{"path": d.unit.path, "line": d.unit.line, "end_line": d.unit.end, "symbol": d.unit.name, "kind": d.unit.kind,
             "status": d.status, **({"from": {"path": d.old.path, "symbol": d.old.name}} if d.old and (d.status == "moved" or d.old.path != d.unit.path) else {}),
             **d.data} for d in [*ranked, *moved]]  # fmt: skip
    return {
        "found": bool(change.files),
        "base": change.base_sha,
        "head": change.head_sha,
        "files": [
            {"path": f.path, "status": f.status, "added": f.plus, "removed": f.minus}
            for f in change.files
        ],
        "cannot_tell": [*unread, *foreign],
        "rows": data,
        "cut": cut,
        "diff_tokens": cost,
        "text": body,
    }


def _fit(block: str, room: int) -> str:
    """The lines of a block within ``room`` tokens, each shortened before the last ones are dropped."""
    lines = block.split("\n")
    for limit in (1200, 600, 300):
        lines = [_cut(line, limit) for line in lines]
        if estimate_tokens("\n".join(lines)) <= room:
            return "\n".join(lines)
    kept: list[str] = []
    while lines and estimate_tokens("\n".join([*kept, lines[0]])) + 20 <= room:
        kept.append(lines.pop(0))
    return "\n".join([*kept, f"  ... {_s(len(lines), 'more line')} cut: a larger --budget"])


def _fork_note(change: _Change, base_id: str) -> str:
    """Said when the base is not an ancestor: what the base gained since the fork then shows as taken away."""
    out = _run(change.root, ["merge-base", change.base_sha, change.head_sha or "HEAD"])
    fork = (out or b"").decode("ascii", "replace").strip()
    if fork == change.base_sha:
        return ""
    if not fork:
        return f"{base_id} and the head share no history"
    return (f"{base_id} is not an ancestor of the head: its own changes since the fork show as removed here; "
            f"for the branch alone: --base {fork[:12]}")  # fmt: skip
