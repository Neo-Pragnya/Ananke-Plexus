"""Shell command classification for the guard (docs/reference/graph-first.md §3.1, steps 3-6). Standard library only.

Recognises common read and search forms; it is not a sandbox (a determined script is not parsed, §4).

The first command of a ``&&``/``;``/newline chain or pipeline that matters decides. A leading ``cd DIR`` (and
``git -C DIR``) is honoured: the path in the result is joined onto ``DIR``, so the guard finds the repository from the
target and not only from the session's folder. A ``cd`` to something that is not a plain path (``$VAR``, ``-``)
makes the command ``other``: the guard does not guess.
"""

from __future__ import annotations

import posixpath
import re
import shlex
from dataclasses import dataclass

_SPEC = "docs/reference/graph-first.md"

MAX_QUESTION_CHARS = 400  # the same limit as ananke.plexus.usage.MAX_QUESTION_CHARS

GRAPH_COMMANDS = frozenset(
    {
        "outline",
        "symbol",
        "callers",
        "literal",
        "constant",
        "table",
        "config",
        "tests",
        "ask",
        "map",
    }
)
_READERS = frozenset({"cat", "less", "more", "bat", "batcat"})
_RANGED_AFTER = frozenset({"head", "tail"})
_SEARCHERS = frozenset({"grep", "egrep", "fgrep", "rg", "ag", "ack"})
_WRAPPERS = frozenset({"env", "command", "time", "nohup", "nice", "builtin", "exec"})
_PUNCTUATION = ";&|<>()\n"
_PIPES = frozenset({"|", "|&"})
_REDIRECTS = frozenset({">", ">>", "<", "<<", "<<<", ">&", "&>", "&>>", "<&", ">|", "<>", "<<-"})
_WRITE_REDIRECTS = frozenset({">", ">>", "&>", "&>>", ">|"})
# Options that take a value, per searcher (short letters, long names). Everything else is a flag.
_GREP_ARGS = (
    "efmABCdD",
    {
        "--regexp", "--file", "--max-count", "--after-context", "--before-context", "--context",
        "--devices", "--directories", "--label", "--binary-files",
    },
)  # fmt: skip
_RG_ARGS = (
    "efgtTmABCMjdE",
    {
        "--regexp", "--file", "--glob", "--iglob", "--type", "--type-not", "--max-count",
        "--after-context", "--before-context", "--context", "--max-columns", "--threads", "--max-depth",
        "--replace", "--encoding", "--sort", "--sortr", "--type-add", "--pre", "--pre-glob", "--ignore-file",
        "--max-filesize", "--context-separator", "--colors", "--path-separator", "--field-match-separator",
        "--engine",
    },
)  # fmt: skip
_AG_ARGS = (
    "ABCGgmp",
    {
        "--ignore", "--ignore-dir", "--file-search-regex", "--max-count", "--depth", "--after", "--before",
        "--context", "--pager", "--path-to-ignore",
    },
)  # fmt: skip
_GIT_GREP_ARGS = (
    "efmABCO",
    {
        "--max-depth", "--max-count", "--after-context", "--before-context", "--context",
        "--open-files-in-pager", "--threads",
    },
)  # fmt: skip
_ANANKE_VALUED = frozenset(
    {
        "--project", "--target", "--ran", "--wanted", "--fallback", "--expect", "--path", "--budget",
        "--seed", "--depth", "-o", "--out", "--by", "--since", "--top",
    }
)  # fmt: skip
_HEREDOC = re.compile(r"<<-?\s*(['\"]?)([A-Za-z_][A-Za-z0-9_]*)\1")
_PATCH_FILE = re.compile(r"^\*\*\* (?:Update|Add|Delete) File: (.+?)\s*$", re.MULTILINE)
_SED_RANGE = re.compile(r"^(\d+|\$)(,\s*(\d+|\$))?p$")
_NR = re.compile(r"\bF?NR\b")
_ASSIGNMENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*=.*")


@dataclass(frozen=True)
class ShellAction:
    """What a shell command line does, as far as the guard cares."""

    action: str  # a guard.core.ACTIONS value: read, ranged_read, search, edit, graph, miss, other
    path: str | None = (
        None  # file read or edited, folder searched, or the project of an ananke command
    )
    pattern: str | None = None  # search pattern, when exactly one is given
    graph_command: str | None = None  # "outline", "symbol", ... for ``ananke context ...``
    target: str | None = None  # ``--target`` of ``ananke context miss``
    more_paths: tuple[str, ...] = ()  # a search's other folders or files, after ``path``
    span: int | None = None  # for a ranged read: how many lines it asks for, when the command says


_OTHER = ShellAction("other")


