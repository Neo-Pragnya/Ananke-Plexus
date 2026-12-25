"""``ananke context flow`` and ``ananke context calls``: one hop of value flow at a function's resolved call sites,
and a bounded yes/no table of which functions call a name.

Read from the source at question time (like ``params``), never stored, so it is always current and works at
``--rev``. A call site is resolved when the graph links it to the function (a call edge) or the source binds the
callee to it (its own module, an import, an import alias, ``self``/the class for a method); a nested function's
sites are the calls by its name inside the function that defines it. Anything dynamic (``*args``, ``**kwargs``,
a name the scope does not bind) is listed as "cannot tell", never guessed. One hop per call; ``--depth`` (at most
3) follows parameters and returns again, with a bound on the rows printed.
"""

from __future__ import annotations

import ast
import builtins
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ananke.plexus import lookup, shapes
from ananke.plexus.params import _arguments

MAX_DEPTH = 3
MAX_TARGETS = 3
MAX_ROWS = 60
MAX_USES = 5
MAX_FROM = 200
_DEFS = (ast.FunctionDef, ast.AsyncFunctionDef)
_COMPS = (ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)
_Def = ast.FunctionDef | ast.AsyncFunctionDef


@dataclass
class _Target:
    name: str  # the graph name, or ``outer.<locals>.inner`` for a nested function
    path: str
    fn: _Def
    method: bool
    node_id: str = ""
    outer: _Def | None = None


@dataclass
class _Site:
    path: str
    line: int  # on disk
    symbol: str  # the caller as the graph names it ("" at module level)
    call: ast.Call
    parents: dict[int, ast.AST]
    tree: ast.Module
    where: list[int] | None

    @property
    def scope(self) -> _Def | None:
        node: ast.AST | None = self.call
        while node is not None:
            node = self.parents.get(id(node))
            if isinstance(node, _DEFS):
                return node
        return None

    @property
    def caller(self) -> str:
        """The caller to follow with another ``flow``: the graph symbol, or ``outer.inner`` inside a nested def."""
        scope = self.scope
        if scope is None or not self.symbol:
            return self.symbol
        return (
            self.symbol
            if self.symbol.rsplit(".", 1)[-1] == scope.name
            else f"{self.symbol}.{scope.name}"
        )

    def disk(self, line: int) -> int:
        return self.where[line - 1] if self.where and 0 < line <= len(self.where) else line

    def head(self) -> str:
        return f"{self.path}:{self.line} {self.symbol or '(module level)'}"


def _def_at(tree: ast.Module | None, short: str, line: int) -> _Def | None:
    best = None
    for fn in ast.walk(tree) if tree else ():
        if isinstance(fn, _DEFS) and fn.name == short:
            if line in (fn.lineno, *(d.lineno for d in fn.decorator_list)):
                return fn
            if best is None and fn.lineno <= line <= (fn.end_lineno or fn.lineno):
                best = fn
    return best


def _targets(root: Path, graph: Any, name: str, rel: str | None) -> list[_Target]:
    """The functions and methods ``name`` means; ``outer.inner`` also finds a function nested in ``outer``."""
    from ananke.plexus.context import _int, _matches

    out = []
    for n in (n for n in _matches(graph, name, rel) if n.kind in ("function", "method")):
        fn = _def_at(
            lookup._tree(root, n.path), n.name.rsplit(".", 1)[-1], _int(n.metadata.get("line"))
        )
        if fn is not None:
            out.append(_Target(n.name, n.path, fn, n.kind == "method", n.node_id))
    if out or "." not in name:
        return out
    outer, _, inner = name.rpartition(".")
    for t in _targets(root, graph, outer, rel):
        nested = next((d for d in ast.walk(t.fn) if isinstance(d, _DEFS) and d.name == inner and d is not t.fn),
                      None)  # fmt: skip
        if nested is not None:
            out.append(_Target(f"{t.name}.<locals>.{inner}", t.path, nested, False, outer=t.fn))
    return out


def _imported_as(tree: ast.Module, short: str) -> set[str]:
    return {a.asname or a.name for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) for a in n.names
            if a.name == short}  # fmt: skip


