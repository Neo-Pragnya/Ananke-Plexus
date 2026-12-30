"""``ananke context inherits``: a class's bases, method order and subclasses; what a method overrides, who overrides
it and where its ``super()`` call goes.

Resolved bases and subclasses come from the code graph's ``inherits`` edges (which follow imports, aliases and
re-exports). The order of the bases and the ones outside the repository are read from the class statement itself:
a library base is named and marked external, never followed. ``super().m()`` in a class used as a mixin reaches a
different method for each class that inherits it, so the answer lists the target per class, from each one's method
resolution order (C3). A class nested inside another is not in the graph: it is found by the name of its base in
the files that mention that name, and marked "by name".
"""

from __future__ import annotations

import ast
import builtins
from collections import deque
from pathlib import Path
from typing import Any

from ananke.plexus import lookup

MAX_LISTED = 30  # subclasses, overriders, per-class super() targets: the most one answer lists
MAX_CLASSES = 2000  # the most classes one answer walks
_EXT = "ext:"


def _error(message: str) -> Exception:
    from ananke.plexus.context import ContextError

    return ContextError("INVALID_REQUEST", message)


class _Family:
    """The classes of the graph with their resolved bases, subclasses and methods; class statements read lazily."""

    def __init__(self, root: Path, graph: Any = None) -> None:
        from ananke.plexus.context import fresh_graph

        self.root = root
        graph = fresh_graph(root) if graph is None else graph
        self.classes = {n.node_id: n for n in graph.nodes if n.kind == "class"}
        self.methods: dict[str, dict[str, Any]] = {}
        for n in graph.nodes:
            if n.kind == "method" and "." in n.name:
                cls, _, short = n.name.rpartition(".")
                self.methods.setdefault(f"class:{n.path}:{cls}", {})[short] = n
        self.resolved: dict[str, list[str]] = {}
        self.subs: dict[str, list[str]] = {}
        for e in graph.edges:
            if e.kind == "inherits" and e.source in self.classes and e.target in self.classes:
                self.resolved.setdefault(e.source, []).append(e.target)
                self.subs.setdefault(e.target, []).append(e.source)
        self._bases: dict[str, list[tuple[str, str]]] = {}
        self._mro: dict[str, list[str] | None] = {}
        self._defs: dict[str, list[Any]] = {}
        self._ups: dict[str, list[tuple[str, str, str]]] = {}

    def line(self, cid: str) -> int:
        line = self.classes[cid].metadata.get("line") if cid in self.classes else 0
        return line if isinstance(line, int) else 0

    def where(self, cid: str) -> str:
        return f"{self.classes[cid].path}:{self.line(cid)}" if cid in self.classes else ""

    def name(self, key: str) -> str:
        return key[len(_EXT) :] if key.startswith(_EXT) else self.classes[key].name

    def statement(self, cid: str) -> tuple[ast.ClassDef | None, dict[str, str]]:
        """The class statement of a graph class, and the file's import bindings (local name → dotted origin)."""
        node = self.classes[cid]
        if not node.path.endswith(".py"):
            return None, {}
        for _, tree, where in lookup._trees(self.root, node.path):
            bound = _bindings(tree)
            for item in tree.body:
                at = (
                    where[item.lineno - 1]
                    if where and 0 < item.lineno <= len(where)
                    else getattr(item, "lineno", 0)
                )
                if (
                    isinstance(item, ast.ClassDef)
                    and item.name == node.name
                    and at == self.line(cid)
                ):
                    return item, bound
            for item in tree.body:
                if isinstance(item, ast.ClassDef) and item.name == node.name:
                    return item, bound
        return None, {}

    def bases(self, cid: str) -> list[tuple[str, str]]:
        """(key, label) of each base in order: key is a class id, or ``ext:<name>`` for one outside the graph."""
        if cid in self._bases:
            return self._bases[cid]
        resolved = list(self.resolved.get(cid, []))
        statement, bound = self.statement(cid) if cid in self.classes else (None, {})
        out: list[tuple[str, str]] = []
        for base in statement.bases if statement is not None else ():
            chain = lookup._chain(base.value if isinstance(base, ast.Subscript) else base)
            if chain is None:
                out.append((f"{_EXT}{ast.unparse(base)}", "an expression, not resolved"))
                continue
            head, _, rest = chain.partition(".")
            origin = bound.get(head, "")
            wanted = {chain.rsplit(".", 1)[-1], (origin or chain).rsplit(".", 1)[-1]}
            hit = next((t for t in resolved if self.classes[t].name in wanted), None)
            if hit is not None:
                resolved.remove(hit)
                out.append((hit, self.where(hit)))
            elif origin:
                full = f"{origin}.{rest}" if rest else origin
                out.append(
                    (
                        f"{_EXT}{full}",
                        f"external: imported from {origin.rsplit('.', 1)[0] if not rest else origin}; its source is not in the repository",
                    )
                )
            elif chain in dir(builtins):
                out.append((f"{_EXT}{chain}", "builtin"))
            else:
                out.append(
                    (
                        f"{_EXT}{chain}",
                        "not resolved by the graph (outside the repository or made at run time)",
                    )
                )
        out += [
            (t, self.where(t)) for t in resolved
        ]  # resolved through an assignment the text doesn't show
        self._bases[cid] = out
        return out

    def mro(self, key: str, seen: frozenset[str] = frozenset()) -> list[str] | None:
        """C3 method resolution order (without ``object``); an external base is a leaf; ``None`` if inconsistent."""
        if key.startswith(_EXT):
            return [key]
        if key in self._mro:
            return self._mro[key]
        if key in seen or len(seen) > 100:
            return None
        bases = [k for k, _ in self.bases(key) if k != f"{_EXT}object"]
        seqs: list[list[str]] = []
        for b in bases:
            got = self.mro(b, seen | {key})
            if got is None:
                self._mro[key] = None
                return None
            seqs.append(list(got))
        seqs.append(list(bases))
        out = [key]
        while any(seqs):
            seqs = [s for s in seqs if s]
            head = next((s[0] for s in seqs if not any(s[0] in t[1:] for t in seqs)), None)
            if head is None:
                self._mro[key] = None
                return None
            out.append(head)
            seqs = [s[1:] if s[0] == head else s for s in seqs]
        self._mro[key] = out
        return out

    def descendants(self, cid: str) -> list[tuple[str, str]]:
        """(subclass id, the class it inherits through) for every class below, nearest first, bounded."""
        out: list[tuple[str, str]] = []
        seen = {cid}
        queue = deque([cid])
        while queue and len(out) < MAX_CLASSES:
            here = queue.popleft()
            for sub in self.subs.get(here, []):
                if sub not in seen:
                    seen.add(sub)
                    out.append((sub, here))
                    queue.append(sub)
        return out

    def defining(self, key: str, method: str) -> Any:
        return None if key.startswith(_EXT) else self.methods.get(key, {}).get(method)

    def at(self, key: str, method: str) -> str:
        """``Class.method (path:line)`` of the method a class defines."""
        node = self.defining(key, method)
        return f"{self.name(key)}.{method} ({node.path}:{node.metadata.get('line', 0)})"

    def defs(self, key: str) -> list[ast.FunctionDef | ast.AsyncFunctionDef]:
        """The method definitions in the class's own statement (none for a base outside the graph)."""
        if key not in self._defs:
            statement = None if key.startswith(_EXT) else self.statement(key)[0]
            self._defs[key] = [m for m in (statement.body if statement else ())
                               if isinstance(m, (ast.FunctionDef, ast.AsyncFunctionDef))]  # fmt: skip
        return self._defs[key]

    def _calls_up(self, key: str) -> list[tuple[str, str, str]]:
        """(method, name called, base) of each ``super().name(...)`` (base empty), ``super(X, self).name(...)`` (base
        ``super X``) and ``Base.name(...)`` of a class."""
        if key not in self._ups:
            out = self._ups[key] = []
            path = self.classes[key].path
            tree = lookup._tree(self.root, path)
            aliases = lookup._aliases(tree, path) if tree is not None else {}
            for fn in self.defs(key):
                for node in ast.walk(fn):
                    if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)):
                        continue
                    on = node.func.value
                    if isinstance(on, ast.Call) and lookup._chain(on.func) == "super":
                        after = _super_after(on, self.name(key), aliases)
                        out.append((fn.name, node.func.attr, f"super {after}" if after else ""))
                    elif (chain := lookup._chain(on)) and chain.split(".")[0] not in (
                        "self",
                        "cls",
                    ):
                        out.append(
                            (fn.name, node.func.attr, aliases.get(chain, chain).rsplit(".", 1)[-1])
                        )
        return self._ups[key]

    def runs(self, order: list[str], method: str) -> list[str]:
        """Of the classes in one method order, those whose ``method`` can run on an instance: the first that defines
        it, then the ones a class of the order reaches by ``super().method(...)`` or ``Base.method(...)``."""

        def first(keys: list[str]) -> list[str]:
            return [k for k in keys if any(m.name == method for m in self.defs(k))][:1]

        out = first(order)
        for at, key in enumerate(order):
            for caller, called, base in self._calls_up(key) if not key.startswith(_EXT) else ():
                if called != method or (caller == method and key not in out):
                    continue  # another method's call, or the call of a definition that is itself replaced
                if base.startswith("super "):  # the rest of this very order, after the class named
                    after = next((i for i, k in enumerate(order) if self.name(k) == base[6:]), None)
                    above = order[after + 1 :] if after is not None else []
                else:
                    named = next((k for k in order[at:] if base and self.name(k) == base), None)
                    above = (self.mro(named) or []) if named else [] if base else order[at + 1 :]
                out += [k for k in first(above) if k not in out]
        return out


