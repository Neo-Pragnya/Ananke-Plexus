"""The new ``ananke context`` questions: literal, constant, table, config, tests.

docs/reference/graph-first.md §2.1. Frozen in wave 0; built in wave 1 (P2 Facts).

Every function returns a result dict with at least:

- ``"found"`` (bool): ``False`` makes the command exit 1 (nothing found / no such constant / no such table / no
  test reaches it);
- ``"text"`` (str): the rendered answer, ending with the cost line ``(~N tokens; reading the files would be ~M)``;
- ``"rows"`` (list of dicts): resolved answers, each with ``symbol``, ``path``, ``line`` and a ``role`` or
  ``evidence``; ``"mentions"`` (list of ``"path:line"``) for text-only matches where the command has them.

Usage errors raise :class:`ananke.plexus.context.ContextError` (exit 2), as ``outline``/``symbol``/``callers`` do.

The facts come from :func:`ananke.plexus.graph.facts.extract`, kept per file in ``.ananke/context/facts.json`` and
keyed like the fragments of the shared cache (blob and extractor stamp), so an edit re-reads only the files it
touched. ``tests`` and the callers of a config reader also read the code graph (``context.fresh_graph``).

When the argument is not a name but words (``"where are the supported units listed"``), each command looks for the
name its words describe best: a literal equal to one of the words, the constant, table, config key or symbol whose
name shares the most words with them.
"""

from __future__ import annotations

import ast
import os
import re
import warnings
from collections.abc import Iterable, Mapping
from contextvars import ContextVar
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

from ananke.plexus.graph.facts import (
    FACTS_VERSION,
    ConstantDef,
    ConstantUse,
    FileFacts,
    Registration,
    TableUse,
    extract,
    is_test_path,
)

if TYPE_CHECKING:
    from ananke.plexus.graph.models import GraphNode, GraphSnapshot

_SPEC = "docs/reference/graph-first.md"

LiteralMatch = Literal["exact", "prefix", "contains"]

# The facts file's own version: FACTS_VERSION, and ".sides" since a conflicted file is read per side (an older
# file kept such a file's facts empty under the same content key).
_INDEX_VERSION = f"{FACTS_VERSION}.sides"
FACTS_FILE = "facts.json"
MAX_ROWS = 20
MAX_LIMIT = 1000  # ``table --limit N``: the most rows one answer shows
MAX_MENTIONS = 10
MAX_CANDIDATES = 20
MAX_QUERY_CHARS = 400
MAX_SOURCE_BYTES = 5_000_000
MAX_DEPTH = 5
_SYMBOL_KINDS = ("function", "method", "class")
_IDENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*")
_SPLIT = re.compile(r"[A-Z]?[a-z]+|[A-Z]+(?![a-z])|[0-9]+")
_QUERY_WORD = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:/-]*")


# Words that say what kind of question it is, not what it is about.
def _stem_word(word: str) -> str:
    word = word.lower()
    return word[:-1] if len(word) > 3 and word.endswith("s") and not word.endswith("ss") else word


_STOP_WORDS = "a an the which what where who whose how why when does do did is are was were be been being to of in on at for by with from into through and or not no that this these those it its there their then than as code function functions method methods class classes symbol symbols test tests list lists listed table tables sql config configuration setting settings key keys variable variables environment env value values word words string strings literal constant constants file files module modules row rows column columns data use uses used using read reads reading write writes writing produce produces produced check checks checked enforce enforces enforced hold holds held must every any all some each get gets come comes depend depends cover covers covered exercise exercises call calls called"
_STOP = frozenset(_STOP_WORDS.split())
_STOP = frozenset({*_STOP, *(_stem_word(w) for w in _STOP)})
_ROLE_RANK = {
    "registered": 0,
    "raises": 1,
    "compares": 2,
    "match": 3,
    "keyword": 4,
    "dict": 5,
    "decorator": 6,
    "argument": 7,
}
_CANDIDATE_ROLES = ("compares", "match", "keyword", "dict", "argument")


# ── the facts of every Python file, kept per file ───────────────────────────────────────────────


@dataclass
class _Index:
    root: Path
    state: str
    files: dict[str, FileFacts]
    _graph: GraphSnapshot | None = field(default=None, repr=False)

    def graph(self) -> GraphSnapshot:
        if self._graph is None:
            from ananke.plexus.context import fresh_graph

            self._graph = fresh_graph(self.root)
        return self._graph


def _read_facts(root: Path, rel: str) -> FileFacts:
    """The facts of one file read from disk; nothing for a file that can't be read or parsed."""
    target = root / rel
    try:
        info = os.stat(target)
        if not os.path.isfile(target) or info.st_size > MAX_SOURCE_BYTES:
            return FileFacts(path=rel)
        data = target.read_bytes()
    except OSError:
        return FileFacts(path=rel)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        try:
            tree = ast.parse(data, filename=rel)
        except (SyntaxError, ValueError, RecursionError, MemoryError, UnicodeError):
            return _side_facts(data, rel)
    return extract(tree, rel)


def _side_facts(data: bytes, rel: str) -> FileFacts:
    """A file that does not parse because of merge conflict markers: the facts of each side (``ours``, ``base``
    when the markers carry one, ``theirs``), each parsed alone, with the line numbers of the file on disk. A line
    outside the regions comes once. Any other file that does not parse has no facts."""
    from dataclasses import replace

    from ananke.plexus import sides

    text = data.decode("utf-8", "replace")
    found = sides.conflicted(text, rel)
    if not found:
        return FileFacts(path=rel)
    kinds = (
        "literals",
        "constants",
        "constant_uses",
        "configs",
        "tables",
        "registrations",
        "imports",
    )
    merged: dict[str, dict[Any, None]] = {kind: {} for kind in kinds}
    for which in sides.present_sides(found):
        side_text, where = sides.side(text, found, which)
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            try:
                tree = ast.parse(side_text, filename=rel)
            except (SyntaxError, ValueError, RecursionError, MemoryError):
                continue  # this side does not parse alone: the others still answer
        facts = extract(tree, rel)
        for kind in kinds:
            for row in getattr(facts, kind):
                disk = where[row.line - 1] if 0 < row.line <= len(where) else row.line
                merged[kind].setdefault(replace(row, line=disk), None)
    rows = {kind: tuple(sorted(merged[kind], key=lambda r: r.line)) for kind in kinds}
    return FileFacts(
        path=rel,
        literals=rows["literals"],
        constants=rows["constants"],
        constant_uses=rows["constant_uses"],
        configs=rows["configs"],
        tables=rows["tables"],
        registrations=rows["registrations"],
        imports=rows["imports"],
    )


def _kept_facts(raw: object, rel: str) -> FileFacts | None:
    if not isinstance(raw, dict):
        return None
    try:
        facts = FileFacts.from_json(raw)
    except (TypeError, ValueError, KeyError, AttributeError, RecursionError):
        return None
    return facts if facts.path == rel and facts.version == FACTS_VERSION else None


def _index(root: Path) -> _Index:
    """Every Python file's facts, as the files are now. Re-reads only files whose content key changed."""
    from ananke.plexus import context
    from ananke.plexus.graph.fragments import worktree_keys

    _QUESTION_ROOT.set(root)
    tree = context.REV_TREE.get()
    if tree is not None:  # at a revision: the facts of its blobs, written nowhere in the work tree
        return _Index(root, f"rev:{tree.sha}", tree.facts())
    state = context.source_state(root)
    saved = context._read_cache(
        root, FACTS_FILE
    )  # a stale one still serves the files that didn't change
    entries: dict[str, Any] = {}
    if isinstance(saved, dict) and saved.get("facts_version") == _INDEX_VERSION:
        found = saved.get("files")
        entries = found if isinstance(found, dict) else {}
        if saved.get("source_state") == state:
            files = {rel: _kept_facts(item[1], rel) for rel, item in entries.items() if _pair(item)}
            if len(files) == len(entries) and all(f is not None for f in files.values()):
                return _Index(root, state, {k: v for k, v in files.items() if v is not None})
    keys = {rel: key for rel, key in worktree_keys(root).items() if rel.endswith(".py")}
    files_now: dict[str, FileFacts] = {}
    out: dict[str, list[Any]] = {}
    for rel in sorted(keys):
        key = keys[rel]
        old = entries.get(rel)
        facts = (
            _kept_facts(old[1], rel)
            if isinstance(old, list) and _pair(old) and old[0] == key
            else None
        )
        if facts is None:
            facts = _read_facts(root, rel)
        files_now[rel] = facts
        out[rel] = [key, facts.to_json()]
    context._write_cache(
        root, FACTS_FILE, {"source_state": state, "facts_version": _INDEX_VERSION, "files": out}
    )
    return _Index(root, state, files_now)


def facts_index(root: Path) -> dict[str, FileFacts]:
    """Every Python file's facts as the files are now, keyed by repository-relative path (read-only for callers)."""
    return _index(_root(root)).files


def _pair(item: object) -> bool:
    return isinstance(item, list) and len(item) == 2 and isinstance(item[0], str)


MAX_HISTORY = 20  # ``literal TEXT --history``: the most commits one answer lists


def _count_at(root: Path, text: str, rev: str, scope: str | None) -> int:
    from ananke.plexus.context import _git

    out = _git(root, "grep", "-c", "-F", "-I", "-e", text, rev, "--", scope or ".") or ""
    return sum(int(n) for n in (row.rpartition(":")[2] for row in out.splitlines()) if n.isdigit())


