"""Graph build, query, and impact services."""

import ast
import hashlib
import io
import json
import os
import posixpath
import re
import warnings
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from ananke.plexus.graph import receivers
from ananke.plexus.graph.javascript import (
    JS_SKIP_DIRS,
    JS_SUFFIXES,
    ModuleResolver,
    build_javascript,
    external_name,
    is_minified,
)
from ananke.plexus.graph.javascript import MAX_SOURCE_BYTES as JS_MAX_SOURCE_BYTES
from ananke.plexus.graph.javascript import _file_node as _js_file_node
from ananke.plexus.graph.javascript import _ImportRef as JsImportRef
from ananke.plexus.graph.javascript import _language as _js_language
from ananke.plexus.graph.javascript import _Linker as JsLinker
from ananke.plexus.graph.javascript import _Parsed as JsParsed
from ananke.plexus.graph.javascript import parse_file as parse_js_file
from ananke.plexus.graph.models import GraphEdge, GraphNode, GraphSnapshot, ImpactReport
from ananke.plexus.graph.notebook_files import WrittenFile, WrittenFiles, find_written
from ananke.plexus.graph.python_imports import (
    ROOT_MARKERS,
    FileImports,
    ImportStatement,
    ModuleIndex,
    Symbols,
    attribute_chain,
    import_statements,
    read_imports,
    resolve_imports,
)
from ananke.plexus.graph.rust import MAX_SOURCE_BYTES as RUST_MAX_SOURCE_BYTES
from ananke.plexus.graph.rust import RUST_SKIP_DIRS, RUST_SUFFIXES, build_rust
from ananke.plexus.graph.rust import _Crates as RustCrates
from ananke.plexus.graph.rust import _file_node as _rust_file_node
from ananke.plexus.graph.rust import _Parsed as RustParsed
from ananke.plexus.graph.rust import _Parser as RustParser

_SKIP_DIRS = {"node_modules", "site-packages", "__pycache__"}
_MAX_SOURCE_BYTES = 2_000_000
_MAX_NOTEBOOK_BYTES = 50_000_000  # outputs can make a notebook huge; only its source is used
_DATA_SUFFIXES = {
    ".csv", ".tsv", ".parquet", ".json", ".jsonl", ".xlsx", ".xls", ".feather", ".pkl", ".pickle",
    ".npy", ".npz", ".h5", ".hdf5", ".arrow", ".orc", ".avro",
}  # fmt: skip
_DATA_READERS = {
    "read_csv", "read_table", "read_parquet", "read_json", "read_excel", "read_feather", "read_pickle",
    "read_hdf", "read_orc", "load", "loadtxt", "genfromtxt",
}  # fmt: skip
_DATA_WRITERS = {
    "to_csv", "to_parquet", "to_json", "to_excel", "to_feather", "to_pickle", "to_hdf", "to_orc",
    "save", "savez", "savetxt",
}  # fmt: skip
# A hostile file can overflow the parser rather than fail its grammar; either way it just doesn't parse.
_PARSE_FAILURES = (SyntaxError, ValueError, RecursionError, MemoryError)
_PYTHON_CELL_MAGICS = {"%%time", "%%timeit", "%%capture", "%%prun"}  # the body is ordinary Python
_PATH_READERS = {"read_text", "read_bytes"}
_PATH_WRITERS = {"write_text", "write_bytes"}
_PATH_KEYWORDS = ("path", "filepath_or_buffer", "path_or_buf", "file", "fname")


def _iter_project_files(
    repository_root: Path, suffixes: tuple[str, ...], skip: frozenset[str] = frozenset()
) -> list[Path]:
    """Sources of the project itself: not hidden directories (.git, .venv, caches), dependencies or virtual
    environments (any directory holding a ``pyvenv.cfg``). Skipped folders aren't walked at all."""
    found = []
    for folder, directories, files in os.walk(repository_root):
        if "pyvenv.cfg" in files:
            directories.clear()
            continue
        directories[:] = [
            d
            for d in directories
            if not d.startswith(".") and d not in _SKIP_DIRS and d not in skip
        ]
        found += [Path(folder, name) for name in files if name.endswith(suffixes)]
    return sorted(found)


def _iter_python_files(repository_root: Path) -> list[Path]:
    return _iter_project_files(repository_root, (".py",))


def _parse_notebook_source(source: str) -> ast.Module:
    """Top-level ``await`` is valid in a notebook."""
    flags = ast.PyCF_ONLY_AST | ast.PyCF_ALLOW_TOP_LEVEL_AWAIT
    with warnings.catch_warnings():
        # invalid escapes in someone's notebook aren't this tool's output
        warnings.simplefilter("ignore", SyntaxWarning)
        tree: ast.Module = compile(source, "<notebook>", "exec", flags=flags)
    return tree


def _read_notebook(path: Path) -> tuple[str, list[tuple[int, int]], dict[str, object]]:
    """A notebook's Python as one module, without running anything.

    Returns the source, a map from each of its lines to ``(cell, line in cell)`` (both from 1) and metadata.
    Magics become ``pass`` so line numbers hold; a cell magic or a cell that doesn't parse is left out and listed.
    """
    if path.stat().st_size > _MAX_NOTEBOOK_BYTES:
        raise ValueError("notebook too large")
    return _read_notebook_text(path.read_text(encoding="utf-8"))


def _read_notebook_text(text: str) -> tuple[str, list[tuple[int, int]], dict[str, object]]:
    """:func:`_read_notebook` from the notebook file's text."""
    notebook = json.loads(text)
    cells = notebook["cells"]  # nbformat 3 has worksheets instead, and is reported as a parse error
    info = notebook.get("metadata", {})
    language = info.get("kernelspec", {}).get("language") or info.get("language_info", {}).get(
        "name", "python"
    )
    meta: dict[str, object] = {"notebook": True, "language": language}
    if language != "python":
        return "", [], meta
    lines: list[str] = []
    line_map: list[tuple[int, int]] = []
    unparsed: list[int] = []
    magics: dict[str, int] = {}
    code_cells = 0
    for number, cell in enumerate(cells, 1):
        if cell.get("cell_type") != "code":
            continue
        code_cells += 1
        raw = cell.get("source", "")
        text = "".join(raw) if isinstance(raw, list) else str(raw)
        magic_name = text.lstrip().split(maxsplit=1)[0] if text.lstrip().startswith("%%") else ""
        if magic_name and magic_name not in _PYTHON_CELL_MAGICS:
            # %%writefile, %%bash and the like: the body isn't this notebook's own Python
            unparsed.append(number)
            magics[magic_name] = magics.get(magic_name, 0) + 1
            continue
        cleaned = []
        for line in text.splitlines():
            body = line.lstrip()
            magic = body.startswith(("%", "!")) or body.endswith("?")
            cleaned.append(f"{line[: len(line) - len(body)]}pass" if magic else line)
        try:
            _parse_notebook_source("\n".join(cleaned))
        except _PARSE_FAILURES:
            unparsed.append(number)
            continue
        lines += cleaned
        line_map += [(number, i) for i in range(1, len(cleaned) + 1)]
    meta["code_cells"] = code_cells
    if unparsed:
        meta["unparsed_cells"] = unparsed
    if magics:
        meta["cell_magics"] = dict(sorted(magics.items()))
    return "\n".join(lines) + "\n", line_map, meta


def _literal(node: ast.expr | None) -> str | None:
    return node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) else None


