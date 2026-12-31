"""Strings a search line by line cannot see (docs/reference/graph-first.md §2.1, ``literal``).

``git grep`` finds a text that stands on one line of the source. A string joined from adjacent literals, one written
with escapes or wrapped in a docstring, and a string whose middle is only known at run time do not. This module reads
them from the syntax tree: every string as its fixed parts, with a gap where a run-time value goes.
"""

from __future__ import annotations

import ast
import re
from collections.abc import Iterable, Iterator, Sequence
from pathlib import Path
from typing import Any

_SPEC = "docs/reference/graph-first.md"

MAX_FILES = 60  # parsed for one question, those holding most of its words first
NEAR = 40  # lines apart that words of one string may stand
MAX_WORDS = 4  # of the question looked up to choose the files: the longest
GAP = "\0"  # a run-time value between two fixed parts
_WORD = re.compile(r"[^\W_]\w*")
_PLACE = re.compile(r"\{[^{}]*\}|%(?:\(\w+\))?[-#0 +]*\d*(?:\.\d+)?[srdifgxeoXEG]")

Parts = list[str]


def _plain(text: str) -> str:
    """Whitespace as one space: a wrapped docstring reads as its sentence."""
    return re.sub(r"\s+", " ", text)


class Phrases:
    """Which of many phrases a text holds, without trying each: a phrase of two words or more is tried only where the
    text has the same signs between the same two letters."""

    _joint = re.compile(r"(?=(\w\W+\w))")

    def __init__(self, phrases: Iterable[str]) -> None:
        self.by_joint: dict[str, list[str]] = {}
        self.rest: list[str] = []
        for phrase in phrases:
            joints = self._joint.findall(phrase)
            if joints:
                self.by_joint.setdefault(max(joints, key=len), []).append(phrase)
            else:
                self.rest.append(phrase)

    def held(self, text: str) -> set[str]:
        found = {p for p in self.rest if p in text}
        for joint in set(self._joint.findall(text)) & self.by_joint.keys():
            found.update(p for p in self.by_joint[joint] if p in text)
        return found


def _template(text: str) -> str:
    return _PLACE.sub(GAP, text).replace("{{", "{").replace("}}", "}")


def rendered(node: ast.AST) -> tuple[str, str] | None:
    """(how the string is made, its text with :data:`GAP` for each run-time value); ``None``: no string here."""
    if isinstance(node, ast.Constant):
        return ("string", node.value) if isinstance(node.value, str) else None
    if isinstance(node, ast.JoinedStr):
        text = "".join(
            v.value if isinstance(v, ast.Constant) and isinstance(v.value, str) else GAP
            for v in node.values
        )
        return "f-string part", text
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        operands: list[ast.AST] = []
        stack: list[ast.AST] = [node]
        while stack:
            item = stack.pop()
            if isinstance(item, ast.BinOp) and isinstance(item.op, ast.Add):
                stack += [item.right, item.left]
            else:
                operands.append(item)
        found = [rendered(item) for item in operands]
        if not any(found):
            return None
        return "concatenation part", "".join(f[1] if f else GAP for f in found)
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Mod):
        left = rendered(node.left)
        return ("%-format template", _template(left[1])) if left else None
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
        held = rendered(node.func.value)
        if held is None:
            return None
        if node.func.attr == "format":
            return "format template", _template(held[1])
        if node.func.attr == "join" and len(node.args) == 1:
            items = node.args[0]
            if isinstance(items, (ast.List, ast.Tuple)) and items.elts:
                pieces = [rendered(item) for item in items.elts]
                return "joined list", held[1].join(p[1] if p else GAP for p in pieces)
    return None