def literal_history(
    root: Path, text: str, *, path: str | None = None, rev: str | None = None
) -> dict[str, Any]:
    """``context literal TEXT --history``: the commits (newest first, at most MAX_HISTORY) where the number of
    times TEXT occurs in tracked files changed, with the count before and after; from git alone (``log -S``)."""
    from ananke.plexus.context import _git

    root = _root(root)
    query = _query(text, "literal")
    scope = _under(root, path)
    head = rev or "HEAD"
    if _git(root, "rev-parse", "--verify", "--quiet", f"{head}^{{commit}}") is None:
        raise _error_of(f"{head} is not a commit here")
    log = _git(root, "log", f"--max-count={MAX_HISTORY + 1}", "-S", query, "--format=%H%x09%h%x09%ad%x09%s",
               "--date=short", head, "--", scope or ".") or ""  # fmt: skip
    commits = [row.split("\t", 3) for row in log.splitlines() if row.count("\t") >= 3]
    now = _count_at(root, query, head, scope)
    lines = [f'"{query}" is on {now} line{"" if now == 1 else "s"} of tracked files at {head}'
             + (f" under {scope}" if scope else "") + " (counts below are lines too)"]  # fmt: skip
    rows: list[dict[str, Any]] = []
    for i, (sha, short, day, subject) in enumerate(commits[:MAX_HISTORY]):
        after = _count_at(root, query, sha, scope)
        parent = _git(root, "rev-parse", "--verify", "--quiet", f"{sha}^") is not None
        before = _count_at(root, query, f"{sha}^", scope) if parent else 0
        mark = ""
        if before == 0 and after and i == len(commits) - 1:
            mark = "  first seen"
        elif after == 0 and i == 0 and now == 0:
            mark = "  last removed"
        title = subject if len(subject) <= 60 else subject[:57] + "..."
        lines.append(f"{short} {day} {before} -> {after}{mark}  {title}")
        rows.append({"commit": sha, "date": day, "before": before, "after": after})
    if len(commits) > MAX_HISTORY:
        lines.append(f"... and older commits (first {MAX_HISTORY} shown; narrow with --path)")
    if not commits:
        lines.append(f"no commit reachable from {head} changed how often it occurs")
    lines.insert(
        1, f"commits where that count changed ({len(rows)}, newest first):" if rows else ""
    )
    lines = [line for line in lines if line]
    return _finish(root, lines, [], {"found": bool(rows), "query": query, "rows": rows})


def _error_of(message: str) -> Exception:
    from ananke.plexus.context import ContextError

    return ContextError("INVALID_REQUEST", message)


# ── shared helpers ──────────────────────────────────────────────────────────────────────────────


def _root(root: Path) -> Path:
    return root.resolve()


def _query(value: str, what: str) -> str:
    from ananke.plexus.context import ContextError

    text = value.strip()
    if not text:
        raise ContextError("INVALID_REQUEST", f"give a {what}")
    if len(text) > MAX_QUERY_CHARS:
        raise ContextError("INVALID_REQUEST", f"a {what} of at most {MAX_QUERY_CHARS} characters")
    return text


def _under(root: Path, path: str | None) -> str | None:
    if not path:
        return None
    from ananke.plexus.context import _inside

    return _inside(root, path)


def _within(rel: str, scope: str | None) -> bool:
    return scope is None or rel == scope or rel.startswith(scope.rstrip("/") + "/")


_stem = _stem_word


def _parts(name: str) -> set[str]:
    """The words of an identifier: ``LARDER_REORDER_AT`` → larder, reorder, at; ``runCommand`` → run, command."""
    out = set()
    for chunk in re.split(r"[^A-Za-z0-9]+", name):
        for piece in _SPLIT.findall(chunk) or [chunk]:
            if piece:
                out.add(_stem(piece))
    return out


def _words(text: str) -> list[str]:
    """The content words of a question, stemmed, in order, without the words that only say what kind it is."""
    out: list[str] = []
    for token in _QUERY_WORD.findall(text):
        for part in sorted(_parts(token)):
            if part not in _STOP and len(part) > 1 and part not in out:
                out.append(part)
    return out


def _is_words(text: str) -> bool:
    return bool(re.search(r"\s", text.strip()))


def _score(words: Iterable[str], names: Iterable[str]) -> tuple[int, int]:
    """How well a name describes the words: (words it has, its words that weren't asked) — more, then fewer."""
    wanted = set(words)
    parts: set[str] = set()
    for name in names:
        parts |= _parts(name)
    return len(wanted & parts), len(parts - wanted)


def _best(scored: list[tuple[tuple[int, int], Any]], top: int = 5) -> list[Any]:
    """The items with the best score (at least one word in common), up to ``top``."""
    good = [(s, item) for s, item in scored if s[0] > 0]
    if not good:
        return []
    best = max(s[0] for s, _ in good)
    chosen = sorted(((s, item) for s, item in good if s[0] == best), key=lambda p: p[0][1])
    fewest = chosen[0][0][1]
    return [item for s, item in chosen if s[1] == fewest][:top]


def _module_of(rel: str) -> str:
    """``pkg/sub/mod.py`` → ``pkg.sub.mod``; ``pkg/__init__.py`` → ``pkg``."""
    parts = rel[:-3].split("/") if rel.endswith(".py") else rel.split("/")
    if parts and parts[-1] == "__init__":
        parts = parts[:-1]
    return ".".join(parts)


def _names_module(written: str, module: str) -> bool:
    """Whether a module as written in an import (``kinds``, ``larder.kinds``) can be ``module`` (path-derived, which
    may carry a source folder such as ``src.``)."""
    return bool(written) and (module == written or module.endswith("." + written))


def _absolute(written: str, rel: str) -> str:
    """A relative import's module (``.kinds`` in ``pkg/use.py``) made absolute (``pkg.kinds``)."""
    level = len(written) - len(written.lstrip("."))
    if not level:
        return written
    package = rel.split("/")[:-1]
    if level > 1:
        package = package[: len(package) - (level - 1)] if level - 1 <= len(package) else []
    rest = written[level:]
    return ".".join([*package, rest] if rest else package)


def _finish(
    root: Path, lines: list[str], paths: Iterable[str], result: dict[str, Any]
) -> dict[str, Any]:
    """The result with its text, ending in the cost line."""
    from ananke.plexus.context import estimate_tokens, scope_note

    if not result.get("found", True) and (note := scope_note(root)):
        lines = [*lines, f"({note})"]
    body = "\n".join(lines) + "\n"
    for row in result.get("rows") or ():
        if (
            isinstance(row, dict)
            and isinstance(row.get("line"), int)
            and (side := _side(str(row.get("path", "")), row["line"]))
        ):
            row["side"] = side  # in a file holding merge conflict markers
    read = 0
    from ananke.plexus.context import REV_TREE

    tree = REV_TREE.get()
    for rel in sorted(set(paths)):
        try:
            read += (((tree.size(rel) or 0) if tree else os.path.getsize(root / rel)) + 3) // 4
        except OSError:
            continue
    cost = (
        f"(~{estimate_tokens(body) + 12} tokens; reading the files would be ~{read})\n"
        if read
        else f"(~{estimate_tokens(body) + 12} tokens; no file to read instead)\n"
    )
    return {**result, "text": body + cost}


def _int(value: object) -> int:
    return value if isinstance(value, int) else 0


def _where(row: dict[str, Any]) -> str:
    return _at(row["path"], int(row["line"]))


def _at(path: str, line: int) -> str:
    """``path:line``, and in a file holding merge conflict markers the side the line stands on."""
    side = _side(path, line)
    return f"{path}:{line} [{side}]" if side else f"{path}:{line}"


# The root of the question being answered (set by ``_index``), so a row can say its side of a merge conflict.
_QUESTION_ROOT: ContextVar[Path | None] = ContextVar("ananke_question_root", default=None)


def _side(path: str, line: int) -> str:
    """``ours``, ``base``, ``theirs`` or ``outside the conflict`` for a line of a conflicted Python file; ''
    for any other file, and at a revision (a commit holds no conflict)."""
    from ananke.plexus import sides
    from ananke.plexus.context import REV_TREE

    root = _QUESTION_ROOT.get()
    if root is None or REV_TREE.get() is not None:
        return ""
    return sides.label_at(root, path, line)


def _label(symbol: str) -> str:
    return symbol or "(module level)"


def _row_order(row: dict[str, Any]) -> tuple[bool, bool, str, int]:
    return (bool(row.get("test")), not row["symbol"], row["path"], int(row["line"]))


def _grep(root: Path, *args: str) -> list[tuple[str, int]]:
    """``git grep -n`` hits as (path, line); nothing outside git."""
    from ananke.plexus.context import _git

    listed = _git(root, "grep", "-n", "-I", "--untracked", *args, "--", ":(exclude).ananke") or ""
    hits = []
    for line in listed.splitlines():
        path, _, rest = line.partition(":")
        number = rest.split(":", 1)[0]
        if number.isdigit():
            hits.append((path, int(number)))
    return hits


def _mentions(
    root: Path, hits: list[tuple[str, int]], known: set[tuple[str, int]], scope: str | None
) -> list[str]:
    return [f"{p}:{n}" for p, n in hits if (p, n) not in known and _within(p, scope)]


def _render_mentions(
    mentions: list[str], what: str, notes: Mapping[str, str] | None = None
) -> list[str]:
    if not mentions:
        return []
    noun = "mention" if len(mentions) == 1 else "mentions"
    lines = [f"{len(mentions)} other {noun} of {what}, text only:"]
    lines += [
        m + (f"  {notes[m]}" if notes and m in notes else "") for m in mentions[:MAX_MENTIONS]
    ]
    if len(mentions) > MAX_MENTIONS:
        lines.append(f"... and {len(mentions) - MAX_MENTIONS} more")
    return lines


# ── literal ─────────────────────────────────────────────────────────────────────────────────────


def _quality(found: str, text: str, match: LiteralMatch) -> int | None:
    """0 the same string, 1 starts with it, 2 contains it; ``None`` when ``match`` doesn't allow it."""
    if found == text:
        return 0
    if match == "exact":
        return None
    if found.startswith(text):
        return 1
    if match == "contains" and text in found:
        return 2
    return None


def _registered_symbol(reg: Registration) -> str:
    """The registered function's graph name: ``self.handle`` in ``Store.setup`` → ``Store.handle``."""
    target = reg.target
    head, _, attr = target.partition(".")
    if head in ("self", "cls") and attr and "." in reg.symbol:
        return f"{reg.symbol.split('.', 1)[0]}.{attr}"
    return target.rsplit(".", 1)[-1] if "." in target and reg.kind == "dict" else target


