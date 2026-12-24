"""Assignments, exception handlers and call shapes, read from the Python source when asked (graph-first.md §2.1).

``attribute`` says where an attribute gets its value, ``handlers`` which ``except`` clauses catch an exception and
what each does with it (a closed list of roles), ``keyword_calls`` which calls of a function pass a keyword. None of
this is a graph edge or a stored fact: the Python files whose text has the word are parsed at question time (at most
``lookup.MAX_ATTRIBUTE_FILES``; a file with merge conflict markers is read per side). Every "nothing found" names
what was looked at, and what could not be decided is counted as "cannot tell", never as none.
"""

from __future__ import annotations

import ast
import builtins
import re
from pathlib import Path
from typing import Any

from ananke.plexus import lookup

MAX_ROWS = 20
_WORD = re.compile(r"[A-Za-z_][A-Za-z0-9_]*\Z")
_LOGS = frozenset(
    {"debug", "info", "warning", "warn", "error", "exception", "critical", "log", "print"}
)
_FIRST = (".__init__", ".__post_init__")
_BROAD_TEXT = re.compile(r"^\s*except\s*(:|\(?\s*(Exception|BaseException)\b)")
_CLASS_LINE = re.compile(r"^\s*class\s+(\w+)\s*\((.*)")


def _error(code: str, message: str) -> Exception:
    from ananke.plexus.context import ContextError

    return ContextError(code, message)


def _start(
    root: Path, path: str | None, name: str, what: str
) -> tuple[Path, str | None, list[str]]:
    from ananke.plexus.context import _inside

    parts = name.split(".")
    if not 0 < len(parts) <= 2 or not all(_WORD.match(p) for p in parts):
        raise _error("INVALID_REQUEST", f"{name!r} isn't {what}: try plot_id or Bed.plot_id")
    root = root.resolve()
    return root, (_inside(root, path) if path else None), parts


def _done(root: Path, lines: list[str], paths: list[str], result: dict[str, Any]) -> dict[str, Any]:
    from ananke.plexus.questions import _finish

    return _finish(root, lines, paths, result)


def _python_only(root: Path, rel: str, what: str) -> dict[str, Any]:
    line = f"{rel}: {what} are read in Python files only (not supported for this language yet); nothing was looked at"
    return _done(root, [line], [], {"found": False})


def _files(root: Path, words: list[str], rel: str | None) -> tuple[list[str], int]:
    """The Python files to parse (``rel`` alone, else those whose text has one of the words) and how many other
    files mention them (not read)."""
    if rel:
        return [rel], 0
    pattern = [a for w in words for a in ("-e", w)]
    listed = lookup._git(
        root, "grep", "-l", "-w", "-I", "--untracked", *pattern, "--", ".", ":(exclude).ananke"
    )
    paths = [p for p in listed.splitlines() if p]
    python = [p for p in paths if p.endswith(".py")]
    return python[: lookup.MAX_ATTRIBUTE_FILES], len(paths) - len(python)


def _nodes(root: Path, files: list[str]) -> Any:
    """(path, node, symbol, innermost class, parent, line on disk) for every node of every file (each side of a file
    with conflict markers; a line outside the regions comes once)."""
    seen: set[tuple[str, int, str]] = set()
    for rel, tree, where in (t for f in files for t in lookup._trees(root, f)):
        for node, symbol, cls, parent in lookup.walk_named(tree):
            line = getattr(node, "lineno", 0)
            line = where[line - 1] if where and 0 < line <= len(where) else line
            if where is not None:  # each side: a line outside the regions comes once
                key = (rel, line, ast.dump(node, include_attributes=False)[:200])
                if key in seen:
                    continue
                seen.add(key)
            yield rel, node, symbol, cls, parent, line


def _one(node: ast.AST | None) -> str:
    text = " ".join(ast.unparse(node).split()) if node is not None else ""
    return text if len(text) <= 80 else text[:77] + "..."


def _chain(node: ast.AST) -> str:
    return lookup._chain(node) or "an expression"


def _rows(rows: list[str], limit: int = MAX_ROWS) -> list[str]:
    return rows[:limit] + ([f"... and {len(rows) - limit} more"] if len(rows) > limit else [])


def _s(n: int, word: str) -> str:
    return f"{n} {word}" + ("" if n == 1 else "s")


