"""The reading commands at another revision: ``--rev REV`` and ``--against B`` (graph-first.md §2.1).

A :class:`Tree` is one commit's files as git's object store holds them: listed with ``git ls-tree``, read with
``git cat-file --batch``, parsed in memory through the shared fragment cache (keyed by blob id, so a blob the
working tree has too is never parsed again) and joined into a graph and a facts index. While a question runs at a
revision, :data:`ananke.plexus.context.REV_TREE` holds the tree and the few places that read files, ``git grep``,
the graph and the facts answer from it. Nothing is checked out and nothing is written to the work tree or the
index; new fragments go to the shared cache in the git folder like any build's.
"""

from __future__ import annotations

import difflib
import os
import re
import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING, Any

from ananke.plexus.context import REV_TREE, ContextError

if TYPE_CHECKING:
    from ananke.plexus.graph.facts import FileFacts
    from ananke.plexus.graph.models import GraphSnapshot
    from ananke.plexus.graph.service import FileKind

AGAINST_COMMANDS = ("outline", "symbol", "callers")
_ROW = re.compile(r"^(\S+?):(\d+)\b(.*)$")  # path:line rest
_SPAN = re.compile(r"^(\d+)-(\d+) (.*)$")  # an outline row: start-end kind name
_BODY = re.compile(r"^(\S+?):(\d+)-(\d+) (\S+) (\S+)")  # a symbol heading


