"""What one definition does, read from its syntax, for ``context changed`` (:mod:`.changed`) to compare at two commits.

:func:`units` cuts a file into the definitions the code graph names (functions, classes without their methods,
methods) and the rest of the module. :func:`facts_of` lists what a unit calls, raises, catches, reads and assigns.
:func:`exits` walks a function's statements forwards and gives, for each ``raise``, ``return`` and ``assert``, the
writes that may have happened before it: a may-analysis, so a write on one path only counts, and one on a path that
ended earlier does not. Nothing here reads the graph or a file.
"""

from __future__ import annotations

import ast
import builtins
from collections import Counter
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from typing import Any

DEFS = (ast.FunctionDef, ast.AsyncFunctionDef)
Def = ast.FunctionDef | ast.AsyncFunctionDef
_NESTED = (*DEFS, ast.ClassDef, ast.Lambda)
_BUILTINS = frozenset(dir(builtins))
_MIN_MOVED = 60  # characters of a body's dump below which two equal bodies say nothing
Event = tuple[int, str]  # (line, what is written)


def one(node: ast.AST | None, limit: int = 80) -> str:
    try:
        text = " ".join(ast.unparse(node).split()) if node is not None else ""
    except RecursionError:
        return "(a very long expression)"
    return text if len(text) <= limit else text[: limit - 3] + "..."


def chain(node: ast.AST) -> str | None:
    parts = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    return ".".join([node.id, *reversed(parts)]) if isinstance(node, ast.Name) else None


def is_constant(name: str) -> bool:
    return len(name) > 1 and name.upper() == name and any(c.isalpha() for c in name)


@dataclass
class Unit:
    """One definition of a file as the graph names it; ``name`` is "" for the module's own statements."""

    path: str
    name: str
    kind: str  # "function" | "method" | "class" | "module"
    node: ast.AST
    line: int
    end: int
    body: list[
        ast.stmt
    ]  # its own statements: a class without its methods, a module without its definitions

    @property
    def short(self) -> str:
        return self.name.rsplit(".", 1)[-1]

    @property
    def fn(self) -> Def | None:
        return self.node if isinstance(self.node, DEFS) else None


def _within(body: list[ast.stmt]) -> Iterator[ast.stmt]:
    """The statements of a module or class body, with those under ``if``, ``try`` and ``with`` (a definition may be
    given there); the compound statement comes first."""
    for item in body:
        yield item
        if isinstance(item, (ast.If, ast.Try, ast.With)):
            inner = [*item.body, *getattr(item, "orelse", []), *getattr(item, "finalbody", [])]
            for handler in getattr(item, "handlers", []):
                inner += handler.body
            yield from _within(inner)


def units(tree: ast.Module, rel: str) -> dict[str, Unit]:
    """Name to unit, in the order of the file. A name defined twice (a property and its setter, an overload) has
    ``name#2`` for the second."""
    out: dict[str, Unit] = {}

    def put(name: str, kind: str, node: ast.AST, body: list[ast.stmt]) -> None:
        key, n = name, 1
        while key in out:
            n += 1
            key = f"{name}#{n}"
        first = min([node.lineno, *(d.lineno for d in getattr(node, "decorator_list", []))])  # type: ignore[attr-defined]
        out[key] = Unit(rel, name, kind, node, first, node.end_lineno or first, body)  # type: ignore[attr-defined]

    rest: list[ast.stmt] = []
    for item in _within(tree.body):
        if isinstance(item, DEFS):
            put(item.name, "function", item, item.body)
        elif isinstance(item, ast.ClassDef):
            inner = list(_within(item.body))
            put(item.name, "class", item, [s for s in item.body if not isinstance(s, DEFS)])
            for member in inner:
                if isinstance(member, DEFS):
                    put(f"{item.name}.{member.name}", "method", member, member.body)
        elif item in tree.body:
            rest.append(item)
    out[""] = Unit(rel, "", "module", tree, 1, 1, rest)
    return out


# ── equal or not ────────────────────────────────────────────────────────────────────────────────────────────


def _is_doc(item: ast.stmt) -> bool:
    return (
        isinstance(item, ast.Expr)
        and isinstance(item.value, ast.Constant)
        and isinstance(item.value.value, str)
    )


