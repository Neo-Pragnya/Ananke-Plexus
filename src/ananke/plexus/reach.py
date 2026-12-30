"""How tests and calls reach a name, read from the source at question time (graph-first.md §2.1, §5).

- :class:`Fixtures`: pytest fixtures by parameter name, with pytest's own lookup rule (the test's module, then the
  ``conftest.py`` files from its folder up to the root) and the autouse fixtures in force for a test file. Feeds
  ``context tests`` its "through fixture" links; nothing is stored.
- :func:`import_uses`: ``context callers NAME`` for a name the project does not define as a symbol: a function of
  the standard library or a dependency (``json.loads``, ``loads``), a builtin (``int``), or a module (``json``, or
  one of the project's own). Calls are resolved by import binding: ``import json`` then ``json.loads(``, ``from
  json import loads`` then ``loads(``, aliases of both. Python files only.
"""

from __future__ import annotations

import ast
import builtins
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from ananke.plexus.lookup import _aliases, _git, _trees, walk_named

if TYPE_CHECKING:
    from ananke.plexus.graph.models import GraphSnapshot

# A decorator makes a fixture when the last part of its dotted name is one of these (``pytest.fixture``,
# ``pytest.fixture(autouse=True)``, ``fixture``, ``pytest_asyncio.fixture``). Closed list.
FIXTURE_DECORATORS = frozenset({"fixture", "yield_fixture"})
MAX_FILES = 200
_BUILTINS = frozenset(dir(builtins))


@dataclass(frozen=True)
class Fixture:
    name: str
    path: str
    line: int  # the ``def`` line
    autouse: bool


def _dotted(node: ast.AST) -> str:
    parts = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if not isinstance(node, ast.Name):
        return ""
    parts.append(node.id)
    return ".".join(reversed(parts))


def _fixture(node: ast.FunctionDef | ast.AsyncFunctionDef) -> bool | None:
    """``None`` when not a fixture, else whether it is autouse."""
    for decorator in node.decorator_list:
        call = decorator if isinstance(decorator, ast.Call) else None
        name = _dotted(call.func if call else decorator)
        if name.rsplit(".", 1)[-1] in FIXTURE_DECORATORS:
            return any(
                k.arg == "autouse" and isinstance(k.value, ast.Constant) and k.value.value is True
                for k in (call.keywords if call else [])
            )
    return None


def _folders(rel: str) -> list[str]:
    """The conftest.py files that apply to ``rel``, nearest first."""
    parts = rel.split("/")[:-1]
    return ["/".join([*parts[:cut], "conftest.py"]) for cut in range(len(parts), -1, -1)]


class Fixtures:
    """The fixtures defined in the test files, and the parameters of each test-file function."""

    def __init__(self, root: Path, test_files: list[str]) -> None:
        self.defs: dict[str, dict[str, Fixture]] = {}
        self.params: dict[
            tuple[str, str], tuple[int, list[str]]
        ] = {}  # (path, qualified name) -> (line, names)
        for rel in test_files:
            if not rel.endswith(".py"):
                continue
            for _, tree, _where in _trees(root, rel)[:1]:
                self._read(rel, tree)

    def _read(self, rel: str, tree: ast.Module) -> None:
        here = self.defs.setdefault(rel, {})
        items = [(n, "") for n in tree.body]
        items += [
            (n, f"{c.name}.") for c in tree.body if isinstance(c, ast.ClassDef) for n in c.body
        ]
        for node, prefix in items:
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            args = node.args
            names = [a.arg for a in [*args.posonlyargs, *args.args, *args.kwonlyargs]]
            names = [n for n in names if n not in ("self", "cls")]
            self.params[(rel, prefix + node.name)] = (node.lineno, names)
            autouse = _fixture(node)
            if autouse is not None:
                here.setdefault(node.name, Fixture(node.name, rel, node.lineno, autouse))

    def is_fixture(self, rel: str, name: str) -> bool:
        return name.rsplit(".", 1)[-1] in self.defs.get(rel, {})

    def visible(self, rel: str, name: str) -> Fixture | None:
        """The fixture a parameter ``name`` of a function in ``rel`` gets: its module first, then conftest files."""
        for where in [rel, *_folders(rel)]:
            found = self.defs.get(where, {}).get(name)
            if found is not None:
                return found
        return None

    def autouse(self, rel: str) -> list[Fixture]:
        """Autouse fixtures in force in ``rel``, nearest first; a nearer fixture hides one of the same name."""
        out: dict[str, Fixture] = {}
        for where in [rel, *_folders(rel)]:
            for fixture in self.defs.get(where, {}).values():
                if fixture.autouse:
                    out.setdefault(fixture.name, fixture)
        return list(out.values())

    def requested(self, rel: str, name: str) -> list[tuple[str, Fixture | None]]:
        """The parameters of a test-file function that name fixtures: each with the fixture, or ``None`` when no
        fixture of that name is defined in the project (pytest's own, or a plugin's)."""
        _, names = self.params.get((rel, name), (0, []))
        if not name.rsplit(".", 1)[-1].startswith("test") and not self.is_fixture(rel, name):
            return []
        return [(n, self.visible(rel, n)) for n in names]


