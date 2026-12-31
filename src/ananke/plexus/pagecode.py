"""The code a Markdown page writes: its code spans, its code blocks and what each says (docs/reference/graph-first.md
§2.1, ``doc``). Text only: nothing here knows the project."""

from __future__ import annotations

import ast
import re
import textwrap
import warnings
from collections.abc import Iterator
from dataclasses import dataclass

_SPEC = "docs/reference/graph-first.md"

_FENCE = re.compile(r"^(\s*(?:>\s*)*(?:[-*+]\s+|\d+[.)]\s+)?)(`{3,}|~{3,})\s*([^`]*)$")
_SPAN = re.compile(r"(?<!`)(`+)(?!`)((?:(?!\n[ \t]*\n).)+?)(?<!`)\1(?!`)", re.DOTALL)
_OPTIONAL = re.compile(r"\[\s*,\s*([^\[\]=]+?)(?:=([^\[\]]+))?\s*\]")
_DEF = re.compile(r"^(?:async\s+)?def\s+")
_CALL = re.compile(r"(?<![\w.])((?:[A-Za-z_]\w*\.)*[A-Za-z_]\w*)\(")
_VALUE = re.compile(r"^\s*((?:[A-Za-z_]\w*\.)*[A-Z][A-Z0-9_]+)\s*(?::[^=]*)?=\s*([^=].*)$")

PYTHON = frozenset({"python", "py", "python3", "pycon", "pyi", "ipython"})
SHELL = frozenset({"sh", "bash", "zsh", "shell", "console", "shell-session", "terminal"})
PLAIN = frozenset({"", "text", "txt", "plain", "plaintext", "output"})


@dataclass(frozen=True)
class Span:
    text: str
    line: int


@dataclass(frozen=True)
class Block:
    lang: str
    line: int  # of its first inner line
    lines: tuple[str, ...]

    @property
    def text(self) -> str:
        return "\n".join(self.lines)


@dataclass(frozen=True)
class Written:
    """A call, or the head of a definition, as a page writes it."""

    name: str
    node: ast.Call | ast.FunctionDef | ast.AsyncFunctionDef
    partial: bool = False  # it has "..." among its arguments

    @property
    def stated(self) -> bool:
        """Whether it states parameters (``f(a, b=1)``, ``def f(...)``) and is not a call with values."""
        if not isinstance(self.node, ast.Call):
            return True
        return all(isinstance(a, (ast.Name, ast.Starred)) for a in self.node.args)

    @property
    def empty(self) -> bool:
        node = self.node
        return isinstance(node, ast.Call) and not node.args and not node.keywords


def read(text: str) -> tuple[list[Span], list[Block]]:
    """The code spans and the fenced blocks of a page, each with its line."""
    prose: list[str] = []
    blocks: list[Block] = []
    lines = text.splitlines()
    at = 0
    if lines and lines[0].strip() == "---":  # front matter
        end = next((n for n in range(1, len(lines)) if lines[n].strip() == "---"), 0)
        prose += [""] * (end + 1 if end else 0)
        at = len(prose)
    while at < len(lines):
        opened = _FENCE.match(lines[at])
        if opened is None:
            prose.append(lines[at])
            at += 1
            continue
        mark, info = opened.group(2), opened.group(3).strip()
        inner: list[str] = []
        first = at + 1
        prose.append("")
        at += 1
        while at < len(lines):
            closing = lines[at].strip().lstrip("> ")
            prose.append("")
            at += 1
            if closing.startswith(mark) and not closing.strip(mark[0]):
                break
            inner.append(re.sub(r"^\s*>\s?", "", lines[at - 1]) if ">" in opened.group(1) else lines[at - 1])  # fmt: skip
        lang = re.split(r"[\s,{:]", info.lstrip("{."), maxsplit=1)[0].lower() if info else ""
        blocks.append(Block(lang, first + 1, tuple(textwrap.dedent("\n".join(inner)).split("\n"))))
    joined = "\n".join(prose)
    spans = []
    for found in _SPAN.finditer(joined):
        inside = " ".join(found.group(2).replace("\\|", "|").split())
        if inside:
            spans.append(Span(inside, joined.count("\n", 0, found.start()) + 1))
    return spans, blocks


def parse(text: str, mode: str = "exec") -> ast.AST | None:
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            return ast.parse(text, mode=mode)
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return None


def chain(node: ast.AST) -> str:
    """``a.b.c`` of names and attributes; "" for anything else."""
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute) and (owner := chain(node.value)):
        return f"{owner}.{node.attr}"
    return ""