def _dump(nodes: list[Any]) -> str:
    """The structure of these nodes as text, without docstrings and places. A loop, not a recursion: a long chain of
    ``+`` in generated code is deeper than Python's stack allows."""
    out: list[str] = []
    stack = [n for n in reversed(nodes) if n is not None]
    while stack:
        node = stack.pop()
        if not isinstance(node, ast.AST):
            out.append(repr(node))
            continue
        out.append(type(node).__name__)
        for name, value in ast.iter_fields(node):
            if name in ("type_comment", "ctx", "kind"):
                continue
            if isinstance(value, list):
                if name == "body" and isinstance(node, (*DEFS, ast.ClassDef)) and value and _is_doc(value[0]):  # fmt: skip
                    value = value[1:]
                out.append(f"{name}:{len(value)}")
                stack += reversed(value)
            elif isinstance(value, ast.AST):
                out.append(name)
                stack.append(value)
            else:
                out.append(f"{name}={value!r}")
    return "\n".join(out)


def body_key(unit: Unit) -> str:
    """Equal for two units whose code is the same; comments, layout and docstrings do not count."""
    own = [s for i, s in enumerate(unit.body) if not (i == 0 and _is_doc(s))]
    node = unit.node
    if isinstance(node, DEFS):
        return _dump([*own, node.args, node.returns, *node.decorator_list]) + type(node).__name__
    if isinstance(node, ast.ClassDef):
        return _dump([*own, *node.bases, *node.keywords, *node.decorator_list])
    return _dump([s for s in own if not isinstance(s, (ast.Import, ast.ImportFrom))])


def whole_text(node: ast.AST) -> str:
    """The node with its docstring and the place of each part, for telling a comment or layout edit."""
    doc = ast.get_docstring(node, clean=False) if isinstance(node, (*DEFS, ast.ClassDef)) else ""
    first = getattr(node, "lineno", 0)
    places = [f"{n.lineno - first}:{n.col_offset}" for n in ast.walk(node) if isinstance(n, (ast.stmt, ast.expr))]  # fmt: skip
    return f"{doc}\n{' '.join(places)}"


def import_key(unit: Unit) -> str:
    return _dump([s for s in unit.body if isinstance(s, (ast.Import, ast.ImportFrom))])


def movable(key: str) -> bool:
    return len(key) >= _MIN_MOVED


# ── signatures ──────────────────────────────────────────────────────────────────────────────────────────────


@dataclass
class Param:
    name: str
    default: str | None  # as written, None when it must be given
    kind: str  # "position", "either", "keyword", "*", "**"
    index: int | None  # its place among the positional ones


def params(fn: Def) -> list[Param]:
    a = fn.args
    named = [*a.posonlyargs, *a.args]
    gap = len(named) - len(a.defaults)
    out = [
        Param(arg.arg, one(a.defaults[i - gap]) if i >= gap else None,
              "position" if i < len(a.posonlyargs) else "either", i)
        for i, arg in enumerate(named)
    ]  # fmt: skip
    if a.vararg:
        out.append(Param(a.vararg.arg, "", "*", None))
    out += [Param(arg.arg, one(d) if d is not None else None, "keyword", None)
            for arg, d in zip(a.kwonlyargs, a.kw_defaults, strict=True)]  # fmt: skip
    if a.kwarg:
        out.append(Param(a.kwarg.arg, "", "**", None))
    return out


def signature(fn: Def) -> str:
    back = f" -> {ast.unparse(fn.returns)}" if fn.returns is not None else ""
    marks = "".join(f"@{one(d, 40)} " for d in fn.decorator_list)
    word = "async " if isinstance(fn, ast.AsyncFunctionDef) else ""
    return " ".join(f"{marks}{word}({ast.unparse(fn.args)}){back}".split())


