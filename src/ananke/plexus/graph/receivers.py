"""What the object before a call is, when one file's code says so (graph-first.md §5).

A call ``bag.add(x)`` names a method of whatever ``bag`` holds. The resolver joins it only when the file states the
type: ``bag = Basket(...)`` bound once in the function, a parameter annotated ``bag: Basket``, an attribute built
in the class (``self.bag = Basket(...)`` or annotated), ``super()``. The receiver is recorded as written
(``["new", "Basket"]``, ``["ann", "mod", "Basket"]``, ``["super"]``, ``["super", "X"]`` for ``super(X, self)``) and resolved later, across files, by
:meth:`ananke.plexus.graph.python_imports.Symbols.resolve_call`. Anything else gives no receiver, and no edge.

Two module-level facts help the same resolution: a name assigned from another name (``read = mod.read``, a
re-export) and what a function returns (a module bound by an import inside it, or its return annotation).
Both extractors (``service.build_graph`` and the fragments' ``_python_symbols``) call these functions, so the two
graphs stay equal.
"""

from __future__ import annotations

import ast
from collections.abc import Iterator

from ananke.plexus.graph.python_imports import attribute_chain

Receiver = list[str]

_FUNCTIONS = (ast.FunctionDef, ast.AsyncFunctionDef)


def annotation_chain(node: ast.expr | None) -> list[str]:
    """``Basket``, ``mod.Basket``, ``Basket | None``, ``Optional[Basket]`` or ``"Basket"`` as a dotted chain."""
    if node is None:
        return []
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        parts = node.value.strip().split(".")
        return parts if all(p.isidentifier() for p in parts) else []
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.BitOr):
        sides = [s for s in (node.left, node.right) if not _is_none(s)]
        return annotation_chain(sides[0]) if len(sides) == 1 else []
    if isinstance(node, ast.Subscript) and attribute_chain(node.value)[-1:] == ["Optional"]:
        return annotation_chain(node.slice)
    return attribute_chain(node)


def _is_none(node: ast.expr) -> bool:
    return isinstance(node, ast.Constant) and node.value is None


def _value_receiver(value: ast.expr | None) -> Receiver | None:
    if isinstance(value, ast.Call):
        chain = attribute_chain(value.func)
        return ["new", *chain] if chain else None
    return None


def _names(target: ast.expr) -> Iterator[str]:
    for node in ast.walk(target):
        if isinstance(node, ast.Name):
            yield node.id


def local_receivers(scope: ast.AST) -> dict[str, Receiver]:
    """Names bound exactly once in a function (nested scopes counted too) whose binding states a type."""
    count: dict[str, int] = {}
    typed: dict[str, Receiver | None] = {}

    def bind(name: str, receiver: Receiver | None) -> None:
        count[name] = count.get(name, 0) + 1
        typed[name] = receiver

    for node in ast.walk(scope):
        if isinstance(node, ast.arg):
            chain = annotation_chain(node.annotation)
            bind(node.arg, ["ann", *chain] if chain else None)
        elif isinstance(node, ast.Assign):
            single = len(node.targets) == 1 and isinstance(node.targets[0], ast.Name)
            for target in node.targets:
                for name in _names(target):
                    bind(name, _value_receiver(node.value) if single else None)
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            chain = annotation_chain(node.annotation)
            bind(node.target.id, ["ann", *chain] if chain else _value_receiver(node.value))
        elif isinstance(node, (ast.AugAssign, ast.For, ast.AsyncFor, ast.comprehension)):
            for name in _names(node.target):
                bind(name, None)
        elif isinstance(node, ast.withitem) and node.optional_vars is not None:
            for name in _names(node.optional_vars):
                bind(name, None)
        elif isinstance(node, ast.NamedExpr):
            bind(node.target.id, None)
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            for alias in node.names:
                bind((alias.asname or alias.name).split(".", 1)[0], None)
        elif (isinstance(node, (*_FUNCTIONS, ast.ClassDef)) and node is not scope) or (
            isinstance(node, ast.ExceptHandler) and node.name
        ):
            bind(str(node.name), None)
        elif isinstance(node, (ast.Global, ast.Nonlocal)):
            for name in node.names:  # bound elsewhere as well: never typed here
                bind(name, None)
                count[name] += 1
    return {
        name: receiver
        for name, receiver in typed.items()
        if receiver is not None and count[name] == 1
    }