def patch_paths(command: str) -> list[str]:
    """Files named by an ``apply_patch`` envelope (``*** Update File: P`` ...), in order, without repeats."""
    seen: list[str] = []
    for found in _PATCH_FILE.findall(command):
        if found not in seen:
            seen.append(found)
    return seen


def classify(command: str) -> ShellAction:
    """Classify one shell command line (the first command of a pipeline or ``&&`` chain that matters)."""
    if not command or not command.strip():
        return _OTHER
    if command.lstrip().startswith("apply_patch"):
        paths = patch_paths(command)
        return ShellAction("edit", path=paths[0]) if paths else _OTHER
    try:
        tokens = _tokens(_drop_heredoc_bodies(command))
    except ValueError:
        return _OTHER  # unbalanced quotes: not a command this can read
    base: str | None = None
    segments = _segments(tokens)
    for index, (raw_words, piped_into) in enumerate(segments):
        words = _strip_prefix(raw_words)
        if not words:
            continue
        if words[0] in ("cd", "pushd"):
            if len(words) < 2 or words[1] == "-" or not _plain(words[1]):
                return _OTHER  # cd to something we would only guess at
            base = _join(base, _expand(words[1]))
            continue
        nxt = (
            _strip_prefix(segments[index + 1][0])
            if piped_into and index + 1 < len(segments)
            else None
        )
        found = _classify_words(words, base, nxt)
        if found.action != "other":
            return found
    return _OTHER


# ── tokens and segments ─────────────────────────────────────────────────────────────────────────


def _drop_heredoc_bodies(command: str) -> str:
    """Remove the bodies of here-documents, which are data, not commands."""
    out: list[str] = []
    waiting: str | None = None
    for line in command.split("\n"):
        if waiting is not None:
            if line.strip() == waiting:
                waiting = None
            continue
        out.append(line)
        found = _HEREDOC.search(line)
        if found:
            waiting = found.group(2)
    return "\n".join(out)


def _tokens(command: str) -> list[str]:
    lexer = shlex.shlex(command, posix=True, punctuation_chars=_PUNCTUATION)
    lexer.whitespace = " \t\r"
    lexer.whitespace_split = True
    lexer.commenters = ""
    return list(lexer)


def _segments(tokens: list[str]) -> list[tuple[list[str], bool]]:
    """Split into simple commands, each with whether it pipes into the next. Redirections stay in the words."""
    segments: list[tuple[list[str], bool]] = []
    current: list[str] = []
    for token in tokens:
        if token and all(ch in _PUNCTUATION for ch in token) and token not in _REDIRECTS:
            segments.append((current, token in _PIPES))
            current = []
            continue
        current.append(token)
    segments.append((current, False))
    return [(words, piped) for words, piped in segments if words]


def _strip_prefix(words: list[str]) -> list[str]:
    """Drop ``VAR=value`` assignments and wrappers such as ``env`` or ``time``."""
    i = 0
    while i < len(words) and (_ASSIGNMENT.fullmatch(words[i]) or words[i] in _WRAPPERS):
        i += 1
    return words[i:]


def _split_redirects(words: list[str]) -> tuple[list[str], list[str]]:
    """The words without redirections, and the files written by ``>``/``>>`` (not ``/dev/...``, not ``&N``)."""
    kept: list[str] = []
    written: list[str] = []
    i = 0
    while i < len(words):
        word = words[i]
        if word in _REDIRECTS:
            target = words[i + 1] if i + 1 < len(words) else ""
            if (
                word in _WRITE_REDIRECTS
                and target
                and not target.startswith("/dev/")
                and not target.isdigit()
            ):
                written.append(target)
            if kept and kept[-1].isdigit():
                kept.pop()  # the descriptor of ``2>``
            i += 2
            continue
        kept.append(word)
        i += 1
    return kept, written


def _plain(word: str) -> bool:
    return bool(word) and not any(ch in word for ch in "$`*?[]{}")


def _expand(word: str) -> str:
    return posixpath.expanduser(word) if word.startswith("~") else word


def _join(base: str | None, path: str) -> str:
    if base is None or posixpath.isabs(path):
        return path
    return posixpath.join(base, path)


# ── one simple command ──────────────────────────────────────────────────────────────────────────


def _classify_words(raw: list[str], base: str | None, nxt: list[str] | None) -> ShellAction:
    words, written = _split_redirects(raw)
    if not words:
        return _OTHER
    head = posixpath.basename(words[0])
    found = _ananke(words, base)
    if found is None:
        if head == "git":
            found = _git(words, base)
        elif head in _READERS:
            found = _reader(head, words[1:], base, nxt)
        elif head in _RANGED_AFTER:
            path = _last_operand(words[1:], takes_value={"-n", "-c", "--lines", "--bytes"})
            found = _head_tail(head, words[1:], _join(base, path)) if path else None
        elif head == "sed":
            found = _sed(words[1:], base)
        elif head in ("awk", "gawk"):
            found = _awk(words[1:], base)
        elif head in _SEARCHERS:
            found = _search(head, words[1:], base)
        elif head == "tee":
            files = [w for w in words[1:] if not w.startswith("-")]
            found = ShellAction("edit", path=_join(base, files[0])) if files else None
    if found is not None and found.action != "other":
        return found
    if written:
        return ShellAction("edit", path=_join(base, written[0]))
    return found or _OTHER


