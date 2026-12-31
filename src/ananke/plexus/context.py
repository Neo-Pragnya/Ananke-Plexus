"""Spending fewer tokens on a repository: a small map first, then the right tool for each question.

Three external tools do parts of this well, and each is optional:

- **Serena** answers symbol questions from a language server, so it reads the code as it is now. It is GPL-3.0-or-later, so
  Ananke only ever runs it as a separate process and never imports or bundles it.
- **repomix** packs chosen files, compressed, for a question that needs a lot of code at once.
- **Graphify** finds structure across a repository or several. Its graph is a snapshot that something has to refresh.

The map, ``outline``, ``symbol`` and ``callers`` need none of them. They come from Ananke's own graph, and each one first checks a
fingerprint of the repository, uncommitted edits included, and rebuilds if it changed. So there's no watcher to keep running, and
no answer from before your last edit.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
from concurrent.futures import ThreadPoolExecutor
from contextvars import ContextVar, copy_context
from pathlib import Path
from typing import Any

from ananke.plexus.graph.models import GraphNode, GraphSnapshot
from ananke.plexus.slices import asking, sliced
from ananke.plexus.version import __version__

SERENA_SPEC = "serena-agent==2.1.0"
REPOMIX_SPEC = "repomix==0.5.0"
DEFAULT_BUDGET = 1500
MAX_BUDGET = 20_000
PACK_TIMEOUT = 600
# Generated and vendored text dwarfs source in a pack, and in Graphify's communities.
NOISE = [
    "**/*.min.js",
    "**/*.lock",
    "**/package-lock.json",
    "**/*.ipynb",
    "**/dist/**",
    "**/node_modules/**",
]
SOURCE_SUFFIXES = (".py", ".ts", ".tsx", ".js", ".jsx", ".java", ".go", ".rs", ".sql")
# What each measured best at, on real repositories; see docs/guides/saving-tokens.md.
ROUTES = (
    ("Where do I start in this repository?", "ananke context map", "under 2,000 tokens"),
    (
        "What's in this big file?",
        "ananke context outline FILE",
        "about 290 tokens, against 8,300 to read it",
    ),
    (
        "Show me one function",
        "ananke context symbol NAME",
        "about 1,600 tokens from a big file, against 8,300 to read it",
    ),
    (
        "Who calls this?",
        "ananke context callers NAME",
        "about 130 tokens, and it flags text matches it couldn't resolve",
    ),
    (
        "What's in this small file?",
        "Read it",
        "under about 1,000 tokens, reading costs about the same",
    ),
    (
        "I need many files at once",
        "ananke context pack --include ...",
        "68% fewer on source; 5% if docs are left in",
    ),
    (
        "How does the architecture hang together?",
        "Graphify report, after `graphify update`",
        "5,000 to 21,000 tokens",
    ),
    (
        "How do these repositories connect?",
        "graphify merge-graphs",
        "no other tool here spans repositories",
    ),
    (
        "I need exact references, another language, or a rename",
        "Serena, if connected",
        "a language server is more exact, and covers more languages",
    ),
)
BLOCK_START = "<!-- ananke-context:start -->"
BLOCK_END = "<!-- ananke-context:end -->"
PROJECT_BLOCK = f"""{BLOCK_START}
## Reading this repository