def _sites(root: Path, graph: Any, t: _Target) -> list[_Site]:
    """Every resolved call of ``t``, one row per call (a caller calling it twice has two)."""
    short = t.fn.name
    places: dict[str, set[int]] = {}
    callers: set[tuple[str, str]] = (
        set()
    )  # (path, symbol) the graph resolved: every call by its name there counts
    span: tuple[int, int] | None = None
    if t.outer is not None:
        places[t.path] = set()
        span = (t.outer.lineno, t.outer.end_lineno or t.outer.lineno)
    else:
        for e in graph.edges:
            if e.target == t.node_id and e.kind == "calls" and "#cell=" not in e.source_location:
                p, _, line = e.source_location.rpartition(":")
                if line.isdigit():
                    places.setdefault(p, set()).add(int(line))
                    callers.add((p, e.source.split(":", 2)[-1]))
        ok = ("self (", "class ") if t.method else ("by name", "module ")
        for s in lookup.attribute_sites(
            root, t.name if t.method else short, graph, defined=[t.path]
        ):
            if s.how == "called" and s.certain and s.receiver.startswith(ok):
                places.setdefault(s.path, set()).add(s.line)
    out: list[_Site] = []
    seen: set[tuple[str, int, int]] = set()
    for rel, lines in sorted(places.items()):
        for _, tree, where in lookup._trees(root, rel):
            names = {short} if t.method else {short} | _imported_as(tree, short)
            nodes = list(lookup.walk_named(tree))
            parents = {id(c): p for c, _, _, p in nodes}
            for node, symbol, _, _ in nodes:
                if not isinstance(node, ast.Call):
                    continue
                func = node.func
                if t.method:
                    hit = isinstance(func, ast.Attribute) and func.attr == short
                elif span is not None:
                    hit = (
                        isinstance(func, ast.Name)
                        and func.id == short
                        and span[0] <= node.lineno <= span[1]
                    )
                else:
                    chain = lookup._chain(func) or ""
                    hit = (isinstance(func, ast.Name) and func.id in names) or (
                        isinstance(func, ast.Attribute) and func.attr == short and "." in chain
                        and chain.split(".", 1)[0] not in ("self", "cls"))  # fmt: skip
                site = _Site(rel, 0, symbol, node, parents, tree, where)
                site.line = site.disk(node.lineno)
                key = (rel, site.line, node.col_offset)
                by_name = isinstance(func, ast.Name) and not t.method and (rel, symbol) in callers
                if hit and (span is not None or site.line in lines or by_name) and key not in seen:
                    seen.add(key)
                    out.append(site)
    return sorted(out, key=lambda s: (s.path, s.line, s.call.col_offset))


# ── where an argument comes from ───────────────────────────────────────────────────────────────────────────────


def _binds(target: ast.AST, name: str) -> bool:
    if isinstance(target, ast.Name):
        return target.id == name
    if isinstance(target, (ast.Tuple, ast.List)):
        return any(_binds(e, name) for e in target.elts)
    return isinstance(target, ast.Starred) and _binds(target.value, name)


def _bindings(scope: ast.AST, name: str) -> list[tuple[int, str]]:
    """(line, statement) of each binding of ``name`` in this scope (nested functions, classes, lambdas and
    comprehensions are their own scopes and are not entered)."""
    out: list[tuple[int, str]] = []
    stack = list(ast.iter_child_nodes(scope))
    while stack:
        node = stack.pop()
        text = ""
        if (isinstance(node, ast.Assign) and any(_binds(t, name) for t in node.targets)) or (
            isinstance(node, (ast.AnnAssign, ast.AugAssign)) and _binds(node.target, name)
        ):
            text = shapes._one(node)
        elif isinstance(node, (ast.For, ast.AsyncFor)) and _binds(node.target, name):
            text = f"loop variable: for {shapes._one(node.target)} in {shapes._one(node.iter)}"
        elif (
            isinstance(node, ast.withitem)
            and node.optional_vars is not None
            and _binds(node.optional_vars, name)
        ):
            text = f"with {shapes._one(node.context_expr)} as {shapes._one(node.optional_vars)}"
        elif isinstance(node, ast.NamedExpr) and node.target.id == name:
            text = shapes._one(node)
        elif isinstance(node, ast.ExceptHandler) and node.name == name:
            text = f"except {shapes._one(node.type)} as {name}"
        elif isinstance(node, (ast.Import, ast.ImportFrom)) and name in {
            a.asname or a.name.split(".")[0] for a in node.names
        }:
            text = f"import line: {shapes._one(node)}"
        elif isinstance(node, (*_DEFS, ast.ClassDef)) and node.name == name:
            text = f"{'class' if isinstance(node, ast.ClassDef) else 'def'} {name}"
        if text:
            out.append((getattr(node, "lineno", 0), text))
        if not isinstance(node, (*_DEFS, ast.ClassDef, ast.Lambda, *_COMPS)):
            stack.extend(ast.iter_child_nodes(node))
    return sorted(out)