def _literal_rows(
    index: _Index, accept: Any, scope: str | None
) -> tuple[list[dict[str, Any]], set[tuple[str, int]]]:
    """One row per (file, symbol) holding an accepted string, best first; and every place a fact was found."""
    rows: dict[tuple[str, str], dict[str, Any]] = {}
    places: set[tuple[str, int]] = set()

    def add(rel: str, symbol: str, text: str, role: str, line: int, quality: int) -> None:
        places.add((rel, line))
        rank = _ROLE_RANK.get(role.split(":", 1)[0].split(" ", 1)[0], 9)
        key = (rel, symbol)
        old = rows.get(key)
        order = (quality, rank, line)
        if old is None:
            rows[key] = {
                "symbol": symbol,
                "path": rel,
                "line": line,
                "role": role,
                "text": text,
                "test": is_test_path(rel),
                "_order": order,
                "_roles": [role],
            }
            return
        if role not in old["_roles"]:
            old["_roles"].append(role)
        if order < old["_order"]:
            old.update(line=line, role=role, text=text, _order=order)

    for rel, facts in index.files.items():
        if not _within(rel, scope):
            continue
        for reg in facts.registrations:
            if reg.key is not None and (quality := accept(reg.key)) is not None:
                role = f"registered in {reg.registry}" if reg.registry else "registered"
                add(rel, _registered_symbol(reg), reg.key, role, reg.line, quality)
        for use in facts.literals:
            if (quality := accept(use.text)) is not None:
                add(rel, use.symbol, use.text, use.role, use.line, quality)
    ordered = sorted(
        rows.values(),
        key=lambda r: (
            r["_order"][0],
            r["test"],
            not r["symbol"],
            r["_order"][1],
            r["path"],
            r["line"],
        ),
    )
    for row in ordered:
        roles = row.pop("_roles")
        row.pop("_order")
        if len(roles) > 1:
            row["roles"] = roles
    return ordered, places


def _fixed_parts(node: ast.AST) -> tuple[str, list[str]] | None:
    """A string built at run time and its fixed text: an f-string, ``"a" + x``, ``"...".format()``, ``"..." % x``."""
    if isinstance(node, ast.JoinedStr):
        return "f-string part", [
            v.value for v in node.values if isinstance(v, ast.Constant) and isinstance(v.value, str)
        ]
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        parts: list[str] = []
        stack: list[ast.AST] = [node]
        while stack:
            item = stack.pop()
            if isinstance(item, ast.BinOp) and isinstance(item.op, ast.Add):
                stack += [item.right, item.left]
            elif isinstance(item, ast.Constant) and isinstance(item.value, str):
                parts.append(item.value)
            elif isinstance(item, ast.JoinedStr):
                parts += (_fixed_parts(item) or ("", []))[1]
        return ("concatenation part", parts) if parts else None
    if (
        isinstance(node, ast.BinOp)
        and isinstance(node.op, ast.Mod)
        and isinstance(node.left, ast.Constant)
    ):
        return (
            ("%-format template", [node.left.value]) if isinstance(node.left.value, str) else None
        )
    if (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "format"
    ):
        held = node.func.value
        if isinstance(held, ast.Constant) and isinstance(held.value, str):
            return "format template", [held.value]
    return None


# Roles a plain string has when it is used as code but the facts index does not hold it: the parent node's type, in
# this order. Closed list; any other parent gives "string" (still a row, never dropped). A bare string statement
# (a docstring) is not code: it stays a text mention, like a comment.
_CODE_ROLES: tuple[tuple[type[ast.AST], str], ...] = (
    (ast.IfExp, "conditional expression"),
    (ast.Compare, "compares"),
    (ast.arguments, "default value"),
    (ast.Return, "return value"),
    (ast.MatchValue, "match"),
    (ast.Set, "set member"),
    (ast.List, "list member"),
    (ast.Tuple, "list member"),
    (ast.Call, "argument"),
)
_BUILT_PARENTS = (ast.JoinedStr, ast.FormattedValue, ast.BinOp, ast.Attribute)


def _code_role(node: ast.AST, parent: ast.AST) -> str | None:
    if isinstance(parent, (ast.Expr, *_BUILT_PARENTS)):
        return None
    if isinstance(parent, ast.Subscript):
        return "subscript key" if parent.slice is node else "string"
    if isinstance(parent, ast.Dict):
        return "dict key" if any(k is node for k in parent.keys) else "dict value"
    if isinstance(parent, ast.keyword):
        return f"keyword:{parent.arg}" if parent.arg else "argument"
    return next((role for kind, role in _CODE_ROLES if isinstance(parent, kind)), "string")


def _fragment_rows(
    root: Path, query: str, match: LiteralMatch, mentions: list[str]
) -> tuple[list[dict[str, Any]], list[str], dict[str, str]]:
    """Text mentions that are the fixed part of a string built at run time, as rows naming the enclosing symbol; the
    other mentions; and which of those stand in a docstring, with its definition."""
    from ananke.plexus.lookup import _trees, walk_named

    by_file: dict[str, set[int]] = {}
    for m in mentions:
        rel, _, number = m.rpartition(":")
        if rel.endswith(".py") and number.isdigit():
            by_file.setdefault(rel, set()).add(int(number))
    rows: dict[tuple[str, int], dict[str, Any]] = {}
    notes: dict[str, str] = {}
    for rel in sorted(by_file, key=lambda r: (is_test_path(r), r))[: MAX_ROWS * 4]:
        for _, tree, where in _trees(root, rel):
            for node, symbol, _cls, parent in walk_named(tree):
                built = _fixed_parts(node)
                whole = isinstance(node, ast.Constant) and isinstance(node.value, str)
                if whole:
                    role = _code_role(node, parent)
                    built = (role, [node.value]) if role else None
                if whole and isinstance(parent, ast.Expr):
                    first, last = node.lineno, node.end_lineno or node.lineno
                    if where:
                        first, last = where[first - 1], where[last - 1]
                    for n in by_file[rel]:
                        if first <= n <= last:
                            notes[f"{rel}:{n}"] = _docstring_of(symbol)
                if built is None or not hasattr(node, "lineno"):
                    continue
                start = where[node.lineno - 1] if where else node.lineno
                end = (
                    where[(node.end_lineno or node.lineno) - 1]
                    if where
                    else node.end_lineno or node.lineno
                )
                for line in sorted(
                    n for n in by_file[rel] if start <= n <= end and (rel, n) not in rows
                ):
                    loose: LiteralMatch = match if whole or match == "exact" else "contains"
                    part = next(
                        (p for p in built[1] if _quality(p, query, loose) is not None), None
                    )
                    if part is not None:
                        rows[(rel, line)] = {"symbol": symbol, "path": rel, "line": line, "role": built[0],
                                             "text": part.strip()[:80], "test": is_test_path(rel),
                                             "partial": not whole}  # fmt: skip
    ordered = sorted(
        rows.values(), key=lambda r: (r["test"], not r["symbol"], r["path"], r["line"])
    )
    taken = {f"{p}:{n}" for p, n in rows}
    return ordered, [m for m in mentions if m not in taken], notes


def _docstring_of(symbol: str) -> str:
    return f"(docstring of {symbol})" if symbol else "(docstring of the module)"


def _searched(scanned: dict[str, Any] | None, scope: str | None) -> list[str]:
    """What a ``literal`` answer looked at, and what it cannot tell."""
    lines = [
        f"searched{f' in {scope}' if scope else ''}: Python strings and docstrings, tests included; other files "
        "line by line"
    ]
    if scanned is None:
        return lines
    lines[0] += (
        f"; strings joined, wrapped or built at run time in the {scanned['files']} files holding its words"
    )
    if scanned["unread"]:
        lines.append(
            f"cannot tell: {scanned['unread']} more files hold some of its words (narrow with --path)"
        )
    if scanned["broken"]:
        more = len(scanned["broken"]) - 3
        lines.append(
            f"cannot tell: not readable as Python: {', '.join(scanned['broken'][:3])}"
            + (f" and {more} more" if more > 0 else "")
        )
    return lines


_OTHER_SOURCE = (".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx", ".rs")


def doc_search(text: str) -> str:
    """The plain search for ``text`` kept to documents, in a form the guard allows (an include filter)."""
    quoted = "'" + text.replace("'", "'\\''") + "'"
    return f"grep -rn -F {quoted} --include='*.md' ."


def literal(
    root: Path, text: str, *, path: str | None = None, match: LiteralMatch = "contains"
) -> dict[str, Any]:
    """``context literal TEXT [--path P] [--exact|--prefix]``: every symbol that raises, compares, passes or registers
    the string, with its role and ``path:line``; then text-only mentions."""
    from ananke.plexus import strings
    from ananke.plexus.context import ContextError

    root = _root(root)
    query = _query(text, "string")
    if match not in ("exact", "prefix", "contains"):
        raise ContextError("INVALID_REQUEST", "match is exact, prefix or contains")
    scope = _under(root, path)
    index = _index(root)
    rows, places = _literal_rows(index, lambda found: _quality(found, query, match), scope)
    from ananke.plexus.lookup import held_by_constants

    held = held_by_constants(index.files, query) if not _is_words(query) else []
    places |= {
        (r, n) for _, _, n, r in held
    }  # a constant's member is said once, as "also a member of"
    how: str = match
    mentions: list[str] = []
    phrase: list[dict[str, Any]] = []
    notes: dict[str, str] = {}
    scanned: dict[str, Any] | None = None

    def scan(found: list[dict[str, Any]], *more: dict[str, Any]) -> None:
        """Add the strings a search line by line cannot see to ``found``, and wrapped docstrings to the mentions."""
        nonlocal scanned
        known = {(r["path"], int(r["line"])) for r in (*found, *more)} | places
        scanned = strings.search(root, query, match, scope, sorted(known))
        for row in scanned["rows"]:
            last = row.pop("_last")
            for number in range(int(row["line"]), last + 1):
                if (at := f"{row['path']}:{number}") in mentions:
                    mentions.remove(at)  # said by the row
            found.append(row)
        mentions.extend(at for at in scanned["docstrings"] if at not in mentions)
        notes.update({at: _docstring_of(name) for at, name in scanned["docstrings"].items()})

    if not rows and match == "contains" and _is_words(query):
        # a sentence (an error message) passed as a plain argument is not a stored fact: the code lines holding
        # the whole phrase come first, and only when there are none does the answer fall back to its words
        mentions = _mentions(root, _grep(root, "-F", "-e", query), places, scope)
        phrase, mentions, notes = _fragment_rows(root, query, match, mentions)
        scan(phrase)
        if not phrase and not mentions:
            wanted = {w.lower() for w in _QUERY_WORD.findall(query) if _stem(w) not in _STOP}
            rows, places = _literal_rows(
                index, lambda found: 0 if found.lower() in wanted else None, scope
            )
            how = "one of its words"
            mentions = []
    if phrase:
        rows = sorted(phrase, key=lambda r: r["test"])
    elif rows or not _is_words(query):
        mentions = _mentions(root, _grep(root, "-F", "-e", query), places, scope)
        built, mentions, notes = _fragment_rows(root, query, match, mentions)
        if _is_words(query) or not (rows or built or mentions):
            scan(built, *rows)
        rows = sorted(
            [*rows, *built], key=lambda r: r["test"]
        )  # code before tests, each in its order
    shown = rows[:MAX_ROWS]
    lines = [f'literal "{query}" ({how}): {len(rows)} symbol{"" if len(rows) == 1 else "s"}']
    for row in shown:
        roles = ", ".join(row.get("roles", [row["role"]]))
        found = "" if row["text"] == query else f' "{row["text"]}"'
        lines.append(
            f"{_where(row)} {_label(row['symbol'])}  {roles}{found}"
            + ("  (partial)" if row.get("partial") else "")
            + ("  (test)" if row["test"] else "")
        )
    if len(rows) > MAX_ROWS:
        lines.append(f"... and {len(rows) - MAX_ROWS} more (narrow with --path or --exact)")
    if not rows:
        lines.append(f'no code raises, compares, passes or registers "{query}"')
    for held_as, name, line, rel in held[:MAX_ROWS]:
        lines.append(
            f"also {'the value' if held_as == 'value' else 'a member'} of constant {name} ({rel}:{line}): "
            f"ananke context constant {name}"
        )
    mentions = [
        m
        for m in mentions
        if (m.rsplit(":", 1)[0], int(m.rsplit(":", 1)[1])) not in {(r, n) for _, _, n, r in held}
    ]
    lines += _render_mentions(mentions, f'"{query}"', notes)
    other = sum(m.rsplit(":", 1)[0].endswith(_OTHER_SOURCE) for m in mentions)
    if other:
        lines.append(f"{other} of the mentions are in JavaScript, TypeScript or Rust files: text only (roles are "
                     "read for Python only)")  # fmt: skip
    lines += _searched(scanned, scope)
    if (_is_words(query) and not mentions) or not (rows or mentions or held):
        lines.append(
            f"comments and documents are not indexed; to search them (allowed): {doc_search(query)}"
        )
    return _finish(
        root,
        lines,
        [r["path"] for r in shown] + [m.rsplit(":", 1)[0] for m in mentions[:MAX_MENTIONS]],
        {
            "found": bool(rows or mentions or held),
            "constants": [{"how": h, "name": n, "line": ln, "path": r} for h, n, ln, r in held],
            "query": query,
            "match": how,
            "rows": shown,
            "mentions": mentions,
            "docstrings": [m for m in mentions if m in notes],
            "searched": {k: scanned[k] for k in ("files", "unread", "broken")} if scanned else {},
        },
    )


