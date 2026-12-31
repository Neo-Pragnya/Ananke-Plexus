"""``context doc PAGE``: the code names a Markdown page writes, against the code (docs/reference/graph-first.md §2.1).

Names in code spans and code blocks are resolved in the graph: found, not found, found elsewhere, another signature or
value, an option no parser declares, a text no source holds. Nothing is decided about the prose. Read-only.
"""

from __future__ import annotations

import ast
import builtins
import difflib
import keyword
import re
import sys
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ananke.plexus import deltas, lookup, pagecode, strings
from ananke.plexus.clis import Clis, Told, parser_files, statements
from ananke.plexus.graph.facts import is_test_path

_SPEC = "docs/reference/graph-first.md"

DEFAULT_BUDGET = 1500
ALL_BUDGET = 4000
MIN_BUDGET, MAX_BUDGET = 200, 50_000
MAX_READ = 400  # files parsed for the words the graph doesn't know
MAX_PAGES = 200

# class of a row → how the answer names it, the ones to look at first
CLASSES = {
    "missing": "not found",
    "elsewhere": "found elsewhere",
    "signature": "signature differs",
    "value": "value differs",
    "option": "option unknown",
    "no_text": "text in no source",
    "cannot": "cannot tell",
    "text": "text in source",
    "found": "found",
    "other": "not a code name of this project",
}
LOOK = ("missing", "elsewhere", "signature", "value", "option", "no_text", "cannot")
LISTED = (
    "missing",
    "signature",
    "value",
    "option",
)  # what an answer lists unless asked for every class
NO_FILE = "no such Python file"
BARE = "not found, neither called nor dotted"  # a sample word more often than a stale name
_DOTTED = re.compile(r"[A-Za-z_]\w*\.[A-Za-z_]")
_IDENT = re.compile(r"[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*")
_PATH = re.compile(r"^(\.{0,2}/?(?:[\w.@-]+/)*[\w.@-]*\.([A-Za-z][A-Za-z0-9]{0,8}))(?:(?:::|:)([\w.]+(?:-\d+)?)|#L(\d+)\S*)?$")  # fmt: skip
_FILES = frozenset(["cfg", "conf", "css", "csv", "db", "env", "gif", "gz", "html", "ini", "ipynb", "jpg", "js", "json", "jsonl", "jsx", "lock", "log", "md", "mjs", "parquet", "pdf", "plist", "png", "py", "pyi", "rs", "rst", "sh", "sql", "sqlite", "sqlite3", "svg", "tar", "tgz", "toml", "ts", "tsv", "tsx", "txt", "whl", "xml", "yaml", "yml", "zip"])  # fmt: skip
_TOOLS = frozenset(["apt", "awk", "bash", "brew", "bun", "cargo", "cat", "cd", "chmod", "cp", "curl", "cut", "docker", "echo", "env", "export", "find", "gh", "git", "grep", "head", "jq", "kill", "kubectl", "ls", "make", "mkdir", "mv", "mypy", "node", "npm", "npx", "pip", "pipx", "pnpm", "poetry", "pre-commit", "ps", "psql", "pyright", "pytest", "python", "python3", "rg", "rm", "ruff", "rustc", "sed", "sh", "sleep", "sort", "source", "sqlite3", "ssh", "sudo", "tail", "tar", "tee", "test", "time", "touch", "uv", "uvx", "wc", "wget", "which", "xargs", "yarn", "zsh"])  # fmt: skip
_BUILTINS = frozenset(dir(builtins)) | frozenset(keyword.kwlist) | {"self", "cls", "null", "true", "false"}  # fmt: skip
_BUILTIN_MEMBERS = frozenset(m for t in (str, list, dict, set, bytes, tuple, int, float) for m in dir(t))  # fmt: skip
_STDLIB = frozenset(sys.stdlib_module_names)
_CODE = (".rs", ".ts", ".tsx", ".js", ".jsx", ".mjs", ".go", ".sql", ".sh")
_ASIDE = ("docs", "scripts", "examples", "benchmarks", "tools")  # code beside the product's own
_OPTION = re.compile(r"(?<![\w-])--[A-Za-z][\w-]*")


@dataclass
class Row:
    text: str  # as the page writes it
    line: int
    how: str = ""  # one of CLASSES; "" while it is looked up
    at: str = ""  # path:line in the code
    note: str = ""
    name: str = ""  # the graph's name of what was found
    word: str = ""  # what the text search looks for
    shaped: bool = False  # written as a code name: a call, a dotted, snake-case or camel-case name
    lines: list[int] = field(default_factory=list)
    last: str = ""  # the last part of a dotted name whose owner the project doesn't define
    command: bool = False  # a word of a command line of the project's own program
    instead: tuple[str, str, str, str] | None = (
        None  # what it is (how, at, note, name) unless it is a text
    )


@dataclass
class _Seen:
    """What the text search found of one word, best place per kind."""

    places: dict[str, str] = field(default_factory=dict)
    notes: dict[str, str] = field(default_factory=dict)
    unread: int = 0

    def put(self, kind: str, at: str, note: str = "") -> None:
        aside = self.places.get(kind, "").split("/", 1)[0] in _ASIDE and at.split("/", 1)[0] not in _ASIDE  # fmt: skip
        if kind not in self.places or aside:
            self.places[kind], self.notes[kind] = at, note


@dataclass(frozen=True)
class _Hit:
    path: str
    line: int
    name: str
    kind: str

    @property
    def at(self) -> str:
        return f"{self.path}:{self.line}"