def _origin(expr: ast.expr, site: _Site) -> tuple[str, str]:
    """What the expression is, from the caller's source: (description, the command that follows it or "")."""
    if isinstance(expr, ast.Await):
        expr = expr.value
    try:
        ast.literal_eval(expr)
        return f"literal {shapes._one(expr)}", ""
    except (ValueError, TypeError, SyntaxError, MemoryError, RecursionError):
        pass
    if isinstance(expr, ast.IfExp):
        branches: list[ast.expr] = []
        while isinstance(expr, ast.IfExp):
            branches.append(expr.body)
            expr = expr.orelse
        return "conditional, one of: " + " | ".join(shapes._one(b) for b in [*branches, expr]), ""
    if isinstance(expr, ast.Attribute):
        return f"attribute {shapes._one(expr)}", f"ananke context attribute {expr.attr}"
    if isinstance(expr, ast.Call):
        callee = lookup._chain(expr.func)
        return (f"result of {callee}(...)", f"ananke context symbol {callee}") if callee else \
            (f"result of a call: {shapes._one(expr)}", "")  # fmt: skip
    if not isinstance(expr, ast.Name):
        return f"expression {shapes._one(expr)}", ""
    name = expr.id
    node: ast.AST | None = site.call
    while (
        node is not None
    ):  # a lambda or comprehension between the call and its function binds first
        node = site.parents.get(id(node))
        if isinstance(node, ast.Lambda) and name in {
            a.arg for a in node.args.args + node.args.kwonlyargs
        }:
            return f"parameter {name} of a lambda (line {site.disk(node.lineno)}): cannot tell", ""
        if isinstance(node, _COMPS):
            for gen in node.generators:
                if _binds(gen.target, name):
                    return (f"comprehension variable: for {shapes._one(gen.target)} in {shapes._one(gen.iter)} "
                            f"(line {site.disk(node.lineno)})", "")  # fmt: skip
        if isinstance(node, _DEFS):
            break
    scope = site.scope
    if scope is not None:
        a = scope.args
        if name in {
            x.arg for x in (*a.posonlyargs, *a.args, *a.kwonlyargs, a.vararg, a.kwarg) if x
        }:
            return f"parameter {name} of {site.caller}", f"ananke context flow {site.caller}.{name}"
    for where, holder in (("", scope), ("module-level ", site.tree)):
        found = _bindings(holder, name) if holder is not None else []
        if found:
            before = [b for b in found if b[0] <= site.call.lineno] or found
            line, text = before[-1]
            more = (
                f" (+{len(found) - 1} more binding{'s' if len(found) > 2 else ''})"
                if len(found) > 1
                else ""
            )
            return f"{where}name {name}, bound at {site.path}:{site.disk(line)}: {text}{more}", ""
    if hasattr(builtins, name):
        return f"builtin {name}", ""
    return f"name {name}, not bound in this file: cannot tell", ""


def _position(t: _Target, param: str) -> tuple[int | None, ast.expr | None, str] | None:
    """(position among the positional parameters as a call passes them, default, "*"/"**"/""); None if absent."""
    a = t.fn.args
    positional = [x.arg for x in (*a.posonlyargs, *a.args)]
    static = any(lookup._chain(d) == "staticmethod" for d in t.fn.decorator_list)
    drop = 1 if t.method and not static and positional else 0
    for arg, default, kind in _arguments(t.fn):
        if arg.arg == param:
            index = positional.index(param) - drop if param in positional else None
            return (index if index is None or index >= 0 else None), default, kind
    return None


def _given(
    site: _Site, t: _Target, param: str, place: tuple[int | None, ast.expr | None, str]
) -> tuple[str, Any]:
    """How the call passes ``param``: ("by keyword"|"by position N", expr), ("cannot tell", why) or
    ("not passed", default)."""
    call, (index, default, kind) = site.call, place
    given = next((k.value for k in call.keywords if k.arg == param), None)
    if given is not None:
        return "by keyword", given
    if index is not None:
        func = call.func
        cls = t.name.split(".")[0] if t.method else ""
        explicit = isinstance(func, ast.Attribute) and lookup._chain(func.value) == cls and not any(
            lookup._chain(d) in ("classmethod", "staticmethod") for d in t.fn.decorator_list)  # fmt: skip
        pos = index + (1 if explicit else 0)
        star = next((j for j, x in enumerate(call.args) if isinstance(x, ast.Starred)), None)
        if star is not None and star <= pos:
            return "cannot tell", f"*{shapes._one(call.args[star].value)} (positions not known)"  # type: ignore[attr-defined]
        if pos < len(call.args):
            return f"by position {pos + 1}", call.args[pos]
    spread = next((k for k in call.keywords if k.arg is None), None)
    if spread is not None:
        return "cannot tell", f"**{shapes._one(spread.value)}"
    if kind:
        return "cannot tell", f"collected by {kind}{param}"
    return "not passed", default


def _param_rows(root: Path, graph: Any, name: str, param: str, rel: str | None, depth: int, indent: str,
                seen: set[str], budget: list[int]) -> list[str]:  # fmt: skip
    rows: list[str] = []
    targets = _targets(root, graph, name, rel)
    if not targets:
        return [
            f"{indent}no function or method named {name} in the graph (record a miss if it is made at run time)"
        ]
    for t in targets[:MAX_TARGETS]:
        place = _position(t, param)
        head = f"{indent}{t.path}:{t.fn.lineno} {t.name}"
        if place is None:
            rows.append(f"{head}: {param} is not one of its parameters")
            continue
        sites = _sites(root, graph, t)
        rows.append(f"{head}: {shapes._s(len(sites), 'resolved call site')}"
                    + (f", default {shapes._one(place[1])}" if place[1] is not None else ""))  # fmt: skip
        for site in sites:
            if budget[0] <= 0:
                break
            budget[0] -= 1
            how, given = _given(site, t, param, place)
            if how == "cannot tell":
                rows.append(f"{indent}  {site.head()}  cannot tell: {given}")
                continue
            if how == "not passed":
                rows.append(f"{indent}  {site.head()}  not passed"
                            + (f": the default {shapes._one(given)}" if given is not None else ""))  # fmt: skip
                continue
            text, follow = _origin(given, site)
            rows.append(
                f"{indent}  {site.head()}  {how}: {text}"
                + (f"  -> {follow}" if follow and depth <= 1 else "")
            )
            nxt = (
                follow.removeprefix("ananke context flow ")
                if follow.startswith("ananke context flow ")
                else ""
            )
            if depth > 1 and nxt and nxt not in seen:
                seen.add(nxt)
                caller, _, p = nxt.rpartition(".")
                rows += _param_rows(
                    root, graph, caller, p, None, depth - 1, indent + "    ", seen, budget
                )
    if len(targets) > MAX_TARGETS:
        rows.append(
            f"{indent}... and {len(targets) - MAX_TARGETS} more definitions named {name} (narrow with --path)"
        )
    return rows


