"""``ananke context flow`` and ``ananke context calls``: one hop of value flow at a function's resolved call sites,
and a bounded yes/no table of which functions call a name.

Read from the source at question time (like ``params``), so it is always current and works at ``--rev``; only the
writers ``context table`` finds through a parameter are kept, under the state of the sources (:func:`param_writers`). A call site is resolved when the graph links it to the function (a call edge) or the source binds the
callee to it (its own module, an import, an import alias, ``self``/the class for a method); a nested function's
sites are the calls by its name inside the function that defines it. Anything dynamic (``*args``, ``**kwargs``,
a name the scope does not bind) is listed as "cannot tell", never guessed. One hop per call; ``--depth`` (at most
3) follows parameters and returns again, with a bound on the rows printed.
"""

from __future__ import annotations

import ast
import builtins
import hashlib
import re
from dataclasses import dataclass
from functools import cached_property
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


def _sites(root: Path, graph: Any, t: _Target, edges_only: bool = False) -> list[_Site]:
    """Every resolved call of ``t``, one row per call (a caller calling it twice has two); ``edges_only``: the
    graph's call edges alone, without the receivers the source binds."""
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
        for s in (
            ()
            if edges_only
            else lookup.attribute_sites(
                root, t.name if t.method else short, graph, defined=[t.path]
            )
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


def flow(root: Path, name: str, *, returns: bool = False, depth: int = 1, path: str | None = None,
         forward: bool = False, tables: bool = False, check: str | None = None) -> dict[str, Any]:  # fmt: skip
    """``context flow F.P [--depth N]``: where the value passed as parameter P of F comes from at each resolved call
    site. ``context flow F --returns [--depth N]``: what each resolved caller does with F's result.
    ``context flow F.P --forward [--depth N] [--tables] [--check C]``: the functions P's value is passed on to."""
    from ananke.plexus.context import _inside, fresh_graph

    root = root.resolve()
    if not 1 <= depth <= MAX_DEPTH:
        raise shapes._error("INVALID_REQUEST", f"--depth {depth}: give 1 to {MAX_DEPTH}")
    parts = name.split(".")
    if not all(p.isidentifier() for p in parts) or (not returns and len(parts) < 2):
        raise shapes._error("INVALID_REQUEST", f"{name!r}: give FUNCTION.PARAM (prepare.amount), or FUNCTION "
                            "--returns (prepare --returns)")  # fmt: skip
    if ((tables or check) and not forward) or (forward and returns):
        raise shapes._error("INVALID_REQUEST", "--tables and --check go with --forward; --forward and --returns "
                            "are two questions: ask one")  # fmt: skip
    if check is not None and not all(p.isidentifier() for p in check.removeprefix(".").split(".")):
        raise shapes._error(
            "INVALID_REQUEST", f"--check {check!r} isn't a call name: try save or Store.save"
        )
    rel = _inside(root, path) if path else None
    graph = fresh_graph(root)
    if forward:
        return _forward(root, graph, name, rel, depth, tables, check)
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


# ── where a parameter's value goes (--forward) ────────────────────────────────────────────────────────────────


def _passes(expr: ast.expr, names: dict[str, str]) -> str | None:
    """ "as is" for a followed name passed unchanged, "derived" for an expression built from one, else None."""
    if isinstance(expr, ast.Name) and expr.id in names:
        return names[expr.id]
    if isinstance(expr, ast.Attribute) and (_self_attr(expr) or "") in names:
        return names[_self_attr(expr) or ""]
    used = {n.id for n in ast.walk(expr) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load)}
    used |= {a for n in ast.walk(expr) if isinstance(n, ast.Attribute) and (a := _self_attr(n))}
    return "derived" if used & names.keys() else None


def _self_attr(node: ast.AST) -> str | None:
    """``self.X`` (a value stored on the instance) as the key ``self.X``, else None."""
    if (
        isinstance(node, ast.Attribute)
        and isinstance(node.value, ast.Name)
        and node.value.id == "self"
    ):
        return f"self.{node.attr}"
    return None


def _on_self(fn: _Def) -> bool:
    """A method whose first parameter is named ``self`` (the only spelling followed through stored values)."""
    first = (*fn.args.posonlyargs, *fn.args.args)[:1]
    return bool(first) and first[0].arg == "self"


def _self_sets(fn: _Def) -> list[tuple[int, ast.expr, ast.expr | None]]:
    """(line, ``self.X``, value) of each assignment to an attribute of ``self``, in line order (the value of an
    augmented or unpacked one is None: it is set there, to something this does not follow)."""
    out: list[tuple[int, ast.expr, ast.expr | None]] = []
    for a in ast.walk(fn):
        if isinstance(a, (ast.Assign, ast.AnnAssign, ast.AugAssign)) and a.value is not None:
            for target in a.targets if isinstance(a, ast.Assign) else [a.target]:
                for el in target.elts if isinstance(target, ast.Tuple) else [target]:
                    if _self_attr(el):
                        whole = el is target and not isinstance(a, ast.AugAssign)
                        out.append((a.lineno, el, a.value if whole else None))
    return sorted(out, key=lambda x: x[0])


@dataclass
class _Kin:
    """The classes that share an instance with a storing method. ``methods``: (path, class, how the class is related,
    definition, whether it runs on an instance the value is stored on)."""

    methods: list[tuple[str, str, str, _Def, bool]]
    related: bool
    limits: list[str]


MAX_SUBCLASSES = 50  # the most subclasses one stored value is followed into, nearest first