def written(text: str) -> Written | None:
    """A span that is one call or one definition head: ``f(a, b=1)``, ``C.m(x, *, y) -> T``, ``f(a[, b])``."""
    text = text.strip().rstrip(";").removeprefix("await ").lstrip("@")
    if "(" not in text:
        return None
    text = _OPTIONAL.sub(lambda m: f", {m.group(1)}={m.group(2) or '...'}", text).replace("…", "...")  # fmt: skip
    text = re.sub(
        r"=\s*(?=[,)])|=\s*[\d.]+ [A-Za-z]+(?=[,)])", "=...", text
    )  # `f(limit=)`, `f(limit=8 MiB)`
    if not _DEF.match(text):
        tree = parse(text, "eval")
        if isinstance(tree, ast.Expression):
            call = tree.body
            if isinstance(call, ast.Call) and (name := chain(call.func)):
                holes = [a for a in call.args if _hole(a)]
                kept = ast.Call(call.func, [a for a in call.args if not _hole(a)],
                                [k for k in call.keywords if k.arg or not _hole(k.value)])  # fmt: skip
                return Written(name, ast.copy_location(kept, call), bool(holes))
            return None
    head = _DEF.sub("", text).rstrip(":")
    name, _, rest = head.partition("(")
    name = name.strip()
    if not re.fullmatch(r"(?:[A-Za-z_]\w*\.)*[A-Za-z_]\w*", name):
        return None
    partial = bool(re.search(r"[(,]\s*\.\.\.\s*(?=[,)])", "(" + rest))
    rest = re.sub(r"(?<=[(,])\s*\.\.\.\s*(,|(?=\)))", "", "(" + rest)
    rest = re.sub(r",\s*,", ",", rest)
    tree = parse(f"def f{rest}: ...")
    if isinstance(tree, ast.Module) and len(tree.body) == 1 and isinstance(tree.body[0], ast.FunctionDef):  # fmt: skip
        return Written(name, tree.body[0], partial)
    return None


def _hole(node: ast.AST) -> bool:
    return isinstance(node, ast.Constant) and node.value is Ellipsis


def value(text: str) -> tuple[str, str] | None:
    """``NAME = value`` (also ``NAME: 300`` and ``NAME == 300``) for an upper-case name."""
    found = _VALUE.match(text) or re.match(
        r"^\s*((?:[A-Za-z_]\w*\.)*[A-Z][A-Z0-9_]+)\s*(?:==|:)\s*([^=:\s].*)$", text
    )
    return (found.group(1), found.group(2).split("  #")[0].strip()) if found else None


def python_of(block: Block) -> ast.Module | None:
    """A block as Python: as written, or the lines after its prompts."""
    text = block.text
    if any(row.startswith(">>>") for row in block.lines):
        text = "\n".join(row[4:] for row in block.lines if row.startswith((">>>", "...")))
    tree = parse(text)
    return tree if isinstance(tree, ast.Module) else None


def calls_in(row: str) -> Iterator[str]:
    """``f(...)`` with balanced brackets, in a line that isn't Python."""
    for found in _CALL.finditer(row):
        depth = 0
        for at in range(found.end() - 1, len(row)):
            depth += (row[at] == "(") - (row[at] == ")")
            if not depth:
                yield row[found.start() : at + 1]
                break


def commands(lines: tuple[str, ...]) -> Iterator[tuple[int, list[str]]]:
    """(offset, words) of each simple command of a shell text: prompts, comments, quotes and joined lines handled."""
    held, start = "", 0
    for n, row in enumerate(lines):
        row = re.sub(r"^\s*(?:\$|%|#(?=\s+[a-z][\w-]*\s+-))\s+", "", row) if not held else row
        start = start if held else n
        held += row
        if held.endswith("\\"):
            held = held[:-1] + " "
            continue
        for words in split(held):
            yield start, words
        held = ""
    if held:
        for words in split(held):
            yield start, words


def split(row: str) -> list[list[str]]:
    """The simple commands of one line, as words; a quoted word keeps no quotes and gets a leading NUL."""
    out: list[list[str]] = [[]]
    word, quoted, quote = "", False, ""
    for char in row + " ":
        if quote:
            if char == quote:
                quote = ""
            else:
                word += char
        elif char in "'\"":
            quote, quoted = char, True
        elif char == "#" and not word and not quoted:
            break
        elif char.isspace() or char in ";|&()":
            if word or quoted:
                out[-1].append("\0" + word if quoted else word)
            word, quoted = "", False
            if char in ";|&()" and out[-1]:
                out.append([])
        else:
            word += char
    if word or quoted:
        out[-1].append("\0" + word if quoted else word)
    while_assigned = [
        [w for i, w in enumerate(words) if not _assignment(words, i)] for words in out
    ]
    return [words for words in while_assigned if words]


def _assignment(words: list[str], at: int) -> bool:
    return all(re.match(r"^[A-Za-z_]\w*=", w) for w in words[: at + 1])