# ── constant ────────────────────────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class _Def:
    path: str
    constant: ConstantDef


def _all_defs(index: _Index) -> dict[str, list[_Def]]:
    defs: dict[str, list[_Def]] = {}
    for rel, facts in index.files.items():
        for const in facts.constants:
            defs.setdefault(const.name, []).append(_Def(rel, const))
    return defs


def _find_defs(index: _Index, query: str, scope: str | None) -> list[_Def]:
    defs = _all_defs(index)
    if not _is_words(query):
        short = query.rsplit(".", 1)[-1]
        found = [d for d in defs.get(short, []) if _within(d.path, scope)]
        if not found:
            found = [
                d
                for name, items in defs.items()
                if name.lower() == short.lower()
                for d in items
                if _within(d.path, scope)
            ]
        if found or not _words(query):
            return found
    words = _words(query)
    scored = [
        (_score(words, [d.constant.name]), d)
        for items in defs.values()
        for d in items
        if _within(d.path, scope)
    ]
    return _best(scored)


def _imported_from(facts: FileFacts, rel: str) -> dict[str, set[str]]:
    """Upper-case name → the absolute modules this file imports it from."""
    out: dict[str, set[str]] = {}
    for use in facts.imports:
        module, _, name = use.name.rpartition(".")
        out.setdefault(name, set()).add(_absolute(module, rel) if module else _absolute(".", rel))
    return out


def _constant_users(index: _Index, target: _Def, unique: bool) -> list[tuple[str, ConstantUse]]:
    """Uses that refer to this definition: in its own file, imported from its module, through its module's name,
    or — when no other file defines the name — by the name alone."""
    name = target.constant.name
    module = _module_of(target.path)
    found = []
    for rel, facts in index.files.items():
        imported = _imported_from(facts, rel).get(name, set())
        for use in facts.constant_uses:
            if use.name == name:
                if rel == target.path:
                    ok = True
                elif imported:
                    ok = any(_names_module(m, module) for m in imported)
                else:
                    ok = unique
            elif use.name.endswith("." + name):
                prefix = use.name[: -len(name) - 1]
                ok = _names_module(prefix, module) or unique
            else:
                continue
            if ok:
                found.append((rel, use))
    return found


def _user_rows(index: _Index, target: _Def, defs: dict[str, list[_Def]]) -> list[dict[str, Any]]:
    unique = len({d.path for d in defs.get(target.constant.name, [])}) <= 1
    rows: dict[tuple[str, str], dict[str, Any]] = {}
    for rel, use in _constant_users(index, target, unique):
        if use.symbol == target.constant.name and rel == target.path:
            continue  # the definition naming itself
        key = (rel, use.symbol)
        if key not in rows or use.line < rows[key]["line"]:
            rows[key] = {
                "symbol": use.symbol,
                "path": rel,
                "line": use.line,
                "role": "uses",
                "test": is_test_path(rel),
            }
    return sorted(rows.values(), key=_row_order)


def _shape(text: str) -> str:
    """Character classes with runs collapsed: ``dairy`` → ``a``, ``shelf.restocked`` → ``a.a``, ``Some Words`` →
    ``Aa Aa``."""
    out: list[str] = []
    for char in text:
        kind = "a" if char.islower() else "A" if char.isupper() else "9" if char.isdigit() else char
        if not out or out[-1] != kind or kind not in "aA9":
            out.append(kind)
    return "".join(out)


def _candidates(index: _Index, target: _Def, defs: dict[str, list[_Def]]) -> list[dict[str, Any]]:
    """Strings of the members' shape used in the definition's package that the constant doesn't list."""
    members = set(target.constant.members)
    shapes = {_shape(m) for m in members}
    package = target.path.split("/", 1)[0] + "/" if "/" in target.path else ""
    listed: dict[str, list[str]] = {}
    for items in defs.values():
        for d in items:
            for member in d.constant.members:
                listed.setdefault(member, []).append(d.constant.name)
    found: dict[str, dict[str, Any]] = {}
    for rel, facts in sorted(index.files.items()):
        if not rel.startswith(package) or is_test_path(rel):
            continue
        for use in facts.literals:
            if use.role.split(":", 1)[0] not in _CANDIDATE_ROLES or use.text in members:
                continue
            if _shape(use.text) not in shapes or use.text in found:
                continue
            found[use.text] = {
                "text": use.text,
                "symbol": use.symbol,
                "path": rel,
                "line": use.line,
                "role": use.role,
                "listed_in": sorted(set(listed.get(use.text, []))),
            }
            if len(found) >= MAX_CANDIDATES:
                return list(found.values())
    return list(found.values())


MAX_KEYS = 40  # ``constant NAME --keys``: the most entries one answer lists
MAX_REST_KEYS = 300  # keys without their values, after the entries shown


def _keys_alone(const: ConstantDef) -> list[str]:
    """The keys (or members) of a constant without their values, at most :data:`MAX_REST_KEYS`."""
    keys = [k if len(k) <= 60 else k[:57] + "..." for k, _ in const.entries]
    lines = [f"  {len(keys)} keys: {', '.join(keys[:MAX_REST_KEYS])}"] if keys else []
    if len(keys) > MAX_REST_KEYS:
        lines.append(f"  ... and {len(keys) - MAX_REST_KEYS} more (--full, --value V)")
    if const.note:
        lines.append(f"  {const.note}")
    if not keys and not const.note:
        lines.append("  no entries: not a dict, list, tuple or set written as a literal")
    return lines


def _entry_lines(const: ConstantDef) -> list[str]:
    """The entries of a table of keys and values, one line each, in the default answer."""
    if not any(v for _, v in const.entries):
        return []
    lines = [f"  {k}: {v}" if v else f"  {k}" for k, v in const.entries[:MAX_KEYS]]
    if len(const.entries) > MAX_KEYS:
        lines.append(f"  ... and {len(const.entries) - MAX_KEYS} more (--keys for the keys, --key K for one, --full)")  # fmt: skip
    return lines


def _entry_answer(
    root: Path, found: list[_Def], key: str | None, value: str | None
) -> dict[str, Any]:
    """``constant NAME --keys | --key K | --value V``: the entries of each definition, one line each, bounded. A row of a table (its first element
    is K), and an entry too long for one line, are given as written."""
    from ananke.plexus import tables

    lines: list[str] = []
    rows: list[dict[str, Any]] = []
    for d in found:
        const = d.constant
        lines.append(f"{_at(d.path, const.line)} {const.name} = {const.value or 'expression'}")
        entries = const.entries
        if key is None and value is None:
            lines += _keys_alone(const)
            rows += [{"symbol": const.name, "path": d.path, "line": const.line, "key": k, "value": v}
                     for k, v in entries]  # fmt: skip
            continue
        if key is not None:
            picked = [e for e in entries if e[0] == key or e[0].startswith(key + ".")]
        else:
            picked = [e for e in entries if str(value) in e[1] or (not e[1] and str(value) in e[0])]
        written: list[tables.Row] = []
        if key is not None and (not picked or any((v or k).endswith("...") for k, v in picked)):
            table = tables.read(
                root, d.path, const.name, const.line
            )  # a row of a table, or one cut short
            written = tables.rows_of(table, key) if table is not None else []
        if written:
            picked = [(r.key, r.text) for r in written]
            lines += [f"  lines {r.first}-{r.last}:\n{r.text}" for r in written[:MAX_KEYS]]
        for k, v in picked[:MAX_KEYS] if not written else ():
            lines.append(f"  {k}: {v}" if v else f"  {k}")
        if len(picked) > MAX_KEYS:
            lines.append(f"  ... and {len(picked) - MAX_KEYS} more (narrow with --key or --value)")
        asked = f"key {key}" if key is not None else f"a value holding {value!r}"
        if not picked:
            lines.append(f"  no entry with {asked} among its {len(entries)} entries")
        if const.note:
            lines.append(f"  {const.note}")
        if not entries and not const.note:
            lines.append("  no entries: not a dict, list, tuple or set written as a literal")
        rows += [{"symbol": const.name, "path": d.path, "line": const.line, "key": k, "value": v}
                 for k, v in picked]  # fmt: skip
    if not rows and any(d.constant.note or not d.constant.entries for d in found):
        lines.append("The graph cannot answer this from the literal; if you need it, record a miss "
                     "(`ananke context miss`) before reading the file.")  # fmt: skip
    return _finish(root, lines, [d.path for d in found], {"found": bool(rows), "rows": rows})