def _kin(root: Path, family: Any, t: _Target, owner: str, body: list[_Def]) -> _Kin:
    """The class ``owner`` of the storing method ``t``, then every class on the method order of it and of each subclass
    on whose instances ``t`` runs (``inheritance._Family``: the graph's resolved bases, C3 order)."""
    from ananke.plexus.inheritance import _EXT, _by_name

    mine = f"class:{t.path}:{owner}"
    own = [(t.path, owner, "", m, True) for m in body]
    if mine not in family.classes:
        return _Kin(own, False, [f"{owner} is not a class of its own in the graph (nested, or made in a function): its "
                                 "subclasses and bases are not followed"])  # fmt: skip
    below = [k for k, _ in family.descendants(mine)]
    limits: list[str] = []
    open_bases: dict[str, None] = {}
    replaced: dict[str, None] = {}
    orders: list[list[str]] = []
    for key in [mine, *below[:MAX_SUBCLASSES]]:
        order = family.mro(key)
        if order is None:
            limits.append(f"cannot tell: the bases of {family.name(key)} ({family.where(key)}) give no consistent "
                          "method order: its instances are not followed")  # fmt: skip
            continue
        for k in order:
            open_bases.update({f"{family.name(b)}, a base of {family.name(k)} ({family.where(k)})": None
                               for b, _ in (family.bases(k) if not k.startswith(_EXT) else ())
                               if b.startswith(_EXT) and b != f"{_EXT}object"})  # fmt: skip
        ran = family.runs(order, t.fn.name)
        if key == mine or mine in ran:
            orders.append(order)
        elif ran:
            replaced.setdefault(family.at(ran[0], t.fn.name))
    rows: dict[tuple[str, int], tuple[str, str, str, _Def, bool]] = {}
    bases = set(family.mro(mine) or ())
    for order in orders:
        for k in (k for k in order if k != mine and not k.startswith(_EXT)):
            how = (f"base of {owner}" if k in bases else f"subclass of {owner}" if k in below
                   else f"beside {owner} among the bases of {family.name(order[0])}")  # fmt: skip
            for m in family.defs(k):
                at = (family.classes[k].path, m.lineno)
                if at not in rows or not rows[at][4]:
                    rows[at] = (
                        at[0],
                        family.name(k),
                        f" ({how})",
                        m,
                        k in family.runs(order, m.name),
                    )
    namesakes = [k for k, n in family.classes.items() if n.name == owner]
    loose = _by_name(root, family, owner, {s for k in namesakes for s in family.subs.get(k, ())})
    groups: list[tuple[str, list[str]]] = [
        ("cannot tell: not a class in the graph, so what it reads, sets or replaces is not followed: ", [*open_bases]),
        (f"not stored on instances of a subclass whose method replaces {t.name} without calling it: ", [*replaced]),
        (f"cannot tell: a base written {owner} that the graph does not resolve, so the class is not followed: ",
         [f"{qual} ({rel}:{line})" for qual, rel, line, _ in loose]),
    ]  # fmt: skip
    limits += [text + "; ".join(items[:3]) + (f" (+{len(items) - 3} more)" if len(items) > 3 else "")
               for text, items in groups if items]  # fmt: skip
    if len(below) > MAX_SUBCLASSES:
        limits.append(f"{len(below) - MAX_SUBCLASSES} more subclasses of {owner} are not read")
    return _Kin(own + list(rows.values()), bool(below) or len(bases) > 1, limits)


def _followed(fn: _Def, start: dict[str, str]) -> dict[str, str]:
    """The parameters reached and the local names bound from their value (``n = p.strip()``, ``for x in p``)."""
    names = dict(start)
    for _ in range(3):  # a name bound from a name bound from the value, a few rounds deep
        for node in ast.walk(fn):
            how: str | None = None
            targets: list[ast.expr] = []
            if isinstance(node, (ast.Assign, ast.AnnAssign)) and node.value is not None:
                how = _passes(node.value, names)
                targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            elif isinstance(node, (ast.For, ast.AsyncFor)) and _passes(node.iter, names):
                how, targets = "derived", [node.target]
            for t in targets if how else ():
                for n in (n for n in ast.walk(t) if isinstance(n, ast.Name) and n.id not in names):
                    names[n.id] = how if isinstance(t, ast.Name) else "derived"  # type: ignore[assignment]
    return names