def signature_changes(old: Def, new: Def) -> list[str]:
    """What a caller must know: parameters added (required or not), removed, given or losing a default, moved."""
    before = {p.name: p for p in params(old)}
    after = {p.name: p for p in params(new)}
    out = []
    for name, p in after.items():
        shown = f"{p.kind if p.kind.startswith('*') else ''}{name}"
        was = before.get(name)
        if was is None:
            need = "" if p.kind.startswith("*") else (" (required)" if p.default is None else f"={p.default}")  # fmt: skip
            out.append(f"added {shown}{need}")
        elif was.default != p.default:
            old_d = "required" if was.default is None else f"={was.default}"
            new_d = "required" if p.default is None else f"={p.default}"
            out.append(f"{shown} was {old_d}, now {new_d}")
        elif was.kind != p.kind:
            out.append(f"{shown} was {_KIND[was.kind]}, now {_KIND[p.kind]}")
    out += [f"removed {n}" for n in before if n not in after]
    order = [n for n, p in before.items() if n in after and p.index is not None]
    now = [n for n in after if n in before and before[n].index is not None]
    if order != now and set(order) == set(now):
        out.append("order of the parameters changed")
    return out


_KIND = {"position": "positional only", "either": "positional or keyword", "keyword": "keyword only",
         "*": "*args", "**": "**kwargs"}  # fmt: skip


def misfit(call: ast.Call, fn: Def, bound: bool) -> str:
    """Why this call does not fit ``fn`` ("" when it does, or when ``*``/``**`` hide what is passed). ``bound``: the
    first parameter (self, cls) is given by the call's receiver."""
    found = params(fn)
    if bound and found and found[0].index == 0:
        found = found[1:]
        found = [Param(p.name, p.default, p.kind, p.index - 1 if p.index is not None else None)
                 for p in found]  # fmt: skip
    names = {p.name: p for p in found}
    open_args = any(p.kind == "*" for p in found)
    open_words = any(p.kind == "**" for p in found)
    starred = any(isinstance(a, ast.Starred) for a in call.args)
    spread = any(k.arg is None for k in call.keywords)
    words = {k.arg for k in call.keywords if k.arg}
    out = []
    gone = sorted(w for w in words if (w not in names or names[w].kind.startswith("*")) and not open_words)  # fmt: skip
    if gone:
        out.append(f"passes {', '.join(gone)}, not taken")
    places = [p for p in found if p.index is not None]
    if not starred and not open_args and len(call.args) > len(places):
        out.append(f"passes {len(call.args)} by position, {len(places)} taken")
    if not starred and not spread:
        given = {p.name for p in places[: len(call.args)]} | words
        lacking = [p.name for p in found if p.default is None and p.name not in given]
        if lacking:
            out.append(f"omits {', '.join(lacking)}")
    return "; ".join(out)


# ── what a body does ────────────────────────────────────────────────────────────────────────────────────────


@dataclass
class Facts:
    calls: Counter[str] = field(default_factory=Counter)
    raises: Counter[str] = field(default_factory=Counter)
    catches: Counter[str] = field(default_factory=Counter)
    reads: set[str] = field(default_factory=set)  # attributes read, as written: "self.state"
    constants: set[str] = field(default_factory=set)
    attrs: dict[str, Counter[str]] = field(default_factory=dict)  # "self.state" → the values given
    keys: dict[str, Counter[str]] = field(default_factory=dict)  # a dict's key → the values given
    conditions: Counter[str] = field(default_factory=Counter)


def own_nodes(unit: Unit) -> Iterator[ast.AST]:
    """Every node of the unit; nested definitions count, a class's methods and a module's definitions do not."""
    for item in unit.body:
        if unit.fn is None and isinstance(item, (*DEFS, ast.ClassDef)) and unit.kind == "module":
            continue
        yield from ast.walk(item)
    node = unit.node
    if isinstance(node, (*DEFS, ast.ClassDef)):
        for each in node.decorator_list:
            yield from ast.walk(each)
    if isinstance(node, DEFS):
        yield from ast.walk(node.args)


def resolved(name: str, aliases: dict[str, str]) -> str:
    """A dotted name with its first part followed through the file's imports."""
    head, dot, rest = name.partition(".")
    return aliases.get(head, head) + dot + rest