def _full_answer(root: Path, found: list[_Def], budget: int | None, start: int) -> dict[str, Any]:
    """``constant NAME --full [--budget N] [--from ROW]``: the value of each definition as it is written."""
    from ananke.plexus import tables
    from ananke.plexus.context import REV_TREE

    lines: list[str] = []
    rows: list[dict[str, Any]] = []
    for d in found:
        const = d.constant
        lines.append(f"{_at(d.path, const.line)} {const.name} = {const.value or 'expression'}")
        table = tables.read(root, d.path, const.name, const.line)
        if table is None:
            lines.append(
                "  cannot tell: the file could not be read as Python here (conflict markers?)"
            )
            continue
        tree = REV_TREE.get()
        rev = tree.rev if tree is not None else ""
        again = f"ananke context constant {const.name} --path {d.path}" + (
            f" --rev {rev}" if rev else ""
        )
        shown, cut = tables.whole(table, budget or tables.DEFAULT_BUDGET, start, f"{again} --full")
        lines += shown
        rows.append({"symbol": const.name, "path": d.path, "line": const.line, "end": table.last,
                     "rows": len(table.rows), "cut": cut, "source": "\n".join(shown[1:])})  # fmt: skip
    return _finish(root, lines, [d.path for d in found], {"found": bool(rows), "rows": rows})


def constant(
    root: Path,
    name: str,
    *,
    path: str | None = None,
    candidates: bool = False,
    key: str | None = None,
    value: str | None = None,
    keys: bool = False,
    full: bool = False,
    budget: int | None = None,
    start: int = 1,
) -> dict[str, Any]:
    """``context constant NAME [--path P] [--candidates]``: definition, members, resolved users, and with
    ``candidates`` the same-shape literals of the package that are not listed. With ``keys`` (all entries), ``key``
    (what NAME maps K to) or ``value`` (entries whose value text holds V): the entries alone, one line each. With ``full``: the value as written, whole rows from row ``start``
    on within ``budget`` tokens."""
    from ananke.plexus.context import ContextError

    if (budget is not None or start != 1) and not full:
        raise ContextError("INVALID_REQUEST", "--budget and --from go with --full")
    if full and (keys or key is not None or value is not None or candidates):
        raise ContextError("INVALID_REQUEST", "--full goes alone; for one row use --key")
    if start < 1 or (budget is not None and budget < 1):
        raise ContextError("INVALID_REQUEST", "--budget and --from start at 1")
    root = _root(root)
    query = _query(name, "constant name")
    scope = _under(root, path)
    index = _index(root)
    found = _find_defs(index, query, scope)
    if not found:
        lines = [f"no constant named {query}" + (f" in {scope}" if scope else "")]
        return _finish(root, lines, [], {"found": False, "query": query, "rows": [], "members": []})
    if full:
        return _full_answer(root, found, budget, start)
    if keys or key is not None or value is not None:
        return _entry_answer(root, found, key, value)
    defs = _all_defs(index)
    def_rows = [
        {"symbol": d.constant.name, "path": d.path, "line": d.constant.line, "role": "defines"}
        for d in found
    ]
    users: list[dict[str, Any]] = []
    for d in found:
        users += [u for u in _user_rows(index, d, defs) if u not in users]
    users.sort(key=_row_order)
    rows = (def_rows + users)[:MAX_ROWS]
    first = found[0]
    members = list(first.constant.members)
    lines = []
    for d in found:
        listed = ", ".join(d.constant.members[:30])
        more = f", ... ({len(d.constant.members)} in all)" if len(d.constant.members) > 30 else ""
        held = f" = {d.constant.value}" if d.constant.value else ""
        count = f": {listed}{more}" if d.constant.members else ""
        lines.append(f"{_at(d.path, d.constant.line)} {d.constant.name}{held}{count}")
        lines += _entry_lines(d.constant)
    lines.append(f"used by {len(users)}:" if users else "no resolved users")
    for row in rows[len(def_rows) :]:
        lines.append(f"{_where(row)} {_label(row['symbol'])}" + ("  (test)" if row["test"] else ""))
    if len(def_rows) + len(users) > MAX_ROWS:
        lines.append(f"... and {len(def_rows) + len(users) - MAX_ROWS} more")
    known = {(r["path"], int(r["line"])) for r in def_rows + users}
    mentions = sorted(
        {
            m
            for d in found
            for m in _mentions(root, _grep(root, "-w", "-e", d.constant.name), known, None)
        }
    )
    lines += _render_mentions(mentions, ", ".join(sorted({d.constant.name for d in found})))
    result: dict[str, Any] = {
        "found": True,
        "query": query,
        "rows": rows,
        "mentions": mentions,
        "members": members,
        "definitions": [
            {
                "name": d.constant.name,
                "path": d.path,
                "line": d.constant.line,
                "value": d.constant.value,
                "members": list(d.constant.members),
            }
            for d in found
        ],
    }
    paths = [r["path"] for r in rows]
    if candidates:
        extra = _candidates(index, first, defs)
        result["candidates"] = extra
        lines.append(
            f"{len(extra)} string{'' if len(extra) == 1 else 's'} of the same shape in "
            f"{first.path.split('/', 1)[0] if '/' in first.path else 'the repository'} not in {first.constant.name}:"
        )
        for c in extra:
            also = f"  (in {', '.join(c['listed_in'])})" if c["listed_in"] else ""
            lines.append(
                f'{_at(c["path"], c["line"])} "{c["text"]}" {_label(c["symbol"])}  {c["role"]}{also}'
            )
        paths += [c["path"] for c in extra]
    return _finish(root, lines, paths, result)


# ── table ───────────────────────────────────────────────────────────────────────────────────────


def _table_names(index: _Index) -> set[str]:
    return {t.name.lower() for facts in index.files.values() for t in facts.tables}


def _choose_tables(index: _Index, query: str) -> list[str]:
    known = _table_names(index)
    low = query.lower()
    if low in known:
        return [low]
    if not _is_words(query):
        return []
    tokens = {t.lower() for t in _QUERY_WORD.findall(query)}
    exact = sorted(tokens & known)
    if exact:
        return exact
    return [str(name) for name in _best([(_score(_words(query), [n]), n) for n in sorted(known)])]


def _orm_usage(index: _Index, name: str) -> list[dict[str, Any]]:
    """Table use the data model sees beyond SQL strings (ORM models, migrations), kept per source state."""
    from ananke.plexus import context

    cache = "tables.json"
    tree = context.REV_TREE.get()
    if tree is not None:
        tree.note("ORM models and migrations are not read at a revision: SQL in strings only")
        return []
    saved = context._read_cache(index.root, cache)
    usage: Any = None
    if isinstance(saved, dict) and saved.get("source_state") == index.state:
        usage = saved.get("usage")
    if not isinstance(usage, list):
        try:
            from ananke.plexus.intel.context import RepoContext
            from ananke.plexus.intel.data_model import analyze

            report = analyze(RepoContext.open(index.root))
            usage = [u for u in report.get("usage", []) if isinstance(u, dict)]
        except (
            Exception
        ):  # the data model is a second source: without it the answer is only shorter
            usage = []
        context._write_cache(index.root, cache, {"source_state": index.state, "usage": usage})
    rows = []
    for item in usage:
        if str(item.get("table", "")).lower() != name:
            continue
        where = str(item.get("evidence", ""))
        rel, _, line = where.rpartition(":")
        rows.append(
            {
                "symbol": str(item.get("symbol", "")),
                "path": rel or where,
                "line": int(line) if line.isdigit() else 0,
                "role": "writes" if item.get("access") == "write" else "reads",
                "evidence": f"data model ({item.get('origin', 'inferred')})",
            }
        )
    return rows


_SQL_VERBS = ("SELECT", "INSERT", "UPDATE", "DELETE", "REPLACE", "MERGE", "CREATE", "ALTER", "DROP")
_EVIDENCE_CHARS = 120  # facts.TableUse.evidence is cut there


# ``INSERT INTO t (id, {...})``, ``SET {...}``, ``SELECT {...}``: columns the statement does not spell out.
_OPEN_COLUMNS = re.compile(
    r"\binto\s+\S+\s*\([^()]*\{\.\.\.\}|\b(?:set|select)\s+\{\.\.\.\}", re.IGNORECASE
)


def _sql_doubt(
    text: str, own: str, verb: str | None, column: str | None, rest: str = ""
) -> str | None:
    """ "" when a statement's evidence has the verb and names the column, None when it does not, else why it cannot
    say (cut before the column, no verb first). ``own`` is the statement's verb when the evidence starts otherwise,
    ``rest`` the names past the cut."""
    first = own or text.split(" ", 1)[0].upper()
    doubt = ""
    if verb and first != verb:
        if first in _SQL_VERBS:
            return None
        doubt = "the statement does not start with a verb"
    if column and not re.search(rf"(?<![\w.]){re.escape(column)}(?!\w)", text, re.IGNORECASE):
        named = {n.lower() for n in rest.split()}
        if column.lower() in named:
            return doubt
        if _OPEN_COLUMNS.search(text):
            return doubt or "its columns are put together at run time"
        if len(text) < _EVIDENCE_CHARS or (rest and "..." not in named):
            return None
        doubt = doubt or f"the evidence is cut at {_EVIDENCE_CHARS} characters"
    return doubt


def _sql_filter(
    rows: dict[tuple[str, ...], dict[str, Any]],
    uses: dict[tuple[str, ...], list[tuple[int, str, str, str]]],
    verb: str | None,
    column: str | None,
) -> int:
    """Keep the rows one of whose statements (``uses``: line, evidence, verb, names past the cut) passes :func:`_sql_doubt`, each shown
    by the first that does; one that only cannot say is marked ``cannot tell``. Returns how many were left out."""
    out = 0
    for key, row in list(rows.items()):
        stated = uses.get(key) or [(row["line"], str(row.get("evidence") or ""), "", "")]
        passed = [(d, line, text) for line, text, own, rest in sorted(stated, key=lambda s: s[0])
                  if (d := _sql_doubt(text, own, verb, column, rest)) is not None]  # fmt: skip
        if not passed:
            rows.pop(key)
            out += 1
            continue
        doubt, row["line"], text = min(passed, key=lambda p: bool(p[0]))
        row["evidence"] = f"{text}  (cannot tell: {doubt})" if doubt else text
    return out