class _Code:
    """The project's names, looked up once for all the pages of a question."""

    def __init__(self, root: Path) -> None:
        from ananke.plexus import questions

        self.root = root
        self.index = questions._index(root)
        self.graph = self.index.graph()
        self.defs: dict[str, list[_Hit]] = {}
        self.classes: dict[str, list[_Hit]] = {}
        self.modules: dict[str, list[str]] = {}
        for node in self.graph.nodes:
            if node.kind == "file":
                stem = node.path.rsplit("/", 2)[-2] if node.path.endswith("/__init__.py") and "/" in node.path else node.name.rsplit(".", 1)[0]  # fmt: skip
                self.modules.setdefault(stem, []).append(node.path)
            line = node.metadata.get("line")
            if node.kind not in ("function", "method", "class") or not isinstance(line, int):
                continue
            hit = _Hit(node.path, line, node.name, node.kind)
            self.defs.setdefault(node.name.rsplit(".", 1)[-1], []).append(hit)
            if node.kind == "class":
                self.classes.setdefault(node.name.rsplit(".", 1)[-1], []).append(hit)
        for rel, facts in self.index.files.items():
            for const in facts.constants:
                self.defs.setdefault(const.name, []).append(_Hit(rel, const.line, const.name, "constant"))  # fmt: skip
        for hits in self.defs.values():
            hits.sort(key=lambda h: (is_test_path(h.path), h.path.split("/", 1)[0] in _ASIDE, h.path, h.line))  # fmt: skip
        self._units: dict[str, dict[str, deltas.Unit]] = {}
        self._imports: dict[str, dict[str, tuple[str, str]]] = {}
        self._outside: dict[str, set[str]] = {}
        self._files: list[str] | None = None
        self._clis: Clis | None = None

    # ── files and modules ──

    def files(self) -> list[str]:
        from ananke.plexus.context import REV_TREE

        if self._files is None:
            tree = REV_TREE.get()
            listed = lookup._git(self.root, "ls-files", "--cached", "--others", "--exclude-standard")  # fmt: skip
            self._files = sorted(tree.blobs) if tree is not None else sorted(set(listed.splitlines()))  # fmt: skip
        return self._files

    def clis(self) -> Clis:
        if self._clis is None:
            self._clis = Clis(self.root, parser_files(self.root), self.imports)
        return self._clis

    def module(self, parts: list[str]) -> list[str]:
        if parts[-1] in ("__init__", "__main__") and len(parts) > 1:
            return [f for f in self.modules.get(parts[-1], []) if lookup.in_module(f, parts)]
        return [f for f in self.modules.get(parts[-1], []) if lookup.in_module(f, parts)]

    def units(self, rel: str) -> dict[str, deltas.Unit]:
        if rel not in self._units:
            tree = lookup._tree(self.root, rel) if rel.endswith((".py", ".pyi")) else None
            self._units[rel] = deltas.units(tree, rel) if tree is not None else {}
        return self._units[rel]

    def imports(self, rel: str) -> dict[str, tuple[str, str]]:
        """Local name → (file of the project, name in it; "" for the module itself)."""
        if rel in self._imports:
            return self._imports[rel]
        found: dict[str, tuple[str, str]] = {}
        outside: set[str] = set()
        self._imports[rel], self._outside[rel] = found, outside
        tree = lookup._tree(self.root, rel)
        for node in statements(tree) if tree is not None else ():
            if isinstance(node, ast.Import):
                for alias in node.names:
                    files = self.module(alias.name.split("."))
                    if files and alias.asname:
                        found[alias.asname] = (files[0], "")
                    elif not files:
                        outside.add(alias.asname or alias.name.split(".")[0])
            elif isinstance(node, ast.ImportFrom):
                base = (node.module or "").split(".") if node.module else []
                if node.level:
                    folder = rel.split("/")[: -node.level]
                    base = [*folder, *base]
                for alias in node.names:
                    name = alias.asname or alias.name
                    if whole := self.module([*base, alias.name]):
                        found[name] = (whole[0], "")
                    elif files := (self.module(base) if base else []):
                        found[name] = (files[0], alias.name)
                    else:
                        outside.add(name)
        return found

    def outside(self, rel: str) -> set[str]:
        self.imports(rel)
        return self._outside[rel]

    # ── names ──

    def in_file(self, rel: str, rest: list[str], depth: int = 0) -> _Hit | None:
        """``rest`` as a name of this module: defined in it, or imported into it."""
        units = self.units(rel)
        name = ".".join(rest)
        if name in units and name:
            unit = units[name]
            line = unit.node.lineno if hasattr(unit.node, "lineno") else unit.line
            return _Hit(rel, line, name, unit.kind)
        top = units.get("")
        for item in top.body if top else ():
            targets = item.targets if isinstance(item, ast.Assign) else [item.target] if isinstance(item, ast.AnnAssign) else []  # fmt: skip
            if any(isinstance(t, ast.Name) and t.id == rest[0] for t in targets):
                return _Hit(rel, item.lineno, rest[0], "constant" if len(rest) == 1 else "value")
        if rest[0] in units and len(rest) > 1 and units[rest[0]].kind == "class":
            return self.member(_Hit(rel, units[rest[0]].line, rest[0], "class"), rest[1:])[0]
        found = self.imports(rel).get(rest[0])
        if found and found != (rel, rest[0]) and depth < 4:
            names = ([found[1]] if found[1] else []) + rest[1:]
            return self.in_file(found[0], names, depth + 1) if names else _Hit(found[0], 1, "", "module")  # fmt: skip
        tree = lookup._tree(self.root, rel) if depth < 4 else None
        for item in tree.body if tree else ():
            if isinstance(item, ast.ImportFrom) and any(a.name == "*" for a in item.names):
                base = [*(rel.split("/")[: -item.level] if item.level else []), *(item.module or "").split(".")]  # fmt: skip
                for file in self.module([p for p in base if p]):
                    if file != rel and (hit := self.in_file(file, rest, depth + 1)):
                        return hit
        return None

    def bases(self, cls: _Hit) -> tuple[list[_Hit], str]:
        """The project classes ``cls`` is built on, itself first, and a base outside the project ("" for none)."""
        out: list[_Hit] = []
        todo, outside = [cls], ""
        while todo and len(out) < 30:
            cur = todo.pop(0)
            if cur in out:
                continue
            out.append(cur)
            unit = self.units(cur.path).get(cur.name)
            for base in unit.node.bases if unit and isinstance(unit.node, ast.ClassDef) else ():
                base = base.value if isinstance(base, ast.Subscript) else base
                name = pagecode.chain(base)
                hit = self.in_file(cur.path, name.split(".")) if name else None
                if hit is not None and hit.kind == "class":
                    todo.append(hit)
                elif name not in ("object", "Protocol", "Generic", "ABC", "abc.ABC"):
                    outside = outside or name or "an expression"
        return out, outside

    def member(self, cls: _Hit, rest: list[str]) -> tuple[_Hit | None, str]:
        """``rest`` as a method, field or attribute of a class or of what it is built on; else its outside base."""
        family, outside = self.bases(cls)
        for each in family:
            units = self.units(each.path)
            unit = units.get(f"{each.name}.{rest[0]}")
            if unit is not None:
                return _Hit(each.path, unit.node.lineno, unit.name, "method"), ""  # type: ignore[attr-defined]
            own = units.get(each.name)
            for node in ast.walk(own.node) if own else ():
                name = ""
                if isinstance(node, (ast.AnnAssign, ast.Assign)):
                    for target in node.targets if isinstance(node, ast.Assign) else [node.target]:
                        name = target.id if isinstance(target, ast.Name) and node in own.body else name  # type: ignore[union-attr]  # fmt: skip
                        if isinstance(target, ast.Attribute) and pagecode.chain(target.value) == "self":  # fmt: skip
                            name = target.attr if target.attr == rest[0] else name
                elif isinstance(node, ast.ClassDef):
                    name = node.name
                if name == rest[0]:
                    return _Hit(each.path, node.lineno, f"{each.name}.{name}", "field"), ""  # type: ignore[attr-defined]
        return None, outside

    def near(self, name: str) -> str:
        """The closest names the project has, for a name it has not."""
        short = name.rsplit(".", 1)[-1]
        close = difflib.get_close_matches(short, self.defs, 2, 0.82) if len(short) > 3 else []
        return "; close: " + ", ".join(f"{self.defs[c][0].name} ({self.defs[c][0].at})" for c in close) if close else ""  # fmt: skip


# ── one page ──