class _Walk:
    """One forward walk: the graph's call edges by caller, the classes, the table facts and the check asked."""

    def __init__(self, root: Path, graph: Any, tables: bool, check: str | None) -> None:
        from ananke.plexus.questions import table_writes

        self.root, self.check = root, check
        self.by_id = {n.node_id: n for n in graph.nodes}
        self.named = {(n.path, n.name): n for n in graph.nodes if n.kind in ("function", "method")}
        self.shorts = {n.name.rsplit(".", 1)[-1] for n in self.named.values()}
        self.out: dict[str, list[tuple[int, Any]]] = {}
        for e in graph.edges:
            line = e.source_location.rpartition(":")[2]
            if e.kind == "calls" and line.isdigit() and e.target in self.by_id:
                self.out.setdefault(e.source, []).append((int(line), self.by_id[e.target]))
        self.classes = _Classes(root, graph)
        self.writes = table_writes(root) if tables else None
        self.graph = graph
        self.seen: set[tuple[str, str]] = set()
        self.chains: dict[str, dict[int, set[str]]] = {}
        self.stored: set[tuple[str, str]] = set()
        self.memo: list[Any] = []  # the facts index, loaded once for the walk when a value needs it

    def order(self, key: _Key) -> list[_Key]:
        """The class and the classes it inherits from, in method resolution order where the graph gives one."""
        every = self.classes.above(key)
        cid = f"class:{key[0]}:{key[1]}"
        if len(every) < 2 or cid not in self.family.classes:
            return sorted(every, key=lambda k: (k != key, k))
        order = [
            self.family.classes[k] for k in self.family.mro(cid) or () if k in self.family.classes
        ]
        return [(n.path, n.name) for n in order] or sorted(every, key=lambda k: (k != key, k))

    @cached_property
    def family(self) -> Any:
        from ananke.plexus.inheritance import _Family

        return _Family(self.root, self.graph)

    def target(self, n: Any) -> _Target | None:
        fn = _def_at(lookup._tree(self.root, n.path), n.name.rsplit(".", 1)[-1], _line(n))
        return (
            _Target(n.name, n.path, fn, n.kind == "method", n.node_id) if fn is not None else None
        )

    def facts(self, t: _Target) -> str:
        text = ""
        if self.writes is not None:
            written = self.writes.get((t.path, t.name), [])
            parts = [
                ", ".join(written[:5])
                + (f" (+{len(written) - 5} more)" if len(written) > 5 else "")
            ]
            parts = (parts if written else []) + _param_tables(
                self.root, self.graph, t, memo=self.memo
            )
            text += f"  writes {'; '.join(parts)}" if parts else "  writes no table"
        if self.check:
            seen, why = _scan(self.root, t.path, t.name, t.method, t.fn, self.check, self.classes)
            mark = _mark(seen).strip()
            lines = f"line {', '.join(map(str, sorted(seen)[:3]))}" + (
                " (+more)" if len(seen) > 3 else ""
            )
            verdict = ("no" + (f" ({why[0]})" if why else "") if not seen else mark if mark.startswith("by name")
                       else f"yes ({lines}{'; ' + mark.strip('()') if mark else ''})")  # fmt: skip
            text += f"  calls {self.check}: {verdict}"
        return text

    def callee(self, t: _Target, call: ast.Call) -> tuple[_Target | None, str, str]:
        """(the function a call reaches, how its receiver was resolved, why not when it is not resolved)."""
        chain = lookup._chain(call.func) or ""
        func = call.func
        short = (
            func.attr
            if isinstance(func, ast.Attribute)
            else func.id
            if isinstance(func, ast.Name)
            else ""
        )
        written = chain or shapes._one(func)
        hits = [n for line, n in self.out.get(t.node_id, []) if short and line == call.lineno
                and n.name.rsplit(".", 1)[-1] == short]  # fmt: skip
        if not hits and chain:
            # the graph keeps one call edge per caller and callee, on its first line: a later call written the same
            # way in the same function reaches the same function
            lines = self.chains.get(t.node_id)
            if lines is None:
                lines = self.chains[t.node_id] = {}
                for c in (c for c in ast.walk(t.fn) if isinstance(c, ast.Call)):
                    lines.setdefault(c.lineno, set()).add(lookup._chain(c.func) or "")
            hits = list({n.node_id: n for line, n in self.out.get(t.node_id, [])
                         if n.name.rsplit(".", 1)[-1] == short and chain in lines.get(line, ())}.values())  # fmt: skip
        via = ""
        if not hits and isinstance(
            call.func, ast.Attribute
        ):  # a method on a receiver the source binds
            tree = lookup._tree(self.root, t.path)
            owner = t.name.rsplit(".", 1)[0].rsplit(".", 1)[-1] if t.method else None
            bound = _receivers(t.fn, owner, self.classes.methods)
            got = _receiver(
                call, bound, lookup._aliases(tree, t.path) if tree else {}, self.classes, t.path
            )
            if isinstance(got, list) and len(got) > 1:
                return None, "", f"{written}(...): {_two(got[0][1], len(got))}"
            for key in self.order(got[0]) if isinstance(got, list) else ():
                n = self.named.get((key[0], f"{key[1]}.{short}"))
                if n is not None:
                    hits, via = [n], f" on {shapes._one(call.func.value)}: {got[0][1]}"  # type: ignore[index]
                    break
        if len(hits) > 1:
            return (
                None,
                "",
                f"{written}(...): {len(hits)} functions of that name on line {call.lineno}",
            )
        if hits and hits[0].kind == "class":
            init = self.named.get((hits[0].path, f"{hits[0].name}.__init__"))
            if init is None:
                return (
                    None,
                    "",
                    f"{written}(...): makes {hits[0].name}, which has no __init__ here (not followed)",
                )
            hits = [init]
        if hits:
            got_t = self.target(hits[0])
            return got_t, via, "" if got_t else f"{written}(...): not parsed"
        if not short:
            return None, "", f"{written}(...): a call through an expression"
        if isinstance(func, ast.Attribute) and isinstance(
            func.value,
            (ast.Constant, ast.JoinedStr, *_COMPS, ast.List, ast.Dict, ast.Set, ast.Tuple),
        ):
            return None, "", ""  # a str, list or dict method  # fmt: skip
        return (
            None,
            "",
            "not resolved" if short in self.shorts or not chain else "",
        )

    def stores(self, t: _Target, names: dict[str, str], depth: int, indent: str) -> list[str]:
        """Where a value method ``t`` stores on ``self`` is read: the other methods that read ``self.X`` of its class,
        its subclasses and the bases they share an instance with, and the calls they hand it to (one stored hop; code
        outside these classes is not followed, and a base the graph does not resolve is named)."""
        owner = t.name.rsplit(".", 1)[0]
        found = [(ln, value, key, how) for ln, target, value in _self_sets(t.fn)
                 if value and (key := _self_attr(target)) and (t.path, f"{owner}.{key}") not in self.stored
                 and (how := _passes(value, names))]  # fmt: skip
        tree = lookup._tree(self.root, t.path) if found and _on_self(t.fn) else None
        cls = next((c for c in ast.walk(tree) if isinstance(c, ast.ClassDef) and any(
            isinstance(m, _DEFS) and (m.name, m.lineno) == (t.fn.name, t.fn.lineno) for m in c.body)),
            None) if tree else None  # fmt: skip
        if cls is None:
            return []
        kin = _kin(self.root, self.family, t, owner, [m for m in cls.body if isinstance(m, _DEFS)])
        out: list[str] = []
        for line, value, key, how in found:
            self.stored.add((t.path, f"{owner}.{key}"))
            sets = [(path, ln, f"{name}.{m.name}") for path, name, _, m, runs in kin.methods if runs
                    for ln, target, _ in _self_sets(m) if _self_attr(target) == key]  # fmt: skip
            also = [f"{'line ' if path == t.path else path + ':'}{ln} ({where})" for path, ln, where in sets
                    if (path, ln) != (t.path, line)]  # fmt: skip
            head = f"{indent}stored as {key} (line {line}" + (
                f", derived: {shapes._one(value)})" if how != "as is" else ")"
            )
            head += (f"; also set at {', '.join(also[:3])}" + (" (+more)" if len(also) > 3 else "")
                     + ", so a reader may get that value") if also else ""  # fmt: skip
            readers = [r for r in kin.methods if (r[0], r[3].lineno) != (t.path, t.fn.lineno) and r[4] and _on_self(r[3])
                       and any(isinstance(n, ast.Attribute) and isinstance(n.ctx, ast.Load) and _self_attr(n) == key
                               for n in ast.walk(r[3]))]  # fmt: skip
            own = sum(not r[2] for r in readers)
            by = [f"{shapes._s(own, 'other method')} of {cls.name}"] if own else []
            if len(readers) > own:
                by.append(f"{shapes._s(len(readers) - own, 'method')} of its subclasses or bases")
            if not by:
                related = " or of its subclasses or bases" if kin.related else ""
                out.append(f"{head}; not read by another method of {cls.name}{related}")
                continue
            out.append(f"{head}; read by {' and '.join(by)}:")
            for path, name, how_related, m, _ in readers[:MAX_USES]:
                n = self.named.get((path, f"{name}.{m.name}"))
                reader = self.target(n) if n is not None else None
                sub = (
                    self.rows(reader, {key: "as is"}, depth, indent + "    ", store=False)
                    if reader
                    else []
                )
                out.append(f"{indent}  {path}:{m.lineno} {name}.{m.name}  reads {key}{how_related}"
                           + ("" if sub else "; not passed to any call" if reader else " (not in the graph)"))  # fmt: skip
                out += sub
            if len(readers) > MAX_USES:
                out.append(f"{indent}  ... and {len(readers) - MAX_USES} more methods read {key}")
        out += [f"{indent}({limit})" for limit in kin.limits]
        miss = (
            "; record a miss for one that cannot be told"
            if any("cannot tell" in x for x in kin.limits)
            else ""
        )
        out.append(f"{indent}(code outside {cls.name}{' and these classes' if kin.related else ''} is not followed: "
                   f"ananke context attribute {found[0][2].removeprefix('self.')} --class {cls.name}{miss})")  # fmt: skip
        return out

    def rows(
        self, t: _Target, start: dict[str, str], depth: int, indent: str, store: bool = True
    ) -> list[str]:
        """One row per function a call hands the value to (its parameters that get it), then that function's own."""
        names = _followed(t.fn, start)
        out: list[str] = []
        loose: dict[str, dict[str, list[int]]] = {"outside the project, not followed": {},
                                                  "cannot tell, not resolved": {}}  # fmt: skip
        for call in sorted((c for c in ast.walk(t.fn) if isinstance(c, ast.Call)),
                           key=lambda c: (c.lineno, c.col_offset)):  # fmt: skip
            given: list[tuple[int | None, str | None, ast.expr]] = [
                (i, None, a) for i, a in enumerate(call.args)
            ]
            given += [(None, k.arg, k.value) for k in call.keywords if k.arg is not None]
            reached = [(i, k, e, h) for i, k, e in given
                       if (h := _passes(e.value if isinstance(e, ast.Starred) else e, names))]  # fmt: skip
            spreads = [k.value for k in call.keywords if k.arg is None and _passes(k.value, names)]
            if not reached and not spreads:
                continue
            at = f"line {call.lineno}"
            callee, via, why = self.callee(t, call)
            if callee is None and why in ("", "not resolved"):
                group = loose[
                    "cannot tell, not resolved" if why else "outside the project, not followed"
                ]
                group.setdefault(lookup._chain(call.func) or shapes._one(call.func), []).append(
                    call.lineno
                )
                continue
            if callee is None:
                out.append(f"{indent}{at}: cannot tell: {why}")
                continue
            head = f"{indent}{callee.path}:{callee.fn.lineno} {callee.name}"
            star = next((j for j, x in enumerate(call.args) if isinstance(x, ast.Starred)), None)
            got: dict[str, tuple[str, str]] = {}
            for index, key, expr, how in reached:
                if isinstance(expr, ast.Starred) or (
                    key is None and star is not None and star <= (index or 0)
                ):
                    inside = (
                        shapes._one(expr)
                        if isinstance(expr, ast.Starred)
                        else "*" + shapes._one(expr)
                    )
                    out.append(f"{indent}{at}: cannot tell: {callee.name} gets it inside {inside}")
                    continue
                param = _parameter(callee, call, index, key)
                if param.startswith("cannot tell"):
                    out.append(f"{head}  {param} ({at})")
                    continue
                bound = (
                    _bindings(t.fn, expr.id)
                    if isinstance(expr, ast.Name) and expr.id not in start
                    else []
                )
                got[param] = (how, "as is" if how == "as is" else f"derived: {shapes._one(expr)}"
                              + (f" ({bound[0][1]}, line {bound[0][0]})" if bound else ""))  # fmt: skip
            out += [
                f"{indent}{at}: cannot tell: spread as **{shapes._one(v)} into {callee.name}"
                for v in spreads
            ]
            if not got:
                continue
            marks = "; ".join(m if len(got) == 1 else f"{p} {m}" for p, (_, m) in got.items())
            row = f"{head}({', '.join(got)})  {marks} at {at}{via}"
            if (callee.path, callee.name) in self.seen:
                out.append(f"{row}  (listed above)")
                continue
            self.seen.add((callee.path, callee.name))
            out.append(row + self.facts(callee))
            if depth > 1:
                out += self.rows(callee, dict.fromkeys(got, "as is"), depth - 1, indent + "  ")
        for label, group in loose.items():
            if group:
                named = [f"{n} (line{'s' if len(ls) > 1 else ''} {', '.join(map(str, ls[:3]))}"
                         f"{', ...' if len(ls) > 3 else ''})" for n, ls in group.items()]  # fmt: skip
                out.append(f"{indent}{label}: {', '.join(named[:5])}"
                           + (f" (+{len(named) - 5} more)" if len(named) > 5 else ""))  # fmt: skip
        if store and t.method:
            out += self.stores(t, names, depth, indent)
        return out


