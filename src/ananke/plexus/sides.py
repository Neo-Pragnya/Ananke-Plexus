"""Other versions of one file: each side of a merge conflict, and the file at another commit (graph-first.md §2.1).

A Python file holding conflict markers does not parse, so the graph has nothing for it. Here each side is rebuilt
(the file with every region's "ours" or "theirs" lines chosen), parsed like any file through the shared cache, keyed
by the side's own bytes, and shown with the line numbers of the file as it is on disk. ``--rev`` reads a file from a
commit with ``git cat-file`` (argument lists only; nothing is checked out or written into the work tree) and parses
it the same way, so the result is cached by the blob id.
"""

from __future__ import annotations

import ast
import re
import subprocess
import warnings
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from ananke.plexus.context import (
    _IDENTIFIER,
    MAX_BODIES,
    SYMBOL_KINDS,
    ContextError,
    _git,
    _inside,
    estimate_tokens,
    source_text,
)
from ananke.plexus.slices import sliced

if TYPE_CHECKING:
    from ananke.plexus.graph.models import GraphSnapshot

_REV = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_./~^@{}-]*")
_MAX_REV = 200  # longer is not a name a person or an agent types
_MAX_FILES = 40  # files at a commit that a symbol is looked for in


@dataclass(frozen=True)
class Region:
    """One conflict region: the lines of its markers (``base`` only in diff3 style) and the side labels."""

    start: int
    base: int | None
    mid: int
    end: int
    ours: str = ""
    theirs: str = ""

    def lines(self, which: str) -> tuple[int, int]:
        if which == "ours":
            return self.start + 1, (self.base or self.mid) - 1
        if which == "theirs":
            return self.mid + 1, self.end - 1
        return (self.base + 1, self.mid - 1) if self.base else (1, 0)


@dataclass(frozen=True)
class Sym:
    """A symbol of one version, with lines of the file as it is on disk (or at the commit)."""

    start: int
    end: int
    kind: str
    name: str
    label: str
    source: str


def _marker(line: str, char: str) -> str | None:
    mark = char * 7
    if line.startswith(mark) and (len(line) == 7 or line[7] in " \t\r"):
        return line[7:].strip()
    return None


def regions(text: str) -> list[Region]:
    """Complete conflict regions (``<<<<<<<``, optional ``|||||||``, ``=======``, ``>>>>>>>``), in order."""
    if "<<<<<<<" not in text:
        return []
    found: list[Region] = []
    start: int | None = None
    base: int | None = None
    mid: int | None = None
    ours = ""
    for number, line in enumerate(text.splitlines(), 1):
        label = _marker(line, "<")
        if label is not None:
            start, base, mid, ours = number, None, None, label
        elif start is None:
            continue
        elif mid is None and base is None and _marker(line, "|") is not None:
            base = number
        elif mid is None and _marker(line, "=") is not None:
            mid = number
        elif mid is not None and (theirs := _marker(line, ">")) is not None:
            found.append(Region(start, base, mid, number, ours, theirs))
            start = base = mid = None
    return found


def side(text: str, found: list[Region], which: str) -> tuple[str, list[int]]:
    """The file with each region's ``which`` lines (``ours``, ``base``, ``theirs``) chosen, and each line's disk line."""
    lines = text.splitlines(keepends=True)
    keep = [True] * len(lines)
    for region in found:
        for n in range(region.start, region.end + 1):
            keep[n - 1] = False
        low, high = region.lines(which)
        for n in range(low, high + 1):
            keep[n - 1] = True
    picked = [(i + 1, line) for i, line in enumerate(lines) if keep[i]]
    return "".join(line for _, line in picked), [n for n, _ in picked]


def present_sides(found: list[Region]) -> tuple[str, ...]:
    """The sides a conflicted file holds: ``ours`` and ``theirs``, and ``base`` when every region carries one."""
    return (
        ("ours", "base", "theirs") if found and all(r.base for r in found) else ("ours", "theirs")
    )


def side_of(found: list[Region], line: int) -> str:
    """Which side a line on disk of a conflicted file stands on: ``ours``, ``base``, ``theirs``, or outside them all."""
    for region in found:
        for which in ("ours", "base", "theirs") if region.start <= line <= region.end else ():
            low, high = region.lines(which)
            if low <= line <= high:
                return which
    return "outside the conflict"


_REGIONS: dict[tuple[str, str, int, int], list[Region]] = {}
_MAX_KEPT = 256