class _Page:
    def __init__(self, code: _Code, rel: str, text: str) -> None:
        self.code, self.rel = code, rel
        self.rows: list[Row] = []
        self.unread: dict[str, int] = {}
        self.words = len(text)
        spans, blocks = pagecode.read(text)
        self.spans, self.blocks = len(spans), len(blocks)
        for span in spans:
            self.span(span.text, span.line)
        for block in blocks:
            self.block(block)

    def add(self, text: str, line: int, how: str = "", at: str = "", note: str = "", name: str = "", *,
            word: str = "", shaped: bool = False) -> Row:  # fmt: skip
        row = Row(
            text, line, how, at, note, name, word or (text if not how else ""), shaped, [line]
        )
        self.rows.append(row)
        return row

    def hit(self, text: str, line: int, hit: _Hit, note: str = "", how: str = "found") -> None:
        test = "in the tests" if is_test_path(hit.path) else ""
        kind = hit.kind if hit.kind in ("module", "field") else ""
        self.add(text, line, how, hit.at, "; ".join(x for x in (note, kind, test) if x), hit.name)

    # ── spans ──

    def span(self, text: str, line: int) -> None:
        code = self.code
        bare = text.strip().rstrip(",;")
        if re.fullmatch(r"[\W\d_]*|[\d.,:]+\s*[a-zA-Z%]{0,3}", bare) or re.match(r"^\w+://", bare):
            self.add(text, line, "other", note="a number, a sign or an address")
            return
        if self.command(text, line) or self.path(bare, line):
            return
        if stated := pagecode.value(bare):
            self.value(text, line, *stated)
            return
        if columns := re.fullmatch(r"(\w+) \(((?:\w+, )*\w+)\)", bare):  # a table and its columns
            for word in (columns.group(1), *columns.group(2).split(", ")):
                self.name(word, line, word)
            return
        if found := pagecode.written(bare):
            self.call(text, line, found)
            return
        if pair := re.match(
            r"^\"?([A-Za-z_][\w.]*)\"?: ?(\S.*)$", bare
        ):  # `reason: too_hot`: a key, and what it holds
            key, held = pair.group(1), pair.group(2).strip("\"' ,")
            if not re.fullmatch(r"value|<.*>|\W*", held):
                self.name(key, line, key)
                if re.fullmatch(r"[A-Za-z][\w.-]*", held) and held not in _BUILTINS | {"none"}:
                    self.add(held, line, word=held)
                return
        clean = (
            bare.removesuffix("=").lstrip("@*").removesuffix("()").rstrip(":").removesuffix("[]")
        )
        clean = re.sub(r"\[[\w\s,.|\[\]\"']*\]$", "", clean) or clean
        if _IDENT.fullmatch(clean):
            self.name(text, line, clean)
            return
        if re.fullmatch(r"[\w.]+:[A-Za-z_][\w.]*", bare):  # module:name
            module, _, name = bare.partition(":")
            if code.module(module.split(".")):
                self.name(text, line, f"{module}.{name}")
                return
        options = _OPTION.findall(bare)
        if options and bare.startswith("-"):
            for option in options:
                self.option(option, line)
            return
        if re.match(r"^-{1,2}[A-Za-z]", bare):
            self.add(text, line, "cannot", note="a short option: not compared")
            return
        tree = pagecode.parse(re.sub(r"<[\w -]+>|…", "_", bare)) if re.search(r"[()\[\]._=|{}]| [<>] ", bare) else None  # fmt: skip
        code_like = " " not in bare or re.search(r"[()\[\]=|{}]| [<>] ", bare)
        if isinstance(tree, ast.Module) and code_like and self.python(tree, line, inline=True):
            return
        if options:
            self.add(text, line, "other", note="a command of another program")
            return
        self.phrase(text, line)

    def phrase(self, text: str, line: int) -> None:
        first = text.split(" ", 1)[0]
        if first in _TOOLS and (" " in text or first == text):
            self.add(text, line, "other", note="a command of another program")
        elif not re.search(r"[A-Za-z]{2}", re.sub(r"<[^<>]*>", "", text)) or re.match(
            r"^\$\w+$", text
        ):
            self.add(text, line, "other", note="a form with nothing fixed in it")
        elif re.search(r"[→≠⇒←]|://", text) or re.fullmatch(
            r"v?\d+(\.\d+)+[\w.+-]*|[\d.,xX]+", text
        ):
            self.add(text, line, "other", note="a note, an address or a version")
        elif re.match(r"^(?:[-?:#*+>] ?|\[\]|[{\[]+)", text) and not text.startswith("--"):
            self.add(text, line, "other", note="a sample, not a name")
        elif re.search(r"[A-Za-z]{2}", text):
            self.add(text, line, word=re.sub(r"<[\w .-]+>|…|\.\.\.", "{x}", text.strip()))
        else:
            self.add(text, line, "other", note="a sign")

    def option(self, option: str, line: int) -> None:
        places = self.code.clis().declared(option)
        if places:
            more = f"and {len(places) - 1} more" if len(places) > 1 else ""
            self.add(option, line, "found", places[0], more, option)
        elif option in ("--help", "--version"):
            self.add(option, line, "other", note="an option every command has")
        else:
            self.add(option, line, word=option)

    def command(self, text: str, line: int, said: str = "") -> bool:
        """A command line of the project's own program, or one that begins at a subcommand."""
        words = [w for w in (pagecode.split(text) or [[]])[0]]
        if not words or not re.match(r"^[\w./-]+$", words[0]):
            return False
        clis = self.code.clis()
        taken = clis.is_program(words)
        if taken:
            told = clis.tell(words, taken)
            program = " ".join(words[:taken])
            if not told:
                self.add(program, line, "found", note="a program of this project")
            self.told(told, line, program)
            return True
        found = clis.path(words) if len(words) > 1 and words[0] not in _TOOLS else None
        if found:
            self.told(found, line, "")
            return True
        return False

    def told(self, told: list[Told], line: int, program: str) -> None:
        path = program
        for each in told:
            label = f"{path} {each.word}".strip()
            if each.word.startswith("-"):
                how = {"missing": "option", "cannot": "cannot"}.get(each.how, each.how)
                if how == "option":  # a hand-written command line keeps its options as texts
                    self.add(label, line, word=each.word)
                    continue
            else:
                how, path = each.how, label
            self.add(label, line, how, each.at, each.note, each.word).command = True

    def path(self, text: str, line: int) -> bool:
        found = _PATH.match(text)
        if not found or (found.group(2) not in _FILES):
            return text.endswith("/") and bool(re.fullmatch(r"[\w./@*<>-]+", text)) and bool(self.add(text, line, "other", note="a folder"))  # fmt: skip
        path, suffix, inner = found.group(1), found.group(2), found.group(3) or ""
        if "/" not in path and suffix not in ("py", "md") and self.code.defs.get(suffix) and self.code.module([path.split(".")[0]]):  # fmt: skip
            return False
        want = path.lstrip("./")
        files = [f for f in self.code.files() if f == want or f.endswith("/" + want)]
        near = (self.rel.rpartition("/")[0] + "/" + want).lstrip("/")
        files = [f for f in files if f in (want, near)] or files
        if not files:
            same = [f for f in self.code.files() if f.endswith("/" + want.rsplit("/", 1)[-1]) or f == want.rsplit("/", 1)[-1]]  # fmt: skip
            if suffix not in ("py", "pyi") or "*" in path:
                self.add(text, line, "other", note="a file, not one of this repository")
            elif same and "/" in want:
                self.add(text, line, "elsewhere", same[0], "no file at that path")
            else:
                self.add(text, line, "missing", note=NO_FILE)
            return True
        if inner and not inner[0].isdigit() and suffix in ("py", "pyi"):
            hits = [h for f in files if (h := self.code.in_file(f, inner.split(".")))]
            if hits:
                self.hit(text, line, hits[0])
            else:
                self.elsewhere(text, line, inner, f"{files[0]} has no {inner}")
            return True
        self.add(text, line, "found" if suffix in ("py", "pyi") else "other", files[0], "a file of this repository")  # fmt: skip
        return True

    # ── names ──

    def elsewhere(self, text: str, line: int, name: str, why: str, owned: bool = False,
                  whole_text: str = "") -> None:  # fmt: skip
        """A name its module or class doesn't have: where it is, or that it is nowhere."""
        short = name.rsplit(".", 1)[-1]
        hits = [h for h in self.code.defs.get(short, []) if not is_test_path(h.path)]
        whole = [h for h in hits if h.name == name]
        hits = whole or ([h for h in hits if h.kind == "method"] if owned else hits)
        if hits:
            more = f", and {len(hits) - 1} more" if len(hits) > 1 else ""
            found = ("elsewhere", hits[0].at, f"{why}; {hits[0].name} is here{more}", hits[0].name)
            if whole_text:  # `kiln.heated` may be a text: an event, a key
                row = self.add(text, line, word=whole_text, shaped=True)
                row.instead, row.last = found, short if whole_text.count(".") == 1 else ""
            else:
                self.add(text, line, *found)
        else:
            row = self.add(text, line, word=whole_text or short, shaped=True)
            row.last = short if whole_text.count(".") == 1 else ""
            row.note = why

    def name(self, text: str, line: int, name: str, *, said: str = "") -> list[_Hit]:
        """One dotted or bare name. Returns what it is, for the call written with it."""
        code = self.code
        parts = name.split(".")
        called = "(" in text
        for cut in range(len(parts), 0, -1):
            files = code.module(parts[:cut])
            rest = parts[cut:]
            if not files or (cut == 1 and (parts[0] in code.classes or (not rest and parts[0] in code.defs))):  # fmt: skip
                continue
            if not rest:
                self.hit(text, line, _Hit(files[0], 1, name, "module"))
                return []
            hits = [h for f in files if (h := code.in_file(f, rest))]
            if hits:
                self.hit(text, line, hits[0])
                return hits
            if cut == 1:  # `kiln.heat()` may be a kiln, not the module
                members = [h for h in code.defs.get(rest[-1], []) if h.kind == "method" and not is_test_path(h.path)]  # fmt: skip
                hits = [_Hit(f, u.node.lineno, u.name, u.kind) for f in files for u in code.units(f).values() if u.short == rest[-1]]  # type: ignore[attr-defined]  # fmt: skip
                if hits:
                    self.hit(text, line, hits[0], "a member in that module")
                    return hits
                if members and all(h.kind == "method" for h in code.defs[rest[-1]]):
                    self.hit(text, line, members[0], f"{files[0]} has none: whose {rest[-1]} it is was not checked")  # fmt: skip
                    return members if len(members) == 1 else []
                if not called and not any(h.kind != "method" and not is_test_path(h.path) for h in code.defs.get(rest[-1], [])):  # fmt: skip
                    row = self.add(text, line, word=name, shaped=True)
                    row.last, row.note = rest[-1], f"{files[0]} has no {'.'.join(rest)}"
                    return []
            if any(rest[0] in code.outside(f) for f in files):
                self.add(
                    text, line, "other", files[0], f"{rest[0]} comes from outside this project"
                )
                return []
            if not called and not all(p.isidentifier() for p in rest):
                break
            self.elsewhere(text, line, ".".join(rest), f"{files[0]} has no {'.'.join(rest)}",
                           whole_text="" if called else name)  # fmt: skip
            return []
        if len(parts) > 1 and parts[0] in code.classes:
            owners = code.classes[parts[0]]
            outside = ""
            for owner in owners:
                hit, base = code.member(owner, parts[1:])
                outside = outside or base
                if hit is not None:
                    self.hit(text, line, hit, f"through {parts[0]}" if hit.name.split(".")[0] != parts[0] else "")  # fmt: skip
                    return [hit]
            if outside:
                self.add(text, line, "cannot", owners[0].at, f"not in {parts[0]}; its base {outside} is outside this project")  # fmt: skip
            else:
                self.elsewhere(text, line, name, f"class {parts[0]} has no {parts[1]}", owned=True)
            return []
        hits = code.defs.get(name, []) if len(parts) == 1 else []
        if hits:
            product = [h for h in hits if not is_test_path(h.path)] or hits
            self.hit(text, line, product[0], f"and {len(product) - 1} more of that name" if len(product) > 1 else "")  # fmt: skip
            return product
        own = parts[0] in _BUILTINS or (parts[0] in _STDLIB and (len(parts) > 1 or not called))
        if own and (parts[0] not in ("self", "cls") or len(parts) == 1):
            self.add(text, line, "other", note="Python's own")
            return []
        if len(parts) == 1 and name in _TOOLS and not called:
            self.add(text, line, "other", note="a command of another program")
            return []
        if len(parts) > 1 and (
            called or parts[0] in ("self", "cls")
        ):  # the owner is an object the page names itself
            hits = [h for h in code.defs.get(parts[-1], []) if h.kind == "method"]
            if hits:
                self.hit(text, line, hits[0], f"whose {parts[-1]} it is was not checked")
                return hits if len(hits) == 1 else []
            if parts[-1] in _BUILTIN_MEMBERS:
                self.add(text, line, "other", note="Python's own")
                return []
        shaped = called or len(parts) > 1 or "_" in name.strip("_") or bool(re.search(r"[a-z][A-Z]", name))  # fmt: skip
        row = self.add(text, line, word=parts[-1] if called else name, shaped=shaped)
        own = (
            re.search(r"[A-Z]", parts[0]) is None
        )  # `Kiln.vent` names a class: its last part alone says nothing
        row.last = parts[-1] if len(parts) > 1 and not called and own else ""
        return []

    # ── signatures and values ──

    def call(self, text: str, line: int, found: pagecode.Written, *, example: bool = False) -> None:
        before = len(self.rows)
        hits = self.name(text if "(" in text else f"{text}(", line, found.name)
        self.rows[before].text = text
        if found.empty or not hits or (found.partial and isinstance(found.node, ast.Call) and not found.node.args and not found.node.keywords):  # fmt: skip
            return
        row = self.rows[before]
        if is_test_path(hits[0].path):
            return
        instance = "." in found.name and found.name.split(".")[0] not in self.code.classes and not self.code.module(found.name.split(".")[:-1])  # fmt: skip
        example = example or instance
        results: list[tuple[str, str, _Hit]] = []
        for hit in hits[:12]:
            fn, bound, why = self.taken(hit)
            if fn is None:
                row.note = "; ".join(x for x in (row.note, why) if x)
                return
            results.append((self.compare(found, fn, bound, hit, example), _shown(hit, fn, bound), hit))  # fmt: skip
        given = {n.id for n in ast.walk(found.node) if isinstance(n, ast.Name)} | {n.arg for n in ast.walk(found.node) if isinstance(n, (ast.keyword, ast.arg))}  # fmt: skip
        results.sort(key=lambda r: -sum(bool(n and re.search(rf"\b{n}\b", r[1])) for n in given))
        fits = next((r for r in results if not r[0] or r[0].startswith("(")), None)
        if fits is None:
            differs, shown, hit = results[0]
            row.how, row.at, row.name = "signature", hit.at, hit.name
            row.note = f"the code: {shown} [{differs}]"
        elif fits[0]:
            row.at, row.note = fits[2].at, "; ".join(x for x in (row.note, fits[0][1:-1]) if x)

    def taken(self, hit: _Hit) -> tuple[ast.FunctionDef | ast.AsyncFunctionDef | None, bool, str]:
        """The definition whose parameters a call of ``hit`` gives, and whether its first one is given already."""
        code = self.code
        unit = code.units(hit.path).get(hit.name)
        if unit is None:
            return None, False, "its signature was not compared"
        if unit.fn is not None:
            marks = {pagecode.chain(d).rsplit(".", 1)[-1] for d in unit.fn.decorator_list}
            return unit.fn, unit.kind == "method" and "staticmethod" not in marks, ""
        family, outside = code.bases(_Hit(hit.path, unit.line, hit.name, "class"))
        for each in family:
            init = code.units(each.path).get(f"{each.name}.__init__")
            if init is not None and init.fn is not None:
                return init.fn, True, ""
        made = _fields_of([code.units(c.path).get(c.name) for c in reversed(family)], outside)
        return (made, False, "") if made is not None else (None, False, "its constructor was not compared")  # fmt: skip

    def compare(self, page: pagecode.Written, fn: ast.FunctionDef | ast.AsyncFunctionDef, bound: bool, hit: _Hit,
                example: bool) -> str:  # fmt: skip
        """Why the page's form differs from the code; "" when it doesn't; "(...)" for a remark only."""
        code = deltas.params(fn)
        if bound and code and code[0].index == 0:
            code = code[1:]
        node = page.node
        if isinstance(node, ast.Call) and any(isinstance(a, ast.Name) and a.id == "_" for a in node.args):  # fmt: skip
            return ""  # written with a placeholder
        wrote: list[tuple[str, ast.expr | None]] = []
        if isinstance(node, ast.Call):
            named_only = (
                bool(node.keywords) and not node.args and not example
            )  # `f(limit=3)` speaks of limit
            taken = {p.name for p in code}
            if named_only and not any(p.kind == "**" for p in code):
                strange = [k.arg for k in node.keywords if k.arg and k.arg not in taken]
                return f"no parameter {', '.join(strange)}" if strange else ""
            if named_only:
                return ""
            if not page.partial and (why := deltas.misfit(node, fn, bound)):
                return why
            if example or not page.stated:
                return ""
            wrote += [(ast.unparse(a).lstrip("*"), None) for a in node.args]
            wrote += [(k.arg, k.value) for k in node.keywords if k.arg]
        else:
            theirs = deltas.params(node)
            if theirs and theirs[0].name in ("self", "cls"):
                theirs = theirs[1:]
            args = node.args
            named = [*args.posonlyargs, *args.args]
            values = dict(zip([a.arg for a in named][len(named) - len(args.defaults):], args.defaults, strict=True))  # fmt: skip
            values.update({a.arg: d for a, d in zip(args.kwonlyargs, args.kw_defaults, strict=True) if d})  # fmt: skip
            wrote = [(p.name, values.get(p.name)) for p in theirs]
        out: list[str] = []
        by_name = {p.name: p for p in code}
        strange = [n for n, _ in wrote if n not in by_name]
        if any(p.kind == "**" for p in code) and isinstance(node, ast.Call):  # it takes any keyword
            strange = [n for n in strange if n not in {k.arg for k in node.keywords}]
        placed = (
            [ast.unparse(a).lstrip("*") for a in node.args] if isinstance(node, ast.Call) else []
        )
        if (
            placed and set(placed) <= set(strange) and len(strange) == len(placed)
        ):  # values of its own names
            return f"(the parameters are {', '.join(p.name for p in code[: len(placed)])})"
        if strange:
            out.append(f"no parameter {', '.join(strange)}")
        left = [p for p in code if p.name not in {n for n, _ in wrote}]
        needed = [p.name for p in left if p.default is None]
        if needed and not page.partial:
            out.append(f"the page leaves out {', '.join(needed)}")
        order = [n for n, _ in wrote if n in by_name and by_name[n].index is not None]
        if not strange and order != sorted(order, key=lambda n: by_name[n].index or 0) and not isinstance(node, ast.Call):  # fmt: skip
            out.append("in another order")
        for name, given in wrote:
            param = by_name.get(name)
            if given is None or param is None or (isinstance(given, ast.Constant) and given.value is Ellipsis):  # fmt: skip
                continue
            if param.default is None:
                out.append(f"{name} has no default")
            elif placed and isinstance(given, ast.Constant) and isinstance(given.value, bool):
                continue  # `retire(name, now=True)` sets a switch, it states no default
            elif param.default and not self.same(given, fn, name, hit.path):
                out.append(f"{name}={param.default}")
        if out:
            return "; ".join(out)
        optional = [p.name for p in left if p.default is not None and not p.kind.startswith("*")]
        states = not isinstance(node, ast.Call) or any(p.default and given is not None and deltas.one(given) == p.default
                                                       for n, given in wrote if (p := by_name.get(n)))  # fmt: skip
        if states and optional and not page.partial:  # it gives the defaults: it is the signature
            return f"the page leaves out {', '.join(optional[:6])}"
        return f"(the page leaves out {', '.join(optional[:6])})" if optional and not page.partial else ""  # fmt: skip

    def same(self, given: ast.expr, fn: ast.FunctionDef | ast.AsyncFunctionDef, name: str, rel: str) -> bool:  # fmt: skip
        args = fn.args
        named = [*args.posonlyargs, *args.args]
        values = dict(zip([a.arg for a in named][len(named) - len(args.defaults):], args.defaults, strict=True))  # fmt: skip
        values.update(
            {a.arg: d for a, d in zip(args.kwonlyargs, args.kw_defaults, strict=True) if d}
        )
        code = values.get(name)
        if code is None or ast.dump(given) == ast.dump(code):
            return True
        try:
            return bool(_value(given, None) == _value(code, (self.code, rel)))
        except ValueError:
            return isinstance(given, ast.Name) and not isinstance(code, ast.Constant)

    def value(self, text: str, line: int, name: str, stated: str) -> None:
        before = len(self.rows)
        hits = [h for h in self.name(text, line, name) if h.kind == "constant"]
        row = self.rows[before]
        if row.how == "":
            row.word, row.shaped = name.rsplit(".", 1)[-1], True
        if not hits or re.fullmatch(r"\W*|<.*>|\.\.\.|…", stated):
            return
        shown = ""
        for hit in hits:
            node = self.assigned(hit)
            how = _states(stated, node, (self.code, hit.path)) if node is not None else None
            if how:
                row.at = hit.at
                return
            code = deltas.one(node, 100) if node is not None else "a value that cannot be read"
            shown = shown or f"the code: {hit.name} = {code}"
            if how is None:
                row.how, row.at, row.note = "cannot", hit.at, f"{shown} (not a value to compare)"
                return
        row.how, row.at, row.note = "value", hits[0].at, shown

    def assigned(self, hit: _Hit) -> ast.expr | None:
        top = self.code.units(hit.path).get("")
        tree = lookup._tree(self.code.root, hit.path)
        for item in [*(top.body if top else ()), *(ast.walk(tree) if tree else ())]:
            if isinstance(item, (ast.Assign, ast.AnnAssign)) and item.lineno == hit.line:
                return item.value
        return None

    # ── blocks ──

    def block(self, block: pagecode.Block) -> None:
        if block.lang in pagecode.SHELL:
            self.shell(block)
            return
        if block.lang in pagecode.PYTHON or (not block.lang and _looks_python(block)):
            tree = pagecode.python_of(block)
            if tree is not None:
                self.python(tree, block.line, stated=not block.lang)
                return
            if block.lang:
                self.add(f"a {block.lang} block", block.line, "cannot", note="does not parse as Python: read for calls and values only")  # fmt: skip
        elif block.lang not in pagecode.PLAIN:
            self.unread[block.lang] = self.unread.get(block.lang, 0) + 1
            return
        for n, row in enumerate(block.lines):
            if self.code.clis().is_program((pagecode.split(re.sub(r"^\s*\$\s+", "", row)) or [[""]])[0]):  # fmt: skip
                self.command(re.sub(r"^\s*\$\s+", "", row), block.line + n)
                continue
            if stated := pagecode.value(row):
                self.value(row.strip(), block.line + n, *stated)
                continue
            for text in pagecode.calls_in(row):
                if (found := pagecode.written(text)) and (found.name.split(".")[-1] in self.code.defs or "_" in found.name or "." in found.name):  # fmt: skip
                    self.call(text, block.line + n, found)

    def shell(self, block: pagecode.Block) -> None:
        clis = self.code.clis()
        others: dict[str, int] = {}
        for n, words in pagecode.commands(block.lines):
            taken = clis.is_program(words)
            if taken:
                told = clis.tell(words, taken)
                program = " ".join(words[:taken])
                self.told(told, block.line + n, program)
                if not told:
                    self.add(program, block.line + n, "found", note="a program of this project")
            elif re.fullmatch(r"[\w./-]+", words[0]):
                others.setdefault(words[0], block.line + n)
        for word, line in others.items():
            self.add(word, line, "other", note="a command of another program")

    def python(self, tree: ast.Module, first: int, *, inline: bool = False, stated: bool = False) -> bool:  # fmt: skip
        """The names of a piece of Python; whether it had any."""
        before = len(self.rows)
        whole: dict[str, str] = {}  # local name → what the block imported or built it from
        bound: set[str] = set()
        made: set[str] = set()  # objects the block built: calling one calls no constructor
        nodes = [n for n in ast.walk(tree)]
        for node in nodes:
            line = first + getattr(node, "lineno", 1) - 1
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                self.imported(node, line, whole, bound)
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                bound.add(node.name)
                head = isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and all(isinstance(s, ast.Pass) or (isinstance(s, ast.Expr) and isinstance(s.value, ast.Constant)) for s in node.body)  # fmt: skip
                if head and node.name in self.code.defs and node in tree.body:
                    text = f"def {node.name}({ast.unparse(node.args)})"  # type: ignore[union-attr]
                    self.call(text, line, pagecode.Written(node.name, node))  # type: ignore[arg-type]
                if not isinstance(node, ast.ClassDef):
                    bound |= {a.arg for a in ast.walk(node.args) if isinstance(a, ast.arg)}
            elif isinstance(node, ast.Lambda):
                bound |= {a.arg for a in ast.walk(node.args) if isinstance(a, ast.arg)}
            elif isinstance(node, ast.ExceptHandler) and node.name:
                bound.add(node.name)
            elif isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store) and not inline:
                bound.add(node.id)
        for node in nodes:
            if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):  # fmt: skip
                target = node.targets[0].id
                built = pagecode.chain(node.value.func) if isinstance(node.value, ast.Call) else ""
                built = whole.get(built.split(".")[0], built.split(".")[0]) + "".join(f".{p}" for p in built.split(".")[1:])  # fmt: skip
                if built.split(".")[-1] in self.code.classes:
                    made.add(target)
                    whole.setdefault(target, built.split(".")[-1])
                if lookup.is_constant_name(target) and target in self.code.defs:
                    self.value(ast.unparse(node), first + node.lineno - 1, target, ast.unparse(node.value))  # fmt: skip
        inner = {id(n.value) for n in nodes if isinstance(n, ast.Attribute)} | {id(n.func) for n in nodes if isinstance(n, ast.Call)}  # fmt: skip
        said: set[str] = set()
        for node in sorted((n for n in nodes if hasattr(n, "lineno")), key=lambda n: (n.lineno, n.col_offset)):  # type: ignore[attr-defined]  # fmt: skip
            line = first + getattr(node, "lineno", 1) - 1
            call = node if isinstance(node, ast.Call) else None
            name = pagecode.chain(call.func) if call else "" if id(node) in inner else pagecode.chain(node)  # fmt: skip
            if name.split(".")[0] == "_":
                continue
            if not name or (isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store) and not inline):  # fmt: skip
                continue
            root, _, rest = name.partition(".")
            if root in made and not rest:
                continue
            if root in whole:
                name = whole[root] + (f".{rest}" if rest else "")
            elif root in bound:
                last = name.rsplit(".", 1)[-1]
                if not rest or last in _BUILTIN_MEMBERS or not call:
                    continue
            elif root in _BUILTINS and root not in ("self", "cls"):
                continue
            text = _cut(ast.unparse(node)) if call else name
            if text in said:
                continue
            said.add(text)
            if call:
                self.call(text, line, pagecode.Written(name, call), example=not (inline or stated))
            else:
                known = len(self.rows)
                self.name(text, line, name)
                if not inline and name.islower() and "." not in name and not self.rows[known].how:
                    self.rows[known].how, self.rows[known].note = "other", "a name the example leaves open"  # fmt: skip
        if inline and len(self.rows) == before:
            held = [
                n.value for n in nodes if isinstance(n, ast.Constant) and isinstance(n.value, str)
            ]
            for word in dict.fromkeys(w for w in held if re.fullmatch(r"[A-Za-z][\w.-]*", w)):
                self.add(word, first, word=word)
        return len(self.rows) > before

    def imported(self, node: ast.Import | ast.ImportFrom, line: int, whole: dict[str, str], bound: set[str]) -> None:  # fmt: skip
        for alias in node.names:
            dotted = alias.name if isinstance(node, ast.Import) else f"{node.module or ''}.{alias.name}".lstrip(".")  # fmt: skip
            local = alias.asname or (alias.name.split(".")[0] if isinstance(node, ast.Import) else alias.name)  # fmt: skip
            module = dotted if isinstance(node, ast.Import) else (node.module or "")
            top = module.split(".")
            known = self.code.module(top) or any(self.code.module(top[:n]) for n in range(len(top) - 1, 0, -1)) or self.package(top[0])  # fmt: skip
            if (top[0] in _STDLIB and not self.code.module(top)) or not known:
                bound.add(local)
                self.add(dotted, line, "other", note="a module from outside this project")
                continue
            whole[local] = dotted if alias.asname or isinstance(node, ast.ImportFrom) else local
            if not self.code.module(top) and alias.name != "*":
                row = self.add(dotted, line, "missing", note=f"no module {module}")
                hits = self.code.defs.get(alias.name, [])
                if hits:
                    row.how, row.at, row.note = "elsewhere", hits[0].at, f"no module {module}; {hits[0].name} is here"  # fmt: skip
            elif alias.name != "*":
                self.name(dotted, line, dotted)

    def package(self, top: str) -> bool:
        """Whether a folder of the project's Python files has this name (a package without ``__init__``)."""
        return any(f"/{top}/" in f"/{f}" for f in self.code.index.files)