def _line(n: Any) -> int:
    from ananke.plexus.context import _int

    return _int(n.metadata.get("line"))


def _parameter(t: _Target, call: ast.Call, index: int | None, key: str | None) -> str:
    """The parameter of ``t`` a call's argument lands in, or "cannot tell: why"."""
    a = t.fn.args
    names = [x.arg for x in (*a.posonlyargs, *a.args, *a.kwonlyargs)]
    if key is not None:
        return key if key in names else f"cannot tell: collected by **{a.kwarg.arg}" if a.kwarg else \
            f"cannot tell: {key}= is not one of its parameters"  # fmt: skip
    positional = [x.arg for x in (*a.posonlyargs, *a.args)]
    decorators = {lookup._chain(d) for d in t.fn.decorator_list}
    cls = t.name.split(".")[0] if t.method else ""
    explicit = isinstance(call.func, ast.Attribute) and lookup._chain(call.func.value) == cls
    implicit = t.fn.name == "__init__" or not (explicit and "classmethod" not in decorators)
    drop = 1 if t.method and "staticmethod" not in decorators and implicit else 0
    pos = (index or 0) + drop
    if pos < len(positional):
        return positional[pos]
    return (
        f"cannot tell: collected by *{a.vararg.arg}"
        if a.vararg
        else "cannot tell: more arguments than parameters"
    )


def _forward(root: Path, graph: Any, name: str, rel: str | None, depth: int, tables: bool,
             check: str | None) -> dict[str, Any]:  # fmt: skip
    func, _, param = name.rpartition(".")
    walk = _Walk(root, graph, tables, check)
    lines = [f"where {param} of {func} goes: the functions it is passed to, at each resolved call (forward, "
             f"{'one hop' if depth == 1 else f'--depth {depth}'}; derived = changed on the way):"]  # fmt: skip
    targets = _targets(root, graph, func, rel)
    rows: list[str] = []
    for t in targets[:MAX_TARGETS]:
        if _position(t, param) is None:
            rows.append(f"{t.path}:{t.fn.lineno} {t.name}: {param} is not one of its parameters")
            continue
        walk.seen.add((t.path, t.name))
        rows.append(f"{t.path}:{t.fn.lineno} {t.name}({param})  start{walk.facts(t)}")
        rows += walk.rows(t, {param: "as is"}, depth, "  ") or [
            f"  {param} is not passed to any call in {t.name}"
        ]
    if not targets:
        rows.append(
            f"no function or method named {func} in the graph (record a miss if it is made at run time)"
        )
    elif len(targets) > MAX_TARGETS:
        rows.append(
            f"... and {len(targets) - MAX_TARGETS} more definitions named {func} (narrow with --path)"
        )
    lines += shapes._rows(rows, MAX_ROWS)
    lines.append("(calls through getattr, a dict of functions or an object of unknown type are not resolved: "
                 "\"cannot tell\" rows name them)")  # fmt: skip
    paths = sorted(
        {r.strip().split(":", 1)[0] for r in rows if r.strip().split(":", 1)[0].endswith(".py")}
    )
    return shapes._done(root, lines, paths, {"found": bool(targets), "functions": len(walk.seen)})


# ── tables named through a parameter (--tables) ───────────────────────────────────────────────────────────────

MAX_VALUES = 8
_MARK = re.compile(r"__dyn(\d+)__")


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


def _run_time_writes(fn: _Def) -> list[tuple[str, ast.expr]]:
    """(table name with a marker, the run-time part that names it) for each SQL write whose table is built at run
    time; a table name that the string spells out is in the facts already and is not repeated here."""
    from ananke.plexus.intel import data_model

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
            marks = _MARK.findall(ref.name)
            if ref.access == "write" and len(marks) == 1:
                out.append((ref.name, parts[int(marks[0])]))
    return out