Before reading a whole file, use `ananke context outline FILE`, `symbol NAME` or `callers NAME`. If you haven't seen this repository, start with `ananke context map`. They include uncommitted edits. Read a file directly when it's small or you need most of it.
{BLOCK_END}
"""

LOCAL_CLAUDE = "CLAUDE.local.md"  # Claude Code reads this too, and it's meant for one person
SHARED_SETTINGS = ".claude/settings.json"
LOCAL_SETTINGS = ".claude/settings.local.json"
EXCLUDE_START = "# ananke context enable --local: start"
EXCLUDE_END = "# ananke context enable --local: end"

# Where each assistant reads project instructions, and what its file needs at the top.
CLIENTS = {
    "claude-code": ("CLAUDE.md", ""),
    "codex": ("AGENTS.md", ""),
    "copilot": (".github/copilot-instructions.md", ""),
    "kiro": (".kiro/steering/ananke-context.md", "---\ninclusion: always\n---\n\n"),
    "cursor": (
        ".cursor/rules/ananke-context.mdc",
        "---\ndescription: Reading this repository\nalwaysApply: true\n---\n\n",
    ),
    "amazon-q": (".amazonq/rules/ananke-context.md", ""),
}
SESSION_HOOK = 'ananke context map --project "$CLAUDE_PROJECT_DIR" 2>/dev/null || true'
SYMBOL_KINDS = ("function", "method", "class")
MAX_BODIES = 3
MAX_MENTIONS = 12
_IDENTIFIER = re.compile(r"[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*")
# the commit a question is being answered at (``--rev``, a ``revs.Tree``); None: the working tree
REV_TREE: ContextVar[Any] = ContextVar("ananke_rev_tree", default=None)


class ContextError(ValueError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def estimate_tokens(text: str) -> int:
    """About right for English and code, with no dependency. Use it for budgets, not for billing."""
    return (len(text) + 3) // 4


def _git(root: Path, *args: str) -> str | None:
    tree = REV_TREE.get()
    if (
        tree is not None and args and args[0] == "grep"
    ):  # at a revision: search its tree, not the files on disk
        return tree.grep(args[1:])  # type: ignore[no-any-return]
    try:
        done = subprocess.run(  # noqa: S603 - fixed argv
            ["git", "-C", str(root), "-c", "core.quotePath=false", *args],  # noqa: S607 - git from PATH, like the rest of the harness
            capture_output=True,
            timeout=30,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return done.stdout.decode("utf-8", "replace") if done.returncode == 0 else None


_EXTRACTOR_STAMP: str | None = None


def _extractor_stamp() -> str:
    """Changes when the graph builder does, so an upgraded extractor never serves a graph the old one kept."""
    global _EXTRACTOR_STAMP
    if _EXTRACTOR_STAMP is None:
        digest = hashlib.sha256(__version__.encode())
        for path in sorted(Path(__file__).with_name("graph").rglob("*.py")):
            digest.update(path.read_bytes())
        _EXTRACTOR_STAMP = digest.hexdigest()[:16]
    return _EXTRACTOR_STAMP


def _git_status(root: Path) -> tuple[str | None, list[tuple[str, str]] | None]:
    """The commit, and (status code, path relative to ``root``) of each file under ``root`` that differs from it.
    ``!!`` is a folder or file git ignores, which the graph reads all the same; git names a repository inside this
    one by its folder. A path is ``""`` when ``root`` itself lies in such a folder."""
    base = _git(root, "rev-parse", "HEAD", "--show-prefix")
    listed = _git(
        root,
        "status",
        "--porcelain=v1",
        "-z",
        "--untracked-files=all",
        "--ignored=matching",
        "--",
        ".",
    )
    if base is None or listed is None:
        return None, None
    head, _, prefix = base.removesuffix("\n").partition("\n")
    out, fields = [], iter(listed.split("\0"))
    for item in fields:
        paths = [item[3:]] if item else []
        if item[:1] in "RC" and item:  # the name before the rename is a field of its own
            paths.append(next(fields, ""))
        # git counts paths from the repository's top, also when asked in a folder of it
        out += [
            (item[:2], "" if p.endswith("/") and prefix.startswith(p) else p.removeprefix(prefix))
            for p in paths
        ]
    return head, out


def _stamps(root: Path, base: Path) -> list[str]:
    """Path, size and time of each source file the graph reads at or under ``base``, by the graph's own rules (no
    hidden folder, dependencies or virtual environment)."""
    from ananke.plexus.graph.javascript import JS_SUFFIXES
    from ananke.plexus.graph.service import _SKIP_DIRS, _iter_project_files

    if any(p.startswith(".") or p in _SKIP_DIRS for p in base.relative_to(root).parts):
        return []
    suffixes = (*SOURCE_SUFFIXES, *JS_SUFFIXES, ".ipynb")
    files = _iter_project_files(base, suffixes) if base.is_dir() else [base]
    out = []
    for path in files:
        if path.name.endswith(suffixes) and path.is_file():
            info = path.stat()
            out.append(f"{path.relative_to(root).as_posix()}:{info.st_size}:{info.st_mtime_ns}")
    return out


def source_state(root: Path) -> str:
    """Changes whenever a file the graph reads changes: the commit, plus what's different from it (ignored folders and
    repositories inside this one too), and the extractor."""
    head, changed = _git_status(root)
    if head is None or changed is None:
        material = "\n".join(_stamps(root, root))
    else:
        # the same dirty file list can hide new edits, so dirty files count by content
        dirty = []
        for code, path in changed:
            if path.startswith(".ananke/"):
                continue
            target = root / path
            if code == "!!":
                dirty += _stamps(root, target)
                continue
            if (
                target.is_dir()
            ):  # a repository of its own: git names the folder, not what changed in it
                dirty += [code + path, *_stamps(root, target)]
                continue
            if not target.is_file():  # deleted, or renamed: the commit alone would still show it
                dirty.append(code + path)
                continue
            info = target.stat()
            if info.st_size > 1_000_000:  # a big data file is only worth a stat on every question
                dirty.append(f"{path}:{info.st_size}:{info.st_mtime_ns}")
            else:
                dirty.append(f"{path}:{hashlib.sha256(target.read_bytes()).hexdigest()}")
        material = head + "\n".join(sorted(dirty))
    return hashlib.sha256((_extractor_stamp() + material).encode()).hexdigest()[:16]


def _cap(rows: list[str], heading: str, budget_left: int) -> list[str]:
    """As many rows as fit, and a count of the rest, so a cut map says it was cut."""
    out = [heading]
    used = estimate_tokens(heading)
    for i, row in enumerate(rows):
        cost = estimate_tokens(row) + 1
        if used + cost > budget_left:
            out.append(f"- ... and {len(rows) - i} more")
            break
        out.append(row)
        used += cost
    return out


def _render_map(root: Path, report: dict[str, Any], budget: int, state: str) -> str:
    s = report["sections"]
    overview = s["overview"]
    lines = [f"# {root.name}: repository map", ""]
    languages = ", ".join(
        f"{k} {v}"
        for k, v in sorted(overview.get("languages", {}).items(), key=lambda x: -x[1])[:5]
    )
    lines.append(
        f"{_count(overview.get('files', 0), 'file')}, {_count(overview.get('loc', 0), 'line')}. {languages}."
    )
    if overview.get("source_roots"):
        lines.append("Source roots: " + ", ".join(overview["source_roots"][:6]) + ".")
    # each part gets a share, so one large section can't push the others out
    share = max(120, (budget - estimate_tokens("\n".join(lines)) - 60) // 5)
    parts: list[tuple[str, list[str]]] = []
    parts.append(
        (
            "## Components",
            [
                f"- {c['name']} ({c['kind']}, {c.get('language') or 'mixed'}): {c['path']}, {_count(c.get('files', 0), 'file')}"
                for c in overview.get("components", [])
            ],
        )
    )
    api = s["api"]
    parts.append(
        (
            "## Routes",
            [
                f"- {r['method']} {r['path']} -> {str(r.get('handler', '')).split(':', 1)[-1]}"
                for r in api.get("routes", [])
            ],
        )
    )
    data = s["data"]
    parts.append(
        (
            "## Tables",
            [
                f"- {t['name']} ({len(t.get('columns', []))} columns): {t.get('evidence', '')}"
                for t in data.get("tables", [])
            ],
        )
    )
    quality = s["quality"]
    parts.append(
        (
            "## Largest files",
            [
                f"- {f['path']}: {f.get('loc', 0)} lines, {f.get('functions', 0)} functions"
                for f in sorted(quality.get("files", []), key=lambda f: -f.get("loc", 0))
            ],
        )
    )
    parts.append(
        (
            "## Most complex",
            [
                f"- {str(h['symbol']).split(':', 1)[-1]} (complexity {h['complexity']}): {h['path']}:{h['line']}"
                for h in quality.get("hotspots", [])
            ],
        )
    )
    for heading, rows in parts:
        if rows:
            lines += ["", *_cap(rows, heading, share)]
    lines += [
        "",
        f"Map of source state {state}. It rebuilds when the sources change: `ananke context map`.",
        "Next: Serena for symbols in big files, grep for callers, `ananke context pack --include` for many files.",
    ]
    return "\n".join(lines) + "\n"


def _count(number: int, noun: str) -> str:
    return f"{number} {noun}" if number == 1 else f"{number} {noun}s"


def _cache_file(root: Path, name: str) -> str | None:
    """Where a cache file goes, or None if a link would take it elsewhere.

    A repository can commit links, so one here could make a cache write overwrite any file you can write to.
    """
    base = os.path.realpath(root)
    expected = os.path.join(base, ".ananke", "context", name)
    target = os.path.realpath(expected)
    if target != expected or not target.startswith(base + os.sep):
        return None
    return target


def _read_cache(root: Path, name: str) -> Any:
    target = _cache_file(root, name)
    if target is None:
        return None
    try:
        with open(target, encoding="utf-8") as handle:
            saved = json.load(handle)
    except (OSError, ValueError):
        return None
    # another version may read the code differently, so what it saved is no answer here
    return saved if isinstance(saved, dict) and saved.get("written_by") == __version__ else None


def _write_cache(root: Path, name: str, data: dict[str, Any]) -> None:
    """Save a cache file, in a folder that keeps itself out of Git. A read-only checkout simply goes without."""
    write_context_file(root, name, json.dumps({**data, "written_by": __version__}))


def write_context_file(root: Path, name: str, text: str) -> bool:
    """Write ``.ananke/context/<name>`` whole (a temporary file, then a rename), in a folder that keeps itself out of
    Git, never through a link. A read-only checkout simply goes without (``False``)."""
    from ananke.plexus.graph.fragments import write_atomic

    target, marker = _cache_file(root, name), _cache_file(root, ".gitignore")
    if target is None or marker is None:
        return False
    try:
        os.makedirs(os.path.dirname(target), exist_ok=True)
        if not os.path.exists(marker):
            with open(marker, "w", encoding="utf-8") as handle:
                handle.write("*\n")
    except OSError:
        return False
    return write_atomic(Path(os.path.dirname(target)), name, text.encode("utf-8"))


def repo_map(root: Path, *, budget: int = DEFAULT_BUDGET, refresh: bool = False) -> dict[str, Any]:
    """The smallest useful picture of a repository, rebuilt only when its sources change."""
    if not 200 <= budget <= MAX_BUDGET:
        raise ContextError("INVALID_REQUEST", f"budget must be 200 to {MAX_BUDGET}, not {budget}")
    root = root.resolve()
    ensure_names(root)
    state = source_state(root)
    name = f"map-{budget}.json"
    if not refresh:
        saved = _read_cache(root, name)
        if isinstance(saved, dict) and saved.get("source_state") == state:
            return {**saved, "cached": True}
    # a report from a CVE check describes the same code, so the map can use it too
    from ananke.plexus.intel import analyze, cached

    report = cached(root, state, checked_too=True) or analyze(root)
    text = _render_map(root, report, budget, state)
    result = {
        "source_state": state,
        "budget": budget,
        "tokens_estimate": estimate_tokens(text),
        "map": text,
    }
    _write_cache(root, name, result)
    return {**result, "cached": False}


_STATE_HEAD = re.compile(rb'^\{"source_state": "([0-9a-f]+)"')


def _may_match(root: Path, name: str, state: str) -> bool:
    """False when a kept file's first bytes show another source state, so a stale 10 MB graph isn't read for nothing."""
    target = _cache_file(root, name)
    if target is None:
        return False
    try:
        with open(target, "rb") as handle:
            head = handle.read(64)
    except OSError:
        return False
    found = _STATE_HEAD.match(head)
    return found is None or found.group(1).decode() == state


def ensure_names(root: Path) -> None:
    """Leave ``.ananke/context/names.txt``, the code names the guard tells from plain text (graph-first.md §3.1).

    Every command that builds or loads the graph ends with that file in place: :func:`fresh_graph` (saving) writes
    it on a build and on a kept graph; a command that builds the graph another way (the map's analysis, which
    writes nothing) calls this first, so its own build then loads the graph kept here.
    """
    target = _cache_file(root, "names.txt")
    if target is not None and not os.path.exists(target):
        fresh_graph(root)


def _names_from_kept(root: Path, graph: GraphSnapshot) -> None:
    """names.txt for a graph served from graph.json, with the same names (constants too) a build writes."""
    target = _cache_file(root, "names.txt")
    if target is None or os.path.exists(target):
        return
    from ananke.plexus.graph.fragments import names_of
    from ananke.plexus.graph.service import scan_constants

    names = names_of(graph, scan_constants(root))
    write_context_file(root, "names.txt", "".join(f"{n}\n" for n in names))


def build_graph(root: Path) -> GraphSnapshot:
    """The code graph of ``root`` as ``graph.service.build_graph`` gives it, built through the per-file fragments every
    worktree of the repository shares (``graph.fragments.build``; today's build when they can't be used). Writes
    missing fragments, ``.ananke/context/names.txt`` and ``build.json``."""
    from ananke.plexus.graph.fragments import build

    return build(root)[0]


def fresh_graph(root: Path, *, save: bool = True) -> GraphSnapshot:
    """The code graph for the repository as it is now, rebuilt only if its fingerprint changed.

    ``save=False`` reads a kept graph but never writes one, for callers that promise to write nothing.
    """
    tree = REV_TREE.get()
    if tree is not None:
        return tree.graph()  # type: ignore[no-any-return]
    root = root.resolve()
    state = source_state(root)
    saved = _read_cache(root, "graph.json") if _may_match(root, "graph.json", state) else None
    if isinstance(saved, dict) and saved.get("source_state") == state:
        try:
            graph = GraphSnapshot.model_validate(saved["graph"])
        except (ValueError, KeyError):
            pass  # a damaged cache is only a slower answer
        else:
            if save:
                _names_from_kept(root, graph)
            return graph
    if save:
        graph = build_graph(root)
    else:
        from ananke.plexus.graph.fragments import build

        graph, _ = build(root, write=False)
    if save:
        _write_cache(
            root,
            "graph.json",
            # defaults left out (provider, origin, empty fields): the model fills them back in when read
            {"source_state": state, "graph": graph.model_dump(mode="json", exclude_defaults=True)},
        )
    return graph


_WRITTEN_CACHE: dict[str, tuple[tuple[str, ...], Any]] = {}


def written_text(root: Path, rel: str) -> str | None:
    """The text of a file a notebook writes with ``%%writefile``, which may not exist on disk yet."""
    from ananke.plexus.graph.notebook_files import find_written
    from ananke.plexus.graph.service import _iter_project_files

    notebooks = _iter_project_files(root, (".ipynb",))
    # reading many of these shouldn't re-read every notebook each time, and an edit must still show
    stamp = tuple(f"{p}:{p.stat().st_mtime_ns}:{p.stat().st_size}" for p in notebooks)
    cached = _WRITTEN_CACHE.get(str(root))
    if cached is None or cached[0] != stamp:
        cached = (stamp, find_written(root, notebooks))
        _WRITTEN_CACHE[str(root)] = cached
    text: str | None = cached[1].text(rel)
    return text


def _inside(root: Path, path: str) -> str:
    """A repository-relative path, refusing anything outside the repository."""
    resolved = os.path.realpath(os.path.join(root, path))
    base = os.path.realpath(root)
    if not resolved.startswith(base + os.sep):
        raise ContextError("PATH_ESCAPE", f"{path} is outside the repository")
    return os.path.relpath(resolved, base).replace(os.sep, "/")


def _where(node: GraphNode) -> str:
    line, cell = node.metadata.get("line"), node.metadata.get("cell")
    return f"{node.path}#cell={cell}:{line}" if cell else f"{node.path}:{line}"


def _order(node: GraphNode) -> tuple[int, int]:
    return (_int(node.metadata.get("cell")), _int(node.metadata.get("line")))


def _int(value: object) -> int:
    return value if isinstance(value, int) else 0


def outline(
    root: Path, path: str, *, signatures: bool = False, rev: str | None = None
) -> dict[str, Any]:
    """What's in a file, for a fraction of the cost of reading it.

    ``rev``: the file as it is at that commit. A Python file holding merge conflict markers gives each side."""
    from ananke.plexus import sides

    if rev is not None:
        return sides.outline_rev(root, path, rev, signatures=signatures)
    root = root.resolve()
    rel = _inside(root, path)
    target = root / rel
    text = (
        target.read_text(encoding="utf-8", errors="replace")
        if target.is_file()
        else written_text(root, rel)
    )
    if text is None:
        raise ContextError("NOT_FOUND", f"{path} isn't a file in this repository")
    found = sides.conflicted(text, rel)
    if found:
        return sides.conflict_outline(root, rel, text, found, signatures=signatures)
    nodes = [n for n in fresh_graph(root).nodes if n.path == rel and n.kind in SYMBOL_KINDS]
    cost = estimate_tokens(text)
    from ananke.plexus.lookup import outline_rows

    constants = outline_rows(text) if rel.endswith(".py") else []
    if not nodes and not constants:
        raise ContextError(
            "NO_SYMBOLS",
            f"{path} has no symbols this can read, so read it directly (about {cost} tokens)",
        )
    ordered: list[tuple[tuple[int, int], str]] = []
    for n in nodes:
        label = (
            n.metadata.get("signature") if signatures and n.metadata.get("signature") else n.name
        )
        span = f"{n.metadata.get('line')}-{n.metadata.get('end_line')}"
        ordered.append((_order(n), f"{span} {n.kind} {label}"))
    ordered += [((0, start), f"{start}-{end} constant {name}") for start, end, name in constants]
    rows = [row for _, row in sorted(ordered, key=lambda item: item[0])]
    text = f"{rel} (about {cost} tokens to read)\n" + "\n".join(rows) + "\n"
    return {
        "path": rel,
        "read_tokens": cost,
        "symbols": len(nodes),
        "constants": len(constants),
        "text": text,
    }


def _matches(graph: GraphSnapshot, name: str, path: str | None) -> list[GraphNode]:
    if _IDENTIFIER.fullmatch(name) is None:
        raise ContextError(
            "INVALID_REQUEST", f"{name!r} isn't a symbol name: try add or Cart.total"
        )
    found = [
        n
        for n in graph.nodes
        if n.kind in SYMBOL_KINDS
        and (n.name == name or n.name.endswith(f".{name}"))
        and (path is None or n.path == path)
    ]
    if not found and "." in name:
        found = [n for n in module_matches(graph.nodes, name) if path is None or n.path == path]
    return sorted(found, key=lambda n: (n.path, _order(n)))


def module_matches(nodes: Any, name: str) -> list[GraphNode]:
    """Symbols named ``module.function`` or ``pkg.module.Class.method``: the module part matched by path."""
    from ananke.plexus.lookup import in_module

    parts = name.split(".")
    for cut in range(1, len(parts)):
        module, symbol_name = parts[:cut], ".".join(parts[cut:])
        found = [
            n
            for n in nodes
            if n.kind in SYMBOL_KINDS and n.name == symbol_name and in_module(n.path, module)
        ]
        if found:
            return found
    return []


def symbol(root: Path, name: str, *, path: str | None = None, rev: str | None = None,
           part: int | None = None, start: int | None = None) -> dict[str, Any]:  # fmt: skip
    """One function, method or class with its source. Many matches list their locations instead, to choose from.

    ``rev``: as it is at that commit. In a file holding merge conflict markers, the source of each side.
    ``part`` or ``start``: another slice of a definition longer than one answer, by number or from a line of the file."""
    from ananke.plexus import sides

    if part is not None or start is not None:
        if (
            (part is not None and start is not None)
            or min(part or 1, start or 1) < 1
            or 0 in (part, start)
        ):
            raise ContextError("INVALID_REQUEST", "--part N or --from LINE, not both, from 1 on")
        with asking(part, start) as asked:
            piece = symbol(root, name, path=path, rev=rev)
        if asked is not None and asked.missed and not asked.shown:
            raise ContextError("NOT_FOUND", "no such lines: " + "; ".join(asked.missed))
        return piece
    if rev is not None:
        return sides.symbol_rev(root, name, rev, path=path)
    from ananke.plexus import lookup

    root = root.resolve()
    rel = _inside(root, path) if path else None
    if _IDENTIFIER.fullmatch(name):
        with ThreadPoolExecutor(1) as beside:  # git reads the files while the graph loads
            pending = beside.submit(copy_context().run, lookup.inner_lines, root, name, rel)
            graph = fresh_graph(root)
        defs = pending.result()
    else:
        graph, defs = fresh_graph(root), ""
    found = _matches(graph, name, rel)
    split = [
        answer
        for each, text, regions in sides.conflicted_files(root, graph, rel)
        if (answer := sides.conflict_symbol(root, each, text, regions, name))
    ]
    if split and not found:
        return {"name": name, "matches": len(split), "text": "\n\n".join(split) + "\n"}
    if not found:
        try:
            return _symbol_elsewhere(root, graph, name, rel)
        except ContextError:
            if bound := _through_alias(root, name, rel, "symbol"):
                return bound
            raise
    known = {(n.path, _int(n.metadata.get("line"))) for n in found}
    inner = lookup.nested(root, name, rel, graph, known, defs)
    parts = list(split)
    if len(found) + len(inner) > MAX_BODIES:
        listed = [f"{_where(n)} {n.kind} {n.name}" for n in found]
        listed += [lookup.heading(p) for p in inner]
        rows = "\n".join(listed[:50])
        more = f"\n... and {len(listed) - 50} more" if len(listed) > 50 else ""
        text = f"{len(listed)} symbols match {name}. Narrow it with --path, or Class.method:\n{rows}{more}\n"
        return {"name": name, "matches": len(listed), "text": text}
    for n in found:
        start, end = _int(n.metadata.get("line")), _int(n.metadata.get("end_line"))
        heading = f"{_where(n)}-{end} {n.kind} {n.name}"
        if n.metadata.get("cell"):  # a notebook's lines are per cell, and the file is JSON
            parts.append(f"{heading}\n(in a notebook: open that cell)")
            continue
        source = root / n.path
        lines = (
            source.read_text(encoding="utf-8", errors="replace")
            if source.is_file()
            else (written_text(root, n.path) or "")
        ).splitlines()
        parts.append(f"{heading}\n{sliced(root, lines[start - 1 : end], start, n.name, n.path)}")
    parts += [
        f"{lookup.heading(p)}\n{_source_of(root, p.path, p.start, p.end, p.name)}" for p in inner
    ]
    matches = len(found) + len(split) + len(inner)
    return {"name": name, "matches": matches, "text": "\n\n".join(parts) + "\n"}


def source_text(root: Path, rel: str) -> str:
    """The text of ``rel`` as a question reads it: on disk, or at the revision asked about (``--rev``).
    Raises OSError when there is no such file."""
    tree = REV_TREE.get()
    if tree is None:
        return (root / rel).read_text(encoding="utf-8", errors="replace")
    data = tree.read(rel)
    if data is None:
        raise FileNotFoundError(rel)
    return str(data.decode("utf-8", "replace"))


def _source_of(root: Path, rel: str, start: int, end: int, name: str) -> str:
    try:
        text = source_text(root, rel)
    except OSError:
        text = written_text(root, rel) or "" if REV_TREE.get() is None else ""
    return sliced(root, text.splitlines()[start - 1 : end], start, name, rel)


def _not_found(
    root: Path, name: str, rel: str | None, graph: GraphSnapshot | None = None
) -> ContextError:
    from ananke.plexus.lookup import hint

    where = f" in {rel}" if rel else ""
    said = "; ".join(filter(None, [hint(root, name, graph), scope_note(root)]))
    return ContextError("NOT_FOUND", f"no symbol named {name}{where}; {said}")


def scope_note(root: Path) -> str:
    """What an empty answer has to say about where it looked: that there is no Python source under ``root`` at all
    (with what was found instead), or that git leaves out folders whose text was not searched. "" when neither."""
    from ananke.plexus.graph.service import _SKIP_DIRS, _iter_project_files

    if REV_TREE.get() is not None:
        return ""
    if not _iter_project_files(root, (".py", ".ipynb")):
        files = _iter_project_files(root, ("",))
        top = sorted({p.relative_to(root).parts[0] for p in files})
        away = sorted(p.name + (" (a link)" if p.is_symlink() else "") for p in root.iterdir() if p.is_dir()
                      and (p.is_symlink() or p.name in _SKIP_DIRS or p.name.startswith(".")) and p.name != ".git")  # fmt: skip
        return (
            f"there is no Python source under {root.name}/, so this says nothing about the name: looked at "
            f"{len(files)} files in {', '.join(top[:8]) or 'an empty folder'}{', ...' if len(top) > 8 else ''}"
            + (f"; not entered: {', '.join(away[:8])}" if away else "")
        )
    unlisted = []
    for code, path in _git_status(root)[1] or []:
        if (code == "!!" or path.endswith("/")) and (stamps := _stamps(root, root / path)):
            unlisted.append(f"{path or root.name + '/'} ({len(stamps)} source files)")
    return (
        f"not searched as text, because git ignores it or it is a repository of its own (its functions and calls "
        f"are in the graph): {', '.join(unlisted[:5])}{', ...' if len(unlisted) > 5 else ''}"
        if unlisted
        else ""
    )


def _symbol_elsewhere(
    root: Path, graph: GraphSnapshot, name: str, rel: str | None
) -> dict[str, Any]:
    """``symbol`` for a module-level name (a constant, an alias, a table of handlers) or a nested definition."""
    from ananke.plexus import lookup

    places = lookup.module_level(root, name, rel) or lookup.nested(root, name, rel, graph)
    if not places:
        return _attribute_answer(root, graph, name, rel)
    parts = [
        f"{lookup.heading(p)}\n{_source_of(root, p.path, p.start, p.end, p.name)}"
        for p in places[:MAX_BODIES]
    ]
    if len(places) > MAX_BODIES:
        parts.append(
            f"... and {len(places) - MAX_BODIES} more: "
            + ", ".join(f"{p.path}:{p.start}" for p in places[MAX_BODIES:][:20])
        )
    return {"name": name, "matches": len(places), "text": "\n\n".join(parts) + "\n"}


def _callers_elsewhere(
    root: Path, graph: GraphSnapshot, name: str, rel: str | None, away: str | None = None
) -> dict[str, Any]:
    """``callers`` for a module constant (its users, from the facts), another module-level name or a nested
    function (its mentions, labelled unresolved), else an error that says what the name is."""
    from ananke.plexus import lookup, questions

    short = name.rsplit(".", 1)[-1]
    places = lookup.module_level(root, name, rel)
    if places and all(p.kind == "constant" for p in places):
        held = {c.name for f in lookup.facts_index(root).values() for c in f.constants}
        if short in held:
            answer = questions.constant(root, short, path=rel)
            text = (
                f"{short} is a module constant, not a function: its users, from the facts index "
                f"(as `ananke context constant {short}`):\n{answer['text']}"
            )
            return {
                "name": name,
                "resolved": len(answer["rows"]) - len(answer.get("definitions", [])),
                "other_mentions": len(answer.get("mentions", [])),
                "possible_calls": 0,
                "text": text,
            }
    if places:
        first = places[0]
        seen = {f"{p.path}:{p.start}" for p in places}
        possible, other = lookup.split_mentions(root, short, seen, methods=False)
        mentions = possible + other
        rows = [
            f"{short} is a {first.kind} ({first.path}:{first.start}), not a function or class: the graph does "
            f"not resolve its uses; {len(mentions)} mentions, not resolved (text only):",
            *mentions[:MAX_MENTIONS],
        ]
        if len(mentions) > MAX_MENTIONS:
            rows.append(f"... and {len(mentions) - MAX_MENTIONS} more: git grep -n -w {short}")
        return {
            "name": name,
            "resolved": 0,
            "other_mentions": len(mentions),
            "possible_calls": 0,
            "text": "\n".join(rows) + "\n",
        }
    from ananke.plexus import sides

    split = [
        each
        for each, text, regions in sides.conflicted_files(root, graph, rel)
        if sides.conflict_symbol(root, each, text, regions, name)
    ]
    if split:  # defined in a file with conflict markers: the graph has no node for it
        sites = lookup.attribute_sites(root, name, graph, defined=split)
        rows = [
            f"{name} is defined in {', '.join(split)}, which holds merge conflict markers, so the graph has no "
            "calls for it; its uses from the source (each side read):",
            *(lookup.attribute_rows(sites, short, MAX_MENTIONS) or ["none found"]),
        ]
        return {
            "name": name,
            "resolved": 0,
            "source_uses": sum(s.certain for s in sites),
            "other_mentions": sum(not s.certain for s in sites),
            "possible_calls": 0,
            "text": "\n".join(rows) + "\n",
        }
    inner = lookup.nested(root, name, rel, graph)
    if not inner:
        defined = sorted({n.path for n in _matches(graph, name, None)}) if rel else []
        from ananke.plexus import reach

        if (
            defined and "." not in name
        ):  # FILE may bind NAME to a module (a test helper), not to the namesake
            bound = reach.import_uses(root, graph, name, rel, outside=away, limit=MAX_MENTIONS)
            stems = {n.path[:-3].removesuffix("/__init__").replace("/", ".") for n in graph.nodes
                     if n.kind == "file" and n.path.endswith(".py")}  # fmt: skip
            groups = (bound or {}).get("outside_project", [])
            modules = [g for g in groups if any(s == g or s.endswith("." + g) for s in stems)]
            if bound is not None and modules:
                kinds = {n.path: n.kind for n in _matches(graph, name, None)}
                also = "; ".join(f"also a {k} {name} in {p}" for p, k in sorted(kinds.items()))
                return {**bound, "text": f"{bound['text']}({also}, which {rel} does not bind)\n"}
        if defined:
            return _uses_in(root, graph, name, rel or "", defined)

        bound = reach.import_uses(root, graph, name, rel, outside=away, limit=MAX_MENTIONS)
        if bound is not None:  # a name from outside the project, a builtin, or a module
            return bound
        return _attribute_answer(root, graph, name, rel, away)
    rows = []
    total = 0
    for place in inner[:MAX_BODIES]:
        start, end = lookup.outer_span(graph, place)
        listed = (
            _git(root, "grep", "-n", "-h", "-w", "-I", "--untracked", "--", short, place.path) or ""
        )
        uses = [
            f"{place.path}:{n}"
            for n in (
                int(r.split(":", 1)[0]) for r in listed.splitlines() if r.split(":", 1)[0].isdigit()
            )
            if start <= n <= end and n != place.start
        ]
        total += len(uses)
        scope = "it is visible only there, so its uses are"
        if place.kind == "nested method":  # an object of its class can be passed on
            scope = (
                "calls elsewhere through an object of its class are not resolved; its uses there:"
            )
        rows += [
            f"{short} is a {place.kind} inside {place.outer or 'another definition'} ({place.path}:{place.start}); "
            f"{scope} the {len(uses)} mentions inside "
            f"{place.outer or 'it'} (by name, not resolved):",
            *uses[:MAX_MENTIONS],
        ]
    return {
        "name": name,
        "resolved": 0,
        "other_mentions": total,
        "possible_calls": 0,
        "text": "\n".join(rows) + "\n",
    }


def _through_alias(root: Path, name: str, rel: str | None, command: str, *,
                   outside: str | None = None) -> dict[str, Any] | None:  # fmt: skip
    """``symbol``/``callers`` of a name the graph does not know because an import binds it with ``as``: where it is
    bound, then the answer for what it stands for (calls through the alias resolve to the original)."""
    from ananke.plexus.reach import import_aliases

    if "." in name:
        return None
    aliases = import_aliases(root, name, rel)
    if not aliases:
        return None
    heads = [
        f"{name} is bound by an import in {a.path}:{a.line}: {a.written}"
        for a in aliases[:MAX_BODIES]
    ]
    targets = sorted({a.target for a in aliases})
    parts: list[str] = []
    for target in targets[:MAX_BODIES]:
        try:
            if command == "symbol":
                answer = symbol(root, target)
            else:
                answer = callers(root, target, outside=outside)
            parts.append(f"{command} of {target}:\n{answer['text']}")
        except ContextError as exc:
            parts.append(f"{command} of {target}: {exc}\n")
    text = "\n".join(heads) + "\n" + "".join(parts)
    return {"name": name, "aliases": [a.target for a in aliases], "resolved": 0, "source_uses": 0,
            "other_mentions": 0, "possible_calls": 0, "matches": len(targets), "text": text}  # fmt: skip


def _attribute_answer(
    root: Path, graph: GraphSnapshot, name: str, rel: str | None, away: str | None = None
) -> dict[str, Any]:
    """``symbol``/``callers`` for an attribute (``self.attr``, ``Class.attr``, ``mod.attr``): where it is written,
    cleared, read and called, from the source; receivers of unknown type as possible. No site: not found."""
    from ananke.plexus import lookup

    short = name.rsplit(".", 1)[-1]
    sites = lookup.attribute_sites(root, name, graph, files=[rel] if rel else None)
    sites = [s for s in sites if not _left_out(s.path, away)]
    if not sites:
        raise _not_found(root, name, rel, graph)
    sure = sum(s.certain for s in sites)
    rows = [
        f"{short} is not a function, class or module-level name the graph knows; it is used as an attribute "
        f"at {len(sites)} places ({sure} with a known receiver), from the source:",
        *lookup.attribute_rows(sites, short, MAX_MENTIONS),
    ]
    possible, other = lookup.split_mentions(
        root, short, {f"{s.path}:{s.line}" for s in sites}, methods=False
    )
    rest = [m for m in possible + other if not _left_out(m, away)]
    if rest:
        noun = "mention" if len(rest) == 1 else "mentions"
        rows += [f"{len(rest)} other {noun} of {short}, text only:", *rest[:MAX_MENTIONS]]
        if len(rest) > MAX_MENTIONS:
            rows.append(f"... and {len(rest) - MAX_MENTIONS} more: git grep -n -w {short}")
    return {
        "name": name,
        "matches": len(sites),
        "resolved": 0,
        "attribute_sites": sure,
        "other_mentions": len(sites) - sure,
        "possible_calls": 0,
        "outside_applied": True,
        "text": "\n".join(rows) + "\n",
    }


def _uses_in(
    root: Path, graph: GraphSnapshot, name: str, rel: str, defined: list[str]
) -> dict[str, Any]:
    """``callers NAME --path FILE`` when FILE uses NAME but does not define it: the import and the uses there."""
    from ananke.plexus import lookup

    ids = {n.node_id for n in _matches(graph, name, None)}
    edges = sorted(
        (e for e in graph.edges if e.target in ids and e.source_location.startswith(f"{rel}:")),
        key=lambda e: e.source_location,
    )
    seen = {e.source_location for e in edges}
    sites = [
        s
        for s in lookup.attribute_sites(root, name, graph, defined=defined, files=[rel], bare=True)
        if f"{s.path}:{s.line}" not in seen
    ]
    rows = [f"{name} is defined in {', '.join(defined[:4])}, not in {rel}; its uses in {rel}:"]
    rows += [
        f"{e.source_location} {e.source.split(':', 2)[-1]} ({e.kind}, resolved)" for e in edges
    ]
    rows += lookup.attribute_rows(sites, name.rsplit(".", 1)[-1], MAX_MENTIONS)
    if len(rows) == 1:
        rows.append(f"none: {rel} neither imports nor calls it")
    return {
        "name": name,
        "resolved": len(edges),
        "other_mentions": len(sites),
        "possible_calls": sum(not s.certain for s in sites),
        "text": "\n".join(rows) + "\n",
    }


def _left_out(where: str, outside: str | None) -> bool:
    """Whether a ``path:line ...`` row lies in ``outside`` (a file, or a folder and everything under it)."""
    if not outside:
        return False
    rel = where.split(":", 1)[0]
    return rel == outside or rel.startswith(outside.rstrip("/") + "/")


def callers(
    root: Path, name: str, *, path: str | None = None, outside: str | None = None
) -> dict[str, Any]:
    """What calls or inherits from a symbol, plus text matches the graph couldn't resolve, so a dynamic use isn't missed.

    Mentions are split: possible calls (``.name(`` in code, through an object whose type the graph does not know)
    first, then the rest, code files before documents. With nothing resolved, the first line says that is not
    proof of no callers. A Python builtin (``open``, ``builtins.open``, ``io.open``) gets its call sites by scope
    (``fileops.builtin_callers``), and the project's definitions of the same name their own answer after it."""
    from ananke.plexus.fileops import builtin_callers, builtin_name

    if not builtin_name(name):
        return _callers_graph(root, name, path=path, outside=outside)
    root = root.resolve()
    rel = _inside(root, path) if path else None
    away = _inside(root, outside) if outside else None
    answer = builtin_callers(root, name, rel, outside=away, limit=MAX_MENTIONS)
    found = _matches(fresh_graph(root), name, rel) if "." not in name else []
    if found:
        project = _callers_graph(root, name, path=path, outside=outside)
        places = sorted({_where(n) for n in found})
        head = (f"{name} is a Python builtin and also the name of {len(places)} project "
                f"definition{'s' if len(places) != 1 else ''} ({', '.join(places[:4])}"
                f"{' ...' if len(places) > 4 else ''}): the builtin's uses first, then the callers of the "
                "project's definitions; neither hides the other\n")  # fmt: skip
        text = f"{head}{answer['text']}project definitions named {name}:\n{project['text']}"
        answer = {**answer, "text": text, "resolved": project.get("resolved", 0),
                  "project": {k: v for k, v in project.items() if k != "text"}, "found": True}  # fmt: skip
    return _say_outside(answer, away)


def _callers_graph(
    root: Path, name: str, *, path: str | None = None, outside: str | None = None
) -> dict[str, Any]:
    """``callers`` of a name that is not a Python builtin (or of a project definition named like one)."""
    from ananke.plexus import lookup

    root = root.resolve()
    rel = _inside(root, path) if path else None
    away = _inside(root, outside) if outside else None
    if name.startswith("."):  # every use of an attribute or method on any object
        from ananke.plexus.shapes import attribute_uses

        return attribute_uses(root, name, path=rel, outside=away)
    graph = fresh_graph(root)
    if "/" in name or name.endswith(".py"):  # a module by its path: the lines that import it
        from ananke.plexus.reach import module_imports

        return _say_outside(
            module_imports(root, graph, _inside(root, name), rel, outside=away), away
        )
    found = _matches(graph, name, rel)
    if not found:
        try:
            answer = _callers_elsewhere(root, graph, name, rel, away)
        except ContextError:
            if alias := _through_alias(root, name, rel, "callers", outside=outside):
                return alias
            raise
        return _say_outside(answer, away)
    ids = {n.node_id for n in found}
    edges = sorted(
        (
            e
            for e in graph.edges
            if e.target in ids
            and e.kind in ("calls", "inherits")
            and not _left_out(e.source_location, away)
        ),
        key=lambda e: (e.source_location, e.source),
    )
    resolved = [f"{e.source_location} {e.source.split(':', 2)[-1]} ({e.kind})" for e in edges]
    # the graph keeps the first call from each caller, and can't see dynamic use: text finds the rest
    short = name.rsplit(".", 1)[-1]
    seen = {e.source_location for e in edges} | {_where(n) for n in found}
    methods = all(n.kind == "method" for n in found)
    extra: list[str] = []
    if not methods:  # calls through the module object, imports, a second call from one caller
        sites = lookup.attribute_sites(root, name, graph, defined=sorted({n.path for n in found}))
        extra = [
            f"{s.path}:{s.line} {s.symbol or '(module level)'} ({s.how}, {s.receiver})"
            + (f" [{s.side}]" if s.side else "")
            for s in sites
            if s.certain and f"{s.path}:{s.line}" not in seen and not _left_out(s.path, away)
        ]
        seen |= {row.split(" ", 1)[0] for row in extra}
    possible, other = lookup.split_mentions(root, short, seen, methods=methods)
    possible = [m for m in possible if not _left_out(m, away)]
    other = [m for m in other if not _left_out(m, away)]
    registered = lookup.registrations(root, short) if not edges else []
    if edges:
        rows = [f"{len(edges)} resolved, from the code graph:", *resolved]
    elif possible or other or registered or extra:
        rows = [
            f"no caller resolved by the code graph (not proof of none): {len(possible) + len(other)} "
            "unresolved mentions below"
        ]
    else:
        rows = ["0 callers: none resolved by the code graph and no other mention in the repository"]
    if extra:
        rows += [
            f"{len(extra)} more uses by import or through the module object, from the source (a caller above "
            "may call it more than once):",
            *extra[:MAX_MENTIONS],
        ]
        if len(extra) > MAX_MENTIONS:
            rows.append(f"... and {len(extra) - MAX_MENTIONS} more")
    if registered:
        rows += [f"{len(registered)} registered, from the facts index:", *registered[:MAX_MENTIONS]]
    if possible:
        namesakes = sorted(
            {
                n.name
                for n in graph.nodes
                if n.kind in SYMBOL_KINDS
                and n.node_id not in ids
                and n.name.rsplit(".", 1)[-1] == short
            }
        )
        also = (
            f"; also defined as {', '.join(namesakes[:4])}" + (" ..." if len(namesakes) > 4 else "")
            if namesakes
            else ""
        )
        noun = "call" if len(possible) == 1 else "calls"
        rows += [
            f"{len(possible)} possible {noun} through an object of unknown type (not resolved{also}):",
            *possible[:MAX_MENTIONS],
        ]
    room = max(0, MAX_MENTIONS - min(len(possible), MAX_MENTIONS))
    if other:
        rows += [
            f"{len(other)} other mentions of {short}, not resolved (text only):",
            *other[:room],
        ]
    hidden = max(0, len(possible) - MAX_MENTIONS) + max(0, len(other) - room)
    if hidden:
        rows.append(f"... and {hidden} more: git grep -n -w {short}")
    module_files = sorted(
        n.path
        for n in graph.nodes
        if n.kind == "file" and "." not in name
        and (f"/{n.path}").endswith((f"/{short}.py", f"/{short}/__init__.py"))
    )  # fmt: skip
    if module_files:  # a test helper module of the same name: its import lines are another question
        what = (
            "a project module" if len(module_files) == 1 else f"{len(module_files)} project modules"
        )
        rows.append(f"{short} is also the name of {what}: {', '.join(module_files[:4])}; the lines importing one: "
                    f"ananke context callers {module_files[0]}")  # fmt: skip
    return _say_outside(
        {
            "name": name,
            "resolved": len(edges),
            "source_uses": len(extra),
            "other_mentions": len(possible) + len(other),
            "possible_calls": len(possible),
            "outside_applied": True,
            "text": "\n".join(rows) + "\n",
        },
        away,
    )


def _say_outside(answer: dict[str, Any], away: str | None) -> dict[str, Any]:
    """Every row of the answer that lies in ``away`` is left out; the answer says so in its first line."""
    if not away:
        return answer
    text = answer["text"]
    if not answer.get(
        "outside_applied"
    ):  # an answer kind the filter does not reach: say so, never hide it
        return {
            **answer,
            "text": f"(--outside {away} is not applied to this kind of answer)\n{text}",
        }
    return {**answer, "outside": away, "text": f"(rows in {away} left out: --outside)\n{text}"}


def _tool(command: str) -> str | None:
    return shutil.which(command)


def _graphify_state(root: Path) -> dict[str, Any]:
    graph = root / "graphify-out" / "graph.json"
    report: dict[str, Any] = {"installed": bool(_tool("graphify")), "has_graph": graph.is_file()}
    if graph.is_file():
        built = graph.stat().st_mtime
        newest = 0.0
        tracked = _git(root, "ls-files", "-z")
        for name in (tracked or "").split("\0"):
            target = root / name
            if name and name.endswith(SOURCE_SUFFIXES) and target.is_file():
                newest = max(newest, target.stat().st_mtime)
        report["fresh"] = newest <= built
    return report


def _read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except OSError:
        return ""


def status(root: Path) -> dict[str, Any]:
    """Which tools are ready, what each is for, and how to get the missing ones. Runs none of them."""
    root = root.resolve()
    uvx = bool(_tool("uvx"))
    serena_project = (root / ".serena" / "project.yml").is_file()
    return {
        "tools": {
            "map": {
                "ready": True,
                "for": "a small starting picture that can't go stale",
                "licence": "built in",
            },
            "graph": {
                "ready": True,
                "for": "outline, symbol and callers; current with every edit",
                "licence": "built in",
                "enabled_for": sorted(
                    {n for n, (f, _) in CLIENTS.items() if BLOCK_START in _read(root / f)}
                    | ({"claude-code"} if BLOCK_START in _read(root / LOCAL_CLAUDE) else set())
                ),
            },
            "serena": {
                "ready": uvx,
                "for": "symbols in big files, from the code as it is now",
                "licence": "GPL-3.0-or-later; run as a separate process, never bundled",
                "project_set_up": serena_project,
                "setup": serena_setup(root),
            },
            "repomix": {
                "ready": bool(_tool("repomix")) or uvx,
                "for": "many files at once, compressed",
                "licence": "MIT",
                "setup": "pip install ananke-plexus[context]",
            },
            "graphify": {
                **_graphify_state(root),
                "ready": bool(_tool("graphify")),
                "for": "structure across a repository or several; a snapshot, refreshed by `graphify update`",
                "licence": "Apache-2.0",
                "setup": "pip install graphifyy && graphify update .",
            },
        },
        "routes": [{"question": q, "use": u, "why": w} for q, u, w in ROUTES],
    }


def serena_setup(root: Path) -> dict[str, Any]:
    """What connects Serena to Claude Code, for a person to run. Ananke doesn't change a client's settings."""
    server = [
        "uvx", "--python", "3.12", "--from", SERENA_SPEC, "serena", "start-mcp-server", "--context", "claude-code",
        "--project-from-cwd", "--enable-web-dashboard", "false", "--open-web-dashboard", "false",
    ]  # fmt: skip
    return {
        "mcp_server": {
            "command": server[0],
            "args": server[1:],
            "env": {"SERENA_USAGE_REPORTING": "false"},
        },
        "add_to_claude_code": "claude mcp add --scope user --env SERENA_USAGE_REPORTING=false serena -- "
        + " ".join(server),
        # without a project file, language servers stay empty and lookups quietly find nothing
        "each_repository": f"uvx --python 3.12 --from {SERENA_SPEC} serena project create {root} --language python",
    }


def pack(
    root: Path,
    *,
    include: list[str],
    compress: bool = True,
    output: Path | None = None,
) -> dict[str, Any]:
    """Pack chosen files with repomix. ``include`` is required: unscoped, docs drown the source and it saves almost nothing."""
    include = [pattern for pattern in include if pattern.strip()]
    if not include:
        raise ContextError(
            "INVALID_REQUEST", "say which files to pack, such as --include 'src/**/*.py'"
        )
    root = root.resolve()
    command = [_tool("repomix")] if _tool("repomix") else None
    if command is None and _tool("uvx"):
        command = ["uvx", "-q", "--python", "3.12", REPOMIX_SPEC]
    if command is None:
        raise ContextError(
            "TOOL_MISSING", "repomix isn't available: pip install ananke-plexus[context]"
        )
    target = (output or root / ".ananke" / "context" / "pack.xml").resolve()
    target.parent.mkdir(parents=True, exist_ok=True)
    argv = [
        *(c for c in command if c),
        str(root),
        "--output", str(target),
        "--include", ",".join(include),
        "--ignore", ",".join(NOISE),
        "--remove-empty-lines",
        *(["--compress"] if compress else []),
    ]  # fmt: skip
    try:
        done = subprocess.run(  # noqa: S603 - argv list, no shell
            argv,
            capture_output=True,
            timeout=PACK_TIMEOUT,
            check=False,
            cwd=root,
            env=os.environ.copy(),
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise ContextError("TOOL_FAILED", f"repomix didn't finish: {exc}") from exc
    if done.returncode != 0 or not target.is_file():
        tail = done.stderr.decode("utf-8", "replace").strip().splitlines()[-1:] or ["no output"]
        raise ContextError("TOOL_FAILED", f"repomix failed: {tail[0][:300]}")
    text = target.read_text(encoding="utf-8", errors="replace")
    # its secret check can drop a whole file on a false positive, and still exit 0
    log = done.stdout.decode("utf-8", "replace") + done.stderr.decode("utf-8", "replace")
    dropped = re.search(r"Detected (\d+) suspicious files?", log)
    excluded = int(dropped.group(1)) if dropped else 0
    result: dict[str, Any] = {
        "path": str(target),
        "tokens_estimate": estimate_tokens(text),
        "compressed": compress,
        "include": include,
        "excluded": excluded,
        "complete": excluded == 0,
    }
    if excluded:
        result["warning"] = (
            f"repomix left out {excluded} file(s) as possible secrets, which can be false positives. "
            "This pack is incomplete: read them directly, after checking them."
        )
    return result


def benchmark(root: Path) -> dict[str, Any]:
    """What a first look costs here, each way. Estimates, so the comparison is what matters."""
    root = root.resolve()
    tracked = _git(root, "ls-files", "-z")
    names = (
        tracked.split("\0")
        if tracked
        else [p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file()]
    )
    total = 0
    biggest: tuple[int, str] = (0, "")
    for name in names:
        target = root / name
        if (
            name.endswith(SOURCE_SUFFIXES)
            and target.is_file()
            and target.stat().st_size < 2_000_000
        ):
            cost = estimate_tokens(target.read_text(encoding="utf-8", errors="replace"))
            total += cost
            biggest = max(biggest, (cost, name))
    small = repo_map(root)
    return {
        "all_source": total,
        "map": small["tokens_estimate"],
        "map_saving": round(1 - small["tokens_estimate"] / total, 3) if total else 0.0,
        "biggest_file": {"path": biggest[1], "tokens": biggest[0]},
    }


# enable/disable live in context_enable (graph-first.md §3.2). Re-exported here so ``from ananke.plexus.context import
# enable`` keeps working; the moved code looks its helpers up in this module at call time, so patching them here works.
from ananke.plexus import context_enable as _context_enable  # noqa: E402

_choose_clients = _context_enable._choose_clients
_detect_clients = _context_enable._detect_clients
_exclude_locally = _context_enable._exclude_locally
_exclude_path = _context_enable._exclude_path
_hook_entries = _context_enable._hook_entries
_is_our_hook = _context_enable._is_our_hook
_load_settings = _context_enable._load_settings
_remove_exclude_block = _context_enable._remove_exclude_block
_remove_hook = _context_enable._remove_hook
_tracked = _context_enable._tracked
disable = _context_enable.disable
enable = _context_enable.enable

__all__ = [
    "DEFAULT_BUDGET",
    "ROUTES",
    "ContextError",
    "benchmark",
    "callers",
    "disable",
    "enable",
    "estimate_tokens",
    "fresh_graph",
    "outline",
    "pack",
    "repo_map",
    "serena_setup",
    "source_state",
    "status",
    "symbol",
]