# ── attribute: where it gets its value ─────────────────────────────────────────────────────────────────────────


def _is_dataclass(cls: ast.ClassDef) -> bool:
    return any(
        (_chain(d.func if isinstance(d, ast.Call) else d)).endswith("dataclass")
        for d in cls.decorator_list
    )


def _value(parent: ast.AST, node: ast.AST) -> str:
    """The value written, as the source has it (re-printed from the parse)."""
    if isinstance(parent, ast.AugAssign):
        return ast.unparse(parent)[len(ast.unparse(parent.target)) :].strip()
    if isinstance(parent, ast.AnnAssign):
        return (
            f"= {_one(parent.value)}" if parent.value is not None else "(annotation only, no value)"
        )
    if isinstance(parent, ast.Assign):
        direct = any(t is node for t in parent.targets)
        return f"= {_one(parent.value)}" if direct else f"unpacked from {_one(parent.value)}"
    return f"(as the target of {type(parent).__name__.lower()})"


def _writes(
    root: Path, files: list[str], short: str, rel: str | None
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    writes: list[dict[str, Any]] = []
    reads: list[dict[str, Any]] = []
    for path, node, symbol, cls, parent, line in _nodes(root, files):
        row = {"path": path, "line": line, "symbol": symbol, "owner": ""}
        if isinstance(node, ast.Name) and node.id == short and isinstance(node.ctx, ast.Store):
            if (
                isinstance(parent, (ast.Assign, ast.AnnAssign)) and cls and symbol == cls
            ):  # a class body statement
                ann = isinstance(parent, ast.AnnAssign)
                writes.append(
                    {
                        **row,
                        "owner": cls,
                        "kind": "in class body",
                        "value": _value(parent, node),
                        "ann": ann,
                    }
                )
            elif (
                rel
                and not symbol
                and isinstance(parent, (ast.Assign, ast.AnnAssign, ast.AugAssign))
            ):
                writes.append({**row, "kind": "module level", "value": _value(parent, node)})
        elif isinstance(node, ast.Attribute) and node.attr == short:
            receiver = _chain(node.value)
            mine = receiver in ("self", "cls") and cls
            if isinstance(node.ctx, ast.Store):
                kind = (
                    ("in __init__" if symbol.endswith(_FIRST) else "in method")
                    if mine
                    else f"through {receiver}"
                )
                writes.append(
                    {
                        **row,
                        "owner": cls if mine else "",
                        "kind": kind,
                        "value": _value(parent, node),
                    }
                )
            elif isinstance(node.ctx, ast.Load):
                reads.append({**row, "owner": cls if mine else "", "receiver": receiver})
        elif (
            isinstance(node, ast.Call)
            and len(node.args) == 3
            and _chain(node.func).endswith("setattr")
        ):
            key, target = node.args[1], node.args[0]
            if isinstance(key, ast.Constant) and key.value == short:
                receiver = _chain(target)
                mine = receiver in ("self", "cls") and cls
                kind = "setattr" if mine else f"setattr through {receiver}"
                writes.append(
                    {
                        **row,
                        "owner": cls if mine else "",
                        "kind": kind,
                        "value": f"= {_one(node.args[2])}",
                    }
                )
    return writes, reads


def _classes_with_dataclass(root: Path, writes: list[dict[str, Any]]) -> None:
    """Mark class-body writes of a ``@dataclass`` as dataclass fields."""
    for rel in {w["path"] for w in writes if w["kind"] == "in class body"}:
        for _, tree, _ in lookup._trees(root, rel)[:1]:
            names = {
                c.name for c in ast.walk(tree) if isinstance(c, ast.ClassDef) and _is_dataclass(c)
            }
            for w in writes:
                if (
                    w["path"] == rel
                    and w["kind"] == "in class body"
                    and w["owner"] in names
                    and w.get("ann")
                ):
                    w["kind"] = "dataclass field"


def _write_row(w: dict[str, Any]) -> str:
    return f"{w['path']}:{w['line']} {w['symbol'] or '(module level)'}  {w['kind']}  {w['value']}"


_HOWS = ("call", "read", "write", "delete", "getattr")
_NAMED = frozenset({"getattr", "setattr", "hasattr", "delattr"})


def _use(node: ast.AST, parent: ast.AST | None, short: str) -> tuple[str, str] | None:
    """(how, as written) when ``node`` uses attribute ``short``: ``x.short``, or ``getattr(x, "short")`` and kin."""
    if isinstance(node, ast.Attribute) and node.attr == short:
        owner = ast.unparse(node.value)
        if not isinstance(
            node.value, (ast.Name, ast.Attribute, ast.Call, ast.Subscript, ast.Constant)
        ):
            owner = f"({owner})"
        owner = owner if len(owner) <= 40 else owner[:37] + "..."
        if isinstance(parent, ast.Call) and parent.func is node:
            return "call", f"{owner}.{short}()"
        how = {ast.Store: "write", ast.Del: "delete"}.get(type(node.ctx), "read")
        return how, f"{owner}.{short}" + (" = …" if how == "write" else "")
    if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in _NAMED
            and len(node.args) > 1 and isinstance(node.args[1], ast.Constant) and node.args[1].value == short):  # fmt: skip
        return "getattr", ast.unparse(node)[:60]
    return None