def _bound(root: Path, rel: str, tree: ast.Module | None, scope: ast.AST | None, name: str,
           memo: list[Any] | None = None) -> ast.expr | None:  # fmt: skip
    """The expression ``name`` is bound to once: in the scope, at module level, or as a constant imported into the
    file (through the facts' imports). None when it is bound more than once or cannot be told. ``memo`` keeps the
    facts index loaded once for a whole question."""
    from ananke.plexus import questions as q

    for holder in (scope, tree):
        nodes = (
            (holder.body if isinstance(holder, ast.Module) else ast.walk(holder)) if holder else ()
        )
        found = [n.value for n in nodes if isinstance(n, (ast.Assign, ast.AnnAssign)) and n.value is not None
                 and _named(n.targets[0] if isinstance(n, ast.Assign) else n.target, name)]  # fmt: skip
        if found:
            return found[0] if len(found) == 1 else None
    memo = [] if memo is None else memo
    if not memo:
        memo.append(q._index(root))
    index = memo[0]
    facts = index.files.get(rel)
    mods = q._imported_from(facts, rel).get(name, set()) if facts else set()
    defs = [d for d in q._all_defs(index).get(name, [])
            if any(q._names_module(m, q._module_of(d.path)) for m in mods)]  # fmt: skip
    other = lookup._tree(root, defs[0].path) if len(defs) == 1 else None
    return next((n.value for n in (other.body if other else ()) if isinstance(n, (ast.Assign, ast.AnnAssign))
                 and n.lineno == defs[0].constant.line), None)  # fmt: skip


def _named(target: ast.expr, name: str) -> bool:
    return isinstance(target, ast.Name) and target.id == name


def _eval(node: ast.expr | None) -> Any:
    try:
        return ast.literal_eval(node) if node is not None else None
    except (ValueError, TypeError, SyntaxError, MemoryError, RecursionError):
        return None


def _members(node: ast.expr | None, part: str, at: int | None) -> list[Any] | None:
    """What a loop over a literal collection gives: a dict's keys or values (``part``), a list's items, or item
    ``at`` of each pair. None when one of them is not a literal."""
    if isinstance(node, ast.Dict) and None not in node.keys:
        elts = node.values if part == "values" or (part == "items" and at == 1) else node.keys
        at = None if part == "items" else at
    elif isinstance(node, (ast.List, ast.Tuple, ast.Set)) and part == "keys":
        elts = list(node.elts)
    else:
        return None
    got = [_eval(e) for e in elts]
    if at is not None:
        got = [g[at] if isinstance(g, tuple) and len(g) > at else None for g in got]
    return None if any(g is None for g in got) else got


def _values(
    root: Path, site: _Site, expr: ast.expr, memo: list[Any]
) -> tuple[list[Any] | None, str]:
    """The values a call site passes: a literal, a name bound to one, or a loop variable over a literal collection
    (``for k in D``, ``for k, v in D.items()``, ``.keys()``, ``.values()``, ``sorted(...)``). None when they cannot
    be read from the source; and the upper-case constant they come from, if any."""
    if isinstance(expr, ast.Constant) and isinstance(expr.value, (str, int)):
        return [expr.value], ""
    if not isinstance(expr, ast.Name):
        return None, ""
    scope = site.scope
    loops = [n for n in ast.walk(scope or site.tree) if isinstance(n, (ast.For, ast.AsyncFor))
             and _binds(n.target, expr.id) and n.lineno <= site.call.lineno <= (n.end_lineno or n.lineno)]  # fmt: skip
    if not loops:
        held = _eval(_bound(root, site.path, site.tree, scope, expr.id, memo))
        return [held] if isinstance(held, (str, int)) else None, ""
    loop = loops[-1]
    if isinstance(loop.target, ast.Name):
        at = None
    elif isinstance(loop.target, ast.Tuple) and all(
        isinstance(e, ast.Name) for e in loop.target.elts
    ):
        at = [e.id for e in loop.target.elts].index(expr.id)  # type: ignore[attr-defined]
    else:
        return None, ""
    it: ast.expr = loop.iter
    part = "keys"
    if isinstance(it, ast.Call) and isinstance(it.func, ast.Name) and it.func.id in ("sorted", "list", "tuple") \
            and len(it.args) == 1:  # fmt: skip
        it = it.args[0]
    if isinstance(it, ast.Call) and isinstance(it.func, ast.Attribute) and not it.args \
            and it.func.attr in ("items", "keys", "values"):  # fmt: skip
        part = it.func.attr
        it = it.func.value
    node = (
        _bound(root, site.path, site.tree, scope, it.id, memo) if isinstance(it, ast.Name) else it
    )
    return _members(node, part, at), it.id if isinstance(it, ast.Name) and it.id.isupper() else ""


def _param_tables(root: Path, graph: Any, t: _Target, into: dict[str, str] | None = None, edges_only: bool = False,
                  memo: list[Any] | None = None) -> list[str]:  # fmt: skip
    """ "(table named by parameter P: values — from N call sites; M cannot tell: where)" for each SQL write whose
    table name is built from a parameter of ``t`` (directly, or through a lookup in a literal list or dict); ``into``
    gets each table name read and its parameter; and, when some value cannot be read, the name as the statement
    writes it (``stock{...}``) if part of it is fixed."""
    params = {a.arg for a in (*t.fn.args.posonlyargs, *t.fn.args.args, *t.fn.args.kwonlyargs)}
    memo = [] if memo is None else memo
    out: list[str] = []
    for name, part in _run_time_writes(t.fn):
        expr, table = part, None
        head, _, tail = _MARK.split(name, maxsplit=1)
        fixed = f"{head}{{{shapes._one(part)}}}{tail}" if re.search("[A-Za-z]", head + tail) else ""
        partly = f"name partly fixed: {fixed}"
        if isinstance(expr, ast.Name) and expr.id not in params:
            bound = [n.value for n in ast.walk(t.fn) if isinstance(n, ast.Assign) and len(n.targets) == 1
                     and isinstance(n.targets[0], ast.Name) and n.targets[0].id == expr.id]  # fmt: skip
            expr = bound[0] if len(bound) == 1 else expr
        if isinstance(expr, ast.Subscript):
            held = expr.value
            table = _eval(_bound(root, t.path, lookup._tree(root, t.path), t.fn, held.id, memo)
                          if isinstance(held, ast.Name) else held)  # fmt: skip
            expr = expr.slice if isinstance(table, (dict, list, tuple)) else part
        if not (isinstance(expr, ast.Name) and expr.id in params):
            why = f"(table named by {shapes._one(part)}: cannot tell, not a parameter)"
            out += [why] if why not in out else []
            if into is not None and fixed:
                into[f"{head}{{...}}{tail}"] = f"{shapes._one(part)}, not a parameter; {partly}"
            continue
        found: list[str] = []
        unread: list[str] = []
        source: set[str] = set()
        sites = [s for s in _sites(root, graph, t, edges_only) if s.scope is not t.fn]
        for s in sites:
            given = [
                a for i, a in enumerate(s.call.args) if _parameter(t, s.call, i, None) == expr.id
            ]
            given += [k.value for k in s.call.keywords if k.arg == expr.id]
            got, origin = _values(root, s, given[0], memo) if len(given) == 1 else (None, "")
            if got is not None and table is not None:
                got = [table.get(v) if isinstance(table, dict) else table[v]
                       if isinstance(v, int) and -len(table) <= v < len(table) else None for v in got]  # fmt: skip
            names = [head + v + tail for v in got if isinstance(v, str)] if got else []
            if got is None or len(names) != len(got):
                unread.append(f"{s.path}:{s.line}")
                continue
            found += [n for n in names if n not in found]
            source |= {origin} - {""}
        if into is not None:
            note = f"parameter {expr.id}" + (f"; {partly}" if fixed else "")
            into.update({n: note for n in found if n not in into})
            if fixed and (unread or not sites):
                into[f"{head}{{...}}{tail}"] = note
        if not sites:
            out.append(f"(table named by parameter {expr.id}: no resolved call site)")
            continue
        hint = f": context constant {min(source)}" if len(source) == 1 else ""
        shown = ", ".join(found[:MAX_VALUES]) + (f" (+{len(found) - MAX_VALUES} more{hint})"
                                                  if len(found) > MAX_VALUES else "")  # fmt: skip

        known = len(sites) - len(unread)
        text = f"table named by parameter {expr.id}: {shown or 'no value read'}"
        text += f" — from {known} call site{'s' if known != 1 else ''}" if known else ""
        if unread:
            text += (f"{';' if known else ' —'} {len(unread)} call site{'s' if len(unread) > 1 else ''} cannot "
                     f"tell: {', '.join(unread[:3])}" + (f" (+{len(unread) - 3} more)" if len(unread) > 3 else ""))  # fmt: skip
        out += [f"({text})"] if f"({text})" not in out else []
    return out