def facts_of(unit: Unit, aliases: dict[str, str]) -> Facts:
    out = Facts()
    raised: set[int] = set()
    called: set[int] = set()
    for node in own_nodes(unit):
        if isinstance(node, ast.Raise):
            out.raises[one(node.exc) if node.exc is not None else "(again)"] += 1
            raised |= {id(node.exc)}
        elif isinstance(node, (ast.If, ast.While, ast.IfExp)):
            out.conditions[one(node.test)] += 1
        elif isinstance(node, ast.ExceptHandler):
            out.catches[one(node.type) if node.type is not None else "everything"] += 1
        elif isinstance(node, ast.Call):
            called.add(id(node.func))
            name = chain(node.func)
            if id(node) in raised:
                continue
            if name is not None:
                out.calls[resolved(name, aliases)] += 1
            elif isinstance(node.func, ast.Attribute):
                out.calls[f"(...).{node.func.attr}"] += 1
        elif isinstance(node, (ast.Assign, ast.AnnAssign, ast.AugAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            for target in targets:
                _assigned(out, target, node.value, isinstance(node, ast.AugAssign))
        elif isinstance(node, ast.Dict):
            for key, value in zip(node.keys, node.values, strict=True):
                if isinstance(key, ast.Constant) and isinstance(key.value, str):
                    out.keys.setdefault(key.value, Counter())[one(value)] += 1
        elif isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load) and is_constant(node.id):
            out.constants.add(resolved(node.id, aliases))
        elif isinstance(node, ast.Attribute) and isinstance(node.ctx, ast.Load):
            name = chain(node)
            if name is not None and is_constant(node.attr) and not name.startswith(("self.", "cls.")):  # fmt: skip
                out.constants.add(resolved(name, aliases))
            elif name is not None and id(node) not in called:
                out.reads.add(name)
    return out


def _assigned(out: Facts, target: ast.AST, value: ast.expr | None, more: bool) -> None:
    if isinstance(target, (ast.Tuple, ast.List)):
        for each in target.elts:
            _assigned(out, each, value, more)
    elif isinstance(target, ast.Attribute):
        name = chain(target) or f"(...).{target.attr}"
        out.attrs.setdefault(name, Counter())[("changed by " if more else "") + one(value)] += 1
    elif isinstance(target, ast.Subscript):
        key = target.slice
        if isinstance(key, ast.Constant) and isinstance(key.value, str):
            out.keys.setdefault(key.value, Counter())[one(value)] += 1


# ── the writes before each way out ──────────────────────────────────────────────────────────────────────────


@dataclass
class Exit:
    kind: str  # "raise" | "return" | "assert"
    line: int
    text: str
    when: str  # the nearest condition, "" when there is none
    before: set[Event]
    own: set[Event]  # writes in the statement itself: ``return self.save(x)``
    inside: tuple[str, ...]  # the ``with`` blocks around it
    last: bool  # the function's final statement
    scope: str = ""  # a function defined inside this one

    @property
    def key(self) -> tuple[str, str, str, str]:
        return self.kind, self.scope, self.text, self.when


State = frozenset[Event]


class _Walk:
    def __init__(self, events: Callable[[ast.AST], set[Event]], scope: str) -> None:
        self.events, self.scope = events, scope
        self.found: dict[int, Exit] = {}
        self.whens: list[str] = []
        self.withs: list[str] = []
        self.loops: list[tuple[list[State], list[State]]] = []  # states at break, at continue
        self.last: int = 0
        self.nested: list[Def] = []

    def see(self, *nodes: ast.AST | None) -> set[Event]:
        out: set[Event] = set()
        for node in nodes:
            if node is not None:
                out |= self.events(node)
        return out

    def leave(self, node: ast.stmt, kind: str, state: State, own: set[Event], text: str) -> None:
        old = self.found.get(id(node))
        if old is not None:  # a loop's second pass: what an earlier turn wrote
            old.before |= state
            return
        self.found[id(node)] = Exit(
            kind, node.lineno, text, self.whens[-1] if self.whens else "", set(state), own,
            tuple(self.withs), id(node) == self.last, self.scope,
        )  # fmt: skip

    def block(self, body: list[ast.stmt], state: State | None, when: str = "") -> State | None:
        if when:
            self.whens.append(when)
        for item in body:
            if state is None:  # after a return: not reached
                break
            state = self.step(item, state)
        if when:
            self.whens.pop()
        return state

    def step(self, item: ast.stmt, state: State) -> State | None:
        if isinstance(item, DEFS):
            self.nested.append(item)
            return state
        if isinstance(item, ast.ClassDef):
            return state
        if isinstance(item, ast.Return):
            own = self.see(item.value)
            self.leave(item, "return", state, own, f"return {one(item.value)}".rstrip())
            return None
        if isinstance(item, ast.Raise):
            own = self.see(item.exc, item.cause)
            self.leave(item, "raise", state, own, f"raise {one(item.exc) or '(again)'}")
            return None
        if isinstance(item, ast.Assert):
            own = self.see(item.test)
            self.leave(item, "assert", state, own, f"assert {one(item.test)}")
            return state | own
        if isinstance(item, ast.If):
            state = state | self.see(item.test)
            return _either(self.block(item.body, state, one(item.test, 60)),
                           self.block(item.orelse, state, f"not ({one(item.test, 54)})") if item.orelse else state)  # fmt: skip
        if isinstance(item, (ast.For, ast.AsyncFor, ast.While)):
            return self.loop(item, state)
        if isinstance(item, (ast.With, ast.AsyncWith)):
            state = state | self.see(*(w.context_expr for w in item.items))
            self.withs.append(", ".join(one(w.context_expr, 40) for w in item.items))
            after = self.block(item.body, state)
            self.withs.pop()
            return after
        if isinstance(item, ast.Match):
            return self.match(item, state)
        if isinstance(item, ast.Try) or type(item).__name__ == "TryStar":
            return self.attempt(item, state)  # type: ignore[arg-type]
        if isinstance(item, (ast.Break, ast.Continue)):
            if self.loops:
                self.loops[-1][0 if isinstance(item, ast.Break) else 1].append(state)
            return None
        return state | self.see(item)

    def loop(self, item: ast.For | ast.AsyncFor | ast.While, state: State) -> State | None:
        head = item.test if isinstance(item, ast.While) else item.iter
        state = state | self.see(head)
        breaks: list[State] = []
        for _ in range(2):  # the second pass carries what the first turn wrote
            turns: list[State] = []
            self.loops.append((breaks, turns))
            after = self.block(item.body, state)
            self.loops.pop()
            for each in [*turns, *([after] if after is not None else [])]:
                state = state | each
        out: State | None = self.block(item.orelse, state) if item.orelse else state
        for each in breaks:
            out = each if out is None else out | each
        return out

    def match(self, item: ast.Match, state: State) -> State | None:
        state = state | self.see(item.subject)
        out: State | None = state
        for case in item.cases:
            out = _either(out, self.block(case.body, state | self.see(case.guard),
                                          f"{one(item.subject, 30)} is {one(case.pattern, 30)}"))  # fmt: skip
        return out

    def attempt(self, item: ast.Try, state: State) -> State | None:
        within = state | self.everything(item.body)
        out = self.block(item.body, state)
        if item.orelse:
            out = self.block(item.orelse, out)
        for handler in item.handlers:
            what = f"except {one(handler.type, 50)}".rstrip()
            out = _either(out, self.block(handler.body, within, what))
        if item.finalbody:
            passed = within | self.everything([*item.orelse, *item.handlers])
            self.block(item.finalbody, passed)
            out = None if out is None else out | self.everything(item.finalbody)
        return out

    def everything(self, body: list[Any]) -> State:
        """All writes anywhere in these statements: an exception may leave a ``try`` after any of them."""
        return frozenset(event for item in body for event in self.events(item))


def _either(a: State | None, b: State | None) -> State | None:
    return b if a is None else a if b is None else a | b


def exits(fn: Def, events: Callable[[ast.AST], set[Event]], scope: str = "") -> list[Exit]:
    """Every ``raise``, ``return`` and ``assert`` of ``fn`` and of the functions defined inside it (each walked from
    an empty state, named by ``scope``), with the writes on some path before it. ``events``: the writes in an
    expression or a whole statement."""
    walk = _Walk(events, scope)
    walk.last = id(fn.body[-1])
    walk.block(fn.body, frozenset())
    out = sorted(walk.found.values(), key=lambda e: e.line)
    for inner in walk.nested:
        out += exits(inner, events, f"{scope}.{inner.name}" if scope else inner.name)
    return out


def outside_lambdas(node: ast.AST) -> Iterator[ast.AST]:
    """The nodes evaluated with ``node``: not the bodies of functions, classes and lambdas inside it."""
    stack = [node]
    while stack:
        each = stack.pop()
        yield each
        stack += [c for c in ast.iter_child_nodes(each) if not isinstance(c, _NESTED)]