def _ananke(words: list[str], base: str | None) -> ShellAction | None:
    """``ananke context CMD ...`` (also through ``uv run``, ``uvx``, ``python -m ananke``)."""
    i = 0
    head = posixpath.basename(words[0])
    if head == "uv" and words[1:2] == ["run"]:
        i = 2
        while i < len(words) and words[i].startswith("-"):
            i += 1
    elif head == "uvx":
        i = 1
    elif re.fullmatch(r"python(3(\.\d+)?)?", head) and words[1:2] == ["-m"] and len(words) > 2:
        if words[2] in ("ananke", "ananke.plexus"):
            words = ["ananke", *words[3:]]
            i = 0
    if i >= len(words) or posixpath.basename(words[i]) not in ("ananke", "ananke-plexus"):
        return None
    rest = words[i + 1 :]
    if len(rest) < 2 or rest[0] != "context":
        return None
    command, args = rest[1], rest[2:]
    project, positional, target = _ananke_args(args)
    where = _join(base, _expand(project)) if project else base
    if command == "miss":
        question = positional[0] if positional else ""
        if not question.strip() or len(question) > MAX_QUESTION_CHARS:
            return _OTHER  # the command itself refuses it (exit 2), so it unlocks nothing
        return ShellAction("miss", path=where, target=target)
    if command not in GRAPH_COMMANDS:
        return _OTHER
    if command == "outline" and positional:
        return ShellAction(
            "graph", path=_join(where, _expand(positional[0])), graph_command=command
        )
    return ShellAction("graph", path=where, graph_command=command)


def _ananke_args(args: list[str]) -> tuple[str | None, list[str], str | None]:
    values: dict[str, str] = {}
    positional: list[str] = []
    i = 0
    while i < len(args):
        arg = args[i]
        name, eq, value = arg.partition("=")
        if arg.startswith("--") and eq:
            values.setdefault(name, value)
            i += 1
        elif arg in _ANANKE_VALUED:
            values.setdefault(arg, args[i + 1] if i + 1 < len(args) else "")
            i += 2
        elif arg.startswith("-"):
            i += 1
        else:
            positional.append(arg)
            i += 1
    return values.get("--project"), positional, values.get("--target")


def _git(words: list[str], base: str | None) -> ShellAction | None:
    i = 1
    where = base
    while i < len(words) and words[i].startswith("-"):
        if words[i] == "-C" and i + 1 < len(words):
            if not _plain(words[i + 1]):
                return _OTHER
            where = _join(where, _expand(words[i + 1]))
            i += 2
        elif words[i] in ("-c", "--git-dir", "--work-tree", "--namespace"):
            i += 2
        else:
            i += 1
    if i < len(words) and words[i] == "grep":
        return _search("git-grep", words[i + 1 :], where)
    return None


def _reader(
    head: str, args: list[str], base: str | None, nxt: list[str] | None
) -> ShellAction | None:
    files: list[str] = []
    ranged = False
    i = 0
    while i < len(args):
        arg = args[i]
        if head in ("bat", "batcat") and (
            arg in ("-r", "--line-range") or arg.startswith("--line-range=")
        ):
            ranged = True
            i += 1 if "=" in arg else 2
        elif (arg.startswith("+") and head in ("less", "more")) or (
            arg.startswith("-") and arg != "-"
        ):
            i += 1
        else:
            files.append(arg)
            i += 1
    if not files or files[0] == "-":
        return None
    path = _join(base, _expand(files[0]))
    if ranged:
        return ShellAction("ranged_read", path=path)
    if nxt:
        nhead = posixpath.basename(nxt[0])
        if nhead in _RANGED_AFTER:
            return _head_tail(nhead, nxt[1:], path)
        if (nhead == "sed" and "-n" in nxt) or (
            nhead in ("awk", "gawk") and any(_NR.search(w) for w in nxt[1:])
        ):
            return ShellAction("ranged_read", path=path)
        if nhead in _SEARCHERS:
            return ShellAction("search", path=path, pattern=_search(nhead, nxt[1:], None).pattern)
    return ShellAction("read", path=path)