def _counts(rows: list[tuple[int, str, str, str]]) -> str:
    def word(how: str, n: int) -> str:
        return f"{n} getattr/setattr" if how == "getattr" else _s(n, how)

    return ", ".join(word(h, n) for h in _HOWS if (n := sum(r[1] == h for r in rows)))


def attribute_uses(
    root: Path, name: str, *, path: str | None = None, outside: str | None = None
) -> dict[str, Any]:
    """``attribute .NAME`` / ``callers .NAME``: every use of attribute or method NAME on any object (reads, writes,
    calls, deletes, ``getattr`` with the name as a literal), grouped by file, with a count line. Receivers are
    not resolved, so no class is chosen silently; a file with conflict markers is read on its "ours" side."""
    root, rel, parts = _start(root, path, name.lstrip("."), "an attribute name")
    short = parts[-1]
    if rel and not rel.endswith(".py"):
        return _python_only(root, rel, "attributes")
    files, other = _files(root, [short], rel)
    if outside:
        files = [f for f in files if not (f == outside or f.startswith(outside.rstrip("/") + "/"))]
    found: dict[str, list[tuple[int, str, str, str]]] = {}
    for each in files:
        for _rel, tree, where in lookup._trees(root, each)[:1]:
            for node, symbol, _cls, parent in lookup.walk_named(tree):
                use = _use(node, parent, short)
                if use:
                    line = where[node.lineno - 1] if where else node.lineno
                    found.setdefault(each, []).append(
                        (line, use[0], use[1], symbol or "(module level)")
                    )
    looked = f"looked at: {_s(len(files), 'Python file')} whose text has the word {short}"
    tail = (
        [f"{_s(other, 'non-Python file')} mention{'s' if other == 1 else ''} {short} (not read)"]
        if other
        else []
    )
    every = [r for rows in found.values() for r in rows]
    if not every:
        return _done(
            root, [f"no use of .{short} found ({looked})", *tail], [], {"found": False, "uses": 0}
        )
    lines = [f".{short}: {_s(len(every), 'use')} in {_s(len(found), 'file')} ({_counts(every)}), on any object: "
             f"receiver types are not checked ({looked})"]  # fmt: skip
    shown, limit = 0, MAX_ROWS * 2
    later: list[str] = []
    for each, rows in sorted(found.items()):
        room = max(0, limit - shown)
        if not room:
            later.append(f"{each} ({len(rows)})")
            continue
        lines.append(f"{each} ({len(rows)}: {_counts(rows)})")
        lines += [
            f"  {n} {how} {written}  {symbol}" for n, how, written, symbol in sorted(rows)[:room]
        ]
        shown += min(room, len(rows))
        if len(rows) > room:
            lines.append(f"  ... and {len(rows) - room} more here: narrow with --path {each}")
    if later:
        more = ", ".join(later[:MAX_ROWS]) + (
            f", ... and {len(later) - MAX_ROWS} more" if len(later) > MAX_ROWS else ""
        )
        lines.append(f"{_s(len(later), 'more file')} past the row limit (uses each): {more}")
    return _done(
        root,
        lines + tail,
        sorted(found),
        {"found": True, "uses": len(every), "files": sorted(found)},
    )