def _looks_python(block: pagecode.Block) -> bool:
    return bool(re.search(r"^(?:>>> |import |from \w[\w.]* import |def |class |@\w)|^\w[\w.]*\(.*\)\s*(?:->.*|#.*)?$", block.text, re.M))  # fmt: skip


def _cut(text: str, limit: int = 90) -> str:
    text = " ".join(text.split())
    return text if len(text) <= limit else text[: limit - 3] + "..."


def _shown(hit: _Hit, fn: ast.FunctionDef | ast.AsyncFunctionDef, bound: bool) -> str:
    args = ast.unparse(fn.args)
    return _cut(f"{hit.name}({re.sub(r'^(?:self|cls)(?:, )?', '', args) if bound else args})", 200)


def _fields_of(classes: list[deltas.Unit | None], outside: str) -> ast.FunctionDef | None:
    """The constructor a dataclass, named tuple or model has from its fields; ``None`` where it cannot be told."""
    model = outside.rsplit(".", 1)[-1] in ("NamedTuple", "BaseModel")
    if outside and not model:
        return None
    fields: dict[str, str] = {}
    marked = model
    keyword_only = outside.endswith("BaseModel")
    for unit in classes:
        if unit is None or not isinstance(unit.node, ast.ClassDef):
            return None
        for mark in unit.node.decorator_list:
            func = mark.func if isinstance(mark, ast.Call) else mark
            if pagecode.chain(func).rsplit(".", 1)[-1] in ("dataclass", "define", "frozen"):
                marked = True
                keyword_only |= "kw_only=True" in ast.unparse(mark)
        for item in unit.node.body:
            if not isinstance(item, ast.AnnAssign) or not isinstance(item.target, ast.Name):
                continue
            if "ClassVar" in ast.unparse(item.annotation):
                continue
            default = ast.unparse(item.value) if item.value is not None else ""
            made = item.value if isinstance(item.value, ast.Call) else None
            if made and pagecode.chain(made.func).rsplit(".", 1)[-1] in ("field", "Field"):
                given = {k.arg: ast.unparse(k.value) for k in made.keywords}
                if given.get("init") == "False":
                    continue
                default = given.get("default", "...") if {"default", "default_factory"} & set(given) or made.args else ""  # fmt: skip
            fields[item.target.id] = default
    if not marked or any(not n.isidentifier() for n in fields):
        return None
    parts = [n + (f"={d}" if d else "") for n, d in fields.items()]
    if any(d for d in fields.values()) and not keyword_only:
        seen = False
        for part in fields.values():
            if seen and not part:
                keyword_only = True
            seen |= bool(part)
    tree = pagecode.parse(f"def f({'*, ' if keyword_only and parts else ''}{', '.join(parts)}): ...")  # fmt: skip
    first = tree.body[0] if isinstance(tree, ast.Module) and tree.body else None
    return first if isinstance(first, ast.FunctionDef) else None