def label_at(root: Path, rel: str, line: int) -> str:
    """``ours``, ``base``, ``theirs`` or ``outside the conflict`` for a line on disk of a Python file holding merge
    conflict markers; '' for any other file. The regions are kept by the file's size and time."""
    import os

    if not rel.endswith(".py"):
        return ""
    try:
        info = os.stat(root / rel)
    except OSError:
        return ""
    key = (str(root), rel, info.st_mtime_ns, info.st_size)
    if key not in _REGIONS:
        try:
            data = (root / rel).read_bytes() if info.st_size <= 4_000_000 else b""
        except OSError:
            data = b""
        text = data.decode("utf-8", "replace") if b"<<<<<<<" in data else ""
        if len(_REGIONS) >= _MAX_KEPT:
            _REGIONS.clear()
        _REGIONS[key] = conflicted(text, rel) if text else []
    found = _REGIONS[key]
    return side_of(found, line) if found else ""


def conflicted(text: str, rel: str) -> list[Region]:
    """The regions of a Python file that does not parse because of them (a file that parses is not conflicted)."""
    found = regions(text) if rel.endswith(".py") else []
    if not found:
        return []
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            ast.parse(text)
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return found
    return []


def symbols(root: Path, rel: str, data: bytes, where: list[int] | None = None, *,
            signatures: bool = False) -> list[Sym] | None:  # fmt: skip
    """Functions, methods, classes and module constants of a Python file's bytes, or None when they do not parse.

    ``where`` maps each line of ``data`` to its line on disk (a side of a conflict)."""
    from ananke.plexus.graph.fragments import parse_bytes
    from ananke.plexus.lookup import outline_rows

    fragment = parse_bytes(root, rel, data)
    if not fragment.nodes or fragment.nodes[0].metadata.get("parse_error"):
        return None
    text = data.decode("utf-8", "replace")
    lines = text.splitlines()

    def disk(n: int) -> int:
        return where[n - 1] if where and 0 < n <= len(where) else n

    found: list[Sym] = []
    for node in fragment.nodes:
        if node.kind not in SYMBOL_KINDS:
            continue
        start = _number(node.metadata.get("line"), 0)
        end = _number(node.metadata.get("end_line"), start)
        signature = node.metadata.get("signature")
        label = str(signature) if signatures and signature else node.name
        body = "\n".join(lines[start - 1 : end])
        found.append(Sym(disk(start), disk(end), node.kind, node.name, label, body))
    for start, end, name in outline_rows(text):
        body = "\n".join(lines[start - 1 : end])
        found.append(Sym(disk(start), disk(end), "constant", name, name, body))
    return sorted(found, key=lambda s: (s.start, -s.end))


def _number(value: object, default: int) -> int:
    return value if isinstance(value, int) and value > 0 else default


def _named(sym: Sym, name: str, rel: str) -> bool:
    from ananke.plexus.lookup import _split, in_module

    module, short = _split(name)
    if sym.name == name or sym.name.endswith(f".{name}"):
        return True
    return bool(module) and sym.name == short and in_module(rel, module)


def _cut(root: Path, rel: str, found: Sym) -> str:
    """One side's source of a definition in a conflicted file."""
    return sliced(root, found.source.splitlines(), found.start, found.name, rel, sided=True)


def _parse_sides(root: Path, rel: str, text: str, found: list[Region], *,
                 signatures: bool = False) -> dict[str, list[Sym] | None]:  # fmt: skip
    parsed: dict[str, list[Sym] | None] = {}
    for which in ("ours", "theirs"):
        side_text, where = side(text, found, which)
        parsed[which] = symbols(root, rel, side_text.encode("utf-8"), where, signatures=signatures)
    return parsed


def _side_names(found: list[Region]) -> dict[str, str]:
    first = found[0]
    return {
        "ours": f"ours ({first.ours})" if first.ours else "ours",
        "theirs": f"theirs ({first.theirs})" if first.theirs else "theirs",
    }


def _span(which: str, low: int, high: int) -> str:
    return f"{which} {low}-{high}" if high >= low else f"{which} empty"


def _overlaps(sym: Sym, region: Region) -> bool:
    return sym.start <= region.end and sym.end >= region.start


