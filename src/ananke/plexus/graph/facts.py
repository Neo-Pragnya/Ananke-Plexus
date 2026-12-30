"""Per-file facts beyond symbols and calls: literals, constants, config reads, SQL tables, registrations.

docs/reference/graph-first.md §1.1. Frozen in wave 0: the data classes, their JSON form and the signatures below.
Built in wave 1 (P2 Facts). The data classes need only the standard library, so a fragment can carry
:class:`FileFacts` without importing pydantic; ``extract`` reads SQL with ``intel.data_model``'s reader, imported when
first needed.

A fact reader never raises: on hostile or odd input (deep nesting, huge strings, lone surrogates) it returns what it
found so far, and every walk is iterative and bounded.
"""

from __future__ import annotations

import ast
import contextlib
import re
from collections.abc import Iterator
from dataclasses import asdict, dataclass, field
from typing import Any

_SPEC = "docs/reference/graph-first.md"

# Bump when ``extract`` changes what it produces; it is part of the fragment cache's extractor stamp (§1.1).
# "3": a constant carries its entries (key, value text) and a note when it is not a literal.
# "4": every SQL statement of a symbol is kept (it was its first per table and mode), with its verb; CREATE TABLE too.
# "5": the functions whose SQL write names its table at run time; the names of a statement past the cut evidence.
FACTS_VERSION = "5"

# ``LiteralUse.role``: "raises" | "compares" | "keyword:<name>" | "dict:<key>" | "decorator" | "match" | "argument"
LITERAL_ROLES = ("raises", "compares", "keyword", "dict", "decorator", "match", "argument")
MAX_LITERAL_CHARS = 200
MAX_MEMBERS = 500
MAX_ENTRY_CHARS = 160  # one entry's value text, on one line
MAX_FACTS = 20_000  # of each kind, per file
MAX_SQL_CHARS = 200_000
MAX_REST_CHARS = 2_000  # names of one statement kept beside its evidence
_NAMES = re.compile(r"[A-Za-z_]\w*")
# Keyword arguments and dict keys whose string value is a fact whatever its shape (§1.1, plus words of the same kind).
REASON_KEYS = frozenset(
    {
        "reason", "code", "kind", "type", "event", "event_type", "status", "error",
        "cause", "verdict", "outcome", "state", "action",
    }
)  # fmt: skip
# Under any other keyword or key, and as a plain call argument, only a string shaped like a reason word counts:
# words joined by ``_ . : - /`` ("out_of_stock", "shelf.restocked", "purge-expired"), no spaces.
_WORD = re.compile(r"[A-Za-z][A-Za-z0-9]*(?:[._:/-][A-Za-z0-9]+)+")
_UPPER = re.compile(r"_*[A-Z][A-Z0-9_]*")
_CONFIG_OWNERS = ("settings", "config", "cfg", "conf")
_ENV_OWNERS = ("env", "environ", "environment")
_COLLECTION_CALLS = frozenset(
    {"frozenset", "set", "tuple", "list", "dict", "MappingProxyType", "Final"}
)


@dataclass(frozen=True)
class LiteralUse:
    """A string constant in one of the roles of §1.1 (never an f-string or a concatenation)."""

    text: str  # at most MAX_LITERAL_CHARS
    role: str  # see LITERAL_ROLES; "keyword:<name>" and "dict:<key>" carry the name
    symbol: str  # qualified name of the enclosing function/method/class; "" at module level
    line: int


@dataclass(frozen=True)
class ConstantDef:
    """A module-level assignment to an upper-case name."""

    name: str
    line: int
    members: tuple[
        str, ...
    ] = ()  # string/name members of a list, tuple, set, frozenset, or dict keys
    value: str = ""  # what it holds, in short: "str 'x'", "int 5", "list of 3", "frozenset of 2", "f(...)", "= NAME"
    # (key, value as written on one line) of a dict, a tuple/list of pairs or ``dict(k=v)``; (member, "") of a list,
    # tuple or set; a dict value that is itself a dict adds "key.inner" rows (one level)
    entries: tuple[tuple[str, str], ...] = ()
    note: str = (
        ""  # "not a literal: built by A | B", or what ``**A`` / ``*A`` adds that is not listed
    )