def attribute(
    root: Path, name: str, *, cls: str | None = None, path: str | None = None
) -> dict[str, Any]:
    """``context attribute NAME [--class C] [--path FILE]``: where the attribute is assigned, with the value as
    written, the default when there is exactly one (class body, dataclass field or ``__init__``), then its reads
    inside and outside the defining class. Several classes and no ``--class``: listed with how to narrow.
    ``.NAME`` is :func:`attribute_uses`."""
    if name.startswith("."):
        return attribute_uses(root, name, path=path)
    root, rel, parts = _start(root, path, name, "an attribute name")
    short = parts[-1]
    if len(parts) == 2 and parts[0] not in ("self", "cls"):
        cls = cls or parts[0]
    if rel and not rel.endswith(".py"):
        return _python_only(root, rel, "attributes")
    files, other = _files(root, [short], rel)
    writes, reads = _writes(root, files, short, rel)
    _classes_with_dataclass(root, writes)
    owners: dict[str, str] = {}
    for w in writes:
        if w["owner"]:
            owners.setdefault(w["owner"], w["path"])
    looked = (f"looked at: {_s(len(files), 'Python file')} whose text has the word {short}: class bodies, dataclass "
              "fields, self/cls writes in methods, setattr, writes through other receivers"
              + (f", module level of {rel}" if rel else ""))  # fmt: skip
    tail = (
        [f"{_s(other, 'non-Python file')} mention{'s' if other == 1 else ''} {short} (not read)"]
        if other
        else []
    )
    paths = sorted({w["path"] for w in writes})
    lines: list[str]
    if not writes:
        lines = [f"no assignment of {short} found ({looked})"]
        if reads:
            lines.append(
                f"{_s(len(reads), 'read')} of {short} found, e.g. {reads[0]['path']}:{reads[0]['line']}; "
                f"every use on any object, by file: ananke context attribute .{short}"
            )
        return _done(root, lines + tail, paths, {"found": False, "writes": [], "default": None})
    if cls and cls not in owners:
        known = (
            ", ".join(sorted(owners))
            or "none (only writes through other receivers or at module level)"
        )
        lines = [f"no class {cls} assigns {short}; classes that do: {known} ({looked})"]
        return _done(root, lines + tail, paths, {"found": False, "writes": [], "default": None})
    if not cls and len(owners) > 1:
        listed = ", ".join(f"{c} ({p})" for c, p in sorted(owners.items()))
        first = sorted(owners)[0]
        lines = [f"{short} is assigned in {len(owners)} classes: {listed}; narrow with --class {first} "
                 f"(or {first}.{short})"]  # fmt: skip
        return _done(
            root, lines + tail, paths, {"found": True, "ambiguous": sorted(owners), "default": None}
        )
    chosen = cls or next(iter(owners), "")
    mine = [w for w in writes if w["owner"] == chosen] if chosen else writes
    rest = [w for w in writes if w not in mine and not w["owner"]]
    firsts = [w for w in mine if w["kind"] in ("in class body", "dataclass field", "in __init__")]
    lines = []
    default = firsts[0] if len(firsts) == 1 else None
    if default:
        lines.append(f"default: {chosen}.{short} {default['value']} ({default['path']}:{default['line']} "
                     f"{default['symbol']}, {default['kind']})")  # fmt: skip
    elif chosen:
        lines.append(f"no single default for {chosen}.{short}: {len(firsts)} first values (class body, dataclass "
                     "field or __init__); the writes:")  # fmt: skip
    lines += [f"assigned at ({len(mine)}):", *_rows([_write_row(w) for w in mine])]
    if rest:
        lines += [f"written through a receiver of unknown type ({len(rest)}, may be another class's {short}):",
                  *_rows([_write_row(w) for w in rest])]  # fmt: skip
    inside = [r for r in reads if chosen and r["owner"] == chosen]
    outside = [r for r in reads if not r["owner"]]
    if inside:
        lines += [f"read inside {chosen} ({len(inside)}):",
                  *_rows([f"{r['path']}:{r['line']} {r['symbol']}" for r in inside])]  # fmt: skip
    if outside:
        label = f"read outside {chosen}" if chosen else "read"
        lines += [f"{label} ({len(outside)}, receiver not resolved: may be another class's {short}):",
                  *_rows([f"{r['path']}:{r['line']} {r['symbol'] or '(module level)'}  through {r['receiver']}"
                          for r in outside])]  # fmt: skip
    found = {"found": True, "class": chosen, "default": default, "writes": mine + rest}
    return _done(root, lines + tail, paths, found)