def _data_access(call: ast.Call) -> list[tuple[str, str]]:
    """``(reads|writes, path)`` for a call naming a data file with a literal path.

    Computed paths aren't followed: a graph can only state what the source states.
    """
    func = call.func
    name = (
        func.attr
        if isinstance(func, ast.Attribute)
        else func.id
        if isinstance(func, ast.Name)
        else ""
    )
    first = call.args[0] if call.args else None
    keyword = next((k.value for k in call.keywords if k.arg in _PATH_KEYWORDS), None)
    target = _literal(first) or _literal(keyword)
    if name in _PATH_READERS | _PATH_WRITERS and isinstance(func, ast.Attribute):
        owner = func.value
        target = (
            _literal(owner.args[0])
            if isinstance(owner, ast.Call)
            and owner.args
            and getattr(owner.func, "id", "") == "Path"
            else None
        )
        access = ["reads"] if name in _PATH_READERS else ["writes"]
    elif name == "open":
        mode_node = call.args[1] if len(call.args) > 1 else None
        mode = _literal(mode_node) or _literal(
            next((k.value for k in call.keywords if k.arg == "mode"), None)
        )
        mode = mode or "r"
        access = [
            *(["reads"] if "r" in mode or "+" in mode else []),
            *(["writes"] if set(mode) & set("wax+") else []),
        ]
    elif name in _DATA_READERS:
        access = ["reads"]
    elif name in _DATA_WRITERS:
        access = ["writes"]
    else:
        return []
    if not target or posixpath.splitext(target)[1].lower() not in _DATA_SUFFIXES:
        return []
    return [(kind, target) for kind in access]


def _data_path(raw: str, rel_path: str, repository_root: Path) -> str | None:
    """A data path inside the repository, relative to its root. URLs and absolute paths are left out."""
    if "://" in raw or raw.startswith(("/", "~")) or "\\" in raw:
        return None
    here = posixpath.normpath(posixpath.join(posixpath.dirname(rel_path), raw))
    from_root = posixpath.normpath(raw)
    # a notebook runs from its own folder; a module usually runs from the repository root
    order = (here, from_root) if rel_path.endswith(".ipynb") else (from_root, here)
    inside = [p for p in order if p != ".." and not p.startswith("../")]
    if not inside:
        return None
    return next((p for p in inside if (repository_root / p).is_file()), inside[0])


def _module_name(rel_path: str) -> str:
    """``src/shop/cart.py`` → ``src.shop.cart``; ``pkg/__init__.py`` → ``pkg``."""
    parts = rel_path.removesuffix(".py").split("/")
    if parts[-1] == "__init__":
        parts = parts[:-1]
    return ".".join(parts)


def _doc(node: ast.AST) -> str:
    try:
        text = ast.get_docstring(node) or ""  # type: ignore[arg-type]
    except TypeError:
        return ""
    return text.strip().splitlines()[0][:200] if text.strip() else ""


def _unparse(node: ast.AST) -> str:
    try:
        return ast.unparse(node)
    except (RecursionError, MemoryError):  # an expression nested too deeply to print
        return "..."


def _signature(fn: ast.FunctionDef | ast.AsyncFunctionDef) -> str:
    args = _unparse(fn.args)
    returns = f" -> {_unparse(fn.returns)}" if fn.returns is not None else ""
    return (
        f"{'async ' if isinstance(fn, ast.AsyncFunctionDef) else ''}def {fn.name}({args}){returns}"
    )


def _symbol_meta(node: ast.AST) -> dict[str, object]:
    meta: dict[str, object] = {
        "line": getattr(node, "lineno", 0),
        "end_line": getattr(node, "end_lineno", getattr(node, "lineno", 0)),
    }
    doc = _doc(node)
    if doc:
        meta["doc"] = doc
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
        meta["signature"] = _signature(node)
        decorators = [_unparse(d) for d in node.decorator_list]
        if decorators:
            meta["decorators"] = decorators
    return meta


def _module_index(repository_root: Path, python_files: list[Path]) -> ModuleIndex:
    """Python files by the names they can be imported as, with the folders that declare a project."""
    rel_paths = [path.relative_to(repository_root).as_posix() for path in python_files]
    folders = {""}
    for rel_path in rel_paths:
        folder = posixpath.dirname(rel_path)
        while folder not in folders:
            folders.add(folder)
            folder = posixpath.dirname(folder)
    declared = [
        folder
        for folder in sorted(folders)
        if folder and any((repository_root / folder / marker).is_file() for marker in ROOT_MARKERS)
    ]
    return ModuleIndex(rel_paths, declared)


def _functions_of(
    rel: str, item: ast.stmt
) -> list[tuple[str, ast.FunctionDef | ast.AsyncFunctionDef]]:
    """A module-level function, or the methods of a module-level class, with their node ids."""
    if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
        return [(f"function:{rel}:{item.name}", item)]
    if isinstance(item, ast.ClassDef):
        return [
            (f"method:{rel}:{item.name}.{member.name}", member)
            for member in item.body
            if isinstance(member, (ast.FunctionDef, ast.AsyncFunctionDef))
        ]
    return []


def _link_bases(symbols: Symbols, file_bases: dict[str, list[tuple[str, list[str]]]]) -> None:
    """Every class's bases in order, resolved once all aliases are known (``None``: not a class of the repository),
    so ``self.name`` and ``super().name`` can reach a method a base class defines."""
    for rel, items in file_bases.items():
        for class_id, chain in items:
            target = symbols.resolve(chain, rel, None)
            symbols.bases.setdefault(class_id, []).append(
                target if target and target.startswith("class:") else None
            )


