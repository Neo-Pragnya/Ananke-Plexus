"""The project's own command lines, read from its parsers (docs/reference/graph-first.md §2.1, ``doc``): programs, their
subcommands and the options each declares. ``argparse``, ``click`` and ``typer`` forms; nothing is run."""

from __future__ import annotations

import ast
import re
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ananke.plexus import lookup

_SPEC = "docs/reference/graph-first.md"

MAX_PARSER_FILES = 200
_MARKS = ("add_parser(", "add_argument(", "ArgumentParser(", ".command(", "Option(", ".option(", "add_typer(",
          "add_command(", "Typer(", ".group(")  # fmt: skip
_GROUPS = ("add_subparsers", "add_argument_group", "add_mutually_exclusive_group")
_PLAIN_DECORATORS = frozenset({"command", "group", "callback", "option", "argument", "pass_context", "pass_obj",
                               "version_option", "help_option", "password_option", "confirmation_option"})  # fmt: skip
EVERYWHERE = frozenset({"--help", "-h", "--install-completion", "--show-completion"})

Key = tuple[str, str, str]  # file, scope (a function's name, "" for the module), variable
_Fn = ast.FunctionDef | ast.AsyncFunctionDef


@dataclass
class _Node:
    options: dict[str, str] = field(default_factory=dict)  # "--name" → path:line
    children: dict[str, list[Key]] = field(default_factory=dict)
    links: list[Key] = field(default_factory=list)
    open: str = ""  # why its options cannot all be told
    at: str = ""
    root: bool = False
    typer: bool = False


@dataclass(frozen=True)
class Told:
    """What one word of a command line is: ``found``, ``missing``, ``elsewhere`` or ``cannot``."""

    word: str
    how: str
    at: str = ""
    note: str = ""