# ── where a result goes ─────────────────────────────────────────────────────────────────────────────────────────


def _role(node: ast.AST, site: _Site) -> tuple[str, list[str], str]:
    """What the code does with the value of ``node``: (description, names it is bound to, follow command)."""
    parent = site.parents.get(id(node))
    while isinstance(parent, (ast.Await, ast.Starred)):
        node, parent = parent, site.parents.get(id(parent))
    one = shapes._one
    if isinstance(parent, ast.Assign) and parent.value is node:
        names = [n.id for t in parent.targets for n in ast.walk(t) if isinstance(n, ast.Name)]
        return f"bound to {', '.join(one(t) for t in parent.targets)}", names, ""
    if isinstance(parent, (ast.AnnAssign, ast.AugAssign, ast.NamedExpr)) and parent.value is node:
        target = parent.target
        return f"bound to {one(target)}", [target.id] if isinstance(target, ast.Name) else [], ""
    if isinstance(parent, ast.Return):
        caller = site.caller
        return (f"returned by {caller}", [], f"ananke context flow {caller} --returns") if caller else \
            ("returned", [], "")  # fmt: skip
    if isinstance(parent, ast.Call) and node in parent.args:
        return (
            f"passed as argument {parent.args.index(node) + 1} of {shapes._chain(parent.func)}",
            [],
            "",
        )
    if isinstance(parent, ast.keyword):
        call = site.parents.get(id(parent))
        callee = shapes._chain(call.func) if isinstance(call, ast.Call) else "a call"
        return (
            (
                f"passed as {parent.arg}= to {callee}"
                if parent.arg
                else f"spread as ** into {callee}"
            ),
            [],
            "",
        )
    if isinstance(parent, ast.Compare):
        return f"compared: {one(parent)}", [], ""
    if isinstance(parent, ast.Expr):
        return "discarded (the result is not used)", [], ""
    if (isinstance(parent, (ast.If, ast.While, ast.IfExp, ast.Assert)) and parent.test is node) or isinstance(
            parent, ast.BoolOp) or (isinstance(parent, ast.UnaryOp) and isinstance(parent.op, ast.Not)):  # fmt: skip
        return f"used as a condition: {one(parent)}", [], ""
    if isinstance(parent, ast.Attribute):
        called = isinstance(site.parents.get(id(parent)), ast.Call)
        return (
            (
                f"its method .{parent.attr}() is called"
                if called
                else f"its attribute .{parent.attr} is read"
            ),
            [],
            "",
        )
    if isinstance(parent, ast.Subscript) and parent.value is node:
        return f"indexed: {one(parent)}", [], ""
    if isinstance(parent, (ast.For, ast.AsyncFor, ast.comprehension)) and parent.iter is node:
        return "iterated over", [], ""
    if isinstance(parent, ast.withitem):
        return "used as a context manager", [], ""
    if isinstance(parent, (ast.Yield, ast.YieldFrom)):
        return "yielded", [], ""
    if isinstance(parent, ast.Lambda):
        return "returned by a lambda", [], ""
    if isinstance(parent, ast.FormattedValue):
        return "formatted into a string", [], ""
    if isinstance(parent, (*_COMPS,)):
        return f"collected by a comprehension: {one(parent)}", [], ""
    if isinstance(parent, (ast.Tuple, ast.List, ast.Set, ast.Dict)):
        return f"put in a {type(parent).__name__.lower()}: {one(parent)}", [], ""
    return f"used in {one(parent)}" if parent is not None else "used", [], ""


def _later_uses(site: _Site, name: str, after: int) -> tuple[list[str], int]:
    """What the caller does with ``name`` after the line it was bound on (nested scopes not entered)."""
    holder: ast.AST = site.scope or site.tree
    found: list[tuple[int, str]] = []
    stack = list(ast.iter_child_nodes(holder))
    while stack:
        node = stack.pop()
        if (
            isinstance(node, ast.Name)
            and node.id == name
            and isinstance(node.ctx, ast.Load)
            and node.lineno > after
        ):
            found.append((node.lineno, _role(node, site)[0]))
        if not isinstance(node, (*_DEFS, ast.ClassDef)):
            stack.extend(ast.iter_child_nodes(node))
    found.sort()
    return [f"{text} (line {site.disk(line)})" for line, text in found[:MAX_USES]], max(
        0, len(found) - MAX_USES
    )