PARAM_TABLES_FILE = "param-tables.json"


def _code_stamp() -> str:
    """Changes with the code that reads the writers (``source_state`` covers the graph package's own)."""
    here = Path(__file__).parent
    names = ("flow.py", "lookup.py", "questions.py", "intel/data_model.py")
    return hashlib.sha256(b"".join((here / n).read_bytes() for n in names)).hexdigest()[:16]


def param_writers(root: Path, index: Any, wanted: set[str]) -> list[tuple[str, str, int, str, str]]:
    """(path, symbol, line, table, what names it) of each function whose SQL names its table through a parameter that a
    caller fills with one of the wanted names; or, where no value can be read, whose partly fixed table name
    (``stock{...}``) one of them fits: that row cannot tell which table it is, and says so. The rows of every table are kept in ``.ananke/context`` under the
    source state the facts index was read at, so any changed file means they are read again; at a revision they are
    read from its blobs and kept nowhere."""
    from ananke.plexus import context

    kept_here = context.REV_TREE.get() is None
    code = _code_stamp()
    saved = context._read_cache(root, PARAM_TABLES_FILE) if kept_here else None
    rows = None
    if saved and (saved.get("source_state"), saved.get("code")) == (index.state, code):
        rows = _kept_rows(saved.get("rows"))
    if rows is None:
        rows = _all_param_writers(root, index)
        # an edit made while they were read must not be kept under the state before it
        if kept_here and context.source_state(root) == index.state:
            body = {"source_state": index.state, "code": code, "rows": rows}
            context._write_cache(root, PARAM_TABLES_FILE, body)
    sure = [r for r in rows if r[3].lower() in wanted]
    doubt = "  (cannot tell: the rest of the name is set at run time)"
    return sure + [(*r[:4], r[4] + doubt) for r in rows if "{...}" in r[3] and _fits(r[3], wanted)]


def _fits(partly: str, wanted: set[str]) -> bool:
    """Whether a wanted name has the fixed part of ``stock{...}`` (three characters at least: less fits too much)."""
    head, _, tail = partly.lower().partition("{...}")
    return len(head + tail) > 2 and any(
        len(w) >= len(head + tail) and w.startswith(head) and w.endswith(tail) for w in wanted
    )


def _kept_rows(raw: Any) -> list[tuple[str, str, int, str, str]] | None:
    """The kept rows, or None when the file does not hold such rows (then they are read again)."""
    kinds = [str, str, int, str, str]
    if not isinstance(raw, list) or any(
        not isinstance(r, list) or [type(x) for x in r] != kinds for r in raw
    ):
        return None
    return [(r[0], r[1], r[2], r[3], r[4]) for r in raw]


def _all_param_writers(root: Path, index: Any) -> list[tuple[str, str, int, str, str]]:
    """The rows of :func:`param_writers` for every table. Only files where a SQL write is followed by a run-time part
    (``DELETE FROM {t}``, ``INTO " + t``), or by a name that ends in one (``stock{t}``), are parsed, each once; the graph is read only when one has such a write."""
    verbs = r"(into|update|delete[[:space:]]+from)[[:space:]]+"
    pattern = verbs + r"""["`[]?[[:alnum:]_.]*(\{|["'][[:space:]]*\+)"""
    listed = lookup._git(root, "grep", "-l", "-i", "-E", "-e", pattern, "--untracked", "--", "*.py")
    writers = [(rel, fn) for rel in sorted(set(listed.splitlines()))[:MAX_FROM]
               if (tree := lookup._tree(root, rel)) for fn in ast.walk(tree)
               if isinstance(fn, _DEFS) and _run_time_writes(fn)]  # fmt: skip
    if not writers:
        return []
    graph = index.graph()
    nodes = {(n.path, n.name.rsplit(".", 1)[-1], _line(n)): n for n in reversed(graph.nodes)
             if n.kind in ("function", "method")}  # fmt: skip
    out = []
    for rel, fn in writers:
        n = nodes.get((rel, fn.name, fn.lineno))
        if n is not None:
            named: dict[str, str] = {}
            target = _Target(n.name, n.path, fn, n.kind == "method", n.node_id)
            _param_tables(root, graph, target, named, True, [index])
            out += [(rel, n.name, fn.lineno, t, p) for t, p in named.items()]
    return out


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


_Key = tuple[str, str]  # a project class: (its file, its name)