class Clis:
    """Every parser of the project's own (not test) Python files, read once."""

    def __init__(self, root: Path, files: list[str], imports: Any) -> None:
        self.root = root
        self.imports = imports  # (file) → {local name: (file of the project, name)}
        self.nodes: dict[Key, _Node] = {}
        self.files = files
        self.given: list[tuple[Key, Key]] = []  # a parser, and the parameter it is given to
        self.programs = _programs(root)
        read = [_File(self, rel, tree) for rel in files[:MAX_PARSER_FILES] if (tree := lookup._tree(root, rel))]  # fmt: skip
        for file in read:  # what a module names first: another file's functions add to it
            file.module()
        for file in read:
            file.functions()
        for key, param in self.given:
            if key in self.nodes:
                self.nodes[key].links.append(param)
        self._names: set[Key] = {k for n in self.nodes.values() for ks in n.children.values() for k in ks}  # fmt: skip

    def node(self, key: Key) -> _Node:
        return self.nodes.setdefault(key, _Node())

    def _whole(self, keys: list[Key]) -> list[_Node]:
        """These parsers with everything they are linked to (a helper given the parser, a parent)."""
        out, seen, todo = [], set(), list(keys)
        while todo:
            key = todo.pop()
            if key in seen or key not in self.nodes:
                continue
            seen.add(key)
            out.append(self.nodes[key])
            todo += self.nodes[key].links
        return out

    def declared(self, option: str) -> list[str]:
        """Where a parser of the project declares ``option``."""
        return sorted({n.options[option] for n in self.nodes.values() if option in n.options}, key=_place)  # fmt: skip

    def is_program(self, words: list[str]) -> int:
        """How many leading words name a program of the project (0: another program)."""
        skip = 0
        if words[:1] in (["uv"], ["poetry"], ["pdm"], ["hatch"]) and words[1:2] == ["run"]:
            skip = 2
        if words[skip : skip + 1] and words[skip].rsplit("/", 1)[-1] in self.programs:
            return skip + 1
        python = re.fullmatch(r"(?:.*/)?python[\d.]*", words[skip]) if words[skip:] else None
        if python and words[skip + 1 : skip + 2] == ["-m"] and len(words) > skip + 2:
            return skip + 3 if self._module_files(words[skip + 2]) else 0
        if python and words[skip + 1 : skip + 2] and words[skip + 1].endswith(".py"):
            return skip + 2 if self._script(words[skip + 1]) else 0
        return 0

    def _module_files(self, dotted: str) -> list[str]:
        parts = dotted.split(".")
        return [f for f in self.files if lookup.in_module(f, parts) or lookup.in_module(f, [*parts, "__main__"])]  # fmt: skip

    def _script(self, path: str) -> list[str]:
        path = path.removeprefix("./")
        return [f for f in self.files if f == path or f.endswith("/" + path)]

    def _roots(self, words: list[str], taken: int) -> list[Key]:
        roots = [k for k, n in self.nodes.items() if n.root and k not in self._names]
        name = words[taken - 1]
        entry = self.programs.get(name.rsplit("/", 1)[-1], "")
        files = (
            self._module_files(entry.partition(":")[0])
            if entry
            else self._script(name)
            if name.endswith(".py")
            else self._module_files(name)
        )
        return [k for k in roots if k[0] in files] or roots

    def tell(self, words: list[str], taken: int) -> list[Told]:
        """Each subcommand and option of a command line whose first ``taken`` words are the program."""
        return self._walk(self._roots(words, taken), words[taken:], bool(self._roots(words, taken)))

    def path(self, words: list[str]) -> list[Told] | None:
        """``context doc --all``: words that begin at a subcommand; ``None`` when the first one is none."""
        first = [k for n in self.nodes.values() for k in n.children.get(words[0], [])]
        if not first or len(words) < 2:
            return None
        told = self._walk(first, words[1:], True)
        known = [t for t in told if t.how != "missing" or t.word.startswith("-")]
        return [Told(words[0], "found", self._at(first)), *known] if known else None

    def _at(self, keys: list[Key]) -> str:
        return next((n.at for n in self._whole(keys) if n.at), "")

    def _walk(self, keys: list[Key], words: list[str], known: bool) -> list[Told]:
        out: list[Told] = []
        above = self._whole(keys)
        path: list[str] = []
        previous = ""
        for word in words:
            if word == "--":
                break
            if re.match(r"^--?[A-Za-z][\w-]*(=.*)?$", word):
                previous = word
                out.append(self._option(word.partition("=")[0], above, " ".join(path)))
                continue
            here = self._whole(keys)
            children = {name: ks for n in here for name, ks in n.children.items()}
            before, previous = previous, ""
            if word in children:
                keys = [k for n in here for k in n.children.get(word, [])]
                above += self._whole(keys)
                path.append(word)
                out.append(Told(word, "found", self._at(keys)))
            elif children and not before and re.fullmatch(r"[a-z][a-z0-9]*(?:[-_][a-z0-9]+)*", word):  # fmt: skip
                other = [k for n in self.nodes.values() for k in n.children.get(word, [])]
                open_ = next((n.open for n in here if n.open), "")
                if other and self._loose(word):
                    out.append(Told(word, "cannot", self._at(other), "added to a parser that could not be followed"))  # fmt: skip
                elif other:
                    out.append(Told(word, "elsewhere", self._at(other), f"a subcommand of another command, not of {' '.join(path) or 'the program'}"))  # fmt: skip
                elif open_:
                    out.append(Told(word, "cannot", "", open_))
                else:
                    out.append(Told(word, "missing", "", f"no such subcommand{' of ' + ' '.join(path) if path else ''}"))  # fmt: skip
                keys = other
                above += self._whole(other)
                if not other:
                    break
        return out if known or not out else [Told(t.word, "cannot", "", "no parser of this program is known") for t in out]  # fmt: skip

    def _loose(self, word: str) -> bool:
        """Whether ``word`` is added to a parameter that no call was seen to give a parser."""
        linked = {k for n in self.nodes.values() for k in n.links}
        holds = [k for k, n in self.nodes.items() if word in n.children]
        return any(k[1] and not k[2].startswith("@") and k not in linked and not self.nodes[k].root for k in holds)  # fmt: skip

    def _below(self, nodes: list[_Node]) -> list[tuple[str, _Node]]:
        out: list[tuple[str, _Node]] = []
        todo = [(name, k) for n in nodes for name, ks in n.children.items() for k in ks]
        seen = set()
        while todo:
            name, key = todo.pop()
            if key in seen:
                continue
            seen.add(key)
            for node in self._whole([key]):
                out.append((name, node))
                todo += [(f"{name} {n}", k) for n, ks in node.children.items() for k in ks]
        return out

    def _option(self, option: str, nodes: list[_Node], path: str) -> Told:
        if option in EVERYWHERE:
            return Told(option, "found", "", "every command has it")
        at = next((n.options[option] for n in nodes if option in n.options), "")
        if at:
            return Told(option, "found", at)
        if not option.startswith("--"):
            return Told(option, "cannot", "", "a short option: not compared")
        why = next((n.open for n in nodes if n.open), "")
        places = self.declared(option)
        below = self._below(nodes[-1:] if path else nodes)
        for name, node in below:
            if option in node.options:
                return Told(
                    option, "found", node.options[option], f"an option of its subcommand {name}"
                )
        if why:
            return Told(option, "cannot", places[0] if places else "", why)
        if places:
            return Told(option, "elsewhere", places[0], f"declared by another command, not by {path or 'the program'}")  # fmt: skip
        return Told(option, "missing", "", "no parser of the project declares it")