# ── handlers: which except clause catches an exception, and what it does ─────────────────────────────────────


def _builtin(name: str) -> type[BaseException] | None:
    found = getattr(builtins, name, None)
    return found if isinstance(found, type) and issubclass(found, BaseException) else None


def _bases(root: Path, graph: Any, name: str) -> list[str]:
    """The base names written on the project class ``name`` (its first definition the graph knows)."""
    node = next(
        (n for n in graph.nodes if n.kind == "class" and n.name.rsplit(".", 1)[-1] == name), None
    )
    tree = lookup._tree(root, node.path) if node else None
    for cls in (c for c in ast.walk(tree) if isinstance(c, ast.ClassDef)) if tree else ():
        if cls.name == name:
            return [_chain(b).rsplit(".", 1)[-1] for b in cls.bases]
    return []


def _family(root: Path, graph: Any, name: str) -> tuple[dict[str, str], dict[str, str], bool]:
    """Superclasses and subclasses of ``name`` (each with where the relation comes from: ``built-in`` or
    ``project``), and whether ``except Exception`` catches it."""
    supers: dict[str, str] = {}
    todo, done = [name], set()
    while todo:
        cur = todo.pop()
        done.add(cur)
        found = _builtin(cur)
        if found is not None:
            supers.update({c.__name__: "built-in" for c in found.__mro__[1:] if c.__name__ != cur})
            continue
        for base in _bases(root, graph, cur):
            known = any(
                n.kind == "class" and n.name.rsplit(".", 1)[-1] == base for n in graph.nodes
            )
            supers.setdefault(
                base,
                "built-in" if _builtin(base) else "project" if known else "outside the project",
            )
            todo += [base] if base not in done else []
    supers.pop(name, None)
    for broad in ("Exception", "BaseException", "object"):
        supers.pop(broad, None)
    top = _builtin(name)
    by_exception = (
        issubclass(top, Exception) if top else True
    )  # a project class: assumed an Exception
    subs = {c.__name__: "built-in" for c in vars(builtins).values()
            if top and isinstance(c, type) and issubclass(c, top) and c is not top}  # fmt: skip
    names = {n.node_id: n.name.rsplit(".", 1)[-1] for n in graph.nodes if n.kind == "class"}
    parents: dict[str, set[str]] = {}
    for e in graph.edges:
        if e.kind == "inherits" and e.source in names and e.target in names:
            parents.setdefault(names[e.source], set()).add(names[e.target])
    listed = lookup._git(root, "grep", "-h", "-E", r"^[[:space:]]*class[[:space:]]", "--", "*.py")
    for match in (_CLASS_LINE.match(line) for line in listed.splitlines()):
        if match:
            written = {
                w.rsplit(".", 1)[-1] for w in re.findall(r"[\w.]+", match.group(2).split(")")[0])
            }
            parents.setdefault(match.group(1), set()).update(written)
    grew = True
    while grew:
        grew = False
        for child, ups in parents.items():
            if child not in subs and child != name and ups & ({name} | set(subs)):
                subs[child], grew = "project", True
    return supers, subs, by_exception


def _logs(node: ast.AST) -> bool:
    return isinstance(node, ast.Call) and _chain(node.func).rsplit(".", 1)[-1] in _LOGS


def _body(stmts: list[ast.stmt]) -> Any:
    """Every node of a handler body, not entering nested definitions."""
    todo: list[ast.AST] = list(stmts)
    while todo:
        node = todo.pop(0)
        yield node
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)):
            todo += list(ast.iter_child_nodes(node))