def _sed(args: list[str], base: str | None) -> ShellAction | None:
    operands = [a for a in args if not a.startswith("-")]
    if any(a.startswith("-i") or a.startswith("--in-place") for a in args):
        script_given = any(a in ("-e", "--expression") for a in args)
        files = operands if script_given else operands[1:]
        return ShellAction("edit", path=_join(base, files[-1])) if files else None
    if not ({"-n", "--quiet", "--silent"} & set(args)) or len(operands) < 2:
        return None
    parts = [p.strip() for p in operands[0].split(";") if p.strip()]
    found = [m for m in (_SED_RANGE.match(p) for p in parts) if m is not None]
    if not parts or len(found) != len(parts):
        return None
    path = _join(base, operands[-1])
    span = 0
    for match in found:
        first, last = match.group(1), match.group(3) or match.group(1)
        if first == "$":
            span += 1
            continue
        if last == "$":
            return (
                ShellAction("read", path=path)
                if int(first) <= 1
                else ShellAction("ranged_read", path=path)
            )
        span += max(0, int(last) - int(first) + 1)
    return ShellAction("ranged_read", path=path, span=span)


def _awk(args: list[str], base: str | None) -> ShellAction | None:
    operands = [a for a in args if not a.startswith("-")]
    if len(operands) >= 2 and _NR.search(operands[0]):
        return ShellAction("ranged_read", path=_join(base, operands[-1]))
    return None


_COUNT = re.compile(r"^([+-]?)(\d+)$")


def _head_tail(head: str, args: list[str], path: str | None) -> ShellAction:
    """``head``/``tail`` as a ranged read with the number of lines it asks for (default 10), or a whole read:
    ``tail -n +1`` (from the first line on) and ``head -n -K`` (all but the last K lines)."""
    count: str | None = None
    i = 0
    while i < len(args):
        arg = args[i]
        if arg in ("-n", "--lines") and i + 1 < len(args):
            count = args[i + 1]
            i += 2
            continue
        if arg.startswith("--lines="):
            count = arg.partition("=")[2]
        elif arg.startswith("-n") and len(arg) > 2:
            count = arg[2:]
        elif re.fullmatch(r"-\d+", arg) or (head == "tail" and re.fullmatch(r"\+\d+", arg)):
            count = arg[1:] if arg.startswith("-") else arg
        elif arg in ("-c", "--bytes") or arg.startswith(("-c", "--bytes=")):
            return ShellAction(
                "ranged_read", path=path
            )  # bytes, not lines: left as a range (a stated limit)
        i += 1
    found = _COUNT.match(count or "10")
    if not found:
        return ShellAction("ranged_read", path=path)
    sign, number = found.group(1), int(found.group(2))
    if head == "tail" and sign == "+":
        return (
            ShellAction("read", path=path) if number <= 1 else ShellAction("ranged_read", path=path)
        )
    if head == "head" and sign == "-":
        return ShellAction("read", path=path)
    return ShellAction("ranged_read", path=path, span=number)


def _last_operand(args: list[str], *, takes_value: set[str]) -> str | None:
    operands: list[str] = []
    i = 0
    while i < len(args):
        arg = args[i]
        if arg in takes_value:
            i += 2
        elif arg.startswith("-") or arg.startswith("+"):
            i += 1
        else:
            operands.append(arg)
            i += 1
    return operands[-1] if operands else None


def _search(head: str, args: list[str], base: str | None) -> ShellAction:
    short, long_names = {
        "rg": _RG_ARGS,
        "ag": _AG_ARGS,
        "ack": _AG_ARGS,
        "git-grep": _GIT_GREP_ARGS,
    }.get(head, _GREP_ARGS)
    patterns: list[str] = []
    from_file = False
    operands: list[str] = []
    options_done = False
    i = 0
    while i < len(args):
        arg = args[i]
        i += 1
        if options_done or not arg.startswith("-") or arg == "-":
            operands.append(arg)
        elif arg == "--":
            options_done = True
        elif arg.startswith("--"):
            name, eq, value = arg.partition("=")
            if name in long_names and not eq:
                value = args[i] if i < len(args) else ""
                i += 1
            if name == "--regexp":
                patterns.append(value)
            elif name == "--file":
                from_file = True
        else:
            # a cluster of short flags; the first letter that takes a value eats the rest or the next word
            letters = arg[1:]
            for j, letter in enumerate(letters):
                if letter not in short:
                    continue
                value = letters[j + 1 :]
                if not value:
                    value = args[i] if i < len(args) else ""
                    i += 1
                if letter == "e":
                    patterns.append(value)
                elif letter == "f":
                    from_file = True
                break
    if not patterns and not from_file:
        if not operands:
            return _OTHER  # no pattern at all
        patterns.append(operands.pop(0))
    where = _join(base, _expand(operands[0])) if operands else base
    more = tuple(p for p in (_join(base, _expand(o)) for o in operands[1:]) if p)
    pattern = patterns[0] if len(patterns) == 1 and not from_file else None
    return ShellAction("search", path=where, pattern=pattern, more_paths=more)