class _File:
    def __init__(self, clis: Clis, rel: str, tree: ast.Module) -> None:
        self.clis, self.rel, self.tree = clis, rel, tree
        self.imports: dict[str, tuple[str, str]] = clis.imports(rel)
        self.defs = {n.name: n for n in statements(tree) if isinstance(n, _Fn)}
        self.shared_names: dict[str, Key] = {}
        self.values = {t.id: item.value for item in tree.body if isinstance(item, ast.Assign)
                       for t in item.targets if isinstance(t, ast.Name)}  # fmt: skip

    def at(self, node: ast.AST) -> str:
        return f"{self.rel}:{getattr(node, 'lineno', 1)}"

    def module(self) -> None:
        for fn in self.defs.values():
            marks = [m.func if isinstance(m, ast.Call) else m for m in fn.decorator_list]
            if any(isinstance(m, ast.Attribute) and m.attr in ("command", "group") for m in marks):
                self.clis.node((self.rel, "", fn.name)).at = f"{self.rel}:{fn.lineno}"
        self.scope("", self.tree, [])
        self.shared_names = self.alias

    def functions(self) -> None:
        for name, fn in self.defs.items():
            self.scope(name, fn, [a.arg for a in (*fn.args.posonlyargs, *fn.args.args, *fn.args.kwonlyargs)])  # fmt: skip
            self.decorated(fn)

    # ── argparse, and how the others are put together ──

    def scope(self, name: str, top: ast.AST, params: list[str]) -> None:
        self.name, self.params = name, params
        self.alias: dict[str, Key] = {}
        self.done: dict[int, Key | None] = {}
        self.loops: dict[str, list[str]] = {}
        self.wanted: tuple[int, str] = (0, "")
        nodes = sorted(_own(top), key=_order)
        for node in nodes:
            if isinstance(node, ast.For):
                self.loop(node)
            elif isinstance(node, ast.Assign):
                if not name and isinstance(
                    node.targets[0], ast.Name
                ):  # known to other files by this name
                    self.wanted = (id(node.value), node.targets[0].id)
                key = self.key(node.value)
                for target in node.targets if key else ():
                    self.alias[ast.unparse(target)] = key  # type: ignore[assignment]
            elif isinstance(node, ast.Return) and node.value is not None and name:
                key = self.key(node.value)
                if key:
                    self.clis.node((self.rel, name, "return")).links.append(key)
            elif isinstance(node, ast.Call):
                self.key(node)

    def loop(self, node: ast.For) -> None:
        given = node.iter
        if isinstance(given, ast.Name):
            given = self.values.get(given.id, given)
        rows: list[ast.AST] = list(given.elts) if isinstance(given, (ast.Tuple, ast.List)) else []
        if isinstance(given, ast.Dict):
            rows = [k for k in given.keys if k is not None]
        targets = node.target.elts if isinstance(node.target, ast.Tuple) else [node.target]
        for n, target in enumerate(targets):
            cells = [r.elts[n] if isinstance(r, (ast.Tuple, ast.List)) and len(r.elts) > n else r for r in rows]  # fmt: skip
            texts = [t for c in cells if (t := _text(c))]
            if isinstance(target, ast.Name) and texts and len(texts) == len(rows):
                self.loops[target.id] = texts

    def key(self, node: ast.AST) -> Key | None:
        if isinstance(node, (ast.Name, ast.Attribute)):
            text = ast.unparse(node)
            if text in self.alias:
                return self.alias[text]
            if text in self.params:
                return (self.rel, self.name, text)
            if isinstance(node, ast.Name):
                if node.id in self.imports:
                    file, name = self.imports[node.id]
                    return (file, "", name) if file in self.clis.files else None
                if (self.rel, "", node.id) in self.clis.nodes:
                    return (self.rel, "", node.id)
            return self.shared_names.get(text)
        if not isinstance(node, ast.Call):
            return None
        if id(node) not in self.done:
            self.done[id(node)] = None
            self.done[id(node)] = self.call(node)
        return self.done[id(node)]

    def call(self, node: ast.Call) -> Key | None:
        clis = self.clis
        func = node.func
        attr = func.attr if isinstance(func, ast.Attribute) else func.id if isinstance(func, ast.Name) else ""  # fmt: skip
        named = (
            self.wanted[1] if self.wanted[0] == id(node) else f"@{node.lineno}:{node.col_offset}"
        )
        fresh: Key = (self.rel, self.name, named)
        if attr in ("ArgumentParser", "Typer"):
            made = clis.node(fresh)
            made.root, made.at, made.typer = True, self.at(node), attr == "Typer"
            for word in node.keywords:
                if word.arg == "parents" and isinstance(word.value, (ast.List, ast.Tuple)):
                    self.parents(made, word.value)
                if word.arg == "callback" and isinstance(word.value, ast.Name) and word.value.id in self.defs:  # fmt: skip
                    self.typer_options(made, self.defs[word.value.id])
            return fresh
        if (
            isinstance(func, ast.Call)
            and isinstance(func.func, ast.Attribute)
            and func.func.attr == "command"
        ):
            self.by_hand(node, func, func.func)
            return None
        if not isinstance(func, ast.Attribute) or attr not in (*_GROUPS, "add_parser", "add_argument", "add_typer", "add_command"):  # fmt: skip
            return self.passed(node, attr)
        base = self.key(func.value)
        if base is None:
            return None
        if attr in _GROUPS:
            return base
        if attr == "add_argument":
            for arg in node.args:
                text = _text(arg)
                if text.startswith("-"):
                    clis.node(base).options.setdefault(text, self.at(node))
                elif isinstance(arg, ast.Starred) or (not text and not isinstance(arg, ast.Constant)):  # fmt: skip
                    clis.node(base).open = f"an option is named at run time ({self.at(node)})"
            return None
        if attr == "add_parser":
            first = node.args[0] if node.args else None
            names = [_text(first)] if _text(first) else self.loops.get(first.id, []) if isinstance(first, ast.Name) else []  # fmt: skip
            made = clis.node(fresh)
            made.at = self.at(node)
            if not names:
                clis.node(base).open = f"a subcommand is named at run time ({self.at(node)})"
            for word in node.keywords:
                if word.arg == "parents" and isinstance(word.value, (ast.List, ast.Tuple)):
                    self.parents(made, word.value)
                if word.arg == "aliases" and isinstance(word.value, (ast.List, ast.Tuple)):
                    names = [*names, *(t for e in word.value.elts if (t := _text(e)))]
            for name in names:
                clis.node(base).children.setdefault(name, []).append(fresh)
            return fresh
        child = self.key(node.args[0]) if node.args else None
        if child is None and node.args and isinstance(node.args[0], ast.Name):
            child = self.function_key(node.args[0].id)
        name = next((_text(k.value) for k in node.keywords if k.arg == "name"), "") or (
            _text(node.args[1]) if len(node.args) > 1 else "")  # fmt: skip
        if child is None:
            clis.node(base).open = f"a command group cannot be read ({self.at(node)})"
        elif name:
            clis.node(base).children.setdefault(name, []).append(child)
        elif attr == "add_typer":
            clis.node(base).links.append(child)
        else:
            clis.node(base).children.setdefault(child[2].replace("_", "-"), []).append(child)
        return None

    def by_hand(self, node: ast.Call, mark: ast.Call, func: ast.Attribute) -> None:
        """``app.command("name")(function)``."""
        base = self.key(func.value)
        own = self.function_key(node.args[0].id) if node.args and isinstance(node.args[0], ast.Name) else None  # fmt: skip
        if base is None or own is None:
            return
        fn = self.defs.get(own[2]) if own[0] == self.rel else _function(self.clis.root, own)
        made = self.clis.node(own)
        made.at = f"{own[0]}:{fn.lineno}" if fn else self.at(node)
        name = _text(mark.args[0]) if mark.args else own[2].lower().replace("_", "-")
        self.clis.node(base).children.setdefault(name, []).append(own)
        if fn is not None and own[0] == self.rel:
            self.typer_options(made, fn)
        elif fn is None or own[0] != self.rel:
            made.open = "its function stands in another file"

    def parents(self, made: _Node, given: ast.List | ast.Tuple) -> None:
        for item in given.elts:
            key = self.key(item)
            if key:
                made.links.append(key)
            else:
                made.open = "a parent parser cannot be read"

    def function_key(self, name: str) -> Key | None:
        if name in self.defs:
            return (self.rel, "", name)
        found = self.imports.get(name)
        return (found[0], "", found[1]) if found and found[0] in self.clis.files else None

    def passed(self, node: ast.Call, attr: str) -> Key | None:
        """A parser given to a function of the project: what that function adds belongs to the parser."""
        target = self.function_key(attr) if isinstance(node.func, ast.Name) else None
        if isinstance(node.func, ast.Attribute) and isinstance(node.func.value, ast.Name):
            module = self.imports.get(node.func.value.id)
            if module and not module[1]:
                target = (module[0], "", attr)
        given = [(n, "", a) for n, a in enumerate(node.args)] + [(-1, k.arg or "", k.value) for k in node.keywords]  # fmt: skip
        held = [(n, w, key) for n, w, a in given if isinstance(a, (ast.Name, ast.Attribute, ast.Call)) and (key := self.key(a))]  # fmt: skip
        if target is None:
            for _, _, key in held if attr not in ("print", "len", "id", "append", "CliRunner", "invoke") else ():  # fmt: skip
                if isinstance(node.func, ast.Name) and key in self.clis.nodes and not self.clis.nodes[key].typer:  # fmt: skip
                    self.clis.nodes[key].open = f"the parser is given to {attr} ({self.at(node)})"
            return None
        fn = self.defs.get(target[2]) if target[0] == self.rel else _function(self.clis.root, target)  # fmt: skip
        names = [a.arg for a in (*fn.args.posonlyargs, *fn.args.args)] if fn else []
        for n, word, key in held:
            param = word or (names[n] if 0 <= n < len(names) else "")
            if param:
                self.clis.given.append((key, (target[0], target[2], param)))
        return (target[0], target[2], "return") if fn and any(isinstance(s, ast.Return) and s.value for s in _own(fn)) else None  # fmt: skip

    # ── click and typer ──

    def decorated(self, fn: _Fn) -> None:
        clis = self.clis
        own: Key = (self.rel, "", fn.name)
        kind = ""
        self.name, self.params, self.alias, self.done = "", [], {}, {}
        self.wanted = (0, "")
        for mark in fn.decorator_list:
            call = mark if isinstance(mark, ast.Call) else None
            func = call.func if call else mark
            if not isinstance(func, ast.Attribute) or func.attr not in ("command", "group", "callback"):  # fmt: skip
                continue
            base = self.key(func.value)
            node = clis.node(own)
            node.at = node.at or f"{self.rel}:{fn.lineno}"
            kind = "typer" if base in clis.nodes and base and clis.nodes[base].typer else kind or "click"  # fmt: skip
            if base is None or base not in clis.nodes:
                if isinstance(func.value, ast.Name) and func.value.id == "click":
                    node.root = True
                continue
            if func.attr == "callback":
                clis.nodes[base].links.append(own)
                continue
            texts = [_text(a) for a in call.args[:1]] + [_text(k.value) for k in call.keywords if k.arg == "name"] if call else []  # fmt: skip
            name = next((t for t in texts if t), "") or fn.name.lower().replace("_", "-")
            clis.nodes[base].children.setdefault(name, []).append(own)
        if not kind:
            return
        node = clis.node(own)
        if kind == "typer":
            self.typer_options(node, fn)
            return
        for mark in fn.decorator_list:
            call = mark if isinstance(mark, ast.Call) else None
            func = call.func if call else mark
            last = func.attr if isinstance(func, ast.Attribute) else func.id if isinstance(func, ast.Name) else ""  # fmt: skip
            if last == "option" and call:
                self.names(node, call, "")
            elif last not in _PLAIN_DECORATORS:
                node.open = f"options may come from the decorator {last} ({self.at(mark)})"

    def typer_options(self, node: _Node, fn: _Fn) -> None:
        args = [*fn.args.posonlyargs, *fn.args.args]
        given: list[ast.expr | None] = [None] * (len(args) - len(fn.args.defaults)) + list(fn.args.defaults)  # fmt: skip
        for arg, default in [*zip(args, given, strict=True), *zip(fn.args.kwonlyargs, fn.args.kw_defaults, strict=True)]:  # fmt: skip
            marks = [n for n in ast.walk(arg.annotation) if isinstance(n, ast.Call)] if arg.annotation else []  # fmt: skip
            made: ast.AST | None = self.shared(default)
            calls = [c for c in (*marks, made) if isinstance(c, ast.Call)]
            option = next((c for c in calls if _last(c.func) == "Option"), None)
            if option is not None:
                self.names(node, option, arg.arg)
            elif default is not None and not any(_last(c.func) == "Argument" for c in calls):
                if isinstance(made, ast.Name):
                    node.open = f"{arg.arg} has a default that cannot be read ({self.at(arg)})"
                self.implied(node, arg)

    def shared(self, node: ast.expr | None) -> ast.expr | None:
        """An option kept in a module-level name, here or in the module it is imported from."""
        if not isinstance(node, ast.Name):
            return node
        if node.id in self.values:
            return self.values[node.id]
        found = self.imports.get(node.id)
        tree = lookup._tree(self.clis.root, found[0]) if found else None
        for item in tree.body if tree and found else ():
            if isinstance(item, ast.Assign) and any(isinstance(t, ast.Name) and t.id == found[1] for t in item.targets):  # type: ignore[index]  # fmt: skip
                return item.value
        return node

    def names(self, node: _Node, call: ast.Call, param: str) -> None:
        texts = [t for a in call.args if (t := _text(a)).startswith("-")]
        for text in texts:
            for one in re.split(r"[/\s,]+", text):
                node.options.setdefault(one, self.at(call))
        if not texts and param:
            node.options.setdefault(f"--{param.replace('_', '-')}", self.at(call))
            node.options.setdefault(f"--no-{param.replace('_', '-')}", self.at(call))

    def implied(self, node: _Node, arg: ast.arg) -> None:
        node.options.setdefault(f"--{arg.arg.replace('_', '-')}", self.at(arg))
        node.options.setdefault(f"--no-{arg.arg.replace('_', '-')}", self.at(arg))