def spans(query: str, text: str) -> bool:
    """Whether ``query`` can be (part of) ``text`` with something in its gaps: ``"kiln k1 is hot"`` in
    ``"kiln GAP is hot"``. At least half of the question must stand in the fixed parts, two words of it at least."""
    asked = _PLACE.sub(GAP, query)
    if GAP in asked and asked in text:
        return True
    parts = text.split(GAP)
    if len(parts) < 2:
        return False
    for first in range(len(parts)):
        starts = [0] if first else []  # the question may begin inside the value before this part
        head = parts[first]
        begins = (
            [n for n in range(len(head)) if query.startswith(head[n:])]
            if first < len(parts) - 1
            else []
        )
        for at, held in [(len(head) - n, head[n:]) for n in begins] + [(n, "") for n in starts]:
            fixed, place, whole = held, at, True
            for number in range(first if not held else first + 1, len(parts)):
                part = parts[number]
                if not part:
                    place = len(query) if number == len(parts) - 1 else place
                    continue
                found = query.find(part, place)
                if found >= 0:
                    fixed += part
                    place = found + len(part)
                    continue
                tail = next((n for n in range(len(part), 0, -1) if query.endswith(part[:n])
                             and len(query) - n >= place), 0)  # fmt: skip
                fixed += part[:tail]
                place = len(query)
                break
            whole = place >= len(query)
            if whole and len(fixed.strip()) * 2 >= len(query) and len(_WORD.findall(fixed)) >= 2:
                return True
    return False


def candidates(
    root: Path, queries: Sequence[str], scope: str | None, every_word: bool = False
) -> dict[str, tuple[dict[str, list[int]], int]]:
    """For each question the Python files that hold at least half of its longest words near each other (within
    :data:`NEAR` lines; ``every_word``: all of them), with those lines, and how many more files there were. One search for
    all questions."""
    from ananke.plexus.lookup import grep_any
    from ananke.plexus.questions import _within

    wanted = {}
    for query in queries:
        found = {w for w in _WORD.findall(_PLACE.sub(" ", query))}
        wanted[query] = sorted(found, key=lambda w: (-len(w), w))[:MAX_WORDS]
    every = sorted({w for words in wanted.values() for w in words})
    places: dict[str, dict[str, list[int]]] = {w: {} for w in every}
    held_by = re.compile("|".join(sorted(map(re.escape, every), key=lambda w: -len(w))))
    within = {w: [v for v in every if v in w] for w in every}  # a word may stand in another
    tokens = re.compile(r"\w+")
    inside: dict[str, set[str]] = {}  # a word of the source → the words looked for in it
    for rel, line, text in grep_any(root, every, "*.py", "*.pyi"):
        if _within(rel, scope):
            held_here: set[str] = set()
            for token in set(tokens.findall(text)):
                if (words_in := inside.get(token)) is None:
                    words_in = {v for w in held_by.findall(token) for v in within[w]}
                    inside[token] = words_in
                held_here |= words_in
            for word in held_here:
                places[word].setdefault(rel, []).append(line)
    out = {}
    for query, words in wanted.items():
        enough = len(words) if every_word else (len(words) + 1) // 2
        held: dict[str, tuple[int, list[int]]] = {}
        for rel in {r for w in words for r in places[w]}:
            marks = sorted((line, w) for w in words for line in places[w].get(rel, ()))
            lines: set[int] = set()
            most = first = done = 0
            near: dict[str, int] = {}  # the words from ``first`` to ``last``, how often each
            for last, (line, word) in enumerate(marks):
                near[word] = near.get(word, 0) + 1
                while line - marks[first][0] > NEAR:
                    gone = marks[first][1]
                    near[gone] -= 1
                    if not near[gone]:
                        del near[gone]
                    first += 1
                if len(near) >= enough:
                    lines.update(n for n, _ in marks[max(first, done) : last + 1])
                    done = last + 1
                    most = max(most, len(near))
            if lines:
                held[rel] = (most, sorted(lines))
        ordered = sorted(held, key=lambda r: (-held[r][0], r))
        out[query] = ({r: held[r][1] for r in ordered[:MAX_FILES]}, max(0, len(ordered) - MAX_FILES))  # fmt: skip
    return out


def search(
    root: Path, query: str, match: str, scope: str | None, known: Sequence[tuple[str, int]]
) -> dict[str, Any]:
    """Strings holding ``query`` that the line search did not give: ``rows`` (code), ``docstrings`` (``path:line`` to
    the definition), ``files`` read, and what could not be read (``unread``: past the limit; ``broken``: no tree)."""
    return search_all(root, [query], match, scope, known)[query]