MAX_SQL_FILES = 50


def _sql_file_uses(root: Path, names: list[str]) -> list[tuple[str, TableUse, str]]:
    """Statements of tracked ``.sql`` files (a schema kept among documents too) that read or write one of
    the tables, as rows of the file itself; nothing is stored. At most :data:`MAX_SQL_FILES` files per table."""
    from ananke.plexus.context import _git, source_text
    from ananke.plexus.graph.facts import MAX_SQL_CHARS
    from ananke.plexus.intel import data_model

    out: list[tuple[str, TableUse, str]] = []
    files: set[str] = set()
    for name in names:
        listed = _git(root, "grep", "-l", "-i", "-I", "-w", "-F", "-e", name, "--", "*.sql") or ""
        files.update(sorted(r for r in listed.splitlines() if r.endswith(".sql"))[:MAX_SQL_FILES])
    for rel in sorted(files):
        try:
            text = source_text(root, rel)
        except OSError:
            continue
        if len(text) > MAX_SQL_CHARS:
            continue
        try:
            sql = data_model._read_sql(text, trusted=True)
        except Exception:  # noqa: S112 - the SQL reader failing loses this file's rows only
            continue
        lines = text.splitlines()
        for ref in [*sql.refs, *sql.made]:
            if ref.name.lower() in names:
                said = (
                    " ".join(lines[ref.line].split())[:_EVIDENCE_CHARS]
                    if ref.line < len(lines)
                    else ""
                )
                mode = {"write": "writes", "create": "creates"}.get(ref.access, "reads")
                use = TableUse(ref.name, mode, "(SQL file)", ref.line + 1, said, ref.verb)
                out.append((rel, use, ""))
    return out


def _table_uses(index: Any, names: set[str] | None) -> list[tuple[str, TableUse, str]]:
    """(path, use, through) for each use of the tables named (every table for None) in the facts; SQL held in a
    constant counts for the code that uses the constant, ``through`` naming it."""
    defs = _all_defs(index)
    found: list[tuple[str, TableUse, str]] = []
    for rel, facts in index.files.items():
        own = {c.name for c in facts.constants}
        for use in facts.tables:
            if names is not None and use.name.lower() not in names:
                continue
            if use.symbol in own:  # SQL held in a constant: the code that uses the constant
                target = next(d for d in defs[use.symbol] if d.path == rel)
                unique = len({d.path for d in defs[use.symbol]}) <= 1
                users = [
                    (r, u)
                    for r, u in _constant_users(index, target, unique)
                    if u.symbol != use.symbol
                ]
                for user_rel, user in users:
                    via = TableUse(
                        use.name, use.mode, user.symbol, user.line, use.evidence, use.verb, use.rest
                    )
                    found.append((user_rel, via, use.symbol))
                if users:
                    continue
            found.append((rel, use, ""))
    return found


def table_writes(root: Path) -> dict[tuple[str, str], list[str]]:
    """(path, symbol) -> the SQL tables the symbol writes, from the same facts and rules as ``context table``."""
    out: dict[tuple[str, str], set[str]] = {}
    for rel, use, _ in _table_uses(_index(_root(root)), None):
        if use.mode == "writes":
            out.setdefault((rel, use.symbol), set()).add(use.name)
    return {k: sorted(v) for k, v in out.items()}


def table(
    root: Path,
    name: str,
    *,
    mode: Literal["both", "writes", "reads"] = "both",
    verb: str | None = None,
    column: str | None = None,
    limit: int | None = None,
) -> dict[str, Any]:
    """``context table NAME [--writes|--reads] [--verb V] [--column C] [--limit N]``: symbols that read and write
    the SQL table, with evidence (writers and readers alternate; ``mode`` keeps one kind: a row that both writes and
    reads counts as a writer). ``verb``/``column`` filter on the SQL evidence the facts keep (``_sql_filter``).
    ``limit`` shows up to N rows (1 to :data:`MAX_LIMIT`; default :data:`MAX_ROWS`)."""
    from ananke.plexus.context import ContextError

    if limit is not None and not 1 <= limit <= MAX_LIMIT:
        raise ContextError("INVALID_REQUEST", f"limit is a number of rows from 1 to {MAX_LIMIT}")
    cap = MAX_ROWS if limit is None else limit

    if mode not in ("both", "writes", "reads"):
        raise ContextError("INVALID_REQUEST", "mode is both, writes or reads")
    verb = verb.upper() if verb else None
    if verb and verb not in _SQL_VERBS:
        raise ContextError("INVALID_REQUEST", f"verb is one of {', '.join(_SQL_VERBS)}")
    if column is not None and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", column) is None:
        raise ContextError("INVALID_REQUEST", f"{column!r} isn't a column name")
    root = _root(root)
    query = _query(name, "table name")
    index = _index(root)
    names = _choose_tables(index, query)
    found = _table_uses(index, set(names))
    from ananke.plexus.flow import param_writers

    for rel, symbol, line, table_name, param in param_writers(
        root, index, set(names or [query.lower()])
    ):
        found.append(
            (
                rel,
                TableUse(table_name, "writes", symbol, line, f"table named by {param}"),
                "",
            )
        )
    if names or re.fullmatch(
        r"[A-Za-z_][\w.]*", query
    ):  # .sql files in any folder, read at question time
        found += _sql_file_uses(root, names or [query.lower()])
    if verb != "CREATE":  # a table's definition is neither a read nor a write
        found = [f for f in found if f[1].mode != "creates"]
    rows: dict[tuple[str, ...], dict[str, Any]] = {}
    uses: dict[tuple[str, ...], list[tuple[int, str, str, str]]] = {}
    for rel, use, through in found:
        key = (
            rel,
            use.symbol,
            _side(rel, use.line),
        )  # each side of a merge conflict is its own row
        said = use.evidence + (f" (through {through})" if through else "")
        uses.setdefault(key, []).append((use.line, said, use.verb, use.rest))
        row = rows.setdefault(
            key,
            {
                "symbol": use.symbol,
                "path": rel,
                "line": use.line,
                "modes": [],
                "evidence": said,
                "test": is_test_path(rel),
            },
        )
        if use.mode not in row["modes"]:
            row["modes"].append(use.mode)
        if use.line < row["line"]:
            row["line"] = use.line
    for row in rows.values():
        modes = row.pop("modes")
        row["role"] = ", ".join(sorted(modes, key=lambda m: m != "writes"))
    if not rows and names:
        for orm in (_orm_usage(index, n) for n in names):
            for row in orm:
                rows.setdefault(
                    (row["path"], row["symbol"]), {**row, "test": is_test_path(row["path"])}
                )
    elif not rows and not _is_words(query):
        for row in _orm_usage(index, query.lower()):
            rows.setdefault(
                (row["path"], row["symbol"]), {**row, "test": is_test_path(row["path"])}
            )
    left_out = _sql_filter(rows, uses, verb, column) if verb or column else 0
    writers = sorted((r for r in rows.values() if r["role"] != "reads"), key=_row_order)
    readers = sorted((r for r in rows.values() if r["role"] == "reads"), key=_row_order)
    ordered: list[dict[str, Any]] = []  # both sides early: a writer, a reader, a writer, ...
    if mode == "writes":
        ordered = list(writers)
    elif mode == "reads":
        ordered = list(readers)
    else:
        for pair in zip(writers, readers, strict=False):
            ordered += pair
        longer = writers if len(writers) > len(readers) else readers
        ordered += longer[min(len(writers), len(readers)) :]
    shown = ordered[:cap]
    label = ", ".join(names) if names else query
    only = (
        "" if mode == "both" else f" (showing {'writers' if mode == 'writes' else 'readers'} only)"
    )
    did = "creating or writing" if verb == "CREATE" else "writing"
    lines = [f"table {label}: {len(writers)} {did}, {len(readers)} reading{only}"]
    asked = " ".join(filter(None, [verb, f"naming {column}" if column else None]))
    if verb or column:
        lines[0] += (
            f"; {asked}: {left_out} rows left out (another verb, or the column is not in the statement), "
            f"from the SQL evidence kept for each statement (at most {_EVIDENCE_CHARS} characters, and the names after them)"
        )
    for row in shown:
        lines.append(
            f"{_where(row)} {_label(row['symbol'])}  {row['role']}  {row['evidence']}"
            + ("  (test)" if row["test"] else "")
        )
    if len(ordered) > cap:
        more = min(len(ordered), MAX_LIMIT)
        lines.append(
            f"... and {len(ordered) - cap} more (--limit {more} shows {'them all' if more == len(ordered) else more})"
        )
    if not ordered and left_out and not rows:
        lines = [
            f"no {verb or 'statement'} of {label}{' naming ' + column if column else ''}; {lines[0]}"
        ]
    elif not ordered and rows:
        lines.append(f"no code {'writes' if mode == 'writes' else 'reads'} {label}")
    elif not ordered:
        like = sorted(n for n in _table_names(index) if query.lower() in n)[:10]
        lines = [
            f"no SQL table named {query}" + (f"; tables like it: {', '.join(like)}" if like else "")
        ]
    return _finish(
        root,
        lines,
        [r["path"] for r in shown],
        {
            "found": bool(ordered),
            "query": query,
            "tables": names,
            "rows": shown,
            "mode": mode,
            "total_rows": len(ordered),
        },
    )


# ── config ──────────────────────────────────────────────────────────────────────────────────────


def _choose_keys(index: _Index, query: str) -> list[str]:
    readers: dict[str, set[str]] = {}
    for facts in index.files.values():
        for read in facts.configs:
            readers.setdefault(read.key, set()).add(read.symbol.rsplit(".", 1)[-1])
    if query in readers:
        return [query]
    folded = [k for k in readers if k.lower() == query.lower()]
    if folded or not _is_words(query):
        return sorted(folded)
    words = _words(query)
    scored = [
        (
            max(
                _score(words, [key]),
                max((_score(words, [s]) for s in readers[key]), default=(0, 0)),
            ),
            key,
        )
        for key in sorted(readers)
    ]
    return [str(k) for k in _best(scored)]