def _super_after(call: ast.Call, own: str, aliases: dict[str, str]) -> str:
    """The class ``super(X, self)`` starts after, by its last name; "" for ``super()`` and for X the class itself."""
    chain = lookup._chain(call.args[0]) if call.args else None
    name = aliases.get(chain, chain).rsplit(".", 1)[-1] if chain else ""
    return "" if name == own else name


def _bindings(tree: ast.Module) -> dict[str, str]:
    out: dict[str, str] = {}
    for node in tree.body:
        if isinstance(node, ast.Import):
            for a in node.names:
                out[a.asname or a.name.split(".")[0]] = a.name if a.asname else a.name.split(".")[0]
        elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
            for a in node.names:
                out[a.asname or a.name] = f"{node.module}.{a.name}"
    return out


def _by_name(
    root: Path, family: _Family, name: str, known: set[str]
) -> list[tuple[str, str, int, str]]:
    """Classes whose written base ends in ``name`` that the graph did not resolve as subclasses: nested classes, and
    subclasses of a library class. (qualified name, path, line, base as written)."""
    from ananke.plexus.shapes import _files

    files, _ = _files(root, [name], None)
    out: list[tuple[str, str, int, str]] = []
    for rel in files:
        for _, tree, where in lookup._trees(root, rel):
            names = {name} | {k for k, v in _bindings(tree).items() if v.rsplit(".", 1)[-1] == name}
            stack: list[tuple[ast.AST, str, bool]] = [(n, "", True) for n in tree.body]
            while stack and len(out) < MAX_CLASSES:
                node, outer, top = stack.pop()
                if not isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
                    continue
                qual = f"{outer}.{node.name}" if outer else node.name
                if isinstance(node, ast.ClassDef):
                    for base in node.bases:
                        chain = lookup._chain(
                            base.value if isinstance(base, ast.Subscript) else base
                        )
                        if (
                            chain
                            and chain.rsplit(".", 1)[-1] in names
                            and not (top and f"class:{rel}:{node.name}" in known)
                        ):
                            line = where[node.lineno - 1] if where else node.lineno
                            out.append((qual, rel, line, chain))
                stack += [(n, qual, False) for n in node.body]
    return sorted(set(out), key=lambda r: (r[1], r[2]))