def _roles(handler: ast.ExceptHandler) -> str:
    """What the handler does, from a CLOSED list: re-raises, raises OTHER('first string'), returns, continues,
    breaks, logs and goes on, swallows; anything else is ``goes on (other statements)``."""
    found: list[str] = []
    for node in _body(handler.body):
        role = ""
        if isinstance(node, ast.Raise):
            exc = node.exc
            if exc is None or (isinstance(exc, ast.Name) and exc.id == handler.name):
                role = "re-raises"
            elif isinstance(exc, ast.Call):
                first = next(
                    (
                        a.value
                        for a in exc.args
                        if isinstance(a, ast.Constant) and isinstance(a.value, str)
                    ),
                    None,
                )
                role = (
                    f"raises {_chain(exc.func)}({first!r})"
                    if first is not None
                    else f"raises {_chain(exc.func)}(...)"
                )
            else:
                role = f"raises {_one(exc)}"
        elif isinstance(node, ast.Return):
            role = f"returns {_one(node.value)}" if node.value is not None else "returns"
        elif isinstance(node, (ast.Continue, ast.Break)):
            role = "continues" if isinstance(node, ast.Continue) else "breaks"
        if role and role not in found:
            found.append(role)
    if found:
        return "; ".join(found)
    if all(isinstance(s, ast.Pass) or (isinstance(s, ast.Expr) and isinstance(s.value, ast.Constant))
           for s in handler.body):  # fmt: skip
        return "swallows"
    return (
        "logs and goes on"
        if any(_logs(n) for n in _body(handler.body))
        else "goes on (other statements)"
    )


def handlers(
    root: Path, exception: str, *, path: str | None = None, broad: bool = False
) -> dict[str, Any]:
    """``context handlers EXC [--path FILE] [--broad]``: every ``except`` clause naming the exception, alone, in a
    tuple, or a superclass or subclass of it (the relation is said), with its symbol and what it does. Bare ``except:``
    and ``except Exception`` are counted as "also catches it", listed only with ``broad``."""
    from ananke.plexus.context import fresh_graph

    root, rel, parts = _start(root, path, exception, "an exception name")
    short = parts[-1]
    if rel and not rel.endswith(".py"):
        return _python_only(root, rel, "except clauses")
    supers, subs, by_exception = _family(root, fresh_graph(root), short)
    # a built-in superclass (ValueError for a project error) catches it like a broad handler: counted, --broad lists
    outer = {n for n, o in supers.items() if o == "built-in" and _builtin(short) is None}
    words = [short, *sorted(set(supers) - outer), *sorted(subs)]
    listed = lookup._git(root, "grep", "-n", "-E", r"^[[:space:]]*except", "--", rel or "*.py")
    hits = lookup._hits(listed)
    word = re.compile(r"\b(" + "|".join(map(re.escape, words)) + r")\b")
    outer_word = (
        re.compile(r"\b(" + "|".join(map(re.escape, sorted(outer))) + r")\b") if outer else None
    )
    wide = [(p, t) for p, _, t in hits if _BROAD_TEXT.match(t)
            and (by_exception or "Exception" not in t.replace("BaseException", ""))]  # fmt: skip
    wider = [
        (p, t) for p, _, t in hits if outer_word and outer_word.search(t) and not word.search(t)
    ]
    keep = {p for p, _, t in hits if word.search(t) or t.rstrip().endswith("(")}
    keep |= {p for p, _ in wide + wider} if broad else set()
    files = sorted(keep)[: lookup.MAX_ATTRIBUTE_FILES]
    rows: list[dict[str, Any]] = []
    for p, node, symbol, _, _, line in _nodes(root, files):
        if not isinstance(node, ast.ExceptHandler):
            continue
        caught = (
            node.type.elts if isinstance(node.type, ast.Tuple) else [node.type] if node.type else []
        )
        named = [_chain(c).rsplit(".", 1)[-1] for c in caught]
        relation = None
        if short in named:
            relation = "in a tuple" if len(named) > 1 else ""
        elif hit := next((n for n in named if n in supers and (broad or n not in outer)), None):
            relation = f"superclass of {short} ({supers[hit]}), catches it"
        elif hit := next((n for n in named if n in subs), None):
            relation = f"subclass of {short} ({subs[hit]}), catches part of it"
        elif broad and (not named or {"Exception", "BaseException"} & set(named)):
            relation = "broad"
        if relation is None:
            continue
        clause = f"except {ast.unparse(node.type)}" if node.type else "except:"
        clause += f" as {node.name}" if node.name else ""
        text = f"{p}:{line} {symbol or '(module level)'}  {clause}" + (
            f"  {relation}" if relation else ""
        )
        rows.append({"path": p, "line": line, "symbol": symbol, "relation": relation or "names it",
                     "roles": _roles(node), "text": f"{text}  -> {_roles(node)}"})  # fmt: skip
    rows.sort(key=lambda r: (r["path"], r["line"]))
    named_rows = [
        r
        for r in rows
        if r["relation"] != "broad" and "(built-in), catches it" not in r["relation"]
    ]
    bare = sum(1 for _, t in wide if re.match(r"^\s*except\s*:", t))
    also = (f"also catches it: {_s(len(wide), 'broad handler')} (bare except: {bare}, except Exception: "
            f"{len(wide) - bare})")  # fmt: skip
    if wider:
        also += f" and {_s(len(wider), 'handler')} of a built-in superclass ({', '.join(sorted(outer))})"
    also += ", counted from the text" + ("" if broad else "; list them with --broad")
    related = [f"{n} ({o})" for n, o in [*supers.items(), *sorted(subs.items())]]
    relations = ", ".join(related[:6]) + (
        f" and {len(related) - 6} more" if len(related) > 6 else ""
    )
    looked = (f"looked at: the except lines of {rel or 'every Python file'}, then {_s(len(files), 'file')} whose "
              f"except lines name {', '.join(words[:6])}" + (" ..." if len(words) > 6 else "")
              + f"; related classes: {relations or 'none known'}")  # fmt: skip
    if named_rows:
        lines = [
            f"{_s(len(named_rows), 'except clause')} catch {short} or a related class ({looked}):"
        ]
    else:
        lines = [f"no except clause names {short}, a superclass or a subclass of it ({looked})"]
    lines += _rows([r["text"] for r in rows], 40)
    if wide or wider:
        lines.append(also)
    return _done(root, lines, [r["path"] for r in rows], {"found": bool(named_rows), "rows": rows,
                                                          "broad": len(wide) + len(wider)})  # fmt: skip