def statements(tree: ast.AST) -> Iterator[ast.stmt]:
    """Every statement at any depth, expressions not entered."""
    todo: list[ast.AST] = [tree]
    while todo:
        node = todo.pop()
        for part in ("body", "orelse", "finalbody", "handlers", "cases"):
            for item in getattr(node, part, ()):
                if isinstance(item, ast.stmt):
                    yield item
                todo.append(item)


def _own(top: ast.AST) -> Iterator[ast.AST]:
    """The nodes of a scope with a line, without those of the functions in it (a class body belongs to its scope)."""
    todo = list(ast.iter_child_nodes(top))
    while todo:
        node = todo.pop()
        if isinstance(node, _Fn):
            continue
        if hasattr(node, "lineno"):
            yield node
        todo += ast.iter_child_nodes(node)


def _order(node: ast.AST) -> tuple[int, int, bool]:
    return getattr(node, "lineno", 0), getattr(node, "col_offset", 0), not isinstance(node, ast.For)


def _text(node: ast.AST | None) -> str:
    return node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) else ""


def _last(node: ast.AST) -> str:
    return node.attr if isinstance(node, ast.Attribute) else node.id if isinstance(node, ast.Name) else ""  # fmt: skip


def _place(at: str) -> tuple[str, int]:
    path, _, line = at.rpartition(":")
    return path, int(line) if line.isdigit() else 0