def _more(rows: list[str]) -> list[str]:
    return rows[:MAX_LISTED] + (
        [f"  ... and {len(rows) - MAX_LISTED} more"] if len(rows) > MAX_LISTED else []
    )


def _find(family: _Family, name: str, path: str | None) -> list[str]:
    return sorted(
        cid
        for cid, n in family.classes.items()
        if n.name == name
        and (path is None or n.path == path or n.path.startswith(path.rstrip("/") + "/"))
    )


def _order(family: _Family, cid: str) -> str:
    order = family.mro(cid)
    if order is None:
        return "method order: not consistent (C3 fails), so not shown"
    text = ", ".join(family.name(k) for k in order)
    ext = [family.name(k) for k in order if k.startswith(_EXT) and k != f"{_EXT}object"]
    return f"method order: {text}" + (
        f"  (past {', '.join(ext)}: not known, external)" if ext else ""
    )


def _class_lines(family: _Family, cid: str, paths: list[str]) -> list[str]:
    lines = [f"{family.where(cid)} class {family.name(cid)}"]
    bases = family.bases(cid)
    lines.append(
        "bases: "
        + ("; ".join(f"{family.name(k)} ({label})" for k, label in bases) if bases else "none")
    )
    lines.append(_order(family, cid))
    order = family.mro(cid) or []
    overrides = []
    for short, node in sorted(family.methods.get(cid, {}).items()):
        above = next(
            (k for k in order[1:] if k.startswith(_EXT) or family.defining(k, short)), None
        )
        if above is not None and not above.startswith(_EXT):
            overrides.append(f"  {node.name} overrides {family.at(above, short)}")
    if overrides:
        lines.append(f"overrides ({len(overrides)}):")
        lines += _more(overrides)
    below = family.descendants(cid)
    rows = [
        f"  {family.where(s)} {family.name(s)}"
        + ("" if via == cid else f" (through {family.name(via)})")
        for s, via in below
    ]
    lines.append(
        f"subclasses ({len(below)}, all levels):" if below else "subclasses: none in the graph"
    )
    lines += _more(rows)
    paths += [family.classes[s].path for s, _ in below[:MAX_LISTED]]
    return lines