def _value(node: ast.AST, names: tuple[_Code, str] | None, depth: int = 0) -> Any:
    """A literal, arithmetic of literals, or a constant of the same module that is one; ValueError otherwise."""
    if depth > 6:
        raise ValueError
    if isinstance(node, ast.BinOp):
        a, b = _value(node.left, names, depth + 1), _value(node.right, names, depth + 1)
        if isinstance(a, (int, float)) and isinstance(b, (int, float)):
            if isinstance(node.op, ast.Mult):
                return a * b
            if isinstance(node.op, ast.Add):
                return a + b
            if isinstance(node.op, ast.Sub):
                return a - b
            if isinstance(node.op, ast.Div) and b:
                return a / b
            if isinstance(node.op, (ast.Pow, ast.LShift)) and isinstance(b, int) and 0 <= b < 200 and abs(a) < 1e6:  # fmt: skip
                return a**b if isinstance(node.op, ast.Pow) else int(a) << b
        raise ValueError
    if isinstance(node, ast.Call) and pagecode.chain(node.func) in ("frozenset", "set", "tuple", "list", "Path") and len(node.args) == 1:  # fmt: skip
        inner = _value(node.args[0], names, depth + 1)
        return sorted(map(str, inner)) if isinstance(inner, (set, list, tuple)) else inner
    if isinstance(node, (ast.Name, ast.Attribute)) and names is not None:
        code, rel = names
        hit = code.in_file(rel, pagecode.chain(node).split(".")) if pagecode.chain(node) else None
        top = code.units(hit.path).get("") if hit is not None else None
        for item in top.body if top and hit else ():
            if isinstance(item, (ast.Assign, ast.AnnAssign)) and item.lineno == hit.line and item.value is not None:  # type: ignore[union-attr]  # fmt: skip
                return _value(item.value, (code, hit.path), depth + 1)  # type: ignore[union-attr]
        raise ValueError
    try:
        return ast.literal_eval(node)
    except (ValueError, TypeError, SyntaxError, MemoryError, RecursionError):
        raise ValueError from None