# ── keyword_calls: the calls of a function that pass a keyword ─────────────────────────────────────────────────


def _position(root: Path, name: str, rel: str | None, keyword: str) -> tuple[int, str] | str | None:
    """Where ``keyword`` stands among the positional parameters of the one definition of ``name``: (index,
    ``path:line``); ``"absent"`` when that definition has no such parameter; None when no single one is known."""
    from ananke.plexus.context import _matches, _where, fresh_graph

    found = [n for n in _matches(fresh_graph(root), name, rel) if n.kind in ("function", "method")]
    if len(found) != 1:
        return None
    node, line = found[0], int(str(found[0].metadata.get("line", 0)) or 0)
    tree = lookup._tree(root, node.path)
    short = name.rsplit(".", 1)[-1]
    for fn in (
        (f for f in ast.walk(tree) if isinstance(f, (ast.FunctionDef, ast.AsyncFunctionDef)))
        if tree
        else ()
    ):
        if fn.name == short and fn.lineno <= line <= (fn.end_lineno or line):
            params = [a.arg for a in [*fn.args.posonlyargs, *fn.args.args]][
                1 if node.kind == "method" else 0 :
            ]
            names = params + [a.arg for a in fn.args.kwonlyargs]
            if keyword in params:
                return params.index(keyword), _where(node)
            return None if fn.args.kwarg else ("absent" if keyword not in names else None)
    return None


def _place(row: str) -> tuple[str, int]:
    path, _, rest = row.partition(":")
    return path, int(rest.split(" ", 1)[0])


def _same(node: ast.AST, value: str) -> bool | None:
    """Whether the expression is the literal ``value``; None when it is not a literal (cannot tell)."""
    try:
        literal = ast.literal_eval(node)
    except (ValueError, TypeError, SyntaxError, MemoryError, RecursionError):
        return None
    return ast.unparse(node) == value or str(literal) == value or repr(literal) == value


def call_lines(root: Path, name: str, *, path: str | None = None,
               outside: str | None = None) -> dict[str, Any]:  # fmt: skip
    """``context callers NAME --args``: every call of NAME (by its last name, as ``--with`` finds them), one row each
    with the call as written: its arguments, positional and by keyword (80 characters at most)."""
    from ananke.plexus.context import _inside, _left_out

    root, _, parts = _start(root, path, name, "a function name")
    away = _inside(root, outside) if outside else None
    short = parts[-1]
    files, _ = _files(root, [short], None)
    rows = [
        f"{p}:{line} {symbol or '(module level)'}  {_one(node)}"
        for p, node, symbol, _, _, line in _nodes(root, files)
        if isinstance(node, ast.Call)
        and _chain(node.func).rsplit(".", 1)[-1] == short
        and not _left_out(p, away)
    ]
    rows.sort(key=_place)
    lines = [f"{_s(len(rows), 'call')} of {short}, with the arguments as written (calls by name, receivers not "
             "checked):", *_rows(rows)]  # fmt: skip
    if not rows:
        lines.append(f"(looked at: {_s(len(files), 'Python file')} whose text has the word {short}"
                     + (f", leaving out {away}" if away else "") + ")")  # fmt: skip
    shown = rows[:MAX_ROWS]
    return _done(
        root, lines, [r.split(":", 1)[0] for r in shown], {"found": bool(rows), "calls": len(rows)}
    )