def _function(root: Path, key: Key) -> _Fn | None:
    tree = lookup._tree(root, key[0])
    return next((n for n in statements(tree) if isinstance(n, _Fn) and n.name == key[2]), None) if tree else None  # fmt: skip


def parser_files(root: Path) -> list[str]:
    """The Python files that write a parser, tests left out."""
    from ananke.plexus.graph.facts import is_test_path

    marks = [x for m in _MARKS for x in ("-e", m)]
    listed = lookup._git(root, "grep", "-l", "-F", "-I", "--untracked", *marks, "--", "*.py", ":(exclude).ananke")  # fmt: skip
    return [p for p in listed.splitlines() if p.endswith(".py") and not is_test_path(p)]


def _programs(root: Path) -> dict[str, str]:
    """Console scripts of every ``pyproject.toml``: name → ``module:function``."""
    import tomllib

    from ananke.plexus.context import source_text

    out: dict[str, str] = {}
    listed = lookup._git(root, "grep", "-l", "-F", "-I", "--untracked", "-e", "scripts", "--", "pyproject.toml", "*/pyproject.toml")  # fmt: skip
    for rel in listed.splitlines():
        try:
            project = tomllib.loads(source_text(root, rel)).get("project", {})
        except (OSError, ValueError):
            continue
        scripts = project.get("scripts", {}) if isinstance(project, dict) else {}
        out.update({str(k): str(v) for k, v in scripts.items()} if isinstance(scripts, dict) else {})  # fmt: skip
    return out