def build_graph(repository_root: Path, generated: WrittenFiles | None = None) -> GraphSnapshot:
    """Python files and notebooks, their functions and classes, methods, imports, calls, bases and data files.

    Node ids are stable: ``file:<path>``, ``function:<path>:<name>``, ``class:<path>:<name>`` and
    ``method:<path>:<Class>.<name>``. Symbol metadata carries ``line``, ``end_line``, a one-line ``doc`` and, for
    functions, a ``signature``. ``imports`` edges keep ``module:<name>`` as their target and, when the module is in the
    repository, hold ``file:<path>`` in ``resolved_target``; source roots are detected, so a module can live in a
    subfolder. Two equally good files are never guessed between: the edge's origin is ``ambiguous``. ``calls`` and
    ``inherits`` edges follow each file's definitions, imports and re-exports; they are ``inferred``, and dynamic
    dispatch isn't followed.

    A notebook is a ``file`` node with ``notebook: true``, and its symbols take the same id forms, so adding one
    never changes another file's ids. Its locations read ``<path>#cell=<n>:<line>``, its top-level calls belong to
    the file, and nothing in it is run. ``data:<path>`` nodes and inferred ``reads``/``writes`` edges come from calls
    naming a data file with a literal path; computed paths, URLs and paths outside the repository aren't included.

    JavaScript and TypeScript files take the same id forms; see ``graph.javascript``. So do Rust files; see
    ``graph.rust``.

    A file a notebook writes with ``%%writefile`` counts as a file at that path, with ``written_by`` and
    ``written_cell`` in its metadata and a ``generates`` edge from the notebook. See ``graph.notebook_files``.
    """
    repository_root = repository_root.resolve()
    if generated is None:
        generated = find_written(repository_root, _iter_project_files(repository_root, (".ipynb",)))
    nodes: list[GraphNode] = []
    edges: list[GraphEdge] = []
    parsed: dict[str, ast.Module] = {}
    cell_maps: dict[str, list[tuple[int, int]]] = {}

    def where(rel: str, line: int) -> str:
        cells = cell_maps.get(rel)
        if cells is None:
            return f"{rel}:{line}"
        cell, in_cell = cells[line - 1] if 0 < line <= len(cells) else (0, line)
        return f"{rel}#cell={cell}:{in_cell}"

    virtual = {repository_root / rel: item for rel, item in generated.files.items()}
    python_files = sorted(
        {*_iter_python_files(repository_root), *(p for p in virtual if p.suffix == ".py")}
    )
    index = _module_index(repository_root, python_files)
    source_roots = set(index.source_roots())

    for path in python_files:
        rel_path = path.relative_to(repository_root).as_posix()
        file_id = f"file:{rel_path}"
        file_meta: dict[str, object] = {"module": _module_name(rel_path)}
        if index.root_of(rel_path) in source_roots:
            file_meta["source_root"] = index.root_of(rel_path)
        try:
            if path in virtual:
                file_meta["written_by"] = virtual[path].notebook
                file_meta["written_cell"] = virtual[path].cell
                source = virtual[path].text
            else:
                if path.stat().st_size > _MAX_SOURCE_BYTES:
                    raise ValueError("source file too large")
                source = path.read_text(encoding="utf-8")
            tree = ast.parse(source)
        except (*_PARSE_FAILURES, OSError):
            file_meta["parse_error"] = True
            nodes.append(
                GraphNode(
                    node_id=file_id, kind="file", name=path.name, path=rel_path, metadata=file_meta
                )
            )
            continue
        file_meta["loc"] = source.count("\n") + (0 if source.endswith("\n") or not source else 1)
        doc = _doc(tree)
        if doc:
            file_meta["doc"] = doc
        nodes.append(
            GraphNode(
                node_id=file_id, kind="file", name=path.name, path=rel_path, metadata=file_meta
            )
        )
        parsed[rel_path] = tree

    for path in _iter_project_files(repository_root, (".ipynb",)):
        rel_path = path.relative_to(repository_root).as_posix()
        file_id = f"file:{rel_path}"
        try:
            source, line_map, file_meta = _read_notebook(path)
            tree = _parse_notebook_source(source)
        except (*_PARSE_FAILURES, KeyError, TypeError, AttributeError, OSError):
            nodes.append(
                GraphNode(
                    node_id=file_id,
                    kind="file",
                    name=path.name,
                    path=rel_path,
                    metadata={"notebook": True, "parse_error": True},
                )
            )
            continue
        file_meta["loc"] = len(line_map)
        nodes.append(
            GraphNode(
                node_id=file_id, kind="file", name=path.name, path=rel_path, metadata=file_meta
            )
        )
        if line_map:
            parsed[rel_path] = tree
            cell_maps[rel_path] = line_map

    # Top-level definitions per file, for resolving calls and bases.
    defs: dict[str, dict[str, str]] = {}
    methods: dict[str, dict[str, dict[str, str]]] = {}
    for rel_path, tree in parsed.items():
        file_id = f"file:{rel_path}"
        defs[rel_path] = {}
        methods[rel_path] = {}
        for item in tree.body:
            if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
                fn_id = f"function:{rel_path}:{item.name}"
                nodes.append(
                    GraphNode(
                        node_id=fn_id,
                        kind="function",
                        name=item.name,
                        path=rel_path,
                        metadata=_symbol_meta(item),
                    )
                )
                edges.append(
                    GraphEdge(
                        source=file_id,
                        target=fn_id,
                        kind="owns",
                        source_location=where(rel_path, item.lineno),
                    )
                )
                defs[rel_path][item.name] = fn_id
            elif isinstance(item, ast.ClassDef):
                cls_id = f"class:{rel_path}:{item.name}"
                nodes.append(
                    GraphNode(
                        node_id=cls_id,
                        kind="class",
                        name=item.name,
                        path=rel_path,
                        metadata=_symbol_meta(item),
                    )
                )
                edges.append(
                    GraphEdge(
                        source=file_id,
                        target=cls_id,
                        kind="owns",
                        source_location=where(rel_path, item.lineno),
                    )
                )
                defs[rel_path][item.name] = cls_id
                methods[rel_path][item.name] = {}
                for member in item.body:
                    if isinstance(member, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        m_id = f"method:{rel_path}:{item.name}.{member.name}"
                        nodes.append(
                            GraphNode(
                                node_id=m_id,
                                kind="method",
                                name=f"{item.name}.{member.name}",
                                path=rel_path,
                                metadata=_symbol_meta(member),
                            )
                        )
                        edges.append(
                            GraphEdge(
                                source=cls_id,
                                target=m_id,
                                kind="owns",
                                source_location=where(rel_path, member.lineno),
                            )
                        )
                        methods[rel_path][item.name][member.name] = m_id

    imports: dict[str, FileImports] = {
        rel_path: read_imports(index, rel_path, tree) for rel_path, tree in parsed.items()
    }
    for rel_path, file_imports in imports.items():
        written: set[tuple[str, str, int]] = set()
        for link in file_imports.links:
            if (link.target, link.file, link.line) in written:
                continue
            written.add((link.target, link.file, link.line))
            edges.append(
                GraphEdge(
                    source=f"file:{rel_path}",
                    target=link.target,
                    kind="imports",
                    origin="ambiguous" if link.ambiguous else "extracted",
                    confidence=0.5 if link.ambiguous else 1.0,
                    source_location=where(rel_path, link.line),
                    resolved_target=f"file:{link.file}" if link.file else "",
                )
            )
    symbols = Symbols(index, imports, defs, methods)
    file_bases: dict[str, list[tuple[str, list[str]]]] = {}
    for rel_path, tree in parsed.items():
        symbols.aliases[rel_path] = receivers.aliases(tree)
        file_bases[rel_path] = []
        for item in tree.body:
            if isinstance(item, ast.ClassDef):
                for base in item.bases:
                    chain = attribute_chain(base)
                    if chain:
                        file_bases[rel_path].append((f"class:{rel_path}:{item.name}", chain))
            for caller, function in _functions_of(rel_path, item):
                result = receivers.returns(function)
                if result is not None:
                    symbols.returns[caller] = (result[0], result[1:])
    _link_bases(symbols, file_bases)

    seen: set[tuple[str, str, str]] = set()
    data_nodes: dict[str, GraphNode] = {}
    for rel_path, tree in parsed.items():

        def resolve(func: ast.expr, cls: str | None, rel: str = rel_path) -> str | None:
            return symbols.resolve(attribute_chain(func), rel, cls)

        def add(source: str, target: str, kind: str, line: int, rel: str = rel_path) -> None:
            key = (source, target, kind)
            if source != target and key not in seen:
                seen.add(key)
                edges.append(
                    GraphEdge(
                        source=source,
                        target=target,
                        kind=kind,
                        origin="inferred",
                        confidence=0.8,
                        source_location=where(rel, line),
                    )
                )

        scopes: list[tuple[str, ast.AST, str | None]] = []
        attrs: dict[str, dict[str, list[str]]] = {}
        for item in tree.body:
            if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
                scopes.append((f"function:{rel_path}:{item.name}", item, None))
            elif isinstance(item, ast.ClassDef):
                attrs[item.name] = receivers.class_receivers(item)
                for base in item.bases:
                    target = resolve(base, None)
                    if target and target.startswith("class:"):
                        add(f"class:{rel_path}:{item.name}", target, "inherits", item.lineno)
                for member in item.body:
                    if isinstance(member, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        scopes.append(
                            (f"method:{rel_path}:{item.name}.{member.name}", member, item.name)
                        )
        file_id = f"file:{rel_path}"
        top_level: list[tuple[str, ast.AST, str | None]] = [
            (file_id, item, None)
            for item in tree.body
            if not isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
        ]
        # Most of a notebook is top-level code; in a module that is import-time code, left out as before.
        call_scopes = scopes + top_level if rel_path in cell_maps else scopes
        for caller, body, cls in call_scopes:
            in_function = isinstance(body, (ast.FunctionDef, ast.AsyncFunctionDef))
            for chain, call_line, receiver in receivers.calls(
                body, cls, attrs.get(cls or "", {}), in_function
            ):
                target = symbols.resolve_call(chain, rel_path, cls, receiver)
                if target:
                    add(caller, target, "calls", call_line)
        for caller, body, _ in scopes + top_level:
            for call_node in ast.walk(body):
                if not isinstance(call_node, ast.Call):
                    continue
                for access, raw in _data_access(call_node):
                    data_path = _data_path(raw, rel_path, repository_root)
                    if data_path is None:
                        continue
                    data_id = f"data:{data_path}"
                    if data_id not in data_nodes:
                        data_nodes[data_id] = GraphNode(
                            node_id=data_id,
                            kind="data",
                            name=posixpath.basename(data_path),
                            path=data_path,
                            metadata={"exists": (repository_root / data_path).is_file()},
                        )
                    add(caller, data_id, access, getattr(call_node, "lineno", 0))

    script_paths = sorted(
        {
            *_iter_project_files(repository_root, JS_SUFFIXES, JS_SKIP_DIRS),
            *(p for p in virtual if p.name.endswith(JS_SUFFIXES)),
        }
    )
    script_nodes, script_edges = build_javascript(
        repository_root,
        script_paths,
        {p: item for p, item in virtual.items() if p.name.endswith(JS_SUFFIXES)},
    )
    nodes += script_nodes
    edges += script_edges

    rust_nodes, rust_edges = build_rust(
        repository_root, _iter_project_files(repository_root, RUST_SUFFIXES, RUST_SKIP_DIRS)
    )
    nodes += rust_nodes
    edges += rust_edges

    nodes += [data_nodes[k] for k in sorted(data_nodes)]
    for rel, made in sorted(generated.files.items()):
        if rel.endswith((".py", *JS_SUFFIXES)):
            edges.append(
                GraphEdge(
                    source=f"file:{made.notebook}",
                    target=f"file:{rel}",
                    kind="generates",
                    origin="extracted",
                )
            )
    for node in nodes:
        cells = cell_maps.get(node.path)
        line = node.metadata.get("line")
        if cells and isinstance(line, int) and 0 < line <= len(cells):
            end = node.metadata.get("end_line")
            node.metadata["cell"], node.metadata["line"] = cells[line - 1]
            if isinstance(end, int) and 0 < end <= len(cells):
                node.metadata["end_line"] = cells[end - 1][1]

    snapshot_id = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    return GraphSnapshot(snapshot_id=snapshot_id, nodes=nodes, edges=edges)


def graph_digest(snapshot: GraphSnapshot) -> str:
    """Identifies a graph's content: the same sources give the same digest, whenever it was built."""
    nodes = sorted(
        (n.model_dump(mode="json") for n in snapshot.nodes), key=lambda n: str(n["node_id"])
    )
    edges = sorted(
        ({**e.model_dump(mode="json"), "snapshot_id": ""} for e in snapshot.edges),
        key=lambda e: (
            str(e["source"]),
            str(e["target"]),
            str(e["kind"]),
            str(e["source_location"]),
        ),
    )
    payload = json.dumps({"nodes": nodes, "edges": edges}, sort_keys=True, ensure_ascii=False)
    return f"sha256:{hashlib.sha256(payload.encode()).hexdigest()}"


def persist_graph(repository_root: Path, snapshot: GraphSnapshot) -> Path:
    graph_dir = repository_root / ".ananke" / "graph"
    graph_dir.mkdir(parents=True, exist_ok=True)
    out_path = graph_dir / "metadata.json"
    out_path.write_text(snapshot.model_dump_json(indent=2) + "\n", encoding="utf-8")
    return out_path


def load_graph(repository_root: Path) -> GraphSnapshot | None:
    path = repository_root / ".ananke" / "graph" / "metadata.json"
    if not path.exists():
        return None
    payload = json.loads(path.read_text(encoding="utf-8"))
    return GraphSnapshot.model_validate(payload)


def query_graph(repository_root: Path, needle: str) -> list[GraphNode]:
    snapshot = load_graph(repository_root)
    if snapshot is None:
        return []
    lowered = needle.lower()
    matches = [
        node
        for node in snapshot.nodes
        if lowered in node.name.lower() or lowered in node.path.lower()
    ]
    return matches


def impact_from_paths(repository_root: Path, changed_files: list[str]) -> ImpactReport:
    snapshot = load_graph(repository_root)
    if snapshot is None:
        summary = "Graph not built yet. Run graph build first."
        return ImpactReport(changed_files=changed_files, impacted_symbols=[], summary=summary)

    impacted_symbols: list[str] = []
    impacted_files: set[str] = set()
    path_set = set(changed_files)
    changed_ids = {f"file:{path}" for path in changed_files}
    # A snapshot built before imports were resolved only has the module name to go on.
    legacy = not any(edge.resolved_target for edge in snapshot.edges)
    changed_modules: set[str] = set()
    for node in snapshot.nodes:
        if legacy and node.kind == "file" and node.path in path_set:
            module = str(node.metadata.get("module") or _module_name(node.path))
            changed_modules |= {module, module.removeprefix("src.")}
    for edge in snapshot.edges:
        if edge.kind == "owns" and edge.source.startswith("file:"):
            file_path = edge.source.removeprefix("file:")
            if file_path in path_set:
                impacted_symbols.append(edge.target)
        elif edge.kind == "imports" and edge.source.startswith("file:"):
            # A file that imports a changed module is impacted (dependents, not dependencies).
            importer = edge.source.removeprefix("file:")
            hit = edge.resolved_target in changed_ids or (
                edge.target.removeprefix("module:") in changed_modules
                and not edge.source.endswith(JS_SUFFIXES)
            )
            if hit and importer not in path_set:
                impacted_files.add(importer)
        elif (
            edge.kind in ("calls", "inherits")
            and edge.target.split(":")[1:2]
            and edge.target.split(":")[1] in path_set
        ):
            caller_file = edge.source.split(":")[1]
            if caller_file not in path_set:
                impacted_files.add(caller_file)
        elif edge.kind == "reads" and edge.target.removeprefix("data:") in path_set:
            reader_file = edge.source.split(":")[1]
            if reader_file not in path_set:
                impacted_files.add(reader_file)

    blast_radius = len(impacted_symbols) + len(impacted_files)
    summary = (
        f"{len(changed_files)} changed, {len(impacted_symbols)} impacted symbols, "
        f"{len(impacted_files)} impacted files"
    )
    return ImpactReport(
        changed_files=changed_files,
        impacted_symbols=sorted(impacted_symbols),
        impacted_files=sorted(impacted_files),
        blast_radius=blast_radius,
        summary=summary,
    )


def export_graph(repository_root: Path, fmt: str = "json") -> Path:
    snapshot = load_graph(repository_root)
    if snapshot is None:
        snapshot = build_graph(repository_root)
        persist_graph(repository_root, snapshot)

    graph_dir = repository_root / ".ananke" / "graph"
    graph_dir.mkdir(parents=True, exist_ok=True)

    if fmt == "markdown":
        out_path = graph_dir / "export.md"
        lines = [
            f"# Graph Export {snapshot.snapshot_id}",
            "",
            f"- Nodes: {len(snapshot.nodes)}",
            f"- Edges: {len(snapshot.edges)}",
            "",
            "## Sample Nodes",
        ]
        for node in snapshot.nodes[:20]:
            lines.append(f"- `{node.kind}` {node.path}:{node.name}")
        lines.append("")
        lines.append("## Sample Edges")
        for edge in snapshot.edges[:20]:
            lines.append(f"- `{edge.kind}` {edge.source} -> {edge.target}")
        out_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        return out_path

    out_path = graph_dir / "export.json"
    out_path.write_text(snapshot.model_dump_json(indent=2) + "\n", encoding="utf-8")
    return out_path


# ── One file at a time, then one resolve pass: the graph through the shared cache (graph-first.md §1.1) ─────────
#
# ``build_graph`` above stays the reference and the fallback. The functions below cut the same work in two: what one
# file's bytes alone decide (its symbols, and every reference as written) and what needs the whole repository
# (import targets, call and base targets, data paths, crate roots, source roots). ``build_graph_from`` lists files
# exactly as ``build_graph`` does, asks ``fetch`` for each file's part (from a cache, or parsed), and joins the parts
# in ``build_graph``'s order, so the result is the same nodes and edges in the same order.

FileKind = Literal["python", "notebook", "javascript", "rust"]
FILE_KINDS: tuple[FileKind, ...] = ("python", "notebook", "javascript", "rust")


@dataclass
class FilePart:
    """One file's share of the graph before resolution. ``references[0]`` is always the ``{"k": "file"}`` record.

    Python and notebooks: ``nodes[0]`` is the file node (without ``module``, ``source_root`` or ``written_*``, which
    the resolve pass adds), then symbols; ``edges`` are ``owns``; references are ``defs``, ``import``, ``base``,
    ``call`` and ``data`` records in the order ``build_graph`` meets them. JavaScript and Rust: ``nodes[0]`` is the file
    node; one ``js`` or ``rust`` record holds the parser's output. A ``skip`` file record means "no node at all".
    """

    nodes: list[GraphNode] = field(default_factory=list)
    edges: list[GraphEdge] = field(default_factory=list)
    references: list[dict[str, Any]] = field(default_factory=list)


Fetch = Callable[[str, Path, FileKind, "str | None"], FilePart]


def _decode(data: bytes) -> str:
    """Bytes as ``Path.read_text(encoding="utf-8")`` reads them, universal newlines included."""
    with io.TextIOWrapper(io.BytesIO(data), encoding="utf-8") as handle:
        return handle.read()


def _file_record(lang: str, **extra: object) -> dict[str, Any]:
    return {"k": "file", "lang": lang, **extra}


def _python_symbols(
    rel: str, tree: ast.Module, cells: list[tuple[int, int]] | None, nodes: list[GraphNode]
) -> tuple[list[GraphEdge], list[dict[str, Any]]]:
    """Symbols, ``owns`` edges and unresolved references of one parsed file, as ``build_graph`` makes them."""

    def where(line: int) -> str:
        if cells is None:
            return f"{rel}:{line}"
        cell, in_cell = cells[line - 1] if 0 < line <= len(cells) else (0, line)
        return f"{rel}#cell={cell}:{in_cell}"

    file_id = f"file:{rel}"
    edges: list[GraphEdge] = []
    defs: dict[str, str] = {}
    methods: dict[str, dict[str, str]] = {}
    for item in tree.body:
        if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
            fn_id = f"function:{rel}:{item.name}"
            nodes.append(
                GraphNode(
                    node_id=fn_id,
                    kind="function",
                    name=item.name,
                    path=rel,
                    metadata=_symbol_meta(item),
                )
            )
            edges.append(
                GraphEdge(
                    source=file_id, target=fn_id, kind="owns", source_location=where(item.lineno)
                )
            )
            defs[item.name] = fn_id
        elif isinstance(item, ast.ClassDef):
            cls_id = f"class:{rel}:{item.name}"
            nodes.append(
                GraphNode(
                    node_id=cls_id,
                    kind="class",
                    name=item.name,
                    path=rel,
                    metadata=_symbol_meta(item),
                )
            )
            edges.append(
                GraphEdge(
                    source=file_id, target=cls_id, kind="owns", source_location=where(item.lineno)
                )
            )
            defs[item.name] = cls_id
            methods[item.name] = {}
            for member in item.body:
                if isinstance(member, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    m_id = f"method:{rel}:{item.name}.{member.name}"
                    nodes.append(
                        GraphNode(
                            node_id=m_id,
                            kind="method",
                            name=f"{item.name}.{member.name}",
                            path=rel,
                            metadata=_symbol_meta(member),
                        )
                    )
                    edges.append(
                        GraphEdge(
                            source=cls_id,
                            target=m_id,
                            kind="owns",
                            source_location=where(member.lineno),
                        )
                    )
                    methods[item.name][member.name] = m_id

    refs: list[dict[str, Any]] = [
        {"k": "defs", "defs": defs, "methods": methods, "constants": module_constants(tree)}
    ]
    for statement in import_statements(tree):
        refs.append(
            {
                "k": "import",
                "from": statement.is_from,
                "module": statement.module,
                "level": statement.level,
                "names": [[name, asname] for name, asname in statement.names],
                "line": statement.line,
                "top": statement.top,
                "at": where(statement.line),
            }
        )

    for name, chain in receivers.aliases(tree).items():
        refs.append({"k": "alias", "name": name, "chain": chain})
    scopes: list[tuple[str, ast.AST, str | None]] = []
    attrs: dict[str, dict[str, list[str]]] = {}
    for item in tree.body:
        if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
            scopes.append((f"function:{rel}:{item.name}", item, None))
        elif isinstance(item, ast.ClassDef):
            attrs[item.name] = receivers.class_receivers(item)
            for base in item.bases:
                chain = attribute_chain(base)
                if chain:
                    refs.append(
                        {
                            "k": "base",
                            "src": f"class:{rel}:{item.name}",
                            "chain": chain,
                            "at": where(item.lineno),
                        }
                    )
            for member in item.body:
                if isinstance(member, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    scopes.append((f"method:{rel}:{item.name}.{member.name}", member, item.name))
    for caller, body, _ in scopes:
        result = receivers.returns(body)  # type: ignore[arg-type]
        if result is not None:
            refs.append({"k": "returns", "src": caller, "how": result[0], "chain": result[1:]})
    top_level: list[tuple[str, ast.AST, str | None]] = [
        (file_id, item, None)
        for item in tree.body
        if not isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
    ]
    call_scopes = scopes + top_level if cells is not None else scopes
    for caller, body, cls in call_scopes:
        in_function = isinstance(body, (ast.FunctionDef, ast.AsyncFunctionDef))
        for chain, call_line, receiver in receivers.calls(
            body, cls, attrs.get(cls or "", {}), in_function
        ):
            ref: dict[str, Any] = {
                "k": "call",
                "src": caller,
                "chain": chain,
                "cls": cls,
                "at": where(call_line),
            }
            if receiver is not None:
                ref["recv"] = receiver
            refs.append(ref)
    for caller, body, _ in scopes + top_level:
        for call_node in ast.walk(body):
            if not isinstance(call_node, ast.Call):
                continue
            for access, raw in _data_access(call_node):
                refs.append(
                    {
                        "k": "data",
                        "src": caller,
                        "access": access,
                        "raw": raw,
                        "at": where(getattr(call_node, "lineno", 0)),
                    }
                )
    if cells is not None:  # a notebook's symbols cite their cell, as build_graph's last step does
        for node in nodes:
            line = node.metadata.get("line")
            if isinstance(line, int) and 0 < line <= len(cells):
                end = node.metadata.get("end_line")
                node.metadata["cell"], node.metadata["line"] = cells[line - 1]
                if isinstance(end, int) and 0 < end <= len(cells):
                    node.metadata["end_line"] = cells[end - 1][1]
    return edges, refs


_CONSTANT_LINE = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*)[ \t]*(?::[^=\n]*)?=(?!=)", re.M)


def _is_constant_name(name: str) -> bool:
    return name.isidentifier() and name.isupper()


def module_constants(tree: ast.Module) -> list[str]:
    """Upper-case names assigned directly in the module body (``LIMIT = 3``, ``NAMES: list[str] = [...]``)."""
    found: dict[str, None] = {}
    for item in tree.body:
        targets = (
            item.targets
            if isinstance(item, ast.Assign)
            else [item.target]
            if isinstance(item, ast.AnnAssign)
            else []
        )
        for target in targets:
            if isinstance(target, ast.Name) and _is_constant_name(target.id):
                found[target.id] = None
    return list(found)


def scan_constants(repository_root: Path) -> set[str]:
    """Upper-case module-level names from a line scan of the Python files, for a build that has no fragments.

    A statement in the module body starts in column 0, so ``NAME = ...`` / ``NAME: T = ...`` there is one; this is the
    text form of :func:`module_constants`, without a second parse.
    """
    found: set[str] = set()
    for path in _iter_python_files(repository_root):
        try:
            if path.stat().st_size > _MAX_SOURCE_BYTES:
                continue
            text = path.read_text(encoding="utf-8")
        except (OSError, ValueError):
            continue
        found.update(
            m.group(1) for m in _CONSTANT_LINE.finditer(text) if _is_constant_name(m.group(1))
        )
    return found


def extract_python(
    rel: str, data: bytes | None, virtual: str | None = None
) -> tuple[FilePart, ast.Module | None]:
    """One Python file's part (and its tree, for the facts extractor). ``data`` is ``None`` when unreadable."""
    meta: dict[str, object] = {}
    tree: ast.Module | None = None
    try:
        if virtual is not None:
            source = virtual
        elif data is None:
            raise OSError("unreadable")
        elif len(data) > _MAX_SOURCE_BYTES:
            raise ValueError("source file too large")
        else:
            source = _decode(data)
        tree = ast.parse(source)
    except (*_PARSE_FAILURES, OSError):
        meta["parse_error"] = True
        node = GraphNode(
            node_id=f"file:{rel}",
            kind="file",
            name=posixpath.basename(rel),
            path=rel,
            metadata=meta,
        )
        return FilePart([node], [], [_file_record("python", parsed=False)]), None
    meta["loc"] = source.count("\n") + (0 if source.endswith("\n") or not source else 1)
    doc = _doc(tree)
    if doc:
        meta["doc"] = doc
    nodes = [
        GraphNode(
            node_id=f"file:{rel}",
            kind="file",
            name=posixpath.basename(rel),
            path=rel,
            metadata=meta,
        )
    ]
    edges, refs = _python_symbols(rel, tree, None, nodes)
    return FilePart(nodes, edges, [_file_record("python", parsed=True), *refs]), tree


def extract_notebook(rel: str, data: bytes | None) -> FilePart:
    name = posixpath.basename(rel)
    try:
        if data is None:
            raise OSError("unreadable")
        if len(data) > _MAX_NOTEBOOK_BYTES:
            raise ValueError("notebook too large")
        source, line_map, file_meta = _read_notebook_text(_decode(data))
        tree = _parse_notebook_source(source)
    except (*_PARSE_FAILURES, KeyError, TypeError, AttributeError, OSError):
        node = GraphNode(
            node_id=f"file:{rel}",
            kind="file",
            name=name,
            path=rel,
            metadata={"notebook": True, "parse_error": True},
        )
        return FilePart([node], [], [_file_record("notebook", parsed=False)])
    file_meta["loc"] = len(line_map)
    nodes = [GraphNode(node_id=f"file:{rel}", kind="file", name=name, path=rel, metadata=file_meta)]
    if not line_map:
        return FilePart(nodes, [], [_file_record("notebook", parsed=False)])
    edges, refs = _python_symbols(rel, tree, line_map, nodes)
    return FilePart(nodes, edges, [_file_record("notebook", parsed=True), *refs])


def extract_javascript(rel: str, data: bytes | None, virtual: str | None = None) -> FilePart:
    """As ``build_javascript`` reads one file: oversized and minified files are skipped, broken ones listed."""
    name = posixpath.basename(rel)
    error = FilePart(
        [_js_file_node(rel, name, {"language": _js_language(rel), "parse_error": True})],
        [],
        [_file_record("javascript", parsed=False)],
    )
    skip = FilePart([], [], [_file_record("javascript", skip=True)])
    if virtual is not None:
        text = virtual
    else:
        if data is None:
            return error
        if len(data) > JS_MAX_SOURCE_BYTES:
            return skip
        try:
            text = _decode(data)
        except ValueError:
            return error
    if is_minified(name, text):
        return skip
    try:
        info = parse_js_file(rel, text)
    except Exception:  # whatever a file holds, the rest of the repository still gets mapped
        return error
    record = {
        "k": "js",
        "language": info.language,
        "loc": info.loc,
        "refs": [[ref.spec, ref.line] for ref in info.refs],
        "defs": info.defs,
        "methods": info.methods,
        "fields": info.fields,
        "bindings": {k: [v[0], v[1]] for k, v in info.bindings.items()},
        "exports": info.exports,
        "reexports": {k: [v[0], v[1]] for k, v in info.reexports.items()},
        "stars": info.stars,
        "calls": [[caller, list(chain), line] for caller, chain, line in info.calls],
        "bases": [[caller, list(chain), line] for caller, chain, line in info.bases],
    }
    nodes = [_js_file_node(rel, name, {"language": info.language, "loc": info.loc}), *info.nodes]
    return FilePart(nodes, list(info.owns), [_file_record("javascript", parsed=True), record])


def extract_rust(rel: str, data: bytes | None) -> FilePart:
    """As ``build_rust`` reads one file."""
    name = posixpath.basename(rel)
    error = FilePart(
        [_rust_file_node(rel, name, {"language": "rust", "parse_error": True})],
        [],
        [_file_record("rust", parsed=False)],
    )
    if data is None:
        return error
    if len(data) > RUST_MAX_SOURCE_BYTES:
        return FilePart([], [], [_file_record("rust", skip=True)])
    try:
        text = _decode(data)
    except ValueError:
        return error
    try:
        info = RustParser(rel, text).parse()
    except Exception:  # whatever a file holds, the rest of the repository still gets mapped
        return error
    record = {
        "k": "rust",
        "loc": info.loc,
        "uses": [[list(path), alias, line] for path, alias, line in info.uses],
        "mods": [[mod, line] for mod, line in info.mods],
        "calls": [list(call) for call in info.calls],
        "impls": [list(impl) for impl in info.impls],
    }
    nodes = [_rust_file_node(rel, name, {"language": "rust", "loc": info.loc}), *info.nodes]
    return FilePart(nodes, list(info.owns), [_file_record("rust", parsed=True), record])


def extract_file(
    rel: str, kind: FileKind, data: bytes | None, virtual: str | None = None
) -> tuple[FilePart, ast.Module | None]:
    """One file's part, by kind. The tree is returned for Python files, for the facts extractor."""
    if kind == "python":
        return extract_python(rel, data, virtual)
    if kind == "notebook":
        return extract_notebook(rel, data), None
    if kind == "javascript":
        return extract_javascript(rel, data, virtual), None
    return extract_rust(rel, data), None


@dataclass
class GraphSources:
    """The files ``build_graph`` reads, listed the way it lists them."""

    generated: WrittenFiles
    virtual: dict[Path, WrittenFile]
    python: list[Path]
    notebooks: list[Path]
    scripts: list[Path]
    rust: list[Path]

    def each(self, repository_root: Path) -> list[tuple[str, Path, FileKind, str | None]]:
        """``(rel, path, kind, virtual text)`` for every file that gets a part, in build order."""
        out: list[tuple[str, Path, FileKind, str | None]] = []
        for path in self.python:
            item = self.virtual.get(path)
            out.append(
                (
                    path.relative_to(repository_root).as_posix(),
                    path,
                    "python",
                    item.text if item else None,
                )
            )
        for path in self.notebooks:
            out.append((path.relative_to(repository_root).as_posix(), path, "notebook", None))
        for path in self.scripts:
            if path.name.endswith(".d.ts") or path.is_symlink():
                continue
            item = self.virtual.get(path)
            out.append(
                (
                    path.relative_to(repository_root).as_posix(),
                    path,
                    "javascript",
                    item.text if item else None,
                )
            )
        for path in self.rust:
            if not path.is_symlink():
                out.append((path.relative_to(repository_root).as_posix(), path, "rust", None))
        return out


def _walk_sources(repository_root: Path) -> tuple[list[Path], list[Path], list[Path], list[Path]]:
    """Python files, notebooks, scripts and Rust files, as four ``_iter_project_files`` calls list them, in one walk."""
    python: list[Path] = []
    notebooks: list[Path] = []
    scripts: list[Path] = []
    rust: list[Path] = []
    top = str(repository_root)
    for folder, directories, files in os.walk(repository_root):
        if "pyvenv.cfg" in files:
            directories.clear()
            continue
        directories[:] = [d for d in directories if not d.startswith(".") and d not in _SKIP_DIRS]
        parts = set(folder[len(top) :].split(os.sep)) if folder != top else set()
        js_ok = not parts & JS_SKIP_DIRS
        rust_ok = not parts & RUST_SKIP_DIRS
        for name in files:
            if name.endswith(".py"):
                python.append(Path(folder, name))
            elif name.endswith(".ipynb"):
                notebooks.append(Path(folder, name))
            elif name.endswith(JS_SUFFIXES):
                if js_ok:
                    scripts.append(Path(folder, name))
            elif name.endswith(RUST_SUFFIXES) and rust_ok:
                rust.append(Path(folder, name))
    return sorted(python), sorted(notebooks), sorted(scripts), sorted(rust)


def graph_sources(repository_root: Path, generated: WrittenFiles | None = None) -> GraphSources:
    """The files ``build_graph`` reads, in its order (one walk of the tree instead of its five)."""
    repository_root = repository_root.resolve()
    python, notebooks, scripts, rust = _walk_sources(repository_root)
    if generated is None:
        generated = find_written(repository_root, notebooks)
    virtual = {repository_root / rel: item for rel, item in generated.files.items()}
    python = sorted({*python, *(p for p in virtual if p.suffix == ".py")})
    scripts = sorted({*scripts, *(p for p in virtual if p.name.endswith(JS_SUFFIXES))})
    return GraphSources(generated, virtual, python, notebooks, scripts, rust)


def build_graph_from(
    repository_root: Path, fetch: Fetch, sources: GraphSources | None = None
) -> GraphSnapshot:
    """The graph ``build_graph`` gives, joined from per-file parts that ``fetch`` supplies (cached or parsed)."""
    repository_root = repository_root.resolve()
    if sources is None:
        sources = graph_sources(repository_root)
    virtual = sources.virtual
    nodes: list[GraphNode] = []
    edges: list[GraphEdge] = []
    index = _module_index(repository_root, sources.python)
    source_roots = set(index.source_roots())
    parsed: dict[str, FilePart] = {}
    for path in sources.python:
        rel = path.relative_to(repository_root).as_posix()
        item = virtual.get(path)
        part = fetch(rel, path, "python", item.text if item else None)
        meta: dict[str, object] = {"module": _module_name(rel)}
        if index.root_of(rel) in source_roots:
            meta["source_root"] = index.root_of(rel)
        if item is not None:
            meta["written_by"] = item.notebook
            meta["written_cell"] = item.cell
        meta.update(part.nodes[0].metadata)
        nodes.append(
            GraphNode(node_id=f"file:{rel}", kind="file", name=path.name, path=rel, metadata=meta)
        )
        if part.references[0].get("parsed"):
            parsed[rel] = part
    for path in sources.notebooks:
        rel = path.relative_to(repository_root).as_posix()
        part = fetch(rel, path, "notebook", None)
        nodes.append(part.nodes[0])
        if part.references[0].get("parsed"):
            parsed[rel] = part

    defs: dict[str, dict[str, str]] = {}
    methods: dict[str, dict[str, dict[str, str]]] = {}
    for rel, part in parsed.items():
        nodes += part.nodes[1:]
        edges += part.edges
        record = part.references[1]
        defs[rel] = dict(record["defs"])
        methods[rel] = {cls: dict(members) for cls, members in record["methods"].items()}

    imports: dict[str, FileImports] = {}
    for rel, part in parsed.items():
        statements = []
        at: dict[int, str] = {}
        for ref in part.references:
            if ref["k"] == "import":
                statements.append(
                    ImportStatement(
                        is_from=ref["from"],
                        module=ref["module"],
                        level=ref["level"],
                        names=tuple((name, asname) for name, asname in ref["names"]),
                        line=ref["line"],
                        top=ref["top"],
                    )
                )
                at.setdefault(ref["line"], ref["at"])
        file_imports = resolve_imports(index, rel, statements)
        imports[rel] = file_imports
        written: set[tuple[str, str, int]] = set()
        for link in file_imports.links:
            if (link.target, link.file, link.line) in written:
                continue
            written.add((link.target, link.file, link.line))
            edges.append(
                GraphEdge(
                    source=f"file:{rel}",
                    target=link.target,
                    kind="imports",
                    origin="ambiguous" if link.ambiguous else "extracted",
                    confidence=0.5 if link.ambiguous else 1.0,
                    source_location=at.get(link.line, f"{rel}:{link.line}"),
                    resolved_target=f"file:{link.file}" if link.file else "",
                )
            )
    symbols = Symbols(index, imports, defs, methods)
    file_bases: dict[str, list[tuple[str, list[str]]]] = {}
    for rel, part in parsed.items():
        symbols.aliases[rel] = {
            ref["name"]: list(ref["chain"]) for ref in part.references if ref["k"] == "alias"
        }
        file_bases[rel] = [
            (ref["src"], list(ref["chain"])) for ref in part.references if ref["k"] == "base"
        ]
        for ref in part.references:
            if ref["k"] == "returns":
                symbols.returns[ref["src"]] = (ref["how"], list(ref["chain"]))
    _link_bases(symbols, file_bases)

    seen: set[tuple[str, str, str]] = set()
    data_nodes: dict[str, GraphNode] = {}

    def add(source: str, target: str, kind: str, location: str) -> None:
        key = (source, target, kind)
        if source != target and key not in seen:
            seen.add(key)
            edges.append(
                GraphEdge(
                    source=source,
                    target=target,
                    kind=kind,
                    origin="inferred",
                    confidence=0.8,
                    source_location=location,
                )
            )

    for rel, part in parsed.items():
        refs = part.references
        for ref in refs:
            if ref["k"] == "base":
                target = symbols.resolve(list(ref["chain"]), rel, None)
                if target and target.startswith("class:"):
                    add(ref["src"], target, "inherits", ref["at"])
        for ref in refs:
            if ref["k"] == "call":
                target = symbols.resolve_call(list(ref["chain"]), rel, ref["cls"], ref.get("recv"))
                if target:
                    add(ref["src"], target, "calls", ref["at"])
        for ref in refs:
            if ref["k"] != "data":
                continue
            data_path = _data_path(ref["raw"], rel, repository_root)
            if data_path is None:
                continue
            data_id = f"data:{data_path}"
            if data_id not in data_nodes:
                data_nodes[data_id] = GraphNode(
                    node_id=data_id,
                    kind="data",
                    name=posixpath.basename(data_path),
                    path=data_path,
                    metadata={"exists": (repository_root / data_path).is_file()},
                )
            add(ref["src"], data_id, ref["access"], ref["at"])

    script_nodes, script_edges = _link_javascript(repository_root, sources, fetch)
    nodes += script_nodes
    edges += script_edges
    rust_nodes, rust_edges = _link_rust(repository_root, sources, fetch)
    nodes += rust_nodes
    edges += rust_edges

    nodes += [data_nodes[k] for k in sorted(data_nodes)]
    for rel, made in sorted(sources.generated.files.items()):
        if rel.endswith((".py", *JS_SUFFIXES)):
            edges.append(
                GraphEdge(
                    source=f"file:{made.notebook}",
                    target=f"file:{rel}",
                    kind="generates",
                    origin="extracted",
                )
            )
    snapshot_id = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    return GraphSnapshot(snapshot_id=snapshot_id, nodes=nodes, edges=edges)


def _js_parsed(rel: str, record: dict[str, Any], part: FilePart) -> JsParsed:
    return JsParsed(
        rel=rel,
        language=record["language"],
        loc=record["loc"],
        refs=[JsImportRef(spec, line) for spec, line in record["refs"]],
        defs=dict(record["defs"]),
        methods={k: dict(v) for k, v in record["methods"].items()},
        fields={k: dict(v) for k, v in record["fields"].items()},
        nodes=part.nodes[1:],
        owns=part.edges,
        bindings={k: (v[0], v[1]) for k, v in record["bindings"].items()},
        exports=dict(record["exports"]),
        reexports={k: (v[0], v[1]) for k, v in record["reexports"].items()},
        stars=list(record["stars"]),
        calls=[(caller, tuple(chain), line) for caller, chain, line in record["calls"]],
        bases=[(caller, tuple(chain), line) for caller, chain, line in record["bases"]],
    )


def _link_javascript(
    repository_root: Path, sources: GraphSources, fetch: Fetch
) -> tuple[list[GraphNode], list[GraphEdge]]:
    """``build_javascript``'s second half over cached parts (kept in step with it by the golden tests)."""
    nodes: list[GraphNode] = []
    edges: list[GraphEdge] = []
    parsed: dict[str, JsParsed] = {}
    for path in sources.scripts:
        if path.name.endswith(".d.ts") or path.is_symlink():
            continue
        rel = path.relative_to(repository_root).as_posix()
        item = sources.virtual.get(path)
        part = fetch(rel, path, "javascript", item.text if item else None)
        head = part.references[0]
        if head.get("skip"):
            continue
        if not head.get("parsed"):
            nodes.append(part.nodes[0])
            continue
        info = _js_parsed(rel, part.references[1], part)
        parsed[rel] = info
        nodes.append(part.nodes[0])
        nodes += info.nodes
        edges += info.owns

    known = {node.path for node in nodes}
    resolver = ModuleResolver(repository_root, known)
    linker = JsLinker(parsed, resolver)
    for rel, info in parsed.items():
        source = f"file:{rel}"
        written: set[tuple[str, str, int]] = set()
        for ref in info.refs:
            file = linker.file_of(rel, ref.spec)
            if file == rel:
                continue
            target = f"module:{ref.spec}" if file or ref.spec.startswith(".") else ""
            target = target or f"module:{external_name(ref.spec)}"
            if (target, file, ref.line) in written:
                continue
            written.add((target, file, ref.line))
            edges.append(
                GraphEdge(
                    source=source,
                    target=target,
                    kind="imports",
                    source_location=f"{rel}:{ref.line}",
                    resolved_target=f"file:{file}" if file else "",
                )
            )
        seen: set[tuple[str, str, str]] = set()
        links = [("calls", row) for row in info.calls] + [("inherits", row) for row in info.bases]
        for kind, (caller, chain, line) in links:
            resolved = linker.resolve(rel, chain, caller)
            if resolved is None or resolved == caller or (caller, resolved, kind) in seen:
                continue
            seen.add((caller, resolved, kind))
            edges.append(
                GraphEdge(
                    source=caller,
                    target=resolved,
                    kind=kind,
                    origin="inferred",
                    confidence=0.8,
                    source_location=f"{rel}:{line}",
                )
            )
    return nodes, edges


def _link_rust(
    repository_root: Path, sources: GraphSources, fetch: Fetch
) -> tuple[list[GraphNode], list[GraphEdge]]:
    """``build_rust``'s second half over cached parts (kept in step with it by the golden tests)."""
    nodes: list[GraphNode] = []
    edges: list[GraphEdge] = []
    parsed: dict[str, RustParsed] = {}
    for path in sources.rust:
        if path.is_symlink():
            continue
        rel = path.relative_to(repository_root).as_posix()
        part = fetch(rel, path, "rust", None)
        head = part.references[0]
        if head.get("skip"):
            continue
        nodes.append(part.nodes[0])
        if not head.get("parsed"):
            continue
        record = part.references[1]
        info = RustParsed(
            rel=rel,
            nodes=part.nodes[1:],
            owns=part.edges,
            uses=[(list(p), alias, line) for p, alias, line in record["uses"]],
            mods=[(mod, line) for mod, line in record["mods"]],
            calls=[(c[0], c[1], c[2], c[3], c[4]) for c in record["calls"]],
            impls=[(t, trait, line) for t, trait, line in record["impls"]],
            loc=record["loc"],
        )
        parsed[rel] = info
        nodes += info.nodes
        edges += info.owns

    crates = RustCrates(repository_root, set(parsed))
    functions: dict[str, dict[str, str]] = {}
    methods: dict[str, list[str]] = {}
    by_method: dict[str, list[str]] = {}
    types: dict[str, list[str]] = {}
    for rel, info in parsed.items():
        for node in info.nodes:
            if node.kind == "function" and "::" not in node.name:
                functions.setdefault(rel, {})[node.name] = node.node_id
            elif node.kind == "method":
                methods.setdefault(node.name, []).append(node.node_id)
                by_method.setdefault(node.name.rsplit(".", 1)[-1], []).append(node.node_id)
            elif node.kind == "class":
                types.setdefault(node.name.rsplit("::", 1)[-1], []).append(node.node_id)

    for rel, info in parsed.items():
        source = f"file:{rel}"
        imported: dict[str, str] = {}
        modules: dict[str, str] = {}
        for name, line in info.mods:
            child = crates.child(rel, name)
            edges.append(
                GraphEdge(
                    source=source,
                    target=f"module:{name}",
                    kind="imports",
                    source_location=f"{rel}:{line}",
                    resolved_target=f"file:{child}" if child else "",
                )
            )
        for use_path, alias, line in info.uses:
            file, rest = crates.resolve(rel, use_path)
            edges.append(
                GraphEdge(
                    source=source,
                    target=f"module:{'::'.join(use_path)}",
                    kind="imports",
                    source_location=f"{rel}:{line}",
                    resolved_target=f"file:{file}" if file else "",
                )
            )
            if file and (not rest or rest == ["self"]) and alias not in {"*", "self"}:
                modules[alias] = file
            elif file and len(rest) == 1 and alias != "*":
                fn = functions.get(file, {}).get(rest[0])
                if fn:
                    imported[alias] = fn
                elif f"class:{file}:{rest[0]}" in set(types.get(rest[0], [])):
                    imported[alias] = f"class:{file}:{rest[0]}"
        for type_name, trait, line in info.impls:
            here = types.get(type_name.rsplit("::", 1)[-1], [])
            there = [t for t in types.get(trait, []) if t]
            if len(here) == 1 and len(there) == 1:
                edges.append(
                    GraphEdge(
                        source=here[0],
                        target=there[0],
                        kind="implements",
                        origin="inferred",
                        confidence=0.8,
                        source_location=f"{rel}:{line}",
                    )
                )
        seen: set[tuple[str, str]] = set()
        local = functions.get(rel, {})
        for caller, form, name, qual, line in info.calls:
            target: str | None = None
            confidence = 0.8
            if form == "free":
                target = local.get(name) or imported.get(name)
            elif form == "self" and qual:
                found = [m for m in methods.get(f"{qual}.{name}", []) if m.split(":", 2)[1] == rel]
                found = found or methods.get(f"{qual}.{name}", [])
                target = found[0] if len(found) == 1 else None
            elif form == "path" and qual:
                found = methods.get(f"{qual}.{name}", [])
                if len(found) == 1:
                    target = found[0]
                elif not found:
                    module_file = modules.get(qual)
                    if module_file is None:
                        module_file, rest = crates.resolve(rel, [qual])
                        module_file = module_file if not rest else None
                    if module_file:
                        target = functions.get(module_file, {}).get(name)
            elif form == "dot":
                found = by_method.get(name, [])
                if len(found) == 1:
                    target, confidence = found[0], 0.5
            if target is None or target == caller or (caller, target) in seen:
                continue
            seen.add((caller, target))
            edges.append(
                GraphEdge(
                    source=caller,
                    target=target,
                    kind="calls",
                    origin="inferred",
                    confidence=confidence,
                    source_location=f"{rel}:{line}",
                )
            )
    return nodes, edges