def _states(stated: str, node: ast.expr, names: tuple[_Code, str]) -> bool | None:
    """Whether a page's ``= value`` is what the code gives; ``None``: cannot tell."""
    tree = pagecode.parse(stated, "eval")
    page = tree.body if isinstance(tree, ast.Expression) else None
    if page is not None and ast.dump(page) == ast.dump(node):
        return True
    try:
        code = _value(node, names)
    except ValueError:
        return None
    if isinstance(code, str) and stated.strip("\"'") == code:
        return True
    if isinstance(code, (int, float)) and not isinstance(code, bool):
        number = re.match(r"^([\d_,]*\d(?:\.\d+)?)\s*([A-Za-z%]*)", stated)
        if number and number.end() == len(stated.rstrip(" .")):
            same = float(number.group(1).replace(",", "").replace("_", "")) == float(code)
            return same or (False if number.group(2) in ("", "s", "seconds", "rows", "lines", "tokens") else None)  # fmt: skip
    if page is None:
        return False if isinstance(code, (int, float)) and re.match(r"^\d", stated) else None
    if any(isinstance(n, ast.Constant) and n.value is Ellipsis for n in ast.walk(page)):
        return None
    try:
        wrote = _value(page, None)
    except ValueError:
        return None if not isinstance(page, ast.Name) else False if isinstance(code, str) else None
    if isinstance(code, (set, list, tuple)) and isinstance(wrote, (set, list, tuple)):
        return sorted(map(repr, code)) == sorted(map(repr, wrote))
    return bool(wrote == code)


# ── the words the graph has no definition of ──


def _texts(code: _Code, pages: list[_Page]) -> dict[str, _Seen]:
    """Each such word in the source: as a field, a parameter, a string, a name from outside. One search for all."""
    words = {w for p in pages for r in p.rows if not r.how for w in (r.word, r.last) if w}
    seen = {w: _Seen() for w in words}
    if not words:
        return seen
    asked = {p.rel for p in pages}
    names = {w for w in words if w.isidentifier()}
    phrases = sorted(words - names)
    pattern = re.compile(r"\w+")
    among = strings.Phrases(phrases)
    held: dict[str, dict[str, list[int]]] = {}
    for path, line, text in lookup.grep_any(code.root, sorted(words), ".", ":(exclude)*.md", ":(exclude)*.lock", names=True):  # fmt: skip
        if path in asked:
            continue
        on = (names & set(pattern.findall(text))) | among.held(text)
        for word in on:
            quoted = f'"{word}"' in text or f"'{word}'" in text
            if quoted and path.endswith(".py") and not is_test_path(path) and not text.lstrip().startswith("#"):  # fmt: skip
                seen[word].put("text", f"{path}:{line}")
            if path.endswith((".py", ".pyi")):
                held.setdefault(path, {}).setdefault(word, []).append(line)
            elif not is_test_path(path):
                seen[word].put("file", f"{path}:{line}")
    files = sorted(held, key=lambda f: (is_test_path(f), -len(held[f]), f))
    n = 0
    for rel in files:
        open_ = {w for w in held[rel] if not _settled(seen[w], w)}
        if not open_:
            continue
        if n >= MAX_READ:
            for word in open_:
                seen[word].unread += 1
            continue
        n += 1
        _collect(code, rel, open_, sorted({x for w in open_ for x in held[rel][w]}), seen)
    left = [w for w in phrases if ("{x}" in w or len(re.findall(r"[A-Za-z]{3,}", w)) > 1) and not ({"text", "part"} & set(seen[w].places))]  # fmt: skip
    searched = (
        strings.search_all(code.root, left, "contains", None, [], every_word=True) if left else {}
    )
    for word, found in searched.items():
        for row in found["rows"]:
            kind = "test" if row["test"] else "text"
            seen[word].put(kind, f"{row['path']}:{row['line']}", "" if not row["partial"] else "across run-time values")  # fmt: skip
        for at in found["docstrings"]:
            seen[word].put("doc", at)
        seen[word].unread += found["unread"]
    return seen