def _callers_of(
    index: _Index, rows: list[dict[str, Any]], seen: set[tuple[str, str]]
) -> list[dict[str, Any]]:
    """Code that calls a reader (resolved calls in the code graph): what depends on the setting."""
    graph = index.graph()
    by_place = {
        (n.path, n.name): n.node_id for n in graph.nodes if n.kind in _SYMBOL_KINDS and n.path
    }
    names = {n.node_id: (n.path, n.name) for n in graph.nodes if n.kind in _SYMBOL_KINDS}
    wanted = {
        by_place[(r["path"], r["symbol"])]: r["symbol"]
        for r in rows
        if (r["path"], r["symbol"]) in by_place
    }
    out: dict[tuple[str, str], dict[str, Any]] = {}
    for edge in graph.edges:
        if edge.kind != "calls" or edge.target not in wanted or edge.source not in names:
            continue
        rel, symbol = names[edge.source]
        if (rel, symbol) in seen or (rel, symbol) in out:
            continue
        loc = edge.source_location.rsplit(":", 1)[-1]
        out[(rel, symbol)] = {
            "symbol": symbol,
            "path": rel,
            "line": int(loc) if loc.isdigit() else 0,
            "role": f"calls {wanted[edge.target]}",
            "test": is_test_path(rel),
        }
    return sorted(out.values(), key=_row_order)


def config(root: Path, key: str) -> dict[str, Any]:
    """``context config KEY``: symbols that read the config key or environment variable."""
    root = _root(root)
    query = _query(key, "config key")
    index = _index(root)
    keys = _choose_keys(index, query)
    rows: dict[tuple[str, str], dict[str, Any]] = {}
    for rel, facts in index.files.items():
        for read in facts.configs:
            if read.key in keys:
                at = (rel, read.symbol)
                if at not in rows or read.line < rows[at]["line"]:
                    rows[at] = {
                        "symbol": read.symbol,
                        "path": rel,
                        "line": read.line,
                        "role": "reads",
                        "key": read.key,
                        "test": is_test_path(rel),
                    }
    direct = sorted(rows.values(), key=_row_order)
    via = _callers_of(index, [r for r in direct if r["symbol"]], set(rows)) if direct else []
    ordered = (direct + via)[:MAX_ROWS]
    label = ", ".join(keys) if keys else query
    lines = [
        f"config {label}: read by {len(direct)}"
        + (f", reached from {len(via)} more" if via else "")
    ]
    for row in ordered:
        lines.append(
            f"{_where(row)} {_label(row['symbol'])}  {row['role']}"
            + ("  (test)" if row["test"] else "")
        )
    if len(direct) + len(via) > MAX_ROWS:
        lines.append(f"... and {len(direct) + len(via) - MAX_ROWS} more")
    mentions: list[str] = []
    if not _is_words(query):
        known = {(r["path"], int(r["line"])) for r in direct}
        mentions = _mentions(root, _grep(root, "-F", "-w", "-e", query), known, None)
    if not direct:
        lines = [f"no code reads the config key {query}"]
    lines += _render_mentions(mentions, query)
    return _finish(
        root,
        lines,
        [r["path"] for r in ordered],
        {
            "found": bool(direct),
            "query": query,
            "keys": keys,
            "rows": ordered,
            "mentions": mentions,
        },
    )


# ── tests ───────────────────────────────────────────────────────────────────────────────────────


@dataclass
class _Reach:
    depth: int
    parent: str  # node id it reaches the target through ("" for a target)
    role: str
    where: str


class _Tests:
    """A walk from the target backwards along calls (resolved, then by name in test files) to the tests."""

    def __init__(self, index: _Index) -> None:
        self.index = index
        graph = index.graph()
        self.nodes: dict[str, GraphNode] = {n.node_id: n for n in graph.nodes}
        self.callers: dict[str, list[tuple[str, str, str]]] = {}
        for edge in graph.edges:
            if edge.kind in ("calls", "inherits"):
                self.callers.setdefault(edge.target, []).append(
                    (edge.source, edge.source_location, edge.kind)
                )
        self.spans: dict[str, list[tuple[int, int, GraphNode]]] = {}
        for node in graph.nodes:
            if node.kind in _SYMBOL_KINDS:
                start, end = node.metadata.get("line"), node.metadata.get("end_line")
                if (
                    isinstance(start, int)
                    and isinstance(end, int)
                    and not node.metadata.get("cell")
                ):
                    self.spans.setdefault(node.path, []).append((start, end, node))
        self.test_files = sorted(
            n.path for n in graph.nodes if n.kind == "file" and is_test_path(n.path)
        )
        self._texts: dict[str, list[str]] = {}
        self.by_place = {
            (n.path, n.name): n.node_id for n in graph.nodes if n.kind in _SYMBOL_KINDS
        }
        self.namesakes: dict[str, int] = {}
        for node in graph.nodes:
            if node.kind in _SYMBOL_KINDS:
                short = node.name.rsplit(".", 1)[-1]
                self.namesakes[short] = self.namesakes.get(short, 0) + 1
        self.skipped = 0  # name mentions not counted (see ``walk``)
        self._imports: dict[str, list[str]] = {}
        from ananke.plexus.reach import Fixtures

        self.fixtures = Fixtures(index.root, self.test_files)
        for (rel, name), (line, _params) in self.fixtures.params.items():
            asker = self.by_place.get((rel, name))
            if asker is None:
                continue
            requested = [f for _, f in self.fixtures.requested(rel, name) if f is not None]
            autouse = (
                self.fixtures.autouse(rel) if name.rsplit(".", 1)[-1].startswith("test") else []
            )
            for fixture, kind in [(f, "fixture") for f in requested] + [
                (f, "autouse") for f in autouse
            ]:
                giver = self.by_place.get((fixture.path, fixture.name))
                if giver is not None and giver != asker:
                    self.callers.setdefault(giver, []).append((asker, f"{rel}:{line}", kind))

    def imports_module(self, rel: str, target: str) -> bool:
        """Whether test file ``rel`` imports the module of the file ``target`` (or a name from it)."""
        from ananke.plexus.lookup import _aliases, _tree, in_module

        if rel not in self._imports:
            tree = _tree(self.index.root, rel)
            self._imports[rel] = list(_aliases(tree, rel).values()) if tree is not None else []
        return any(
            in_module(target, dotted.split(".")[:cut])
            for dotted in self._imports[rel]
            for cut in range(1, dotted.count(".") + 2)
        )

    def lines_of(self, rel: str) -> list[str]:
        if rel not in self._texts:
            from ananke.plexus.context import REV_TREE, source_text

            try:
                target = self.index.root / rel
                small = REV_TREE.get() is not None or target.stat().st_size <= MAX_SOURCE_BYTES
                text = source_text(self.index.root, rel) if small else ""
            except OSError:
                text = ""
            self._texts[rel] = text.splitlines()
        return self._texts[rel]

    def enclosing(self, rel: str, line: int) -> GraphNode | None:
        best: tuple[int, GraphNode] | None = None
        for start, end, node in self.spans.get(rel, []):
            if start <= line <= end and (best is None or start >= best[0]):
                best = (start, node)
        return best[1] if best else None

    def by_name(self, names: dict[str, str]) -> list[tuple[str, int, str]]:
        """(test file, line, name) wherever a name appears as a word in a test file, outside imports."""
        usable = {n: v for n, v in names.items() if len(n) > 2}
        if not usable:
            return []
        pattern = re.compile(
            r"\b(" + "|".join(re.escape(n) for n in sorted(usable, key=len, reverse=True)) + r")\b"
        )
        hits = []
        for rel in self.test_files:
            lines = self.lines_of(rel)
            for number, text in enumerate(lines, start=1):
                stripped = text.lstrip()
                if stripped.startswith(("import ", "from ", "#")):
                    continue
                for found in pattern.finditer(text):
                    hits.append((rel, number, found.group(1)))
                    break
        return hits

    def short(self, node_id: str) -> str:
        node = self.nodes.get(node_id)
        return node.name.rsplit(".", 1)[-1] if node is not None else node_id.rsplit(":", 1)[-1]

    def walk(self, targets: list[str], extra: dict[str, str], depth: int) -> dict[str, _Reach]:
        """``targets``: node ids; ``extra``: names that stand for the target (a constant), name → label."""
        seen: dict[str, _Reach] = {t: _Reach(0, "", "target", "") for t in targets}
        frontier = list(targets)
        names_now = dict(extra)
        for level in range(1, depth + 1):
            new: list[str] = []
            for node_id in frontier:
                for source, where, kind in self.callers.get(node_id, []):
                    if source not in seen and source in self.nodes:
                        seen[source] = _Reach(level, node_id, kind, where)
                        new.append(source)
            names = {self.short(n): n for n in frontier if n in self.nodes}
            names.update(names_now)
            for rel, line, word in self.by_name(names):
                node = self.enclosing(rel, line)
                if node is None or node.node_id in seen:
                    continue
                if node.metadata.get("line") == line and self.short(node.node_id) == word:
                    continue  # its own definition
                meant = self.nodes.get(names[word])
                if (  # a name defined twice counts only where its module is imported
                    word not in names_now
                    and meant is not None
                    and self.namesakes.get(word, 0) > 1
                    and not self.imports_module(rel, meant.path)
                ):
                    self.skipped += 1
                    continue
                seen[node.node_id] = _Reach(level, names[word], "by name", f"{rel}:{line}")
                new.append(node.node_id)
            frontier, names_now = new, {}
            if not frontier:
                break
        return seen

    def chain(self, seen: dict[str, _Reach], node_id: str) -> list[str]:
        out = []
        current = node_id
        for _ in range(MAX_DEPTH + 2):
            node = self.nodes.get(current)
            out.append(node.name if node is not None else current)
            reach = seen.get(current)
            if reach is None or not reach.parent:
                break
            current = reach.parent
        return out