class _Classes:
    """The project's classes: the methods each defines and the classes it inherits from, by (file, name), so two
    classes of one name keep their own methods; ``methods`` joins them by last name (the names a file may write)."""

    def __init__(self, root: Path, graph: Any) -> None:
        by_id = {n.node_id: n for n in graph.nodes}
        self.root = root
        self.methods: dict[str, set[str]] = {}
        self.places: dict[str, list[tuple[str, str]]] = {}
        self.own: dict[_Key, set[str]] = {}
        for n in graph.nodes:
            if n.kind == "class":
                short = n.name.rsplit(".", 1)[-1]
                self.methods.setdefault(short, set())
                self.places.setdefault(short, []).append((n.path, n.name))
                self.own.setdefault((n.path, short), set())
            elif n.kind == "method" and "." in n.name:
                owner, _, short = n.name.rpartition(".")
                self.methods.setdefault(owner.rsplit(".", 1)[-1], set()).add(short)
                self.own.setdefault((n.path, owner.rsplit(".", 1)[-1]), set()).add(short)
        self.bases: dict[_Key, set[_Key]] = {}
        for e in graph.edges:
            if e.kind == "inherits" and e.source in by_id and e.target in by_id:
                child, base = by_id[e.source], by_id[e.target]
                self.bases.setdefault((child.path, child.name.rsplit(".", 1)[-1]), set()).add(
                    (base.path, base.name.rsplit(".", 1)[-1]))  # fmt: skip
        self._attrs: dict[_Key, dict[str, str]] = {}
        self._aliases: dict[str, dict[str, str]] = {}

    def above(self, key: _Key) -> set[_Key]:
        """The class and every class it inherits from, as far as the graph resolves them."""
        seen: set[_Key] = set()
        todo = [key]
        while todo:
            one = todo.pop()
            if one not in seen:
                seen.add(one)
                todo += self.bases.get(one, ())
        return seen

    def node(self, key: _Key) -> ast.ClassDef | None:
        tree = lookup._tree(self.root, key[0])
        return next((c for c in ast.walk(tree) if isinstance(c, ast.ClassDef) and c.name == key[1]), None) \
            if tree is not None else None  # fmt: skip

    def _open(self, key: _Key) -> bool:
        """Whether the class statement names a base (or a metaclass) the graph does not resolve to a class here."""
        node = self.node(key)
        if node is None or node.keywords:
            return True
        written = [b for b in node.bases if lookup._chain(b) != "object"]
        return len(written) > len(self.bases.get(key, ()))

    def defines(self, key: _Key, method: str) -> bool | None:
        """Whether the class has the method (its own or inherited); None when a base outside the graph may."""
        line = self.above(key)
        if any(method in self.own.get(c, ()) for c in line):
            return True
        return None if any(self._open(c) for c in line) else False

    def aliases(self, rel: str) -> dict[str, str]:
        if rel not in self._aliases:
            tree = lookup._tree(self.root, rel)
            self._aliases[rel] = lookup._aliases(tree, rel) if tree is not None else {}
        return self._aliases[rel]

    def pick(self, short: str, rel: str) -> list[_Key]:
        """The classes named ``short`` that the file ``rel`` means: the one it defines, else the one it imports;
        every class of that name when it cannot be told."""
        every = sorted({(p, short) for p, _ in self.places.get(short, [])})
        if len(every) < 2:
            return every
        mine = [k for k in every if k[0] == rel]
        if mine:
            return mine
        wanted = {
            v.rpartition(".")[0]
            for v in self.aliases(rel).values()
            if v.rsplit(".", 1)[-1] == short
        }
        dotted = {
            k: "." + k[0].removesuffix(".py").removesuffix("/__init__").replace("/", ".")
            for k in every
        }
        hit = [k for k in every if any(w and dotted[k].endswith("." + w) for w in wanted)]
        return hit if len(hit) == 1 else every

    def attr_class(self, keys: list[_Key], attr: str) -> list[_Key] | None:
        """The class an attribute holds where the class body (or a base in the graph) binds it to one: a
        construction, an annotation, or a typed parameter assigned to it; None otherwise."""
        found: list[_Key] = []
        for key in keys:
            line = sorted(self.above(key), key=lambda k: k != key)  # its own body first
            where = next(
                ((k, self._attr_map(k)[attr]) for k in line if attr in self._attr_map(k)), None
            )
            if where is None:
                return None
            found += self.pick(where[1], where[0][0])
        return sorted(set(found)) or None

    def _attr_map(self, key: _Key) -> dict[str, str]:
        if key not in self._attrs:
            node = self.node(key)
            self._attrs[key] = _attr_classes(node, self.methods) if node is not None else {}
        return self._attrs[key]


def _attr_classes(cls: ast.ClassDef, known: dict[str, set[str]]) -> dict[str, str]:
    """``self`` attributes the class binds to one project class (``receivers.class_receivers``: built by one call or
    annotated), and those only ever assigned a parameter annotated with one class (or None)."""
    from ananke.plexus.graph.receivers import class_receivers

    out = {a: r[-1] for a, r in class_receivers(cls).items() if r[-1] in known}
    seen: dict[str, set[str | None]] = {}
    for member in (m for m in cls.body if isinstance(m, _DEFS)):
        a = member.args
        typed = {
            x.arg: _class_of(x.annotation, known) for x in (*a.posonlyargs, *a.args, *a.kwonlyargs)
        }
        for node in ast.walk(member):
            targets = node.targets if isinstance(node, ast.Assign) else []
            for t in targets:
                if (
                    not (isinstance(t, ast.Attribute) and lookup._chain(t.value) == "self")
                    or t.attr in out
                ):
                    continue
                v = node.value  # type: ignore[attr-defined]
                made = (
                    (lookup._chain(v.func) or "").rsplit(".", 1)[-1]
                    if isinstance(v, ast.Call)
                    else None
                )
                if not (isinstance(v, ast.Constant) and v.value is None):
                    seen.setdefault(t.attr, set()).add(typed.get(v.id) if isinstance(v, ast.Name) else
                                                       made if made in known else None)  # fmt: skip
    out.update({k: next(iter(v)) for k, v in seen.items() if len(v) == 1 and None not in v})  # type: ignore[misc]
    return out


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


def _receiver(call: ast.Call, bound: dict[str, str | None], aliases: dict[str, str], classes: _Classes,
              rel: str) -> str | list[_Key] | None:  # fmt: skip
    """``"module"`` for a call through an imported module, the classes the object a method is called on may be
    where the function binds it (``self.attr`` through what the class binds the attribute to), or None."""
    known = classes.methods
    value = call.func.value if isinstance(call.func, ast.Attribute) else None
    if isinstance(value, ast.Call):  # C(...).method()
        made = (lookup._chain(value.func) or "").rsplit(".", 1)[-1]
        return classes.pick(made, rel) if made in known else None
    chain = (lookup._chain(value) or "") if value is not None else ""
    head, *attrs = chain.split(".")
    if head in bound and not (attrs and head in aliases):
        cls = bound[head]
        keys = classes.pick(cls, rel) if cls else None
        for attr in attrs:
            keys = classes.attr_class(keys, attr) if keys else None
        return keys or None
    if head in aliases and aliases[head].rsplit(".", 1)[-1] not in known:
        return "module"
    last = chain.rsplit(".", 1)[-1]
    return (
        classes.pick(last, rel) if last in known and (head in aliases or not attrs) else None
    )  # C.method(obj)


def _checked(call: ast.Call, want: str, bound: dict[str, str | None], aliases: dict[str, str],
             classes: _Classes, rel: str = "") -> tuple[str, str]:  # fmt: skip
    """``("yes", "")``, ``("name", why)`` (matched by name: the receiver is not resolved, or two classes of its name
    may be meant) or ``("no", why)`` for a call that matches ``want`` by name; ``("yes", "")`` for every form whose
    receiver is not in question."""
    if want.startswith(".") or not isinstance(call.func, ast.Attribute):
        return "yes", ""
    owner, _, method = want.rpartition(".")
    owner = owner.rsplit(".", 1)[-1]
    if owner and owner not in classes.methods:
        return "yes", ""  # module.function: the import chain decided
    got = _receiver(call, bound, aliases, classes, rel)
    if got == "module":
        return "yes", ""
    if not got or isinstance(got, str):
        return "name", "receiver not resolved"
    named = got[0][1]
    if owner:
        every = sorted({(p, owner) for p, _ in classes.places.get(owner, [])})
        owners = [
            o for o in every if classes.defines(o, method)
        ] or every  # the asked name: those with the method
        found = {any(o in classes.above(g) or g in classes.above(o) for o in owners) for g in got}
        if found == {False}:
            return "no", f"{named}" + (
                f" of {got[0][0]}" if named == owner else ""
            ) + f", not {owner}"
        if found == {True} and len(owners) == 1:
            return "yes", ""
        return "name", _two(named, len(got)) if len(got) > 1 else _two(owner, len(owners))
    has = {classes.defines(g, method) for g in got}
    if len(has) > 1:
        return "name", _two(named, len(got))
    one = has.pop()
    if one is None:
        return "name", "receiver not resolved"
    return ("yes", "") if one else ("no", f"{named}, which has no {method}")