@dataclass(frozen=True)
class ConstantUse:
    """A name or ``module.NAME`` attribute that may refer to a constant (resolved later, through imports)."""

    name: str  # as written: "KINDS" or "kinds.KINDS"
    symbol: str
    line: int


@dataclass(frozen=True)
class ConfigRead:
    """``os.environ[...]``, ``os.environ.get``, ``os.getenv``, or ``.get("key")`` on ``*settings``/``*config``."""

    key: str
    symbol: str
    line: int


@dataclass(frozen=True)
class TableUse:
    """A SQL table read or written by a symbol (from ``intel.data_model``)."""

    name: str
    mode: str  # "reads" | "writes" | "creates" (CREATE TABLE)
    symbol: str
    line: int
    evidence: str = ""  # short text, e.g. "SELECT ... FROM items"
    verb: str = (
        ""  # the statement's verb, when the evidence does not start with it (WITH ..., a script)
    )
    rest: str = ""  # the names of the statement the cut evidence does not show; "..." at the end when not all


@dataclass(frozen=True)
class Registration:
    """A function registered by a decorator call (or that call applied by hand) or placed in a dict table."""

    kind: str  # "decorator" | "call" | "dict"
    registry: str  # decorator callee as written ("app.route") or the dict's name ("HANDLERS")
    key: str | None  # the literal key it is registered under, when there is one
    target: str  # the registered function as written
    line: int
    symbol: str = ""  # owner of the dict or decorated function's scope; "" at module level


@dataclass(frozen=True)
class FileFacts:
    """Everything :func:`extract` finds in one file. Ordered by line within each tuple."""

    path: str  # repository-relative POSIX path
    literals: tuple[LiteralUse, ...] = ()
    constants: tuple[ConstantDef, ...] = ()
    constant_uses: tuple[ConstantUse, ...] = ()
    configs: tuple[ConfigRead, ...] = ()
    tables: tuple[TableUse, ...] = ()
    registrations: tuple[Registration, ...] = ()
    version: str = field(default=FACTS_VERSION)
    # ``from M import NAME`` of an upper-case name, as ``ConstantUse("M.NAME", ...)`` (relative dots kept): which
    # module a bare ``NAME`` in this file comes from
    imports: tuple[ConstantUse, ...] = ()
    # (name, line) of each function with a SQL write whose table is named at run time (:mod:`.sqlwrites`)
    writers: tuple[tuple[str, int], ...] = ()

    def to_json(self) -> dict[str, Any]:
        """A JSON-ready dict (tuples become lists)."""
        return asdict(self)

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> FileFacts:
        def rows(key: str, kind: type[Any]) -> tuple[Any, ...]:
            out = []
            for item in data.get(key, ()):
                values = dict(item)
                if "members" in values:
                    values["members"] = tuple(values["members"])
                if "entries" in values:
                    values["entries"] = tuple((str(k), str(v)) for k, v in values["entries"])
                out.append(kind(**values))
            return tuple(out)

        return cls(
            path=str(data["path"]),
            literals=rows("literals", LiteralUse),
            constants=rows("constants", ConstantDef),
            constant_uses=rows("constant_uses", ConstantUse),
            configs=rows("configs", ConfigRead),
            tables=rows("tables", TableUse),
            registrations=rows("registrations", Registration),
            version=str(data.get("version", FACTS_VERSION)),
            imports=rows("imports", ConstantUse),
            writers=tuple((str(n), int(line)) for n, line in data.get("writers", ())),
        )


# ── extraction ──────────────────────────────────────────────────────────────────────────────────


def is_test_path(rel: str) -> bool:
    """Whether a repository-relative path holds tests (``tests/``, ``test_*.py``, ``*_test.py``, ``conftest.py``)."""
    parts = rel.replace("\\", "/").split("/")
    name = parts[-1]
    if any(part in ("tests", "test") for part in parts[:-1]):
        return True
    return (
        name == "conftest.py"
        or (name.startswith("test_") and name.endswith(".py"))
        or name.endswith("_test.py")
    )