def _super_targets(family: _Family, cid: str, method: str) -> list[str]:
    """Where ``super().method()`` written in ``cid.method`` goes, for ``cid`` and each class below it."""
    statement, _ = family.statement(cid)
    body = (
        next(
            (
                n
                for n in statement.body
                if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name == method
            ),
            None,
        )
        if statement
        else None
    )
    calls = [
        n for n in ast.walk(body) if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
        and isinstance(n.func.value, ast.Call) and isinstance(n.func.value.func, ast.Name)
        and n.func.value.func.id == "super"
    ] if body is not None else []  # fmt: skip
    if not calls:
        return []
    tree = lookup._tree(family.root, family.classes[cid].path)
    aliases = lookup._aliases(tree, family.classes[cid].path) if tree is not None else {}
    after = _super_after(calls[0].func.value, family.name(cid), aliases)  # type: ignore[attr-defined]
    out: dict[str, list[str]] = {}
    for user in [cid, *(s for s, _ in family.descendants(cid))][:MAX_CLASSES]:
        order = family.mro(user)
        if order is None or cid not in order:
            continue
        target = "not known (C3 fails)"
        start = next((k for k in order if family.name(k) == after), None) if after else cid
        if start is None:
            out.setdefault(f"not known ({after} is not among its bases)", []).append(
                family.name(user)
            )
            continue
        for k in order[order.index(start) + 1 :]:
            if k.startswith(_EXT):
                target = f"{family.name(k)}.{method}? (external base first: not known)"
                break
            if family.defining(k, method):
                target = family.at(k, method)
                break
        else:
            target = "nothing in the repository (object, or a library base)"
        out.setdefault(target, []).append(family.name(user))
    written = f"super({after}, self)" if after else "super()"
    lines = [f"{written}.{calls[0].func.attr}() in {family.name(cid)}.{method} reaches:"]  # type: ignore[attr-defined]
    rows = [
        f"  {target}  for {', '.join(users[:10])}"
        + (f" and {len(users) - 10} more" if len(users) > 10 else "")
        for target, users in out.items()
    ]
    return lines + _more(rows)


def _method_lines(family: _Family, cid: str, method: str, paths: list[str]) -> list[str]:
    node = family.defining(cid, method)
    order = family.mro(cid) or [cid]
    lines = [
        f"{family.where(cid)} class {family.name(cid)}"
        + ("" if node else f" (does not define {method} itself)")
    ]
    if node is not None:
        line = node.metadata.get("line", 0)
        lines[0] = f"{node.path}:{line} {node.name}"
    above = next((k for k in order[1:] if k.startswith(_EXT) or family.defining(k, method)), None)
    if above is None:
        lines.append(
            ("overrides" if node else "inherits") + f": no {method} above it in the repository"
        )
    elif above.startswith(_EXT):
        lines.append(
            f"may override {family.name(above)}.{method}: an external base comes first (not known)"
        )
    else:
        lines.append(("overrides" if node else "inherits") + f": {family.at(above, method)}")
        paths.append(family.classes[above].path)
    below = [(s, via) for s, via in family.descendants(cid) if family.defining(s, method)]
    rows = [
        f"  {family.classes[s].path}:{family.defining(s, method).metadata.get('line', 0)} {family.name(s)}.{method}"
        for s, _ in below
    ]
    lines.append(f"overridden by ({len(below)}):" if below else "overridden by: none in the graph")
    lines += _more(rows)
    paths += [family.classes[s].path for s, _ in below[:MAX_LISTED]]
    if node is not None:
        lines += _super_targets(family, cid, method)
    return lines