def class_receivers(cls: ast.ClassDef) -> dict[str, Receiver]:
    """Attributes whose type the class states: annotated in its body or on ``self``, or always built by one call.

    An attribute set to ``None`` as well keeps its type; set to anything else (a parameter, two different calls), it
    has none.
    """
    seen: dict[str, set[tuple[str, ...]]] = {}
    for item in cls.body:
        if isinstance(item, ast.AnnAssign) and isinstance(item.target, ast.Name):
            chain = annotation_chain(item.annotation)
            seen.setdefault(item.target.id, set()).add(("ann", *chain) if chain else ("?",))
    for member in cls.body:
        if not isinstance(member, _FUNCTIONS):
            continue
        for node in ast.walk(member):
            value: ast.expr | None
            if isinstance(node, ast.Assign):
                targets, value, annotation = node.targets, node.value, None
            elif isinstance(node, ast.AnnAssign):
                targets, value, annotation = [node.target], node.value, node.annotation
            else:
                continue
            for target in targets:
                if not (
                    isinstance(target, ast.Attribute)
                    and isinstance(target.value, ast.Name)
                    and target.value.id == "self"
                ):
                    continue
                chain = annotation_chain(annotation)
                if chain:
                    seen.setdefault(target.attr, set()).add(("ann", *chain))
                elif value is not None and _is_none(value):
                    continue
                else:
                    receiver = _value_receiver(value)
                    seen.setdefault(target.attr, set()).add(tuple(receiver) if receiver else ("?",))
    return {
        attr: list(next(iter(kinds)))
        for attr, kinds in seen.items()
        if len(kinds) == 1 and next(iter(kinds)) != ("?",)
    }


def calls(
    body: ast.AST, cls: str | None, attrs: dict[str, Receiver], function: bool
) -> Iterator[tuple[list[str], int, Receiver | None]]:
    """Every call in ``body`` as (chain, line, receiver), in ``ast.walk`` order; calls with no chain are left out,
    except ``super().name(...)`` inside a class and ``Made().name(...)`` (chain ``["()", name]``)."""
    local = local_receivers(body) if function else {}
    for node in ast.walk(body):
        if not isinstance(node, ast.Call):
            continue
        line = getattr(node, "lineno", 0)
        chain = attribute_chain(node.func)
        if not chain:
            func = node.func
            if (
                cls is not None
                and isinstance(func, ast.Attribute)
                and isinstance(func.value, ast.Call)
                and isinstance(func.value.func, ast.Name)
                and func.value.func.id == "super"
            ):
                named = attribute_chain(func.value.args[0]) if func.value.args else []
                # ``super(X, self)`` starts after X, which need not be the class it is written in
                yield ["super", func.attr], line, ["super", *(named if named != [cls] else [])]
            elif isinstance(func, ast.Attribute) and (made := _value_receiver(func.value)):
                yield (
                    ["()", func.attr],
                    line,
                    made,
                )  # ``Kiln().stack()``: the method of what the call makes
            continue
        receiver: Receiver | None = None
        if len(chain) == 2 and chain[0] in local and chain[0] not in ("self", "cls"):
            receiver = local[chain[0]]
        elif len(chain) == 3 and chain[0] == "self" and cls is not None and chain[1] in attrs:
            receiver = attrs[chain[1]]
        yield chain, line, receiver


def returns(function: ast.FunctionDef | ast.AsyncFunctionDef) -> list[str] | None:
    """What a function's result is: ``["name", n]`` when every ``return`` gives the same bare name ``n`` and the
    function imports ``n`` itself (a module looked up at call time, resolved later); else ``["ann", *chain]`` from
    its return annotation; else ``None``."""
    names: set[str] = set()
    imported: set[str] = set()
    plain = True
    for node in ast.walk(function):
        if isinstance(node, ast.Return):
            if isinstance(node.value, ast.Name):
                names.add(node.value.id)
            else:
                plain = False
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            imported.update((a.asname or a.name).split(".", 1)[0] for a in node.names)
    if plain and len(names) == 1 and names <= imported:
        return ["name", names.pop()]
    chain = annotation_chain(function.returns)
    return ["ann", *chain] if chain and chain != ["None"] else None


def aliases(tree: ast.Module) -> dict[str, list[str]]:
    """Module-level ``name = other.name`` (a re-export or alias), assigned once in the module body."""
    count: dict[str, int] = {}
    found: dict[str, list[str]] = {}
    for item in tree.body:
        targets = item.targets if isinstance(item, ast.Assign) else []
        for target in targets:
            for name in _names(target):
                count[name] = count.get(name, 0) + 1
        if len(targets) == 1 and isinstance(targets[0], ast.Name) and isinstance(item, ast.Assign):
            chain = attribute_chain(item.value)
            if chain and chain != [targets[0].id]:
                found[targets[0].id] = chain
    return {name: chain for name, chain in found.items() if count[name] == 1}