def keyword_calls(root: Path, name: str, keyword: str, *, path: str | None = None,
                  outside: str | None = None) -> dict[str, Any]:  # fmt: skip
    """``context callers NAME --with KW[=VALUE]``: only the calls that pass the keyword (with that literal value);
    a value passed by position is matched from the single definition's parameters; ``**kwargs``, ``*args`` and a
    value that is not a literal are counted as "cannot tell", never dropped."""
    from ananke.plexus.context import _inside, _left_out

    root, rel, parts = _start(root, path, name, "a function name")
    kw, has_value, value = keyword.partition("=")
    if not _WORD.match(kw):
        raise _error(
            "INVALID_REQUEST", f"--with {keyword!r}: give KW or KW=VALUE, as in hooks=True"
        )
    away = _inside(root, outside) if outside else None
    short = parts[-1]
    place = _position(root, name, rel, kw)
    files, _ = _files(root, [short], None)
    total, kept, unknown, out, by_position = 0, [], [], 0, 0
    for p, node, symbol, _, _, line in _nodes(root, files):
        if (
            not isinstance(node, ast.Call)
            or _chain(node.func).rsplit(".", 1)[-1] != short
            or _left_out(p, away)
        ):
            continue
        total += 1
        where = f"{p}:{line} {symbol or '(module level)'}"
        given = next((k.value for k in node.keywords if k.arg == kw), None)
        how = f"{kw}="
        if given is None and isinstance(place, tuple):
            plain = [a for a in node.args if not isinstance(a, ast.Starred)]
            if len(plain) == len(node.args) and len(plain) > place[0]:
                given, how = (
                    plain[place[0]],
                    f"by position {place[0] + 1} (from the definition {place[1]}): ",
                )
        if given is None:
            spread = [f"**{_one(k.value)}" for k in node.keywords if k.arg is None]
            spread += [f"*{_one(a.value)}" for a in node.args if isinstance(a, ast.Starred)]
            if spread:
                unknown.append(f"{where}  {', '.join(spread)}")
            else:
                out += 1
                by_position += place is None and bool(node.args)
            continue
        same = _same(given, value) if has_value else True
        if same is None:
            unknown.append(f"{where}  {how}{_one(given)} (not a literal)")
        elif same:
            kept.append(f"{where}  {how}{_one(given)}")
        else:
            out += 1
    asked = keyword if has_value else kw
    head = (
        f"{_s(len(kept), 'call')} of {short} pass{'es' if len(kept) == 1 else ''} {asked}: {out} filtered "
        f"out (no {kw}= or another value), {len(unknown)} cannot tell (**kwargs, *args or not a literal)"
    )
    lines = [head]
    if place == "absent":
        lines.append(f"{kw} is not a parameter of {name} (its one definition)")
    if by_position:
        lines.append(f"{by_position} of the calls filtered out pass arguments by position, not matched to {kw}: "
                     f"{name} has no single definition to read its parameters from (narrow with --path)")  # fmt: skip
    kept.sort(key=_place)
    unknown.sort(key=_place)
    lines += _rows(kept)
    if unknown:
        lines += [f"cannot tell ({len(unknown)}):", *_rows(unknown)]
    if not kept:
        lines.append(f"(looked at: {_s(total, 'call')} of {short} in {_s(len(files), 'Python file')} whose text "
                     f"has the word {short}" + (f", leaving out {away}" if away else "") + ")")  # fmt: skip
    return _done(root, lines, [r.split(":", 1)[0] for r in kept], {"found": bool(kept), "calls": total,
                                                                   "filtered": out, "unknown": len(unknown)})  # fmt: skip