def _test_targets(
    index: _Index, walker: _Tests, query: str
) -> tuple[list[str], dict[str, str], str]:
    """Node ids and stand-in names for what the tests must reach, and how it was understood."""
    from ananke.plexus.context import ContextError, _inside

    root = index.root
    if "/" in query or query.endswith(".py"):
        rel = _inside(root, query)
        file_id = f"file:{rel}"
        if file_id not in walker.nodes:
            return [], {}, f"file {rel}"
        ids = [file_id] + [n.node_id for _, _, n in walker.spans.get(rel, [])]
        return ids, {}, f"file {rel}"
    defs = _all_defs(index)
    if not _is_words(query) and _IDENT.fullmatch(query):
        short = query.rsplit(".", 1)[-1]
        ids = [
            n.node_id
            for n in walker.nodes.values()
            if n.kind in _SYMBOL_KINDS and (n.name == query or n.name.endswith("." + query))
        ]
        if not ids and "." in query:  # ``module.function``: the module by its path
            from ananke.plexus.context import module_matches

            ids = [n.node_id for n in module_matches(walker.nodes.values(), query)]
        code = [i for i in ids if not is_test_path(walker.nodes[i].path)]
        if ids:  # a namesake in a test file is not what the tests should reach
            return sorted(code or ids), {}, query
        if short in defs:
            return [], _constant_stand_ins(index, walker, defs[short], defs), f"constant {short}"
        return [], {}, query
    if not _is_words(query):
        raise ContextError("INVALID_REQUEST", f"{query!r} isn't a symbol name or a file")
    words = _words(query)
    scored: list[tuple[tuple[int, int], Any]] = [
        (_score(words, [n.name]), ("node", n.node_id))
        for n in walker.nodes.values()
        if n.kind in _SYMBOL_KINDS
    ]
    scored += [(_score(words, [name]), ("constant", name)) for name in defs]
    chosen = _best(scored)
    ids = [ref for kind, ref in chosen if kind == "node"]
    stand_ins: dict[str, str] = {}
    for kind, ref in chosen:
        if kind == "constant":
            stand_ins.update(_constant_stand_ins(index, walker, defs[ref], defs))
    label = ", ".join(walker.nodes[i].name for i in ids) or ", ".join(stand_ins)
    return ids, stand_ins, label


def _conflict_definers(index: _Index, name: str) -> list[str]:
    """Files holding merge conflict markers where one side or the other defines ``name``."""
    from ananke.plexus import sides

    return [
        rel
        for rel, text, found in sides.conflicted_files(index.root, index.graph(), None)
        if sides.conflict_symbol(index.root, rel, text, found, name)
    ]


def _place(walker: _Tests, node_id: str) -> str:
    node = walker.nodes[node_id]
    return f"{node.path}:{_int(node.metadata.get('line'))}"


def _constant_stand_ins(
    index: _Index, walker: _Tests, found: list[_Def], defs: dict[str, list[_Def]]
) -> dict[str, str]:
    name = found[0].constant.name
    return {name: f"constant:{found[0].path}:{name}"}


def tests(root: Path, target: str, *, depth: int = 2, path: str | None = None) -> dict[str, Any]:
    """``context tests NAME|FILE [--path FILE] [--depth 2]``: test functions and fixtures that reach the symbol or
    file through resolved calls, a fixture they request (by parameter name, or autouse) or a helper, nearest first,
    with the fixtures in force. A name mention counts only where the name is unique or its module is imported."""
    from ananke.plexus.context import ContextError, _inside

    root = _root(root)
    query = _query(target, "symbol, file or constant")
    if not 1 <= depth <= MAX_DEPTH:
        raise ContextError("INVALID_REQUEST", f"depth must be 1 to {MAX_DEPTH}, not {depth}")
    index = _index(root)
    walker = _Tests(index)
    ids, stand_ins, label = _test_targets(index, walker, query)
    notes: list[str] = []
    if not ids and not stand_ins and not _is_words(query) and _IDENT.fullmatch(query):
        definers = _conflict_definers(index, query)
        if definers:  # the graph has no node for a name defined only in a file that does not parse
            short = query.rsplit(".", 1)[-1]
            stand_ins = {short: f"conflict:{definers[0]}:{short}"}
            notes.append(f"{query} is defined in {', '.join(definers)}, which holds merge conflict markers, so the "
                         f"graph has no node for it; the tests below reach it by its name")  # fmt: skip
    if path and ids:
        rel = _inside(root, path)
        kept = [i for i in ids if walker.nodes[i].path == rel]
        if not kept:
            listed = ", ".join(f"{walker.nodes[i].name} ({_place(walker, i)})" for i in ids[:6])
            lines = [f"no symbol named {query} in {rel}; defined at: {listed}"]
            return _finish(root, lines, [], {"found": False, "query": query, "rows": []})
        ids, label = kept, f"{query} in {rel}"
    named = [i for i in ids if not i.startswith("file:")]
    if len(named) > 1 and not query.endswith(".py") and "/" not in query and label == query:
        listed = ", ".join(f"{walker.nodes[i].name} ({_place(walker, i)})" for i in named[:6])
        notes.append(f"{query} is ambiguous: {len(named)} definitions: {listed}" + (" ..." if len(named) > 6 else "")
                     + "; rows reach any of them (narrow with --path FILE or Class.name)")  # fmt: skip
    if any(not walker.nodes[i].path.endswith(".py") for i in ids):
        notes.append("fixtures are read for Python tests only; for other languages rows come from resolved calls "
                     "and name mentions")  # fmt: skip
    if not ids and not stand_ins:
        lines = [f"no symbol, file or constant named {query}"]
        return _finish(root, lines, [], {"found": False, "query": query, "rows": []})
    for name, ref in stand_ins.items():
        walker.nodes.setdefault(ref, _stand_in(ref, name))
    seen = walker.walk(ids, {name: ref for name, ref in stand_ins.items()}, depth)
    if stand_ins:  # code that uses the constant leads on to the tests that call it
        _through_constant_users(index, walker, stand_ins, seen, depth)
    rows: list[dict[str, Any]] = []
    for node_id, reach in seen.items():
        node = walker.nodes.get(node_id)
        if node is None or not node.path or not is_test_path(node.path) or node.kind == "file":
            continue
        line = reach.where.rpartition(":")[2]
        parent = walker.short(reach.parent) if reach.parent else ""
        through = {"fixture": "fixture", "autouse": "autouse fixture", "calls": "helper",
                   "inherits": "subclass", "uses": "user"}.get(reach.role, reach.role)  # fmt: skip
        fixtures = walker.fixtures.requested(node.path, node.name)
        rows.append(
            {
                "symbol": node.name,
                "path": node.path,
                "line": int(line) if line.isdigit() else _int(node.metadata.get("line")),
                "role": "is a test" if reach.depth == 0 else reach.role,
                "depth": reach.depth,
                "chain": walker.chain(seen, node_id),
                "fixture": walker.fixtures.is_fixture(node.path, node.name),
                "through": f"through {through} {parent}" if reach.depth >= 2 else "",
                "fixtures": [f"{n}" for n, _ in fixtures],
                "_fixtures": fixtures,
            }
        )
    rank = {"is a test": 0, "calls": 1, "inherits": 1, "uses": 1, "by name": 2}
    rows.sort(key=lambda r: (r["depth"], rank.get(r["role"], 3), r["path"], r["line"]))
    from ananke.plexus.reach import fixture_label

    shown = rows[:MAX_ROWS]
    lines = [f"tests reaching {label} (depth {depth}): {len(rows)}", *notes]
    for row in shown:
        role = {"fixture": "requests it (fixture)", "autouse": "autouse fixture in force"}.get(
            row["role"], row["role"]
        )
        role = row["through"] if row["through"] else role
        hops = "" if row["depth"] < 3 else f"  via {' -> '.join(row['chain'][1:])}"
        row["_given"] = row.pop("_fixtures")
        given = [fixture_label(f, n) for n, f in row["_given"]]
        held = (
            f"  [fixtures: {', '.join(given[:4])}{' ...' if len(given) > 4 else ''}]"
            if given
            else ""
        )
        lines.append(
            f"{_where(row)} {row['symbol']}  {'fixture, ' if row['fixture'] else ''}{role}{hops}{held}"
        )
    for row in rows[MAX_ROWS:]:
        row.pop("_fixtures", None)
    star = any(f is None for r in shown for _, f in r.pop("_given", []))
    if len(rows) > MAX_ROWS:
        lines.append(f"... and {len(rows) - MAX_ROWS} more")
    autouse: dict[str, list[str]] = {}
    for rel in sorted(
        {r["path"] for r in shown if r["symbol"].rsplit(".", 1)[-1].startswith("test")}
    ):
        found = ", ".join(fixture_label(f, f.name) for f in walker.fixtures.autouse(rel))
        if found:
            autouse.setdefault(found, []).append(rel)
    lines += [
        f"autouse fixtures in force in {', '.join(files)}: {found}"
        for found, files in autouse.items()
    ]
    if star:
        lines.append("* not defined in this project (pytest's own or a plugin's)")
    if walker.skipped:
        noun = "mention" if walker.skipped == 1 else "mentions"
        lines.append(f"{walker.skipped} name {noun} in test files not counted: the name is defined more than "
                     "once and those files do not import its module")  # fmt: skip
    if not rows:
        lines.append(f"no test reaches {label} within {depth} calls (looked at: resolved calls, fixtures by "
                     "parameter name and autouse, and name mentions where the name is unique or its module is "
                     "imported)")  # fmt: skip
    return _finish(
        root,
        lines,
        [r["path"] for r in shown],
        {"found": bool(rows), "query": query, "rows": shown},
    )


def _stand_in(ref: str, name: str) -> GraphNode:
    from ananke.plexus.graph.models import GraphNode

    path = ref.split(":", 2)[1] if ref.count(":") >= 2 else ""
    return GraphNode(node_id=ref, kind="constant", name=name, path=path)


def _through_constant_users(
    index: _Index, walker: _Tests, stand_ins: dict[str, str], seen: dict[str, _Reach], depth: int
) -> None:
    """The code that uses a constant (from the facts), then the tests that reach that code."""
    if depth < 2:
        return
    defs = _all_defs(index)
    by_place = {
        (n.path, n.name): n.node_id for n in walker.nodes.values() if n.kind in _SYMBOL_KINDS
    }
    users: list[str] = []
    for name, ref in stand_ins.items():
        found = [d for d in defs.get(name, []) if f"constant:{d.path}:{name}" == ref] or defs.get(
            name, []
        )
        if not found:
            continue
        unique = len({d.path for d in defs.get(name, [])}) <= 1
        for rel, use in _constant_users(index, found[0], unique):
            node_id = by_place.get((rel, use.symbol))
            if node_id is not None and node_id not in seen and not is_test_path(rel):
                seen[node_id] = _Reach(1, ref, "uses", f"{rel}:{use.line}")
                users.append(node_id)
    if users:
        more = walker.walk(users, {}, depth - 1)
        for node_id, reach in more.items():
            if node_id not in seen:
                seen[node_id] = _Reach(reach.depth + 1, reach.parent, reach.role, reach.where)