def extract(tree: ast.Module, rel: str) -> FileFacts:
    """The facts of one parsed Python file. Pure: no file access, no graph. Never raises (see the module text)."""
    reader = _Reader()
    with contextlib.suppress(Exception):  # hostile input: keep what was found before it failed
        reader.run(tree)
    with contextlib.suppress(Exception):  # apart: a failure here loses these rows only
        from ananke.plexus.graph.sqlwrites import writers

        reader.writers = writers(tree)[:MAX_FACTS]
    return reader.facts(rel)


def _text(node: ast.AST | None) -> str | None:
    """A plain string constant (never an f-string or a concatenation) short enough to be a fact, else ``None``."""
    if not isinstance(node, ast.Constant) or not isinstance(node.value, str):
        return None
    text = node.value
    if not 0 < len(text) <= MAX_LITERAL_CHARS:
        return None
    try:
        text.encode("utf-8")
    except UnicodeEncodeError:  # a lone surrogate can't be stored or searched for
        return None
    return text


def _word(text: str | None) -> bool:
    return text is not None and _WORD.fullmatch(text) is not None


def _dotted(node: ast.AST) -> str | None:
    """``a.b.c`` for a chain of attributes on a name, else ``None``."""
    parts: list[str] = []
    while isinstance(node, ast.Attribute) and len(parts) < 20:
        parts.append(node.attr)
        node = node.value
    if not isinstance(node, ast.Name):
        return None
    parts.append(node.id)
    return ".".join(reversed(parts))


def _is_constant_name(name: str, *, single: bool = False) -> bool:
    """An upper-case name. A one-letter name counts only where it is defined (``T = TypeVar(...)``), not as a use."""
    return (single or len(name) > 1) and _UPPER.fullmatch(name) is not None and name.isupper()


def _describe(value: ast.expr) -> str:
    """What a constant holds, in a few words."""
    inner = _unwrap(value)
    count: int | None = None
    if isinstance(inner, ast.Dict):
        word, count = "dict", len(inner.keys)
    elif isinstance(inner, (ast.List, ast.Tuple, ast.Set)):
        word, count = type(inner).__name__.lower(), len(inner.elts)
    if count is not None:
        if inner is not value and isinstance(value, ast.Call):
            word = (_dotted(value.func) or word).rsplit(".", 1)[-1]
        return f"{word} of {count}"
    if isinstance(value, ast.Constant):
        if isinstance(value.value, str):
            text = value.value if len(value.value) <= 60 else value.value[:57] + "..."
            shown = repr(text.encode("utf-8", "backslashreplace").decode("utf-8"))
            return f"str {shown}"
        if value.value is None or isinstance(value.value, bool):
            return repr(value.value)
        return f"{type(value.value).__name__} {repr(value.value)[:40]}"
    if isinstance(value, ast.Call):
        return f"{(_dotted(value.func) or 'a call')[:60]}(...)"
    if isinstance(value, (ast.Name, ast.Attribute)):
        return f"= {(_dotted(value) or 'an attribute')[:60]}"
    if isinstance(value, ast.JoinedStr):
        return "f-string"
    return "expression"


def _unwrap(value: ast.expr) -> ast.expr:
    """``frozenset({...})``, ``tuple([...])``, ``MappingProxyType({...})``: the collection inside."""
    for _ in range(3):
        if (
            isinstance(value, ast.Call)
            and value.args
            and (_dotted(value.func) or "").rsplit(".", 1)[-1] in _COLLECTION_CALLS
        ):
            value = value.args[0]
    return value


def _members(value: ast.expr) -> tuple[str, ...]:
    value = _unwrap(value)
    items: list[ast.expr | None]
    if isinstance(value, (ast.List, ast.Tuple, ast.Set)):
        items = list(value.elts)
    elif isinstance(value, ast.Dict):
        items = list(value.keys)
    else:
        return ()
    out: list[str] = []
    for item in items:
        if len(out) >= MAX_MEMBERS:
            break
        member = _text(item) if isinstance(item, ast.Constant) else None
        if member is None and item is not None and isinstance(item, (ast.Name, ast.Attribute)):
            member = _dotted(item)
        if member is not None:
            out.append(member)
    return tuple(out)