def conflict_outline(root: Path, rel: str, text: str, found: list[Region], *, title: str = "",
                     signatures: bool = False) -> dict[str, Any]:  # fmt: skip
    """The outline of each side of a conflicted file: symbols that differ, and the regions each one encloses."""
    cost = estimate_tokens(text)
    parsed = _parse_sides(root, rel, text, found, signatures=signatures)
    names = _side_names(found)
    base: dict[tuple[str, str], Sym] | None = (
        None  # diff3 markers: the side both started from, a third column
    )
    if "base" in present_sides(found):
        base_text, where = side(text, found, "base")
        held = symbols(root, rel, base_text.encode("utf-8"), where, signatures=signatures)
        base = None if held is None else {(s.kind, s.name): s for s in held}
    every = [s for syms in parsed.values() for s in syms or []]
    rows = [
        f"{title or rel} (about {cost} tokens to read) holds {len(found)} merge conflict "
        f"region{'s' if len(found) != 1 else ''}; the outline of each side, with lines as on disk:"
    ]
    for i, region in enumerate(found, 1):
        parts = [
            _span(w, *region.lines(w))
            for w in ("ours", "base", "theirs")
            if w != "base" or region.base
        ]
        inside = sorted({s.name for s in every if _overlaps(s, region)})
        at = f" inside {', '.join(inside[:4])}" if inside else " at module level"
        rows.append(f"conflict {i}: lines {region.start}-{region.end} ({', '.join(parts)}){at}")
    for which, syms in parsed.items():
        if syms is None:
            rows.append(f"the {names[which]} side does not parse, so its symbols are not listed")
    if base is None and "base" in present_sides(found):
        rows.append("the base side does not parse, so what each side changed is not said")
    merged: dict[tuple[str, str], dict[str, Sym]] = {}
    for which, syms in parsed.items():
        for sym in syms or []:
            merged.setdefault((sym.kind, sym.name), {}).setdefault(which, sym)
    listed = 0
    for pair in sorted(merged.values(), key=lambda p: min(s.start for s in p.values())):
        ours, theirs = pair.get("ours"), pair.get("theirs")
        any_side = next(iter(pair.values()))
        start = min(s.start for s in pair.values())
        end = max(s.end for s in pair.values())
        notes = [
            str(i) for i, r in enumerate(found, 1) if any(_overlaps(s, r) for s in pair.values())
        ]
        marks = []
        old = None if base is None else base.get((any_side.kind, any_side.name))
        if ours and theirs and ours.source != theirs.source:
            mark = f"differs: ours {ours.start}-{ours.end}, theirs {theirs.start}-{theirs.end}"
            if base is not None:
                moved = [
                    w
                    for w, s in (("ours", ours), ("theirs", theirs))
                    if old is None or s.source != old.source
                ]
                mark += (
                    f", base {old.start}-{old.end}" if old else ", base none"
                ) + f" ({' and '.join(moved)} changed it)"
            marks.append(mark)
        elif not (ours and theirs) and all(parsed.values()):
            mark = f"{'ours' if ours else 'theirs'} only"
            if base is not None:
                mark += (
                    f" ({'theirs' if ours else 'ours'} removed it)"
                    if old
                    else " (added there; not in base)"
                )
            marks.append(mark)
        if notes:
            marks.append(f"encloses conflict {', '.join(notes)}")
        suffix = f"  [{'; '.join(marks)}]" if marks else ""
        rows.append(f"{start}-{end} {any_side.kind} {any_side.label}{suffix}")
        listed += 1
    if not listed:
        rows.append("neither side parses: read the conflict regions above by line range")
    return {
        "path": rel,
        "read_tokens": cost,
        "symbols": listed,
        "conflicts": [f"{r.start}-{r.end}" for r in found],
        "sides_parsed": {w: s is not None for w, s in parsed.items()},
        "text": "\n".join(rows) + "\n",
    }