def _return_rows(root: Path, graph: Any, name: str, rel: str | None, depth: int, indent: str, seen: set[str],
                 budget: list[int]) -> list[str]:  # fmt: skip
    targets = _targets(root, graph, name, rel)
    if not targets:
        return [
            f"{indent}no function or method named {name} in the graph (record a miss if it is made at run time)"
        ]
    rows: list[str] = []
    for t in targets[:MAX_TARGETS]:
        sites = _sites(root, graph, t)
        rows.append(
            f"{indent}{t.path}:{t.fn.lineno} {t.name}: {shapes._s(len(sites), 'resolved call site')}"
        )
        for site in sites:
            if budget[0] <= 0:
                break
            budget[0] -= 1
            text, names, follow = _role(site.call, site)
            uses: list[str] = []
            more = 0
            for n in names[:2]:
                got, extra = _later_uses(site, n, site.call.lineno)
                uses += [f"{n}: {u}" for u in got]
                more += extra
            tail = (
                "; then " + "; ".join(uses)
                if uses
                else "; then not used again in the caller"
                if names
                else ""
            )
            tail += f" (+{more} more uses)" if more else ""
            rows.append(
                f"{indent}  {site.head()}  {text}{tail}"
                + (f"  -> {follow}" if follow and depth <= 1 else "")
            )
            nxt = (
                follow.removeprefix("ananke context flow ").removesuffix(" --returns")
                if follow
                else ""
            )
            if depth > 1 and nxt and nxt not in seen:
                seen.add(nxt)
                rows += _return_rows(
                    root, graph, nxt, None, depth - 1, indent + "    ", seen, budget
                )
    if len(targets) > MAX_TARGETS:
        rows.append(
            f"{indent}... and {len(targets) - MAX_TARGETS} more definitions named {name} (narrow with --path)"
        )
    return rows


def flow(
    root: Path, name: str, *, returns: bool = False, depth: int = 1, path: str | None = None
) -> dict[str, Any]:
    """``context flow F.P [--depth N]``: where the value passed as parameter P of F comes from at each resolved call
    site. ``context flow F --returns [--depth N]``: what each resolved caller does with F's result."""
    from ananke.plexus.context import _inside, fresh_graph

    root = root.resolve()
    if not 1 <= depth <= MAX_DEPTH:
        raise shapes._error("INVALID_REQUEST", f"--depth {depth}: give 1 to {MAX_DEPTH}")
    parts = name.split(".")
    if not all(p.isidentifier() for p in parts) or (not returns and len(parts) < 2):
        raise shapes._error("INVALID_REQUEST", f"{name!r}: give FUNCTION.PARAM (prepare.amount), or FUNCTION "
                            "--returns (prepare --returns)")  # fmt: skip
    rel = _inside(root, path) if path else None
    graph = fresh_graph(root)
    budget = [MAX_ROWS]
    if returns:
        lines = [f"where the result of {name} goes, at each resolved call site (one hop"
                 + (f", --depth {depth}" if depth > 1 else "") + "):"]  # fmt: skip
        rows = _return_rows(root, graph, name, rel, depth, "", {name}, budget)
    else:
        func, _, param = name.rpartition(".")
        lines = [f"where {param} of {func} comes from, at each resolved call site (one hop"
                 + (f", --depth {depth}" if depth > 1 else "") + "):"]  # fmt: skip
        rows = _param_rows(root, graph, func, param, rel, depth, "", {name}, budget)
    lines += rows
    if budget[0] <= 0:
        lines.append(
            f"... stopped at {MAX_ROWS} call sites (narrow with --path or a smaller --depth)"
        )
    found = any(" call site" in r for r in rows)
    lines.append("(calls through getattr, a dict of functions or an object of unknown type are not resolved: "
                 "`ananke context callers NAME` lists them as possible calls)")  # fmt: skip
    paths = sorted(
        {
            r.strip().split(":", 1)[0]
            for r in rows
            if ":" in r and r.strip().split(":", 1)[0].endswith(".py")
        }
    )
    return shapes._done(root, lines, paths, {"found": found, "sites": MAX_ROWS - budget[0]})


# ── calls --from A,B --to X ─────────────────────────────────────────────────────────────────────────────────────


def _matches_callee(call: ast.Call, want: str, aliases: dict[str, str]) -> bool:
    """``.name``: a method call of that name on any object; ``a.b``: the call resolves to ``a.b`` through the file's
    imports; ``name``: the callee's last name (or what an import alias stands for) is ``name``."""
    chain = lookup._chain(call.func) or ""
    if want.startswith("."):
        return isinstance(call.func, ast.Attribute) and call.func.attr == want[1:]
    if not chain:
        return False
    head, _, rest = chain.partition(".")
    full = aliases[head] + (f".{rest}" if rest else "") if head in aliases else chain
    if "." in want:
        return chain == want or full == want or full.endswith(f".{want}")
    return want in (chain.rsplit(".", 1)[-1], full.rsplit(".", 1)[-1])