def _run(root: Path, args: list[str], data: bytes | None = None) -> bytes | None:
    try:
        done = subprocess.run(  # noqa: S603 - fixed argv; object names start with a commit id
            ["git", "-C", str(root), *args],  # noqa: S607 - git from PATH, like the rest of the harness
            input=data,
            capture_output=True,
            timeout=60,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return done.stdout if done.returncode == 0 else None


class Tree:
    """The files of one commit, read from the object store, with the graph and facts built from them on demand."""

    def __init__(self, root: Path, rev: str) -> None:
        from ananke.plexus.sides import commit_of

        self.root = root.resolve()
        self.rev = rev
        self.sha = commit_of(self.root, rev)
        self.short = self.sha[:12]
        self.parsed = 0  # files parsed for this tree (not found in the shared cache)
        self.notes: list[str] = []
        self.blobs: dict[str, str] = {}
        for entry in (_run(self.root, ["ls-tree", "-r", "-z", self.sha]) or b"").split(b"\0"):
            meta, tab, raw = entry.partition(b"\t")
            parts = meta.split(b" ")
            if (
                tab
                and len(parts) == 3
                and parts[1] == b"blob"
                and parts[0] in (b"100644", b"100755")
            ):
                self.blobs[os.fsdecode(raw)] = parts[2].decode("ascii", "replace")
        self._data: dict[str, bytes] = {}
        self._graph: GraphSnapshot | None = None
        self._facts: dict[str, FileFacts] = {}

    @property
    def label(self) -> str:
        return f"{self.rev} ({self.short})"

    def note(self, text: str) -> None:
        if text not in self.notes:
            self.notes.append(text)

    def read_many(self, rels: list[str]) -> None:
        """Read these files' bytes in one ``git cat-file --batch``."""
        wanted = sorted({r for r in rels if r in self.blobs and r not in self._data})
        if not wanted:
            return
        out = _run(
            self.root,
            ["cat-file", "--batch"],
            "".join(f"{self.blobs[r]}\n" for r in wanted).encode(),
        )
        at = 0
        for rel in wanted:
            if out is None or at >= len(out):
                return
            end = out.index(b"\n", at)
            head = out[at:end].split(b" ")
            if len(head) != 3 or not head[2].isdigit():
                at = end + 1
                continue
            size = int(head[2])
            self._data[rel] = out[end + 1 : end + 1 + size]
            at = end + 2 + size

    def read(self, rel: str) -> bytes | None:
        self.read_many([rel])
        return self._data.get(rel)

    def size(self, rel: str) -> int | None:
        data = self.read(rel)
        return None if data is None else len(data)

    def python_files(self) -> list[str]:
        """The Python files a build of this commit reads: as the working-tree walk, without hidden or skipped
        folders and virtual environments."""
        from ananke.plexus.graph.service import _SKIP_DIRS

        venvs = {r.rpartition("/")[0] for r in self.blobs if r.rpartition("/")[2] == "pyvenv.cfg"}
        out = []
        for rel in sorted(self.blobs):
            folders = rel.split("/")[:-1]
            if not rel.endswith(".py") or any(
                f.startswith(".") or f in _SKIP_DIRS for f in folders
            ):
                continue
            if any(v == "" or rel.startswith(v + "/") for v in venvs):
                continue
            out.append(rel)
        return out

    def graph(self) -> GraphSnapshot:
        if self._graph is None:
            self._graph = self._build()
        return self._graph

    def facts(self) -> dict[str, FileFacts]:
        self.graph()
        return self._facts

    def _build(self) -> GraphSnapshot:
        from ananke.plexus.graph import fragments as fr
        from ananke.plexus.graph.facts import FileFacts
        from ananke.plexus.graph.notebook_files import WrittenFiles
        from ananke.plexus.graph.service import FilePart, GraphSources, build_graph_from

        rels = self.python_files()
        cache, _ = fr.locate(self.root, create=True)
        store = fr._Store(cache, write=True, stats=fr.BuildStats())
        if cache is not None:
            store.open_pack([fr._head_pack(cache, self.sha), fr._latest_pack(cache)])
        kept: dict[str, fr.Fragment] = {}
        missing = []
        for rel in rels:
            found = store.load(rel, self.blobs[rel], "python", virtual=False)
            if found is None:
                missing.append(rel)
            else:
                kept[rel] = found
        self.read_many(missing)
        for rel in (
            missing
        ):  # not in the shared cache: parsed from the blob, and kept there for the next question
            data = self._data.get(rel)
            kept[rel] = store.parse(rel, "python", data, self.blobs[rel], None)
            self.parsed += 1
            if data is not None:
                store.save(kept[rel], virtual=False)

        def fetch(rel: str, _path: Path, _kind: FileKind, _virtual: str | None) -> FilePart:
            found = kept[rel]
            return FilePart(found.nodes, found.edges, found.references)

        sources = GraphSources(WrittenFiles(), {}, [self.root / r for r in rels], [], [], [])
        self._facts = {rel: kept[rel].facts or FileFacts(path=rel) for rel in rels}
        return build_graph_from(self.root, fetch, sources)

    def grep(self, args: tuple[str, ...]) -> str | None:
        """``git grep`` as the working-tree call asked for it, over this commit's tree, paths without the prefix."""
        opts: list[str] = []
        patterns: list[str] = []
        paths: list[str] = []
        rest = list(args)
        i = 0
        while i < len(rest):
            arg = rest[i]
            if arg == "--":
                tail = rest[i + 1 :]
                if not patterns and tail:
                    patterns.append(tail.pop(0))
                paths = tail
                break
            if arg == "-e" and i + 1 < len(rest):
                patterns.append(rest[i + 1])
                i += 2
                continue
            if arg != "--untracked":
                (opts if arg.startswith("-") else patterns if not patterns else paths).append(arg)
            i += 1
        argv = ["grep", *opts, *(x for p in patterns for x in ("-e", p)), self.sha, "--", *paths]
        out = _run(self.root, argv)
        if out is None:
            return None
        prefix = f"{self.sha}:"
        return "".join(
            line[len(prefix) :] if line.startswith(prefix) else line
            for line in out.decode("utf-8", "replace").splitlines(keepends=True)
        )


def at(root: Path, rev: str, run: Callable[[], dict[str, Any]]) -> dict[str, Any]:
    """``run()`` answered from ``rev``'s tree: the first line names the commit, a refusal says where it looked."""
    tree = Tree(root, rev)
    token = REV_TREE.set(tree)
    try:
        result = run()
    except ContextError as exc:
        raise ContextError(
            exc.code, f"{exc.message} (at {tree.label}, not the working tree)"
        ) from exc
    finally:
        REV_TREE.reset(token)
    head = f"at {tree.label}, not the working tree (Python files only at a revision):\n"
    tail = "".join(f"({n})\n" for n in tree.notes)
    return {
        **result,
        "rev": rev,
        "commit": tree.sha,
        "text": head + str(result.get("text", "")) + tail,
    }


def answer(root: Path, command: str, subject: str, rev: str | None, against: str | None,
           run: Callable[[str | None], dict[str, Any]], *, own_rev: bool = False) -> dict[str, Any]:  # fmt: skip
    """The CLI's and the tool server's entry. ``run(None)`` is the command on the working tree; at a revision it
    runs with that tree in place, or (``own_rev``: outline and symbol read a commit themselves) as ``run(rev)``."""
    if against is not None and command not in AGAINST_COMMANDS:
        raise ContextError(
            "INVALID_REQUEST", f"--against is taken by {', '.join(AGAINST_COMMANDS)} only"
        )

    def one(which: str | None) -> dict[str, Any]:
        if which is None or own_rev:
            return run(which)
        return at(root, which, lambda: run(None))

    return one(rev) if against is None else compare(root, command, subject, rev, against, one)


def _key(line: str, command: str) -> str | None:
    """What a row is, without its line numbers (which move between revisions); None for a heading."""
    if command == "outline":
        span = _SPAN.match(line)
        return span.group(3) if span else None
    row = _ROW.match(line)
    return f"{row.group(1)}{row.group(3)}" if row else None


def _rows(text: str, command: str) -> dict[str, str]:
    rows: dict[str, str] = {}
    for line in text.splitlines():
        key = _key(line, command)
        if key is not None:
            rows.setdefault(key, line)
    return rows


def _bodies(text: str) -> dict[str, tuple[str, list[str]]]:
    """A symbol answer's definitions: (path kind name) → (heading, source lines)."""
    out: dict[str, tuple[str, list[str]]] = {}
    current: list[str] | None = None
    for line in text.splitlines():
        head = _BODY.match(line)
        if head:
            current = []
            out[f"{head.group(1)} {head.group(4)} {head.group(5)}"] = (line, current)
        elif current is not None:
            current.append(line)
    return out


def compare(root: Path, command: str, subject: str, rev: str | None, against: str,
            run: Callable[[str | None], dict[str, Any]]) -> dict[str, Any]:  # fmt: skip
    """The rows only at ``rev``, only at ``against``, and at both (line numbers left out of the comparison)."""
    from ananke.plexus.sides import commit_of

    root = root.resolve()
    names = []
    answers = []
    for which in (rev, against):
        label = "the working tree" if which is None else f"{which} ({commit_of(root, which)[:12]})"
        names.append(label)
        try:
            answers.append(str(run(which).get("text", "")))
        except ContextError as exc:
            if exc.code not in ("NOT_FOUND", "NO_SYMBOLS"):
                raise
            answers.append("")
            names[-1] += f": {exc.message}"
    a_label = names[0].split(":", 1)[0]
    b_label = names[1].split(":", 1)[0]
    word = "in" if rev is None else "at"
    a_name = "the working tree" if rev is None else str(rev)
    lines = [f"{subject} {word} {a_label} against {b_label}:"]
    lines += [f"({n.split(': ', 1)[1]})" for n in names if ": " in n]
    if command == "symbol":
        a_defs, b_defs = _bodies(answers[0]), _bodies(answers[1])
        groups = [
            (f"only {word} {a_name}", [a_defs[k][0] for k in a_defs if k not in b_defs]),
            (f"only at {against}", [b_defs[k][0] for k in b_defs if k not in a_defs]),
        ]
        same = [
            a_defs[k][0] + "  same source"
            for k in a_defs
            if k in b_defs and a_defs[k][1] == b_defs[k][1]
        ]
        changed = []
        for k in (k for k in a_defs if k in b_defs and a_defs[k][1] != b_defs[k][1]):
            diff = list(difflib.unified_diff(b_defs[k][1], a_defs[k][1], lineterm="", n=1))[2:]
            changed += [f"{a_defs[k][0]}  differs (- {against}, + {a_name}):", *diff[:40]]
        groups.append(("in both", same + changed))
    else:
        a_rows, b_rows = _rows(answers[0], command), _rows(answers[1], command)
        groups = [
            (f"only {word} {a_name}", [v for k, v in a_rows.items() if k not in b_rows]),
            (f"only at {against}", [v for k, v in b_rows.items() if k not in a_rows]),
            ("in both", [v for k, v in a_rows.items() if k in b_rows]),
        ]
    for title, rows in groups:
        lines += [
            f"{title} ({sum(1 for r in rows if not r.startswith(('-', '+', ' ', '@')))}):",
            *rows,
        ]
    if any("... and " in t for t in answers):
        lines.append("(an answer was cut at its row limit: rows past it are not compared)")
    return {
        "command": command,
        "rev": rev,
        "against": against,
        "found": True,
        "text": "\n".join(lines) + "\n",
    }