def fixture_label(fixture: Fixture | None, name: str) -> str:
    if fixture is None:
        return f"{name}*"  # the answer's footer: not defined in this project
    return f"{name} ({fixture.path}:{fixture.line}{', autouse' if fixture.autouse else ''})"


# ── calls to names the project does not define ───────────────────────────────────────────────────


def _project_module(graph: GraphSnapshot, dotted: str) -> str:
    """The module file of the project that a leading part of ``dotted`` names at an import root, else "": ``a/b.py``
    is ``a.b`` when ``a/`` is not itself inside a package (a nested ``pkg/x/json.py`` is ``pkg.x.json``, not ``json``)."""
    files = [n.path for n in graph.nodes if n.kind == "file" and n.path.endswith(".py")]
    packages = {p[: -len("/__init__.py")] for p in files if p.endswith("/__init__.py")}
    parts = dotted.split(".")
    for path in files:
        stem = path[:-3].removesuffix("/__init__")
        for cut in range(1, len(parts) + 1):
            tail = "/".join(parts[:cut])
            if stem == tail or (
                stem.endswith("/" + tail) and stem[: -len(tail) - 1] not in packages
            ):
                return path
    return ""


def _group(full: str, query: str) -> str:
    """The shortest leading part of ``full`` that is ``query`` (or ends in ``.query``), else ""; so ``loads``
    groups ``json.loads`` and ``firing`` groups ``kiln.firing.read_log`` under ``kiln.firing``."""
    parts = full.split(".")
    for cut in range(1, len(parts) + 1):
        lead = ".".join(parts[:cut])
        if lead == query or lead.endswith("." + query):
            return lead
    return ""