def inherits(root: Path, name: str, *, path: str | None = None) -> dict[str, Any]:
    """``context inherits CLASS | CLASS.METHOD | .METHOD [--path P]``."""
    from ananke.plexus.context import _inside
    from ananke.plexus.questions import _finish

    root = root.resolve()
    name = name.strip()
    parts = name.lstrip(".").split(".")
    if not 0 < len(parts) <= 2 or not all(p.isidentifier() for p in parts):
        raise _error(f"{name!r} isn't a class or method: try Oven, Oven.heat or .heat")
    scope = _inside(root, path) if path else None
    family = _Family(root)
    paths: list[str] = []
    lines: list[str] = []
    if name.startswith("."):
        method = parts[0]
        owners = sorted(c for c, ms in family.methods.items() if method in ms and c in family.classes
                        and (scope is None or family.classes[c].path.startswith(scope)))  # fmt: skip
        rows = []
        for cid in owners:
            order = family.mro(cid) or [cid]
            above = next(
                (k for k in order[1:] if k.startswith(_EXT) or family.defining(k, method)), None
            )
            node = family.methods[cid][method]
            what = ("defines it first" if above is None else f"may override {family.name(above)}.{method} (external)"
                    if above.startswith(_EXT) else f"overrides {family.name(above)}.{method}")  # fmt: skip
            rows.append(f"{node.path}:{node.metadata.get('line', 0)} {node.name}  {what}")
            paths.append(node.path)
        lines = [
            f"{len(owners)} classes define {method}:"
            if owners
            else f"no class in the graph defines {method}"
        ]
        lines += _more(rows)
        return _finish(root, lines, paths[:MAX_LISTED], {"found": bool(owners), "rows": owners})
    cls = parts[0]
    found = _find(family, cls, scope)
    for cid in found[:3]:
        lines += (
            _method_lines(family, cid, parts[1], paths)
            if len(parts) == 2
            else _class_lines(family, cid, paths)
        )
        paths.append(family.classes[cid].path)
    if len(found) > 3:
        lines.append(f"... and {len(found) - 3} more classes named {cls} (narrow with --path)")
    if len(parts) == 1:
        known = {s for cid in found for s, _ in family.descendants(cid)}
        loose = [
            r for r in _by_name(root, family, cls, known) if scope is None or r[1].startswith(scope)
        ]
        if loose:
            what = (
                "nested or not resolved by the graph"
                if found
                else f"{cls} is not a class of the repository"
            )
            lines.append(f"classes whose base is written ...{cls} ({len(loose)}, by name: {what}):")
            lines += _more(
                [f"  {rel}:{line} {qual} (base {chain})" for qual, rel, line, chain in loose]
            )
            paths += [r[1] for r in loose[:MAX_LISTED]]
        found_any = bool(found or loose)
    else:
        found_any = bool(found)
    if (
        not found_any and len(parts) == 1 and cls[:1].isupper()
    ):  # a library class made, not subclassed
        from ananke.plexus.context import fresh_graph
        from ananke.plexus.reach import import_uses

        made = import_uses(root, fresh_graph(root), cls, scope)
        if made and made.get("source_uses"):
            lines = [f"no class of the repository is named {cls} or names it as a base; it comes from outside the "
                     "project and is constructed here (not subclassed):", *made["text"].splitlines()]  # fmt: skip
            return _finish(root, lines, [], {"found": True, "constructed": made["source_uses"]})
    if not found_any:
        lines = [f"no class named {cls} in the graph" + (f" under {scope}" if scope else "") + ", and no class "
                 "statement names it as a base. If it is made at run time, record a miss (`ananke context miss`)."]  # fmt: skip
    return _finish(root, lines, paths, {"found": found_any, "rows": found})