def _two(name: str, count: int) -> str:
    return f"{'two' if count == 2 else count} classes named {name}"


def _scan(root: Path, rel: str, name: str, method: bool, fn: _Def, want: str, classes: _Classes
          ) -> tuple[dict[int, tuple[str, str]], list[str]]:  # fmt: skip
    """The lines of ``fn`` that call ``want``: {line: (kind, why)} (kind "yes" or "name"), and why each call matched
    by name only was on another class ("no")."""
    tree = lookup._tree(root, rel)
    aliases = lookup._aliases(tree, rel) if tree is not None else {}
    owner = name.rsplit(".", 1)[0].rsplit(".", 1)[-1] if method else None
    bound = _receivers(fn, owner, classes.methods)
    seen: dict[int, tuple[str, str]] = {}
    why: list[str] = []
    for c in ast.walk(fn):
        if not isinstance(c, ast.Call):
            continue
        by_name = _matches_callee(c, want, aliases)
        if not by_name and not _on_instance(c, want, classes):
            continue
        kind, reason = _checked(c, want, bound, aliases, classes, rel)
        if not by_name and (
            kind == "no" or reason == "receiver not resolved"
        ):  # obj.method for Class.method:
            continue  # only a resolved receiver (one of two classes of the name may be meant: by name)
        if kind == "no":
            why.append(f".{want.rpartition('.')[2]}() at line {c.lineno} is on {reason}")
        elif seen.get(c.lineno, ("",))[0] != "yes":
            seen[c.lineno] = (kind, reason)
    return seen, why


def _mark(seen: dict[int, tuple[str, str]]) -> str:
    """How sure a "yes" is: "" when every line's receiver is resolved, else the lines matched by name and why."""
    hits = sorted(seen)
    guessed = [h for h in hits if seen[h][0] == "name"]
    reasons = list(dict.fromkeys(seen[h][1] for h in guessed))
    if not guessed:
        return ""
    if len(guessed) == len(hits) and len(reasons) == 1:
        return f"  by name ({reasons[0]})"
    return "  (" + "; ".join(f"line {', '.join(str(h) for h in [g for g in guessed if seen[g][1] == r][:3])} "
                             f"by name: {r}" for r in reasons) + ")"  # fmt: skip


def _asked(root: Path, graph: Any, to: str | None, names: list[str] | None, from_file: str | None,
           from_class: str | None, rel: str | None, text: str | None = None) -> list[tuple[str, str]]:  # fmt: skip
    """(function, call) pairs: a file line ``function``, ``function call`` or ``module function call`` (quotes,
    commas and brackets ignored, so a pasted tuple works); ``--to`` is the call where a line names none. ``text``
    holds the lines when they do not come from a file of the repository; a constant's rows are read alike."""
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
    if text:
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
            "INVALID_REQUEST",
            "give --from A,B,C, --from-file FILE (- for standard input), --from-constant NAME or --from-class CLASS",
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


def _constant_rows(root: Path, name: str) -> tuple[list[str], int]:
    """The rows of a table kept in the code: the keys of the dict ``name``, or the members of the list, tuple or
    set, each a string or a tuple of strings; and how many rows are not written so."""
    from ananke.plexus import questions

    found = questions._find_defs(questions._index(root), name, None)
    if not found:
        raise shapes._error("INVALID_REQUEST", f"--from-constant {name}: no constant of that name")
    if len(found) > 1:
        places = ", ".join(f"{d.path}:{d.constant.line}" for d in found[:4])
        raise shapes._error(
            "INVALID_REQUEST", f"--from-constant {name}: {len(found)} constants ({places})"
        )
    at = found[0]
    tree = lookup._tree(root, at.path)
    value = next((n.value for n in ast.walk(tree) if isinstance(n, ast.Assign | ast.AnnAssign)
                  and n.lineno == at.constant.line), None) if tree is not None else None  # fmt: skip
    if (
        isinstance(value, ast.Call) and len(value.args) == 1
    ):  # frozenset({...}), MappingProxyType({...})
        value = value.args[0]
    if isinstance(value, ast.Dict):
        items = [k for k in value.keys if k is not None]
    elif isinstance(value, ast.List | ast.Tuple | ast.Set):
        items = [e for e in value.elts if not isinstance(e, ast.Starred)]
    else:
        items = []
    rows = []
    for item in items:
        parts = item.elts if isinstance(item, ast.Tuple | ast.List) else [item]
        words = [p.value for p in parts if isinstance(p, ast.Constant) and isinstance(p.value, str)]
        if words and len(words) == len(parts):
            rows.append(" ".join(words))
    if not rows:
        raise shapes._error(
            "INVALID_REQUEST",
            f"--from-constant {name} ({at.path}:{at.constant.line}): no row written as strings, such as "
            '("module", "function", "call")',
        )
    held = len(value.keys) if isinstance(value, ast.Dict) else len(getattr(value, "elts", []))
    return rows, held - len(rows)


def calls(root: Path, to: str | None = None, *, names: list[str] | None = None, from_file: str | None = None,
          from_class: str | None = None, path: str | None = None, from_constant: str | None = None,
          text: str | None = None) -> dict[str, Any]:  # fmt: skip
    """``context calls --from A,B --to X`` (or ``--from-file F``, ``--from-class C``): for each function, whether its
    body calls X (a call on some paths only, in a lambda, a comprehension or a nested def still counts), with the
    lines; bounded. A file may pair each function with its own call."""
    from ananke.plexus.context import _inside, _int, _matches, fresh_graph

    root = root.resolve()
    rel = _inside(root, path) if path else None
    graph = fresh_graph(root)
    unread = 0
    if from_constant:
        rows, unread = _constant_rows(root, from_constant)
        text = "\n".join([text or "", *rows])
    pairs = _asked(root, graph, to, names, from_file, from_class, rel, text)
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
            seen, why = _scan(root, n.path, n.name, n.kind == "method", fn, want, classes)
            hits = sorted(seen)
            label = (n.name if len(found) > 1 or not name.endswith(n.name) else name) + (
                "" if one else f" -> {want}"
            )
            label += f"  {n.path}:{fn.lineno}"
            if hits:
                more = f" (+{len(hits) - 3} more)" if len(hits) > 3 else ""
                mark = _mark(seen)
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
    if unread:
        lines.append(
            f"{shapes._s(unread, 'row')} of {from_constant} not written as strings: not checked"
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