def search_all(
    root: Path,
    queries: Sequence[str],
    match: str,
    scope: str | None,
    known: Sequence[tuple[str, int]],
    every_word: bool = False,
) -> dict[str, dict[str, Any]]:
    """:func:`search` for several questions, each file read once."""
    from ananke.plexus.lookup import trees_near

    chosen = candidates(root, queries, scope, every_word)
    asked: dict[str, list[str]] = {}
    for query, (files, _) in chosen.items():
        for rel in files:
            asked.setdefault(rel, []).append(query)
    finds = {q: _Find(q, match, known) for q in queries}
    many = Phrases({f.flat for f in finds.values()}) if match == "contains" and len(finds) > 8 else None  # fmt: skip
    for rel in sorted(asked):
        lines = sorted({n for q in asked[rel] for n in chosen[q][0][rel]})
        trees = trees_near(root, rel, lines)
        for query in asked[rel] if not trees else ():
            finds[query].broken.append(rel)
        for _, tree, where in trees:
            for row in _strings(tree, None if where else lines):
                some = asked[rel]
                if many and (
                    row[2] or GAP not in row[4]
                ):  # nothing to fill in: the text holds it or not
                    held = many.held(_plain(row[4]))
                    some = [q for q in some if finds[q].flat in held] if held else []
                for query in some:
                    finds[query].look(rel, row, where)
    return {q: finds[q].result(len(chosen[q][0]), chosen[q][1]) for q in queries}


def _strings(tree: ast.Module, lines: list[int] | None) -> Iterator[tuple[ast.AST, str, bool, str, str]]:  # fmt: skip
    """(node, symbol, whether it is a docstring, how it is made, text) of each whole string near ``lines``."""
    from ananke.plexus.lookup import walk_near

    inside: set[int] = set()
    for node, symbol, _cls, parent in walk_near(tree, lines):
        if id(parent) in inside:
            inside.add(id(node))
        elif (made := rendered(node)) is not None:
            inside.add(id(node))
            yield node, symbol, isinstance(parent, ast.Expr), made[0], made[1]


class _Find:
    """What was found of one question."""

    def __init__(self, query: str, match: str, known: Sequence[tuple[str, int]]) -> None:
        self.query, self.match, self.flat = query, match, _plain(query)
        self.seen = set(known)
        self.rows: list[dict[str, Any]] = []
        self.docstrings: dict[str, str] = {}
        self.broken: list[str] = []

    def look(self, rel: str, row: tuple[ast.AST, str, bool, str, str], where: list[int] | None) -> None:  # fmt: skip
        from ananke.plexus.graph.facts import is_test_path

        node, symbol, documents, how, text = row
        line = int(node.lineno)  # type: ignore[attr-defined]
        last = int(node.end_lineno or line)  # type: ignore[attr-defined]
        if where:
            line, last = where[line - 1], where[last - 1]
        if any((rel, n) in self.seen for n in range(line, last + 1)):
            return
        if documents:
            if self.flat in _plain(text):
                self.docstrings[f"{rel}:{line}"] = symbol
                self.seen.add((rel, line))
            return
        query, fixed = self.query, GAP not in text
        if self.match == "exact":
            hit = fixed and text == query
        elif self.match == "prefix":
            hit = text.startswith(query)
        else:
            hit = query in text or self.flat in _plain(text) or spans(query, text)
        if hit:
            self.seen.add((rel, line))
            self.rows.append(
                {
                    "symbol": symbol,
                    "path": rel,
                    "line": line,
                    "role": "joined string" if fixed else how,
                    "text": _plain(text).replace(GAP, "{...}").strip()[:80],
                    "test": is_test_path(rel),
                    "partial": not fixed,
                    "_last": last,
                }
            )

    def result(self, files: int, unread: int) -> dict[str, Any]:
        self.rows.sort(key=lambda r: (r["test"], not r["symbol"], r["path"], r["line"]))
        return {
            "rows": self.rows,
            "docstrings": self.docstrings,
            "files": files,
            "unread": unread,
            "broken": self.broken,
        }