def conflict_symbol(root: Path, rel: str, text: str, found: list[Region], name: str) -> str:
    """``name``'s source on each side of a conflicted file ('' when neither side defines it)."""
    parsed = _parse_sides(root, rel, text, found)
    names = _side_names(found)
    hits = {w: [s for s in syms or [] if _named(s, name, rel)] for w, syms in parsed.items()}
    if not any(hits.values()):
        return ""
    spans = ", ".join(f"{r.start}-{r.end}" for r in found)
    note = f"{rel} holds merge conflict markers (regions {spans})"
    broken = [names[w] for w, syms in parsed.items() if syms is None]
    if broken:
        note += f"; the {' and '.join(broken)} side does not parse"
    ours, theirs = hits["ours"], hits["theirs"]
    parts = [note]
    if ours and theirs and [s.source for s in ours] == [s.source for s in theirs]:
        for s in ours:
            parts.append(
                f"{rel}:{s.start}-{s.end} {s.kind} {s.name} (the same on both sides)\n{_cut(root, rel, s)}"
            )
        return "\n".join(parts)
    base_parts: list[str] = []
    if "base" in present_sides(found):  # diff3 markers: what both sides started from
        base_text, where = side(text, found, "base")
        base = symbols(root, rel, base_text.encode("utf-8"), where)
        base_hits = [s for s in base or [] if _named(s, name, rel)][:MAX_BODIES]
        if base is None:
            base_parts.append("--- base: does not parse alone")
        elif not base_hits:
            base_parts.append(f"--- base: no {name} on this side")
        base_parts += [
            f"--- base: {rel}:{s.start}-{s.end} (lines on disk) {s.kind} {s.name}\n{_cut(root, rel, s)}"
            for s in base_hits
        ]
    for which, syms in hits.items():
        other = "theirs" if which == "ours" else "ours"
        if not syms:
            parts.append(
                f"--- {names[which]}: no {name} on this side" if parsed[which] is not None else ""
            )
            continue
        only = "" if hits[other] or parsed[other] is None else ", only on this side"
        for s in syms[:MAX_BODIES]:
            parts.append(
                f"--- {names[which]}{only}: {rel}:{s.start}-{s.end} (lines on disk) {s.kind} {s.name}\n"
                f"{_cut(root, rel, s)}"
            )
    return "\n".join(p for p in parts + base_parts if p)


def conflicted_files(
    root: Path, graph: GraphSnapshot, rel: str | None
) -> list[tuple[str, str, list[Region]]]:
    """Python files the graph could not parse that hold conflict markers: (path, text, regions)."""
    out = []
    for node in graph.nodes:
        if (
            node.kind != "file"
            or not node.metadata.get("parse_error")
            or (rel and node.path != rel)
        ):
            continue
        try:
            text = source_text(root, node.path)
        except OSError:
            continue
        found = conflicted(text, node.path)
        if found:
            out.append((node.path, text, found))
    return out


# --rev: a file at another commit, read-only


def commit_of(root: Path, rev: str) -> str:
    """The commit ``rev`` names. Only a plain commit-ish is taken (never an option, a range or a path); a refusal
    echoes at most the first 40 characters of what was given, and nothing of a malformed one."""
    if len(rev) > _MAX_REV or not _REV.fullmatch(rev) or ".." in rev:
        raise ContextError(
            "INVALID_REQUEST",
            "--rev takes a plain commit-ish (HEAD, MERGE_HEAD, main, v1, a commit id, HEAD~1): not an option, "
            "a range, a path or a space",
        )
    sha = (
        _git(root, "rev-parse", "--verify", "--quiet", "--end-of-options", f"{rev}^{{commit}}")
        or ""
    ).strip()
    if not re.fullmatch(r"[0-9a-f]{40,64}", sha):
        shown = rev if len(rev) <= 40 else rev[:40] + "..."
        raise ContextError(
            "NOT_FOUND", f"{shown} names no commit in this repository (unknown or ambiguous)"
        )
    return sha