class _Classes:
    """The project's classes by their last name: the methods each defines and the classes it inherits from."""

    def __init__(self, root: Path, graph: Any) -> None:
        by_id = {n.node_id: n for n in graph.nodes}
        self.root = root
        self.methods: dict[str, set[str]] = {}
        self.places: dict[str, list[tuple[str, str]]] = {}
        for n in graph.nodes:
            if n.kind == "class":
                short = n.name.rsplit(".", 1)[-1]
                self.methods.setdefault(short, set())
                self.places.setdefault(short, []).append((n.path, n.name))
            elif n.kind == "method" and "." in n.name:
                owner, _, short = n.name.rpartition(".")
                self.methods.setdefault(owner.rsplit(".", 1)[-1], set()).add(short)
        self.bases: dict[str, set[str]] = {}
        for e in graph.edges:
            if e.kind == "inherits" and e.source in by_id and e.target in by_id:
                child = by_id[e.source].name.rsplit(".", 1)[-1]
                self.bases.setdefault(child, set()).add(by_id[e.target].name.rsplit(".", 1)[-1])

    def above(self, name: str) -> set[str]:
        """The class and every class it inherits from, as far as the graph resolves them."""
        seen: set[str] = set()
        todo = [name]
        while todo:
            one = todo.pop()
            if one not in seen:
                seen.add(one)
                todo += self.bases.get(one, ())
        return seen

    def _open(self, name: str) -> bool:
        """Whether the class statement names a base (or a metaclass) the graph does not resolve to a class here."""
        for rel, full in self.places.get(name, [("", "")]):
            tree = lookup._tree(self.root, rel) if rel else None
            short = full.rsplit(".", 1)[-1]
            node = next((c for c in ast.walk(tree) if isinstance(c, ast.ClassDef) and c.name == short), None) \
                if tree is not None else None  # fmt: skip
            if node is None or node.keywords:
                return True
            written = [b for b in node.bases if lookup._chain(b) != "object"]
            if len(written) > len(self.bases.get(name, ())):
                return True
        return False

    def defines(self, name: str, method: str) -> bool | None:
        """Whether the class has the method (its own or inherited); None when a base outside the graph may."""
        line = self.above(name)
        if any(method in self.methods.get(c, ()) for c in line):
            return True
        return None if any(self._open(c) for c in line) else False


def _class_of(expr: ast.AST | None, known: dict[str, set[str]]) -> str | None:
    """The one project class an annotation names (``C``, ``"C"``, ``mod.C``, ``C | None``, ``Optional[C]``)."""
    found: set[str] = set()
    for node in ast.walk(expr) if expr is not None else ():
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            word = node.value.rsplit(".", 1)[-1]
        else:
            word = (
                (lookup._chain(node) or "").rsplit(".", 1)[-1]
                if isinstance(node, (ast.Name, ast.Attribute))
                else ""
            )
        if word in known:
            found.add(word)
    return found.pop() if len(found) == 1 else None