def _settled(seen: _Seen, word: str) -> bool:
    return bool({"field", "text"} & set(seen.places)) and ("field" in seen.places or not word.isidentifier() or "_" not in word)  # fmt: skip


def _collect(
    code: _Code, rel: str, words: set[str], lines: list[int], seen: dict[str, _Seen]
) -> None:
    test = is_test_path(rel)
    phrases = [w for w in words if not w.isidentifier()]
    for _, tree, where in lookup.trees_near(code.root, rel, lines):

        def put(word: str, kind: str, node: ast.AST, note: str = "", where: list[int] | None = where) -> None:  # fmt: skip
            line = getattr(node, "lineno", 1)
            line = where[line - 1] if where else line
            kind = "test" if test and kind != "doc" else kind
            seen[word].put(kind, f"{rel}:{line}", note)

        for node, symbol, cls, parent in lookup.walk_near(tree, lines if where is None else None):
            inside = f"in {symbol}" if symbol else ""
            if isinstance(node, ast.Name) and node.id in words:
                if isinstance(node.ctx, ast.Store):
                    field_ = isinstance(parent, (ast.AnnAssign, ast.Assign)) and (not symbol or symbol == cls)  # fmt: skip
                    put(node.id, "field" if field_ else "local", node, f"a field of {cls}" if field_ and cls else "a module-level name" if field_ else f"a local name {inside}")  # fmt: skip
                else:
                    put(node.id, "used", node)
            elif isinstance(node, ast.Attribute) and node.attr in words:
                own = isinstance(node.ctx, ast.Store)
                put(node.attr, "field" if own else "used", node, (f"an attribute of {cls}" if cls and pagecode.chain(node.value) == "self" else "an attribute set here") if own else "")  # fmt: skip
            elif isinstance(node, ast.arg) and node.arg in words:
                put(node.arg, "param", node, f"a parameter of {symbol or 'a lambda'}")  # fmt: skip
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and node.name in words:  # fmt: skip
                put(node.name, "field", node, f"a nested definition {inside}")  # fmt: skip
            elif isinstance(node, ast.keyword) and node.arg in words:
                put(str(node.arg), "used", node)
            elif isinstance(node, ast.alias):
                for name in {
                    node.asname,
                    node.name.split(".")[0],
                    node.name.split(".")[-1],
                } & words:
                    put(str(name), "outside" if name in code.outside(rel) else "gone", parent)
            elif isinstance(node, ast.Constant) and isinstance(node.value, str):
                if isinstance(parent, ast.Expr):
                    for word in words & set(re.findall(r"\w+", node.value)) | {p for p in phrases if p in node.value}:  # fmt: skip
                        put(word, "doc", node)
                    continue
                if node.value in words:
                    put(node.value, "text", node)
                for word in words & set(re.findall(r"\w+", node.value)) | {p for p in phrases if p in node.value}:  # fmt: skip
                    put(word, "part", node, "inside a longer text")


def _settle(code: _Code, row: Row, every: dict[str, _Seen]) -> None:
    """The class of a word from what the text search found."""
    seen = every[row.word]
    if row.last and not {"text", "part"} & set(
        seen.places
    ):  # `details.rule`: a key or a field, by its last part
        seen = every[row.last]
        known = next((k for k in ("field", "text", "param", "part") if k in seen.places), "")
        if known:
            row.how, row.at = "found" if known in ("field", "param") else "text", seen.places[known]
            row.note = f"{row.last} alone: whose it is was not checked"
            return
        if not seen.unread:
            row.how, row.note = "missing", (f"{row.note}; " if row.note else "") + f"no definition and no text; {row.last} is nowhere either"  # fmt: skip
            return
    places, notes = seen.places, seen.notes
    why = f"{row.note}; " if row.note else ""

    def say(how: str, kind: str = "", note: str = "") -> None:
        row.how, row.at = how, places.get(kind, "")
        row.note = why + note if note else row.note

    if row.instead and row.last and "text" in every[row.last].places and "text" not in places:
        row.how, row.at, row.note = "text", every[row.last].places["text"], f"{row.last} alone: whose it is was not checked"  # fmt: skip
        return
    if row.instead and not {"text", "part"} & set(places):
        row.how, row.at, row.note, row.name = row.instead
        return
    option = row.word.startswith("--")
    called = "(" in row.text
    if "field" in places:
        owner = "; whose it is was not checked" if "." in row.text and not why else ""
        say("found" if not why else "cannot", "field", notes["field"] + owner)
    elif "text" in places and not called:
        say("found" if option else "text", "text", "read by hand: no parser declares it" if option else notes["text"])  # fmt: skip
    elif "param" in places:
        say("found", "param", notes["param"])
    elif "part" in places and not called:
        say("cannot" if option else "text", "part", notes["part"])
    elif "/" in row.word and " " not in row.word and not {"test", "doc"} & set(places):
        say("other", "", "a path")
    elif seen.unread:
        say("cannot", "", f"{seen.unread} more files hold it (or its words) and were not read")
    elif "gone" in places and "outside" not in places:
        say("missing", "gone", "imported here, defined nowhere in this project")
    elif "outside" in places and not why:
        say("other", "outside", "a name from outside this project")
    elif "used" in places and "local" not in places:
        say("cannot" if why else "other", "used", "used, defined nowhere in this project")
    elif "local" in places:
        say("cannot", "local", notes["local"])
    elif "file" in places and (not called or places["file"].rpartition(":")[0].endswith(_CODE)):
        say("text" if not row.shaped else "cannot", "file", "not a Python file: text only")
    elif option:
        say("option", "test", "no parser of the project declares it" + (" (only in the tests)" if "test" in places else ""))  # fmt: skip
    elif "test" in places and re.search(r"[^\w.]", row.word):
        say("text", "test", "only in the tests: a sample?")
    elif "doc" in places and re.search(r"[^\w.]", row.word):
        say("text", "doc", "only in a docstring")
    elif "test" in places:
        say("missing" if called else "no_text", "test", "only in the tests")
    elif "doc" in places:
        say("missing" if row.shaped else "no_text", "doc", "only in a docstring")
    elif row.shaped:
        dotted = _IDENT.fullmatch(row.word) and "." in row.word
        say("missing", "", ("no definition" if called or why else "no definition and no text") + ("" if dotted else code.near(row.word)))  # fmt: skip
    else:
        say("no_text", "", "no name and no text of the project")


# ── the answer ──


def _merge(rows: Iterable[Row]) -> list[Row]:
    out: dict[tuple[str, str, str], Row] = {}
    for row in rows:
        kept = out.setdefault((row.text, row.how, row.at), row)
        if kept is not row and row.line not in kept.lines:
            kept.lines.append(row.line)
    return list(out.values())