def blob_at(root: Path, sha: str, rel: str) -> bytes | None:
    """The bytes of ``rel`` at commit ``sha``, or None when there is no such file there."""
    try:
        done = subprocess.run(  # noqa: S603 - fixed argv, the object name starts with a commit id
            ["git", "-C", str(root), "cat-file", "blob", f"{sha}:{rel}"],  # noqa: S607 - git from PATH
            capture_output=True,
            timeout=30,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return done.stdout if done.returncode == 0 else None


def _rows(syms: list[Sym]) -> list[str]:
    return [f"{s.start}-{s.end} {s.kind} {s.label}" for s in syms]


def outline_rev(root: Path, path: str, rev: str, *, signatures: bool = False) -> dict[str, Any]:
    """The outline of ``path`` as it is at commit ``rev``."""
    root = root.resolve()
    rel = _inside(root, path)
    sha = commit_of(root, rev)
    title = f"{rel} at {rev} ({sha[:12]})"
    data = blob_at(root, sha, rel)
    if data is None:
        raise ContextError("NOT_FOUND", f"{path} isn't a file at {rev} ({sha[:12]})")
    text = data.decode("utf-8", "replace")
    if not rel.endswith(".py"):
        raise ContextError(
            "NO_SYMBOLS",
            f"an outline at another commit is built for Python files only: git show {sha[:12]}:{rel}",
        )
    found = conflicted(text, rel)
    if found:
        result = conflict_outline(root, rel, text, found, title=title, signatures=signatures)
        return {**result, "rev": rev, "commit": sha}
    syms = symbols(root, rel, data, signatures=signatures)
    cost = estimate_tokens(text)
    if syms is None:
        raise ContextError(
            "NO_SYMBOLS", f"{title} does not parse; read it with git show {sha[:12]}:{rel}"
        )
    if not syms:
        raise ContextError(
            "NO_SYMBOLS", f"{title} has no symbols this can read (about {cost} tokens)"
        )
    text_out = f"{title} (about {cost} tokens to read)\n" + "\n".join(_rows(syms)) + "\n"
    return {
        "path": rel,
        "rev": rev,
        "commit": sha,
        "read_tokens": cost,
        "symbols": sum(1 for s in syms if s.kind != "constant"),
        "constants": sum(1 for s in syms if s.kind == "constant"),
        "text": text_out,
    }


def _inner(text: str, rel: str, name: str, listed: list[Sym]) -> list[Any]:
    """The definitions of ``name`` inside functions of one file's text (:func:`ananke.plexus.lookup.nested_in`)."""
    from ananke.plexus.lookup import _split, nested_in

    if not re.search(rf"^\s+(async\s+)?(def|class)\s+{re.escape(_split(name)[1])}\b", text, re.M):
        return []  # not worth a parse
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        try:
            tree = ast.parse(text)
        except (SyntaxError, ValueError, RecursionError, MemoryError):
            return []
    kinds = ("function", "method", "class")
    return nested_in(tree, rel, name, [(s.start, s.end, s.name) for s in listed if s.kind in kinds],
                     {(rel, s.start) for s in listed})  # fmt: skip


def symbol_rev(root: Path, name: str, rev: str, *, path: str | None = None) -> dict[str, Any]:
    """One function, method, class or module constant as it is at commit ``rev``."""
    from ananke.plexus.lookup import _split, heading, in_module

    root = root.resolve()
    if _IDENTIFIER.fullmatch(name) is None:
        raise ContextError(
            "INVALID_REQUEST", f"{name!r} isn't a symbol name: try add or Cart.total"
        )
    rel = _inside(root, path) if path else None
    sha = commit_of(root, rev)
    module, short = _split(name)
    if rel:
        files = [rel]
    else:
        listed = _git(root, "grep", "-l", "-I", "-w", "-e", short, sha, "--", "*.py") or ""
        files = [line.split(":", 1)[1] for line in listed.splitlines() if ":" in line]
        # a module-qualified name (``mod.func``) looks in that module first; ``Class.method`` everywhere
        files = sorted(files, key=lambda f: not in_module(f, module))[:_MAX_FILES]
    parts: list[str] = []
    matches = 0
    for each in files:
        data = blob_at(root, sha, each)
        if data is None:
            continue
        text = data.decode("utf-8", "replace")
        found = conflicted(text, each)
        if found:
            answer = conflict_symbol(root, each, text, found, name)
            if answer:
                matches += 1
                parts.append(answer)
            continue
        there = symbols(root, each, data) or []
        for s in [s for s in there if _named(s, name, each)]:
            matches += 1
            if matches <= MAX_BODIES:
                body = sliced(root, s.source.splitlines(), s.start, s.name, each, rev=rev)
                parts.append(
                    f"{each}:{s.start}-{s.end} {s.kind} {s.name} (at {rev}, {sha[:12]})\n{body}"
                )
        lines = text.splitlines()
        for place in _inner(text, each, name, there):
            matches += 1
            if matches <= MAX_BODIES:
                inner = lines[place.start - 1 : place.end]
                body = sliced(root, inner, place.start, place.name, each, rev=rev)
                parts.append(f"{heading(place)} (at {rev}, {sha[:12]})\n{body}")
    if not matches:
        where = f" in {rel}" if rel else ""
        missing = " (no such file there)" if rel and blob_at(root, sha, rel) is None else ""
        raise ContextError(
            "NOT_FOUND", f"no symbol named {name}{where} at {rev} ({sha[:12]}){missing}"
        )
    if matches > MAX_BODIES:
        parts.append(f"... and {matches - MAX_BODIES} more: narrow it with --path")
    return {
        "name": name,
        "rev": rev,
        "commit": sha,
        "matches": matches,
        "text": "\n\n".join(parts) + "\n",
    }