def _receivers(fn: _Def, owner: str | None, known: dict[str, set[str]]) -> dict[str, str | None]:
    """Local names the function binds to one project class: ``self``/``cls`` of a method, a parameter annotated with
    the class, a name assigned a construction ``C(...)``. A name bound to anything else as well maps to None."""
    bound: dict[str, set[str | None]] = {}
    args = [*fn.args.posonlyargs, *fn.args.args, *fn.args.kwonlyargs]
    static = any((lookup._chain(d) or "").endswith("staticmethod") for d in fn.decorator_list)
    if owner and args and not static:
        bound[args[0].arg] = {owner}
    for a in args:
        if a.annotation is not None and a.arg not in bound:
            bound[a.arg] = {_class_of(a.annotation, known)}
    made_at: dict[int, str | None] = {}  # a name assigned a construction (or annotated): that class
    for node in ast.walk(fn):
        if isinstance(node, (ast.Assign, ast.AnnAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            value = node.value
            made = (
                (lookup._chain(value.func) or "").rsplit(".", 1)[-1]
                if isinstance(value, ast.Call)
                else None
            )
            if isinstance(node, ast.AnnAssign):
                made = _class_of(node.annotation, known) or made
            for target in targets:
                made_at[id(target)] = made if made in known else None
    for node in ast.walk(fn):  # every other binding (loop, with, unpacking, walrus) is not followed
        if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store):
            bound.setdefault(node.id, set()).add(made_at.get(id(node)))
    return {k: next(iter(v)) if len(v) == 1 else None for k, v in bound.items()}


def _receiver(call: ast.Call, bound: dict[str, str | None], aliases: dict[str, str],
              known: dict[str, set[str]]) -> str | None:  # fmt: skip
    """``"module"`` for a call through an imported module, the class of the object a method is called on where the
    function binds it, or None (not resolved)."""
    value = call.func.value if isinstance(call.func, ast.Attribute) else None
    if isinstance(value, ast.Call):  # C(...).method()
        made = (lookup._chain(value.func) or "").rsplit(".", 1)[-1]
        return made if made in known else None
    chain = (lookup._chain(value) or "") if value is not None else ""
    head = chain.split(".", 1)[0]
    if "." not in chain and head in bound:
        return bound[head]
    if head in aliases and aliases[head].rsplit(".", 1)[-1] not in known:
        return "module"
    last = chain.rsplit(".", 1)[-1]
    return (
        last if last in known and (head in aliases or "." not in chain) else None
    )  # C.method(obj)


def _checked(call: ast.Call, want: str, bound: dict[str, str | None], aliases: dict[str, str],
             classes: _Classes) -> tuple[str, str]:  # fmt: skip
    """``("yes", "")``, ``("name", "")`` (matched by name, receiver not resolved) or ``("no", why)`` for a call that
    matches ``want`` by name; ``("yes", "")`` for every form whose receiver is not in question."""
    if want.startswith(".") or not isinstance(call.func, ast.Attribute):
        return "yes", ""
    owner, _, method = want.rpartition(".")
    owner = owner.rsplit(".", 1)[-1]
    if owner and owner not in classes.methods:
        return "yes", ""  # module.function: the import chain decided
    got = _receiver(call, bound, aliases, classes.methods)
    if got == "module":
        return "yes", ""
    if got is None:
        return "name", ""
    if owner:
        related = owner in classes.above(got) or got in classes.above(owner)
        return ("yes", "") if related else ("no", f"{got}, not {owner}")
    has = classes.defines(got, method)
    if has is None:
        return "name", ""
    return ("yes", "") if has else ("no", f"{got}, which has no {method}")


def _asked(root: Path, graph: Any, to: str | None, names: list[str] | None, from_file: str | None,
           from_class: str | None, rel: str | None) -> list[tuple[str, str]]:  # fmt: skip
    """(function, call) pairs: a file line ``function``, ``function call`` or ``module function call`` (quotes,
    commas and brackets ignored, so a pasted tuple works); ``--to`` is the call where a line names none."""
    import re

    from ananke.plexus.context import _inside, _int

    pairs = [(n.strip(), to or "") for n in names or [] if n.strip()]
    if from_file:
        try:
            text = (root / _inside(root, from_file)).read_text(encoding="utf-8")
        except OSError as exc:
            raise shapes._error(
                "INVALID_REQUEST", f"--from-file {from_file}: {exc.strerror}"
            ) from exc
        for raw in text.splitlines():
            words = re.findall(r"[A-Za-z_.][\w.]*", raw.split("#", 1)[0])
            if len(words) == 1:
                pairs.append((words[0], to or ""))
            elif len(words) == 2:
                pairs.append((words[0], words[1]))
            elif len(words) >= 3:
                pairs.append((f"{words[0]}.{words[1]}", words[2]))
    if from_class:
        members = sorted((n for n in graph.nodes if n.kind == "method" and n.name.startswith(f"{from_class}.")
                          and (rel is None or n.path == rel)), key=lambda n: (n.path, _int(n.metadata.get("line"))))  # fmt: skip
        if not members:
            raise shapes._error(
                "INVALID_REQUEST", f"--from-class {from_class}: no class of that name with methods"
            )
        pairs += [(n.name, to or "") for n in members]
    if not pairs:
        raise shapes._error(
            "INVALID_REQUEST", "give --from A,B,C, --from-file FILE or --from-class CLASS"
        )
    if any(not want for _, want in pairs):
        raise shapes._error(
            "INVALID_REQUEST", "give --to CALL (or name the call on each line of --from-file)"
        )
    for _, want in pairs:
        if not all(p.isidentifier() for p in want.removeprefix(".").split(".")):
            raise shapes._error(
                "INVALID_REQUEST", f"{want!r} isn't a call name: try save, os.replace or .unlink"
            )
    return list(dict.fromkeys(pairs))


def calls(root: Path, to: str | None = None, *, names: list[str] | None = None, from_file: str | None = None,
          from_class: str | None = None, path: str | None = None) -> dict[str, Any]:  # fmt: skip
    """``context calls --from A,B --to X`` (or ``--from-file F``, ``--from-class C``): for each function, whether its
    body calls X (a call on some paths only, in a lambda, a comprehension or a nested def still counts), with the
    lines; bounded. A file may pair each function with its own call."""
    from ananke.plexus.context import _inside, _int, _matches, fresh_graph

    root = root.resolve()
    rel = _inside(root, path) if path else None
    graph = fresh_graph(root)
    pairs = _asked(root, graph, to, names, from_file, from_class, rel)
    classes = _Classes(root, graph)
    one = len({w for _, w in pairs}) == 1
    yes: list[str] = []
    no: list[str] = []
    missing: list[str] = []
    paths: list[str] = []
    for name, want in pairs[:MAX_FROM]:
        try:
            found = [n for n in _matches(graph, name, rel) if n.kind in ("function", "method")]
        except Exception:  # a malformed name is reported as not found, the table goes on
            found = []
        if not found:
            missing.append(name if one else f"{name} -> {want}")
            continue
        for n in found[:MAX_TARGETS]:
            tree = lookup._tree(root, n.path)
            fn = _def_at(tree, n.name.rsplit(".", 1)[-1], _int(n.metadata.get("line")))
            if fn is None or tree is None:
                missing.append(f"{name} ({n.path}: not parsed)")
                continue
            aliases = lookup._aliases(tree, n.path)
            owner = n.name.rsplit(".", 1)[0].rsplit(".", 1)[-1] if n.kind == "method" else None
            bound = _receivers(fn, owner, classes.methods)
            seen: dict[int, str] = {}
            why: list[str] = []
            for c in ast.walk(fn):
                if not isinstance(c, ast.Call):
                    continue
                by_name = _matches_callee(c, want, aliases)
                if not by_name and not _on_instance(c, want, classes):
                    continue
                kind, reason = _checked(c, want, bound, aliases, classes)
                if (
                    not by_name and kind != "yes"
                ):  # obj.method for Class.method: only a resolved receiver
                    continue
                if kind == "no":
                    why.append(f".{want.rpartition('.')[2]}() at line {c.lineno} is on {reason}")
                elif seen.get(c.lineno) != "yes":
                    seen[c.lineno] = kind
            hits = sorted(seen)
            label = (n.name if len(found) > 1 or not name.endswith(n.name) else name) + (
                "" if one else f" -> {want}"
            )
            label += f"  {n.path}:{fn.lineno}"
            if hits:
                more = f" (+{len(hits) - 3} more)" if len(hits) > 3 else ""
                guessed = [h for h in hits if seen[h] == "name"]
                mark = ("  by name (receiver not resolved)" if len(guessed) == len(hits) else
                        f"  (line {', '.join(map(str, guessed[:3]))} by name: receiver not resolved)" if guessed else "")  # fmt: skip
                yes.append(
                    f"yes  {label}  calls it at line {', '.join(map(str, hits[:3]))}{more}{mark}"
                )
                paths.append(n.path)
            else:
                no.append(f"no   {label}" + (f"  ({why[0]}" + (f"; +{len(why) - 1} more" if len(why) > 1 else "") + ")"
                                             if why else ""))  # fmt: skip
    what = f"calls of {pairs[0][1]}" if one else "each its own call"
    head = (f"{shapes._s(len(pairs), 'function')} asked, {what} (by the callee's name, import aliases followed; "
            "a method's receiver checked where the function binds it: self, a typed parameter, a construction): "
            f"{len(yes)} yes, {len(no)} no, {len(missing)} not found")  # fmt: skip
    lines = [head, *shapes._rows(no + yes, MAX_ROWS)]
    if len(pairs) > MAX_FROM:
        lines.append(
            f"... and {len(pairs) - MAX_FROM} more asked, not checked (at most {MAX_FROM})"
        )
    if missing:
        lines += [f"not found in the graph ({len(missing)}):", *shapes._rows(missing)]
    return shapes._done(root, lines, paths[:MAX_ROWS], {"found": bool(yes or no), "yes": len(yes), "no": len(no),
                                                         "missing": len(missing)})  # fmt: skip


def _on_instance(call: ast.Call, want: str, classes: _Classes) -> bool:
    """A candidate whose receiver decides: ``Class.method`` asked and the call is ``something.method(...)``, or a
    bare name asked and the call is ``C(...).name(...)`` (no written name to match)."""
    owner, _, method = want.rpartition(".")
    if want.startswith(".") or not isinstance(call.func, ast.Attribute) or call.func.attr != method:
        return False
    return (
        owner.rsplit(".", 1)[-1] in classes.methods
        if owner
        else isinstance(call.func.value, ast.Call)
    )


# ── methods called on instances of a library class ──────────────────────────────────────────────────────────────


def instance_calls(root: Path, made: list[tuple[str, int, str]], limit: int = 12) -> list[str]:
    """For construction sites ``(path, line, name as written)`` of a class from outside the project: the methods
    called on what each one makes, where the source binds the receiver to it (a local name in the same function,
    ``self.attr`` in the same class, or a call straight on the construction). Other receivers are not followed."""
    rows: list[str] = []
    wanted: dict[str, set[tuple[int, str]]] = {}
    for rel, line, written in made:
        wanted.setdefault(rel, set()).add((line, written))
    for rel, marks in sorted(wanted.items()):
        for _, tree, where in lookup._trees(root, rel):
            nodes = list(lookup.walk_named(tree))
            parents = {id(c): p for c, _, _, p in nodes}
            info = {id(n): (s, c) for n, s, c, _ in nodes}
            site = _Site(
                rel,
                0,
                "",
                ast.Call(func=ast.Name(id=""), args=[], keywords=[]),
                parents,
                tree,
                where,
            )
            for node, symbol, cls, parent in nodes:
                if (
                    not isinstance(node, ast.Call)
                    or (site.disk(node.lineno), lookup._chain(node.func)) not in marks
                ):
                    continue
                site.call = node
                at = f"{rel}:{site.disk(node.lineno)} {symbol or '(module level)'}"
                if isinstance(parent, ast.Attribute) and isinstance(
                    parents.get(id(parent)), ast.Call
                ):
                    rows.append(f"{at}  .{parent.attr}() on {shapes._one(node)} directly")
                    continue
                if not (
                    isinstance(parent, ast.Assign)
                    and parent.value is node
                    and len(parent.targets) == 1
                ):
                    continue
                bound = lookup._chain(parent.targets[0]) or ""
                holder: ast.AST = site.scope or tree
                if bound.startswith("self.") and cls:
                    holder = next(
                        (
                            p
                            for p in ast.walk(tree)
                            if isinstance(p, ast.ClassDef) and p.name == cls
                        ),
                        holder,
                    )
                elif "." in bound or not bound:
                    continue
                for use in ast.walk(holder):
                    if (isinstance(use, ast.Call) and isinstance(use.func, ast.Attribute)
                            and lookup._chain(use.func.value) == bound):  # fmt: skip
                        sym = info.get(id(use), (symbol, ""))[0] or "(module level)"
                        rows.append(f"{rel}:{site.disk(use.lineno)} {sym}  .{use.func.attr}() on {bound} "
                                    f"(made at line {site.disk(node.lineno)})")  # fmt: skip
    rows = sorted(dict.fromkeys(rows), key=shapes._place)
    return rows[:limit] + ([f"... and {len(rows) - limit} more"] if len(rows) > limit else [])