def _one_line(node: ast.AST) -> str:
    try:
        text = " ".join(ast.unparse(node).split())
    except (RecursionError, MemoryError, ValueError):  # nested too deeply to print
        return "..."
    return text if len(text) <= MAX_ENTRY_CHARS else text[: MAX_ENTRY_CHARS - 3] + "..."


def _key_text(node: ast.AST) -> str:
    text = _text(node) if isinstance(node, ast.Constant) else None
    return text if text is not None else _one_line(node)


def _entries(value: ast.expr) -> tuple[tuple[tuple[str, str], ...], str]:
    """A collection constant's entries (see :class:`ConstantDef`) and its note. Never evaluates: what is not written
    as a literal (``A | B``, ``{**A}``, a comprehension) is named in the note, not guessed."""
    inner = _unwrap(value)
    rows: list[tuple[str, str]] = []
    spread: list[str] = []

    def add(key: str, text: str, nested: ast.expr | None = None) -> None:
        if len(rows) < MAX_MEMBERS:
            rows.append((key, text))
        sub = _unwrap(nested) if nested is not None else None
        if isinstance(sub, ast.Dict):
            for k2, v2 in zip(sub.keys, sub.values, strict=False):
                if k2 is not None and len(rows) < MAX_MEMBERS:
                    rows.append((f"{key}.{_key_text(k2)}", _one_line(v2)))

    if isinstance(inner, ast.Call) and _dotted(inner.func) == "dict" and not inner.args:
        for kw in inner.keywords:
            if kw.arg is None:
                spread.append(f"**{_one_line(kw.value)}")
            else:
                add(kw.arg, _one_line(kw.value), kw.value)
    elif isinstance(inner, ast.Dict):
        for k, v in zip(inner.keys, inner.values, strict=False):
            if k is None:
                spread.append(f"**{_one_line(v)}")
            else:
                add(_key_text(k), _one_line(v), v)
    elif isinstance(inner, (ast.List, ast.Tuple, ast.Set)):
        items = [e for e in inner.elts if not isinstance(e, ast.Starred)]
        spread = [_one_line(e) for e in inner.elts if isinstance(e, ast.Starred)]
        pairs = bool(items) and all(
            isinstance(e, (ast.Tuple, ast.List)) and len(e.elts) == 2 for e in items
        )
        for e in items:
            if pairs:
                first, second = e.elts  # type: ignore[attr-defined]
                add(_key_text(first), _one_line(second), second)
            else:
                add(_key_text(e), "")
    elif isinstance(inner, (ast.BinOp, ast.DictComp, ast.ListComp, ast.SetComp)):
        return (), f"not a literal: built by {_one_line(value)}"
    note = (
        f"also adds {', '.join(spread)}, whose entries are not listed (not a literal here)"
        if spread
        else ""
    )
    return tuple(rows), note


def _walk(node: ast.AST) -> Iterator[ast.AST]:
    """Like ``ast.walk`` (iterative), with a bound on how many nodes it yields."""
    pending = [node]
    seen = 0
    while pending and seen < 200_000:
        current = pending.pop()
        seen += 1
        yield current
        pending.extend(ast.iter_child_nodes(current))


_Scope = tuple[str, str, str]  # (symbol, kind: module | class | nested | function, class name)


def _rest(said: str, evidence: str) -> str:
    """The names of a statement that its cut evidence does not show whole, in order, at most MAX_REST_CHARS."""
    if len(said) == len(evidence):
        return ""
    shown = set(_NAMES.findall(evidence))
    if (
        said[len(evidence)].isalnum() or said[len(evidence)] == "_"
    ):  # cut inside a name: half a name is none
        shown.discard((_NAMES.findall(evidence) or [""])[-1])
    names = " ".join(n for n in dict.fromkeys(_NAMES.findall(said)) if n not in shown)
    if len(names) <= MAX_REST_CHARS:
        return names or "."  # cut, and nothing new after it
    return names[:MAX_REST_CHARS].rsplit(" ", 1)[0] + " ..."