def _since(code: _Code, pages: list[_Page], since: str, head: str | None) -> str:
    """Keep only the rows whose definition changed between ``since`` and the head."""
    from ananke.plexus.changed import _Change, _fields

    change = _Change(code.root, since, head)
    spans: dict[str, list[tuple[int, int, str]]] = {}
    fields: set[tuple[str, str]] = set()
    gone: dict[str, str] = {}
    for d in [*change.defs, *change.tests]:
        old = d.unit if d.status == "removed" else d.old
        if d.status in ("removed", "moved") and old is not None:
            gone[old.short] = f"{old.path}:{old.line}"
        if d.status == "removed":
            continue
        if d.unit.kind in ("module", "class"):
            before = None if d.status == "added" else d.old
            changed = _fields(before, d.unit)
            fields |= {(d.unit.path, n) for n in changed}
            gone.update({n: f"{d.unit.path}" for n, (_, now) in changed.items() if now is None})
            if d.unit.kind == "class":
                spans.setdefault(d.unit.path, []).append((d.unit.line, d.unit.node.lineno, d.status))  # type: ignore[attr-defined]  # fmt: skip
        else:
            spans.setdefault(d.unit.path, []).append((d.unit.line, d.unit.end, d.status))
    for page in pages:
        kept = []
        for row in page.rows:
            path, _, number = row.at.rpartition(":")
            line = int(number) if number.isdigit() else 0
            status = next((s for a, b, s in spans.get(path, ()) if a <= line <= b), "")
            short = row.name.rsplit(".", 1)[-1] or row.word.rsplit(".", 1)[-1]
            if not status and row.how != "other" and (path, short) in fields:
                status = "changed"
            if not status and row.how in LOOK and short in gone:
                status = f"removed, was {gone[short]}"
            if status and row.how not in ("other", "text"):
                row.note = "; ".join(x for x in (row.note, f"{status} since {since}") if x)
                kept.append(row)
        page.rows = kept
    return f"{change.base.label} and {change.head.label}"


def _listed(row: Row) -> bool:
    """Whether a default answer lists the row: a class that is mostly right, and of the names not found those written
    as a call, dotted, or as a subcommand (a bare word or a file name is a sample more often)."""
    if row.how != "missing":
        return row.how in LISTED
    if row.command or "(" in row.text:
        return True
    return _DOTTED.search(row.text) is not None and row.note != NO_FILE


def _left_out(rows: list[Row]) -> list[str]:
    """One line for each class a default answer does not list."""
    count: dict[str, int] = {}
    for row in rows:
        if row.how in LOOK and not _listed(row):
            label = BARE if row.how == "missing" else CLASSES[row.how]
            count[label] = count.get(label, 0) + 1
    return [f"{label}: {n} (--all-classes lists them)" for label, n in count.items()]


def _line(row: Row) -> str:
    at = f"  {row.at}" if row.at else ""
    where = ",".join(map(str, row.lines[:4])) + ("+" if len(row.lines) > 4 else "")
    return f"  {where} `{_cut(row.text)}`{at}" + (f"  {row.note}" if row.note else "")


def _counts(rows: list[Row]) -> str:
    count = {k: sum(r.how == k for r in rows) for k in CLASSES}
    return ", ".join(f"{CLASSES[k]} {n}" for k, n in count.items() if n) or "no code names"


def _body(rows_: list[Row], budget: int, again: str, limit: int | None = None) -> list[str]:
    """The rows to look at, by class, then what was found, within ``budget`` tokens."""
    from ananke.plexus.context import estimate_tokens

    lines: list[str] = []
    spent = 0
    left: dict[str, int] = {}
    for how in (*LOOK, "text", "found"):
        rows = [r for r in rows_ if r.how == how]
        if not rows or (limit is not None and how not in LOOK):
            continue
        if how in ("text", "found"):  # they agree: one line, by file
            files: dict[str, list[str]] = {}
            for row in rows:
                path, _, number = row.at.rpartition(":")
                files.setdefault(path, []).append(f"{_cut(row.text, 50)}:{number}" if path else _cut(row.text, 50))  # fmt: skip
            shown = [f"  {p + ': ' if p else ''}{', '.join(v)}" for p, v in files.items()]
        else:
            shown = [_line(r) for r in rows]
        head = f"{CLASSES[how]}:"
        kept = 0
        for text in shown:
            cost = estimate_tokens(text)
            if spent + cost > budget or (limit is not None and len(lines) >= limit):
                break
            if not kept:
                lines.append(head)
            lines.append(text)
            spent += cost
            kept += 1
        if kept < len(shown):
            left[CLASSES[how]] = len(shown) - kept
    if left:
        lines.append(f"  ... not shown: {', '.join(f'{k} {n}' for k, n in left.items())} ({again})")
    return lines


def _pages(code: _Code, folder: str) -> list[str]:
    inside = folder.rstrip("/")
    return [f for f in code.files() if f.endswith((".md", ".markdown")) and (inside in ("", ".") or f.startswith(inside + "/") or f == inside)]  # fmt: skip


def doc(root: Path, page: str, *, every: bool = False, since: str | None = None, head: str | None = None,
        budget: int | None = None, classes: bool = False) -> dict[str, Any]:  # fmt: skip
    """``context doc PAGE`` (or ``every`` page of a folder): see the module's text. ``since``: only the names whose
    definition changed between that commit and the head (``head``: the ``--rev`` in place, None for the working tree).
    ``classes``: list the rows of every class; with ``since`` they always are."""
    from ananke.plexus.context import ContextError, _inside, estimate_tokens, source_text
    from ananke.plexus.questions import _finish

    root = root.resolve()
    size = budget or (ALL_BUDGET if every else DEFAULT_BUDGET)
    if not MIN_BUDGET <= size <= MAX_BUDGET:
        raise ContextError("INVALID_REQUEST", f"budget must be {MIN_BUDGET} to {MAX_BUDGET}, not {size}")  # fmt: skip
    rel = "." if page in (".", "./") else _inside(root, page)
    token = lookup.KEPT_TREES.set({})
    try:
        code = _Code(root)
        rels = _pages(code, rel) if every else [rel]
        if every and not rels:
            raise ContextError("NOT_FOUND", f"no Markdown page in {page}")
        pages = []
        for each in rels[:MAX_PAGES]:
            try:
                pages.append(_Page(code, each, source_text(root, each)))
            except OSError as exc:
                hint = " (a folder: use --all)" if (root / each).is_dir() else ""
                raise ContextError("NOT_FOUND", f"no page {each}{hint}") from exc
        seen = _texts(code, pages)
        for made in pages:
            for row in made.rows:
                if not row.how:
                    _settle(code, row, seen)
        between = _since(code, pages, since, head) if since else ""
    finally:
        lookup.KEPT_TREES.reset(token)
    lines: list[str] = []
    flags = (f" --since {since}" if since else "") + (f" --rev {head}" if head else "")
    flags += " --all-classes" if classes else ""
    whole = classes or since is not None

    def shown(rows: list[Row]) -> list[Row]:  # the rows an answer lists
        return rows if whole else [r for r in rows if _listed(r)]

    def head_of(rows: list[Row]) -> str:
        return _counts(rows if whole else [r for r in rows if _listed(r) or r.how not in LOOK])

    for made in pages:
        made.rows = _merge(made.rows)
    total = [r for p in pages for r in p.rows]
    if every:
        lines.append(f"{len(pages)} pages in {rel}: {head_of(total)}")
        lines += [] if whole else _left_out(total)
        if len(rels) > MAX_PAGES:
            lines.append(f"cannot tell: {len(rels) - MAX_PAGES} more pages were not read")
    if since:
        lines.append(f"only names whose definition changed between {between}")
    order = sorted(pages, key=lambda p: (-sum(r.how in LOOK[:6] for r in shown(p.rows)), p.rel)) if every else pages  # fmt: skip
    spent, quiet = 0, 0
    for made in order:
        look = any(r.how in LOOK for r in shown(made.rows))
        if every and (not look or spent > size):
            quiet += 1
            continue
        lines.append(f"{made.rel}: {head_of(made.rows)}")
        again = f"ananke context doc {made.rel}{flags}" + ("" if every else f" --budget {min(MAX_BUDGET, size * 3)}")  # fmt: skip
        lines += (body := _body(shown(made.rows), max(100, size // 6) if every else size, again, 9 if every else None))  # fmt: skip
        spent += estimate_tokens("\n".join([*body, lines[-1]]))
        if not every and not whole:
            lines += _left_out(made.rows)
        if made.unread and not every:
            what = ", ".join(f"{n} {k}" for k, n in sorted(made.unread.items()))
            lines.append(f"blocks not read (no code names expected): {what}")
    if quiet:
        lines.append(f"{quiet} pages not shown: nothing to list, or past the budget (--json has every row)")  # fmt: skip
    if code.clis().files and len(code.clis().files) > 200:
        lines.append("cannot tell: more than 200 files write a parser; the rest were not read")
    lines.append("Code spans and code blocks only: nothing here says whether the prose is true.")
    rows = [{"page": p.rel, "line": r.line, "lines": r.lines, "text": r.text, "class": r.how, "at": r.at, "name": r.name,
             "note": r.note, "listed": _listed(r)} for p in pages for r in p.rows]  # fmt: skip
    counts = {k: sum(r.how == k for r in total) for k in CLASSES}
    return _finish(root, lines, [p.rel for p in pages],
                   {"found": bool(pages), "pages": [p.rel for p in pages], "counts": counts, "names": rows})  # fmt: skip