def _bound(tree: ast.Module) -> set[str]:
    """Names bound at module level by a definition or an assignment (a builtin of that name is hidden)."""
    names: set[str] = set()
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            names.add(node.name)
        elif isinstance(node, (ast.Assign, ast.AnnAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            names |= {t.id for t in targets if isinstance(t, ast.Name)}
    return names


def _file_uses(rel: str, tree: ast.Module, query: str) -> list[tuple[str, int, str, str, str]]:
    """(group, line, enclosing symbol, how, as written) for each use of ``query`` and each import line it needs."""
    aliases = _aliases(tree, rel)
    local = _bound(tree)
    uses: list[tuple[str, int, str, str, str]] = []
    imports: list[tuple[ast.Import | ast.ImportFrom, str]] = []
    for node, symbol, _cls, parent in walk_named(tree):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            imports.append((node, symbol))
            continue
        if not isinstance(node, (ast.Name, ast.Attribute)) or isinstance(parent, ast.Attribute):
            continue
        written = _dotted(node)
        if not written or not isinstance(getattr(node, "ctx", None), ast.Load):
            continue
        head, _, rest = written.partition(".")
        if head in aliases:
            full = aliases[head] + ("." + rest if rest else "")
        elif head in _BUILTINS and head not in local and not rest:
            full = f"builtins.{head}"
        else:
            continue
        group = _group(full, query)
        if group:
            how = "called" if isinstance(parent, ast.Call) and parent.func is node else "used"
            uses.append((group, node.lineno, symbol, how, written))
    groups = sorted({u[0] for u in uses})
    rows = list(uses)
    for node, symbol in imports:
        for alias in node.names:
            plain = isinstance(node, ast.Import) and alias.asname is None
            target = alias.name if plain else aliases.get(alias.asname or alias.name, "")
            group = _group(target, query) or next(
                (g for g in groups if g.startswith(target + ".")), ""
            )
            if target and group:
                rows.append((group, node.lineno, symbol, "imported", ast.unparse(node)[:100]))
                break
    return sorted(set(rows))


def _uses_by_group(
    root: Path, files: list[str], name: str
) -> dict[str, list[tuple[str, int, str, str, str]]]:
    """Import lines and uses of ``name`` in these files, by the dotted name they bind: (path, line, symbol, how, as
    written) each, lines as on disk (a file with conflict markers is read on its "ours" side)."""
    found: dict[str, list[tuple[str, int, str, str, str]]] = {}
    for each in files[:MAX_FILES]:
        for path, tree, where in _trees(root, each)[:1]:
            for full, line, symbol, how, written in _file_uses(path, tree, name):
                on_disk = where[line - 1] if where else line
                found.setdefault(full, []).append((path, on_disk, symbol, how, written))
    return found


def module_imports(root: Path, graph: GraphSnapshot, module: str, rel: str | None, *, outside: str | None = None,
                   limit: int = 12) -> dict[str, Any]:  # fmt: skip
    """``callers tests/helper.py``: the import lines that bind this module file and the uses through them, in every
    form a sibling or a package uses (``import helper``, ``from helper import x``, ``from tests import helper``,
    ``from . import helper``). A name binds the file when its parts are the file's last path parts and the importing
    file lies under the folder left over (the import root a test runner or a source layout puts on the path)."""
    from ananke.plexus.context import ContextError

    paths = {n.path for n in graph.nodes if n.kind == "file"}
    if module not in paths or not module.endswith(".py"):
        raise ContextError(
            "NOT_FOUND",
            f"{module} is not a Python module of this project (looked at: the graph's files)",
        )
    parts = module[:-3].removesuffix("/__init__").split("/")
    names = {".".join(parts[cut:]): "/".join(parts[:cut]) for cut in range(len(parts))}
    # the package at its import root (``src/pkg``): any file of the project may import it by that name, a test beside
    # ``src/`` too, unless a package of the same name lies at another root
    roots = {p.removesuffix("/__init__.py") for p in paths if p.endswith("/__init__.py")}
    roots = {p for p in roots if p.rpartition("/")[0] not in roots}
    everywhere = {full for full, folder in names.items() if [r for r in roots if r.split("/")[-1] == full.split(".")[0]]
                  == [f"{folder}/{full.split('.')[0]}".lstrip("/")]}  # fmt: skip
    files = (
        [rel]
        if rel
        else sorted(
            (
                _git(root, "grep", "-l", "-w", "-I", "--untracked", "-e", parts[-1], "--", "*.py")
                or ""
            ).splitlines()
        )
    )
    if outside:
        files = [f for f in files if not (f == outside or f.startswith(outside.rstrip("/") + "/"))]
    sites = [
        (full, site)
        for full, group in _uses_by_group(root, files, parts[-1]).items()
        if full in names
        for site in group
        if not names[full] or full in everywhere or site[0].startswith(names[full] + "/")
    ]
    bound = sorted({full for full, _ in sites})
    importers = {s[0] for _, s in sites if s[3] == "imported"}
    lines = [f"{module} is a module of this project, imported as {', '.join(bound) or 'nothing found'}; its import "
             f"lines and uses, resolved by import binding (imported in {_s_files(len(importers))}):"]  # fmt: skip
    for how in ("imported", "called", "used"):
        group = sorted({s for _, s in sites if s[3] == how})
        if group:
            lines.append(f"{how} at ({len(group)}):")
            lines += [f"{p}:{n} {s or '(module level)'}  {w}" for p, n, s, _h, w in group[:limit]]
            if len(group) > limit:
                lines.append(f"... and {len(group) - limit} more")
    read = min(len(files), MAX_FILES)
    lines.append(f"(looked at: imports and uses in {rel or _s_files(read) + ' that mention ' + parts[-1]}, as "
                 f"{', '.join(sorted(names))}; importlib, sys.path edits and names another module passes on are not followed)")  # fmt: skip
    return {"name": module, "resolved": 0, "source_uses": len(sites), "other_mentions": 0, "possible_calls": 0,
            "found": bool(sites), "outside_applied": True, "text": "\n".join(lines) + "\n"}  # fmt: skip


def _s_files(n: int) -> str:
    return f"{n} Python file{'' if n == 1 else 's'}"


@dataclass(frozen=True)
class Alias:
    """A name bound by ``import M as NAME`` or ``from M import X as NAME``: where, and what it stands for."""

    path: str
    line: int
    target: str  # absolute dotted name: "pkg.mod" for a module, "pkg.mod.X" for a name from it
    written: str  # the import line as written (stripped, at most 120 characters)


def import_aliases(root: Path, name: str, rel: str | None = None) -> list[Alias]:
    """Where ``name`` is bound by an import with ``as`` (in ``rel`` only when given): Python files whose text holds
    ``as NAME``, read by ``ast``; relative imports made absolute from the file's package."""
    if not name.isidentifier():
        return []
    spec = [rel] if rel else ["*.py"]
    listed = (
        _git(root, "grep", "-l", "-w", "-I", "--untracked", "-e", f"as {name}", "--", *spec) or ""
    )
    found: list[Alias] = []
    for each in sorted(listed.splitlines())[:MAX_FILES]:
        for path, tree, where in _trees(root, each)[:1]:
            lines = _source_lines(root, path)
            for node in ast.walk(tree):
                if not isinstance(node, ast.Import | ast.ImportFrom):
                    continue
                for alias in node.names:
                    if alias.asname != name:
                        continue
                    if isinstance(node, ast.Import):
                        target = alias.name
                    else:
                        base = _absolute_module(path, node.module or "", node.level)
                        target = f"{base}.{alias.name}" if base else alias.name
                    line = where[node.lineno - 1] if where else node.lineno
                    text = lines[line - 1].strip()[:120] if 0 < line <= len(lines) else ""
                    found.append(Alias(path, line, target, text))
    return sorted(set(found), key=lambda a: (a.path, a.line))


def _absolute_module(path: str, module: str, level: int) -> str:
    """``from ..x import y`` in ``a/b/c.py`` names ``a.x``: the package of the file, ``level - 1`` steps up."""
    if not level:
        return module
    parts = path[:-3].split("/")[:-1]  # the file's package
    parts = parts[: len(parts) - (level - 1)] if level > 1 else parts
    return ".".join([*parts, module] if module else parts)


def _source_lines(root: Path, rel: str) -> list[str]:
    from ananke.plexus.context import source_text

    try:
        return source_text(root, rel).splitlines()
    except OSError:
        return []


def import_uses(root: Path, graph: GraphSnapshot, name: str, rel: str | None, *, outside: str | None = None,
                limit: int = 12) -> dict[str, Any] | None:  # fmt: skip
    """``callers NAME [--path FILE]`` for a name bound by an import (or a builtin): import lines, calls and other
    uses, each with its enclosing symbol. ``None`` when no Python file looked at imports or uses it."""
    short = name.rsplit(".", 1)[-1]
    folder = rel is not None and (root / rel).is_dir()
    if rel is not None and folder:  # a folder: the Python files under it that mention the name
        listed = _git(root, "grep", "-l", "-w", "-I", "--untracked", "-e", short, "--",
                      f"{rel.rstrip('/')}/*.py") or ""  # fmt: skip
        files = sorted(listed.splitlines())
    elif rel is not None:
        files = [rel]
    else:
        listed = (
            _git(root, "grep", "-l", "-w", "-I", "--untracked", "-e", short, "--", "*.py") or ""
        )
        files = sorted(listed.splitlines())
    if outside:
        files = [f for f in files if not (f == outside or f.startswith(outside.rstrip("/") + "/"))]
    if rel is not None and not folder and not rel.endswith(".py"):
        text = (
            f"calls by import binding are read for Python files only; {rel} is not one, so its uses of "
            f"{short} are not resolved (not supported for this language yet): git grep -n -w {short} -- {rel}\n"
        )
        return {"name": name, "resolved": 0, "source_uses": 0, "other_mentions": 0, "possible_calls": 0,
                "text": text}  # fmt: skip
    found = _uses_by_group(root, files, name)
    if (
        not found
        and (
            rel is not None or files
        )  # files mention it, none uses it: 0 uses, not "no symbol named"
        and "." in name
        and name.split(".", 1)[0] in sys.stdlib_module_names
    ):
        # a standard-library function the file or folder does not use: say so, not "no symbol named"
        read = len(files[:MAX_FILES])
        text = (
            f"0 uses of {name} in {rel or 'the repository'} ({name} is defined outside this project (standard "
            f"library); looked at the imports and calls of {read} Python file{'' if read == 1 else 's'} "
            + (
                "there); the rest of the repository: ananke context callers " + name
                if rel
                else "that mention " + short + "; a mention in a string or comment is not a use)"
            )
            + "\n"
        )
        return {"name": name, "resolved": 0, "source_uses": 0, "other_mentions": 0, "possible_calls": 0,
                "outside_project": [], "outside_applied": True, "text": text}  # fmt: skip
    if not found:
        return None
    lines: list[str] = []
    total = 0
    for full, sites in sorted(found.items()):
        head = full.split(".", 1)[0]
        if head == "builtins":
            origin = "a builtin, defined outside this project"
        elif _project_module(graph, full):
            origin = f"a module of this project ({_project_module(graph, full)})"
        elif head in sys.stdlib_module_names:
            origin = "defined outside this project (standard library)"
        else:
            origin = "defined outside this project (a dependency or another installed module)"
        in_file = f" in {rel}" if rel else ""
        lines.append(
            f"{full} is {origin}; its import lines and uses{in_file}, resolved by import binding:"
        )
        for how in ("called", "used", "imported"):
            group = [s for s in sites if s[3] == how]
            if group:
                lines.append(f"{how} at ({len(group)}):")
                lines += [
                    f"{p}:{n} {s or '(module level)'}  {w}" for p, n, s, _h, w in group[:limit]
                ]
                if len(group) > limit:
                    lines.append(f"... and {len(group) - limit} more")
        made = [(p, n, w) for p, n, _s, h, w in sites if h == "called"]
        if (
            made and full.rsplit(".", 1)[-1][:1].isupper()
        ):  # a class made here, not subclassed: what is called on it
            from ananke.plexus.flow import instance_calls

            if on := instance_calls(root, made, limit):
                lines += [
                    "methods called on the instances (receiver bound by the construction):",
                    *on,
                ]
        total += len(sites)
    read = min(len(files), MAX_FILES)
    looked = rel or f"{read} Python file{'' if read == 1 else 's'} that mention {short}"
    lines.append(
        f"(looked at: imports and calls in {looked}; text in strings and comments is not counted)"
    )
    if len(files) > MAX_FILES:
        lines.append(f"... {len(files) - MAX_FILES} more files not read: git grep -n -w {short}")
    return {"name": name, "resolved": 0, "source_uses": total, "other_mentions": 0, "possible_calls": 0,
            "outside_project": sorted(found), "outside_applied": True, "text": "\n".join(lines) + "\n"}  # fmt: skip