class _Reader:
    """One pass over a module: an explicit stack, so deep nesting can't exhaust the interpreter's stack."""

    def __init__(self) -> None:
        self.literals: dict[tuple[str, str, str], LiteralUse] = {}
        self.constants: list[ConstantDef] = []
        self.uses: dict[tuple[str, str], ConstantUse] = {}
        self.imports: dict[tuple[str, str], ConstantUse] = {}
        self.configs: dict[tuple[str, str], ConfigRead] = {}
        self.tables: dict[tuple[str, ...], TableUse] = {}
        self.registrations: list[Registration] = []
        self.strings: dict[str, str] = {}  # module-level ``name = "text"``
        self.class_strings: dict[str, dict[str, str]] = {}  # class -> attribute -> text
        self.done: set[int] = set()  # string nodes given a literal role already
        self.sql_done: set[int] = set()  # string nodes read as SQL already
        self.writers: tuple[tuple[str, int], ...] = ()
        self.registry_of: dict[int, str] = {}  # id(dict node) -> the name it is assigned to

    # ── results ──

    def facts(self, rel: str) -> FileFacts:
        def by_line(items: Any) -> tuple[Any, ...]:
            return tuple(sorted(items, key=lambda item: item.line))

        return FileFacts(
            path=rel,
            literals=by_line(self.literals.values()),
            constants=by_line(self.constants),
            constant_uses=by_line(self.uses.values()),
            configs=by_line(self.configs.values()),
            tables=by_line(self.tables.values()),
            registrations=by_line(self.registrations),
            imports=by_line(self.imports.values()),
            writers=self.writers,
        )

    def _keep(self, table: dict[Any, Any], key: Any, item: Any) -> None:
        """First (lowest line) occurrence per key, up to MAX_FACTS keys."""
        old = table.get(key)
        if old is None:
            if len(table) < MAX_FACTS:
                table[key] = item
        elif item.line < old.line:
            table[key] = item

    def literal(self, node: ast.AST, text: str | None, role: str, symbol: str) -> None:
        if text is None:
            return
        self.done.add(id(node))
        line = getattr(node, "lineno", 0)
        self._keep(self.literals, (text, role, symbol), LiteralUse(text, role, symbol, line))

    # ── the walk ──

    def run(self, tree: ast.Module) -> None:
        self._module_names(tree)
        stack: list[tuple[ast.AST, _Scope]] = [(n, ("", "module", "")) for n in reversed(tree.body)]
        while stack:
            node, scope = stack.pop()
            symbol, kind, klass = scope
            self._visit(node, symbol, kind, klass)
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                inner = self._inner(node, scope)
                body_ids = {id(n) for n in node.body}
                children = list(ast.iter_child_nodes(node))
                stack.extend((c, inner if id(c) in body_ids else scope) for c in reversed(children))
            elif (
                kind == "module"
                and isinstance(node, (ast.Assign, ast.AnnAssign))
                and node.value is not None
                and (name := self._assigned_constant(node)) is not None
            ):
                # inside a module-level constant, the constant is the symbol (§1.1 ``constant`` nodes)
                stack.append((node.value, (name, "module", "")))
                stack.extend(
                    (c, scope)
                    for c in reversed(list(ast.iter_child_nodes(node)))
                    if c is not node.value
                )
            else:
                stack.extend((c, scope) for c in reversed(list(ast.iter_child_nodes(node))))

    @staticmethod
    def _assigned_constant(node: ast.Assign | ast.AnnAssign) -> str | None:
        target = (
            node.targets[0] if isinstance(node, ast.Assign) and len(node.targets) == 1 else None
        )
        if isinstance(node, ast.AnnAssign):
            target = node.target
        if isinstance(target, ast.Name) and _is_constant_name(target.id, single=True):
            return target.id
        return None

    @staticmethod
    def _inner(
        node: ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef, scope: _Scope
    ) -> _Scope:
        symbol, kind, klass = scope
        if isinstance(node, ast.ClassDef):
            if kind == "module":
                return (node.name, "class", node.name)
            return (symbol, "nested", klass)
        if kind == "module":
            return (node.name, "function", "")
        if kind == "class":
            return (f"{klass}.{node.name}", "function", klass)
        return (symbol, "function", klass)

    def _module_names(self, tree: ast.Module) -> None:
        """Constants, and the strings held by module and class names (for SQL and config keys passed by name)."""
        from ananke.plexus.intel import data_model

        for item in tree.body:
            if isinstance(item, ast.ClassDef):
                held = self.class_strings.setdefault(item.name, {})
                for inner in item.body:
                    if isinstance(inner, ast.Assign) and len(inner.targets) == 1:
                        target, value = inner.targets[0], inner.value
                        if isinstance(target, ast.Name) and len(held) < MAX_FACTS:
                            text = data_model._string_value(value)
                            if text is not None:
                                held[target.id] = text
                continue
            if not isinstance(item, (ast.Assign, ast.AnnAssign)) or item.value is None:
                continue
            targets = item.targets if isinstance(item, ast.Assign) else [item.target]
            for target in targets:
                if not isinstance(target, ast.Name):
                    continue
                text = data_model._string_value(item.value)
                if text is not None and len(self.strings) < MAX_FACTS:
                    self.strings[target.id] = text
                if _is_constant_name(target.id, single=True) and len(self.constants) < MAX_FACTS:
                    entries, note = _entries(item.value)
                    self.constants.append(
                        ConstantDef(
                            target.id,
                            item.lineno,
                            _members(item.value),
                            _describe(item.value),
                            entries,
                            note,
                        )
                    )

    def _visit(self, node: ast.AST, symbol: str, kind: str, klass: str) -> None:
        if isinstance(node, ast.Raise) and isinstance(node.exc, ast.Call):
            for arg in [*node.exc.args, *(k.value for k in node.exc.keywords)]:
                self.literal(arg, _text(arg), "raises", symbol)
        elif isinstance(node, ast.Compare):
            self._compare(node, symbol)
        elif isinstance(node, ast.Call):
            self._call(node, symbol, klass)
        elif isinstance(node, ast.Dict):
            self._dict(node, symbol)
        elif isinstance(node, ast.MatchValue):
            self.literal(node.value, _text(node.value), "match", symbol)
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            self._decorators(node, symbol, kind, klass)
        elif isinstance(node, ast.Assign):
            self._assign(node, symbol)
        elif isinstance(node, ast.Subscript):
            self._environ_subscript(node, symbol)
        elif isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load):
            if _is_constant_name(node.id):
                use = ConstantUse(node.id, symbol, node.lineno)
                self._keep(self.uses, (node.id, symbol), use)
        elif isinstance(node, ast.Attribute) and isinstance(node.ctx, ast.Load):
            value = node.value
            if (
                _is_constant_name(node.attr)
                and isinstance(value, ast.Name)
                and value.id not in ("self", "cls")
            ):
                name = f"{value.id}.{node.attr}"
                self._keep(self.uses, (name, symbol), ConstantUse(name, symbol, node.lineno))
        elif isinstance(node, ast.ImportFrom):
            module = "." * node.level + (node.module or "")
            for alias in node.names:
                if _is_constant_name(alias.name):
                    name = (
                        f"{module}.{alias.name}"
                        if module and not module.endswith(".")
                        else (f"{module}{alias.name}")
                    )
                    self._keep(self.imports, (name, symbol), ConstantUse(name, symbol, node.lineno))
        if (
            isinstance(node, (ast.Constant, ast.JoinedStr, ast.BinOp))
            and id(node) not in self.sql_done
        ):
            self._sql_text(node, symbol)

    # ── literals ──

    def _compare(self, node: ast.Compare, symbol: str) -> None:
        if not any(
            isinstance(op, (ast.Eq, ast.NotEq, ast.In, ast.NotIn, ast.Is, ast.IsNot))
            for op in node.ops
        ):
            return
        operands = [node.left, *node.comparators]
        for operand in operands:
            if isinstance(operand, (ast.Tuple, ast.List, ast.Set)):
                for item in operand.elts[:MAX_MEMBERS]:
                    self.literal(item, _text(item), "compares", symbol)
            else:
                self.literal(operand, _text(operand), "compares", symbol)
        # "KEY" in os.environ
        if (
            len(node.ops) == 1
            and isinstance(node.ops[0], (ast.In, ast.NotIn))
            and self._is_environ(node.comparators[0])
        ):
            self.config(_text(node.left), symbol, node.lineno)

    def _call(self, node: ast.Call, symbol: str, klass: str) -> None:
        self._config_call(node, symbol)
        self._sql_call(node, symbol, klass)
        inner = node.func
        if (  # ``app.command("name")(handler)``: a decorator call applied by hand
            isinstance(inner, ast.Call)
            and inner.args
            and len(node.args) == 1
            and isinstance(node.args[0], (ast.Name, ast.Attribute))
            and (key := _text(inner.args[0])) is not None
            and (target := _dotted(node.args[0])) is not None
        ):
            registry = _dotted(inner.func) or ""
            self._register(Registration("call", registry, key, target, node.lineno, symbol))
        for keyword in node.keywords:
            value = keyword.value
            if keyword.arg is None or id(value) in self.done:
                continue
            text = _text(value)
            if keyword.arg in REASON_KEYS or _word(text):
                self.literal(value, text, f"keyword:{keyword.arg}", symbol)
        for arg in node.args:
            if id(arg) not in self.done:
                text = _text(arg)
                if _word(text):
                    self.literal(arg, text, "argument", symbol)

    def _dict(self, node: ast.Dict, symbol: str) -> None:
        pairs: list[tuple[str, str, int]] = []
        for key_node, value in zip(node.keys, node.values, strict=False):
            key = _text(key_node)
            if key is None:
                continue
            if isinstance(value, (ast.Name, ast.Attribute)):
                target = _dotted(value)
                if target is not None:
                    pairs.append((key, target, value.lineno))
                continue
            if id(value) in self.done:
                continue
            text = _text(value)
            if key in REASON_KEYS or _word(text):
                self.literal(value, text, f"dict:{key}", symbol)
        if len(pairs) >= 2 and 2 * len(pairs) >= len(node.keys):
            registry = self.registry_of.get(id(node), "")
            for key, target, line in pairs:
                self._register(Registration("dict", registry, key, target, line, symbol))

    def _register(self, registration: Registration) -> None:
        if len(self.registrations) < MAX_FACTS:
            self.registrations.append(registration)

    def _decorators(
        self,
        node: ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef,
        symbol: str,
        kind: str,
        klass: str,
    ) -> None:
        target = self._inner(node, (symbol, kind, klass))[0]
        for decorator in node.decorator_list:
            if not isinstance(decorator, ast.Call):
                continue
            key: str | None = None
            for arg in [*decorator.args, *(k.value for k in decorator.keywords)]:
                text = _text(arg)
                self.literal(arg, text, "decorator", symbol)
                if key is None and text is not None and arg in decorator.args[:1]:
                    key = text
            if key is not None:
                registry = _dotted(decorator.func) or ""
                self._register(
                    Registration("decorator", registry, key, target, node.lineno, symbol)
                )

    def _assign(self, node: ast.Assign, symbol: str) -> None:
        for target in node.targets:
            if isinstance(node.value, ast.Dict) and isinstance(target, (ast.Name, ast.Attribute)):
                name = _dotted(target)
                if name is not None:
                    self.registry_of[id(node.value)] = name
            # REGISTRY["key"] = handler
            if isinstance(target, ast.Subscript) and isinstance(
                node.value, (ast.Name, ast.Attribute)
            ):
                key, registry, handler = (
                    _text(target.slice),
                    _dotted(target.value),
                    _dotted(node.value),
                )
                if key is not None and registry is not None and handler is not None:
                    self._register(
                        Registration("dict", registry, key, handler, node.lineno, symbol)
                    )

    # ── config ──

    @staticmethod
    def _is_environ(node: ast.AST) -> bool:
        name = _dotted(node)
        return name is not None and name.rsplit(".", 1)[-1] == "environ"

    def _key(self, node: ast.AST) -> str | None:
        if isinstance(node, ast.Name):
            held = self.strings.get(node.id)
            return held if held is not None and 0 < len(held) <= MAX_LITERAL_CHARS else None
        return _text(node)

    def config(self, key: str | None, symbol: str, line: int) -> None:
        if key is not None:
            self._keep(self.configs, (key, symbol), ConfigRead(key, symbol, line))

    def _environ_subscript(self, node: ast.Subscript, symbol: str) -> None:
        if isinstance(node.ctx, ast.Load) and self._is_environ(node.value):
            self.config(self._key(node.slice), symbol, node.lineno)

    def _config_call(self, node: ast.Call, symbol: str) -> None:
        func = node.func
        if not node.args:
            return
        if isinstance(func, ast.Name):
            if func.id == "getenv":
                self.config(self._key(node.args[0]), symbol, node.lineno)
            return
        if not isinstance(func, ast.Attribute):
            return
        owner = _dotted(func.value)
        last = owner.rsplit(".", 1)[-1].lower() if owner else ""
        environ = func.attr in ("get", "setdefault", "pop") and (
            last.endswith("environ") or last in _ENV_OWNERS
        )
        settings = (
            func.attr == "get"
            and bool(last)
            and (last.endswith(_CONFIG_OWNERS) or last.startswith(("settings", "config")))
        )
        hit = func.attr == "getenv" or environ or settings
        if hit:
            self.config(self._key(node.args[0]), symbol, node.lineno)

    # ── SQL tables (read with intel.data_model's reader) ──

    def _sql_call(self, node: ast.Call, symbol: str, klass: str) -> None:
        from ananke.plexus.intel import data_model

        for arg in data_model._sql_arguments(node):
            text: str | None = None
            by_name = False
            if isinstance(arg, ast.Name):
                text, by_name = self.strings.get(arg.id), True
            elif (
                isinstance(arg, ast.Attribute)
                and isinstance(arg.value, ast.Name)
                and arg.value.id in ("self", "cls")
            ):
                text, by_name = self.class_strings.get(klass, {}).get(arg.attr), True
            if text is None and not by_name:
                text = data_model._string_value(arg)
            for inner in _walk(arg):
                self.sql_done.add(id(inner))
            if text is not None:
                self._tables(text, symbol, arg.lineno, trusted=True, by_name=by_name)

    def _sql_text(self, node: ast.Constant | ast.JoinedStr | ast.BinOp, symbol: str) -> None:
        from ananke.plexus.intel import data_model

        if isinstance(node, ast.Constant):
            text = node.value if isinstance(node.value, str) else None
        elif isinstance(node, ast.BinOp) and not isinstance(node.op, (ast.Add, ast.Mod)):
            return
        else:
            text = data_model._string_value(node)
        if text is None:
            return
        head = data_model._head_of(text[:4096])
        if head not in data_model.SQL_HEADS and head not in data_model.SQL_PREAMBLE:
            return
        if not isinstance(node, ast.Constant):
            for inner in _walk(node):
                self.sql_done.add(id(inner))
        self._tables(text, symbol, node.lineno, trusted=False, by_name=False)

    def _tables(self, text: str, symbol: str, line: int, *, trusted: bool, by_name: bool) -> None:
        from ananke.plexus.intel import data_model

        if len(text) > MAX_SQL_CHARS:
            return
        try:
            sql = data_model._read_sql(text, trusted=trusted)
        except Exception:  # the SQL reader failing loses this string's tables only
            return
        for ref in [*sql.refs, *sql.made]:
            said = text[ref.start : ref.end].replace(data_model.DYNAMIC, "{...}")
            said = " ".join(said.split())
            evidence = said[:120]
            name = ref.name
            if not 0 < len(name) <= MAX_LITERAL_CHARS:
                continue
            mode = {"write": "writes", "create": "creates"}.get(ref.access, "reads")
            at = line if by_name else line + ref.line
            verb = "" if evidence.split(" ", 1)[0].upper() == ref.verb else ref.verb
            self._keep(
                self.tables,
                (name.lower(), mode, symbol, verb, said),
                TableUse(name, mode, symbol, at, evidence, verb, _rest(said, evidence)),
            )
