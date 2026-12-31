"""Shell command classification for the guard (docs/reference/graph-first.md §3.1, steps 3-6). Standard library only.

Recognises common read and search forms; it is not a sandbox (a determined script is not parsed, §4).

The first command of a ``&&``/``;``/newline chain or pipeline that matters decides. A leading ``cd DIR`` (and
``git -C DIR``) is honoured: the path in the result is joined onto ``DIR``, so the guard finds the repository from the
target and not only from the session's folder. A ``cd`` to something that is not a plain path (``$VAR``, ``-``)
makes the command ``other``: the guard does not guess.

Names assigned earlier in the line (``A=v; $A ...``) are resolved, one level, nothing evaluated, and the same
resolution serves graph commands and the reads and searches the guard refuses. A program that is a variable the line
does not set counts as ``ananke`` only for the exact shape of a graph command (``_graph_shape``): that can add a
count or a mark, never make a read, search or edit harmless.
"""

from __future__ import annotations

import os
import posixpath
import re
import shlex

from ananke.plexus.records import record

TYPE_CHECKING = False  # true for a type checker (see ananke.plexus.records)
if TYPE_CHECKING:
    from typing import Any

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
        "attribute",  # parses the files that name the word (P14)
        "handlers",
        "fileops",  # parses the files that name a callable of its table (P17)
        "inherits",  # the graph's classes and their statements (P19)
        "params",  # parses the files that name the word (P19)
        "flow",  # parses the files of a function's resolved call sites (P20)
        "calls",  # parses the asked functions' files (P20)
        "changed",  # two commits' graphs and the changed files (P28)
        "doc",  # a page's code names against the graph (P30)
    }
)
_READERS = frozenset({"cat", "less", "more", "bat", "batcat"})
_RANGED_AFTER = frozenset({"head", "tail"})
_SEARCHERS = frozenset({"grep", "egrep", "fgrep", "rg", "ag", "ack"})
# Prefixes that run the next word as the program, with the options each may take before it: (flags, options that
# take a value). A CLOSED list: a prefix that is not here, or an option it does not list, ends the prefix and the
# command is classified by that word (usually ``other``). tests/unit/test_gf_guard_shell_forms.py pins the list.
_TRANSPARENT: dict[str, tuple[frozenset[str], frozenset[str]]] = {
    "env": (frozenset({"-i", "-", "--ignore-environment", "-0", "--null"}), frozenset({"-u", "--unset"})),
    "command": (frozenset({"-p"}), frozenset()),
    "nice": (frozenset(), frozenset({"-n", "--adjustment"})),
    "time": (frozenset({"-p"}), frozenset()),
    "nohup": (frozenset(), frozenset()),
    "exec": (frozenset({"-c", "-l"}), frozenset({"-a"})),
    "builtin": (frozenset(), frozenset()),
}  # fmt: skip
# Commands that set or unset a name in a way this module does not follow: the names they touch become unknown.
_SETTERS = frozenset({"unset", "read", "declare", "typeset", "local", "for", "select", "mapfile", "readarray", "getopts"})  # fmt: skip
_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_VAR = re.compile(r"\$(?:\{([A-Za-z_][A-Za-z0-9_]*)\}|([A-Za-z_][A-Za-z0-9_]*))")
# Stands for a ``$`` the shell does not expand (single-quoted or escaped) while a line is parsed.
_LITERAL_DOLLAR = "\x00"
_PUNCTUATION = ";&|<>()\n"
_PIPES = frozenset({"|", "|&"})
_REDIRECTS = frozenset({">", ">>", "<", "<<", "<<<", ">&", "&>", "&>>", "<&", ">|", "<>", "<<-"})
_WRITE_REDIRECTS = frozenset({">", ">>", "&>", "&>>", ">|"})
# Options that take a value, per searcher (short letters, long names). Everything else is a flag.
_GREP_ARGS = (
    "efmABCdD",
    {
        "--regexp", "--file", "--max-count", "--after-context", "--before-context", "--context",
        "--devices", "--directories", "--label", "--binary-files", "--include", "--exclude", "--exclude-dir",
        "--exclude-from", "--group-separator",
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
        "--open-files-in-pager", "--threads", "--regexp", "--file",
    },
)  # fmt: skip
_ANANKE_VALUED = frozenset(
    {
        "--project", "--target", "--ran", "--wanted", "--fallback", "--expect", "--path", "--budget",
        "--seed", "--depth", "-o", "--out", "--by", "--since", "--top", "--rev", "--against", "--kind",
        "--base", "--head", "--only", "--key", "--value", "--from", "--mentions", "--part",
    }
)  # fmt: skip
_HEREDOC = re.compile(r"<<-?\s*(['\"]?)([A-Za-z_][A-Za-z0-9_]*)\1")
_PATCH_FILE = re.compile(r"^\*\*\* (?:Update|Add|Delete) File: (.+?)\s*$", re.MULTILINE)
_SED_RANGE = re.compile(r"^(\d+|\$)(,\s*(\d+|\$))?p$")
_NR = re.compile(r"\bF?NR\b")
_ASSIGNMENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*=.*")


@record
class ShellAction:
    """What a shell command line does, as far as the guard cares."""

    action: str  # a guard.core.ACTIONS value: read, ranged_read, search, edit, graph, miss, other
    path: str | None = (
        None  # file read or edited, folder searched, or the project of an ananke command
    )
    pattern: str | None = None  # search pattern, when exactly one is given
    graph_command: str | None = None  # "outline", "symbol", ... for ``ananke context ...``
    target: str | None = None  # ``--target`` of ``ananke context miss``
    # a search's other folders or files, after ``path``; for a write through a shell variable, the other files the
    # line may write (each value the variable may hold, then the later writes)
    more_paths: tuple[str, ...] = ()
    span: int | None = None  # for a ranged read: how many lines it asks for, when the command says
    # a search's include filters (``--include``, ``-g``: globs; ``-t``: ``type:T``)
    filters: tuple[str, ...] = ()
    # a search reading the whole file ``path`` through a pipe (``cat F | grep NAME``): a code name follows the read rule
    piped_read: bool = False
    # a ranged read's first and last line (``None``: to the end of the file), when the command says both
    lines: tuple[int, int | None] | None = None
    asked: tuple[str, ...] = ()  # the names or files an ``ananke context`` command asks about
    file: str | None = None  # its ``--path``
    commit: str = ""  # its ``--rev``
    slice: str = ""  # of a long definition: ``--part N`` or ``--from LINE`` of ``symbol``
    pair: tuple[str, str] | None = None  # ``changed``: --base and --head ("": the working tree)
    # a text diff the line shows: (folder, "diff" or "show", lines shown when cut by head/tail or "", its arguments)
    diff: tuple[str, ...] | None = None


_OTHER = ShellAction("other")


def _with(found: ShellAction, **changed: Any) -> ShellAction:
    return ShellAction(
        **{name: getattr(found, name) for name in ShellAction.__match_args__} | changed
    )


def patch_paths(command: str) -> list[str]:
    """Files named by an ``apply_patch`` envelope (``*** Update File: P`` ...), in order, without repeats."""
    seen: list[str] = []
    for found in _PATCH_FILE.findall(command):
        if found not in seen:
            seen.append(found)
    return seen


def classify(command: str) -> ShellAction:
    """Classify one shell command line: the first command of a pipeline or ``&&`` chain that matters, and beside it
    the first text diff (``git diff``, ``git show``) the line shows, wherever it stands."""
    diffs: list[tuple[str, ...]] = []
    found = _classify(command, diffs)
    if not diffs:
        return found
    if found.action == "other":
        return ShellAction("diff", path=diffs[0][0] or None, diff=diffs[0])
    return _with(found, diff=diffs[0])


def _classify(command: str, diffs: list[tuple[str, ...]]) -> ShellAction:
    if not command or not command.strip():
        return _OTHER
    if command.lstrip().startswith("apply_patch"):
        paths = patch_paths(command)
        return ShellAction("edit", path=paths[0]) if paths else _OTHER
    try:
        text = _MKTEMP.sub(_temporary, _drop_heredoc_bodies(command))
        tokens = _tokens(_protect_literal_dollars(text) if "$" in text else text)
    except ValueError:
        return _OTHER  # unbalanced quotes: not a command this can read
    base: str | None = None
    names: dict[str, str | None] = {}  # assignments made earlier in the line; None = unknown value
    places = _Places()  # every value a name may hold, for the files a line writes
    writes: list[str] = []  # files written, once one was named through a variable of ``places``
    segments = _segments(tokens)
    feeding: list[list[str]] = []  # the earlier commands of the pipeline the current one reads from
    first: ShellAction | None = None  # what the line is; the rest is then read for a text diff only
    for index, (raw_words, piped_into, settles) in enumerate(segments):
        if not (index and segments[index - 1][1]):
            feeding = []
        places.record(raw_words, settles)
        if _record(raw_words, names, settles):
            continue
        words = _restore(_graph_shape(_strip_prefix(_substitute(raw_words, names))))
        if not words:
            continue
        if words[0] in ("cd", "pushd"):
            if len(words) < 2 or words[1] == "-" or not _plain(words[1]):
                return first or _OTHER  # cd to something we would only guess at
            base = _join(base, _expand(words[1]))
            continue
        nxt = (
            _restore(_strip_prefix(_substitute(segments[index + 1][0], names)))
            if piped_into and index + 1 < len(segments)
            else None
        )
        if posixpath.basename(words[0]) == "git" and (shown := _text_diff(words, base, nxt)):
            diffs.append(shown)
        if first is not None:
            continue
        prev = (
            _restore(_strip_prefix(_substitute(segments[index - 1][0], names)))
            if index and segments[index - 1][1]
            else None
        )
        found = _classify_words(words, base, nxt, prev, feeding)
        if found.action == "edit":
            forms = places.forms(_substitute(raw_words, names))
            if not forms and not writes:
                first = found
                continue
            for form in forms or [raw_words]:
                file = _classify_words(
                    _restore(_strip_prefix(_substitute(form, names))), base, nxt, prev, feeding
                )
                if file.action == "edit" and file.path and file.path not in writes:
                    writes.append(file.path)
        elif found.action != "other" and not writes:
            first = found
            continue
        feeding.append(words)
    if first is not None:
        return first
    if writes:
        return ShellAction("edit", path=writes[0], more_paths=tuple(writes[1:]))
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


_LONG_QUOTED = re.compile(r"\\.|'[^']*'|\"(?:[^\"\\]|\\.)*\"", re.DOTALL)
_HELD = re.compile("\ue000(\\d+)\ue001")
_HOLD_OVER = 256  # a quoted text longer than this is set aside while the line is split


def _tokens(command: str) -> list[str]:
    """The words and operators of a line. ``shlex`` adds one character at a time to a word, which costs the square
    of its length (a quoted script of 130 kB took 0.27 s, past the guard's budget): long quoted texts are set
    aside first and put back in the words."""
    held: list[str] = []

    def hold(found: re.Match[str]) -> str:
        text = found.group(0)
        if len(text) <= _HOLD_OVER:
            return text
        body = text[1:-1]
        held.append(re.sub(r'\\(["\\])', r"\1", body) if text[0] == '"' else body)
        return f"\ue000{len(held) - 1}\ue001"

    if len(command) > _HOLD_OVER and "\ue000" not in command:
        command = _LONG_QUOTED.sub(hold, command)
    lexer = shlex.shlex(command, posix=True, punctuation_chars=_PUNCTUATION)
    lexer.whitespace = " \t\r"
    lexer.whitespace_split = True
    lexer.commenters = ""
    words = list(lexer)
    return [_HELD.sub(lambda m: held[int(m.group(1))], w) for w in words] if held else words


def _segments(tokens: list[str]) -> list[tuple[list[str], bool, bool]]:
    """Split into simple commands: (words, pipes into the next, settles). Redirections stay in the words.

    ``settles``: a name assigned by this command stays set for the rest of the line, because it sits between
    ``;``, ``&&``, newlines or the line's ends, outside parentheses (a pipeline, ``||``, ``&`` or a subshell may not
    run it in this shell, or not at all)."""

    def calm(sep: str) -> bool:
        return sep.replace("\n", "") in ("", ";", "&&")

    segments: list[tuple[list[str], bool, bool]] = []
    current: list[str] = []
    before, depth = "", 0
    for token in tokens:
        if token and all(ch in _PUNCTUATION for ch in token) and token not in _REDIRECTS:
            if current:
                segments.append(
                    (current, token in _PIPES, depth == 0 and calm(before) and calm(token))
                )
            current, before = [], token
            depth += token.count("(") - token.count(")")
            continue
        current.append(token)
    if current:
        segments.append((current, False, depth == 0 and calm(before)))
    return segments


# ── names assigned in the line (one level; nothing is evaluated) ────────────────────────────────────


def _protect_literal_dollars(command: str) -> str:
    """Mark each ``$`` inside single quotes or after a backslash, which the shell leaves as it is."""
    out: list[str] = []
    quote: str | None = None
    i = 0
    while i < len(command):
        ch = command[i]
        if quote == "'":
            quote = None if ch == "'" else quote
            out.append(_LITERAL_DOLLAR if ch == "$" else ch)
        elif ch == "\\" and i + 1 < len(command):
            out.append(_LITERAL_DOLLAR if command[i + 1] == "$" else command[i : i + 2])
            i += 1
        else:
            if ch == quote:
                quote = None
            elif quote is None and ch in "'\"":
                quote = ch
            out.append(ch)
        i += 1
    return "".join(out)


def _record(words: list[str], names: dict[str, str | None], settles: bool) -> bool:
    """Note the names a command that only assigns sets (``A=v``, ``export A=v``, ``readonly A=v``); True if it is
    one. A value is known only when it holds no expansion, no space and is not empty; one set where it may not stay
    set (``settles`` false) is unknown. ``A=v cmd`` sets A for ``cmd`` alone and is not recorded."""
    head = words[0]
    if head in _SETTERS:
        for word in words[1:]:
            name = word.partition("=")[0]
            if _NAME.fullmatch(name):
                names[name] = None
        return False
    if head in ("export", "readonly"):
        body = [w for w in words[1:] if w != "--"]
        if not all(_ASSIGNMENT.fullmatch(w) or _NAME.fullmatch(w) for w in body):
            return False
    elif all(_ASSIGNMENT.fullmatch(w) for w in words):
        body = words
    else:
        return False
    for word in body:
        name, eq, value = word.partition("=")
        if eq:
            known = settles and value and not any(ch in value for ch in "$`\\ \t\n")
            names[name] = value if known else None
    return True


def _substitute(words: list[str], names: dict[str, str | None]) -> list[str]:
    """Each ``$NAME``/``${NAME}`` whose value the line set (and is known) replaced by the value; others kept."""
    if not names:
        return words
    return [
        _VAR.sub(lambda m: names.get(m.group(1) or m.group(2)) or m.group(0), w) if "$" in w else w
        for w in words
    ]


def _graph_shape(words: list[str]) -> list[str]:
    """A program that is a variable the line does not set (``$A context outline F``), followed by exactly the shape
    of a graph command or a miss, is taken as ``ananke``. This can only add a graph count, an outline mark or a miss
    unlock: an unresolved program was ``other`` (allowed) before, and a command that writes a file through ``>`` is
    left alone, so no read, search or edit is made harmless by it."""
    if (
        len(words) > 2
        and _VAR.fullmatch(words[0])
        and words[1] == "context"
        and (words[2] in GRAPH_COMMANDS or words[2] == "miss")
        and not _WRITE_REDIRECTS.intersection(words)
    ):
        return ["ananke", *words[1:]]
    return words


_KEYWORDS = frozenset({"do", "then", "else", "elif", "if", "while", "until", "{", "!"})
_OPENERS = frozenset({"if", "for", "while", "until", "case", "select"})
_CLOSERS = frozenset({"fi", "done", "esac"})
# ``$(mktemp)``, ``$(mktemp -d)``, with ``-t PREFIX``: a new file or folder in the system's temporary folder.
_MKTEMP = re.compile(r"\$\(\s*mktemp(?:\s+-d)?(?:\s+-t\s+[\w.-]+)?\s*\)")
_MAX_FORMS = 16


def _temporary(_found: re.Match[str]) -> str:
    return posixpath.join(os.environ.get("TMPDIR") or "/tmp", "mktemp")  # noqa: S108 - a name, not a file


class _Places:
    """Every value a name may hold where a line writes a file through it (``D=$S/run; ... > $D/log``).

    ``names`` (above) resolves one level and only what is certain, because it also decides which reads and searches
    are refused. A write needs less: the file is outside the repository when it is outside for every value the name
    may hold. So values are kept with their own names resolved, each branch and each loop word adds one, and a value
    this cannot read leaves the name as it is, which counts as a file of the repository. ``HOME`` and ``TMPDIR``
    come from the environment. A part that is not known after a known folder (``/scratch/$i``) is left as written.
    """

    def __init__(self) -> None:
        self._values: dict[str, list[str | None]] = {}
        self._depth = 0  # of if, for, while and case blocks

    def record(self, words: list[str], settles: bool) -> None:
        while words and words[0] in _KEYWORDS | _CLOSERS:
            self._depth += words[0] in _OPENERS
            self._depth = max(0, self._depth - (words[0] in _CLOSERS))
            words = words[1:]
        if not words:
            return
        head = words[0]
        if head in _OPENERS:
            self._depth += 1
            if head == "for" and len(words) > 2 and words[2] == "in":
                plain = all(_plain(w.replace("$", "")) for w in words[3:])
                self._values[words[1]] = [*words[3:]] if plain and len(words) > 3 else [None]
                self._values[words[1]] = [
                    v for w in self._values[words[1]] for v in (self._read(w) if w else [None])
                ]
                return
        if head in ("export", "readonly", "declare", "typeset", "local"):
            body = [w for w in words[1:] if not w.startswith("-")]
        elif head in _SETTERS:
            for word in words[1:]:
                if _NAME.fullmatch(word):
                    self._values[word] = [None]
            return
        elif all(_ASSIGNMENT.fullmatch(w) for w in words):
            body = words
        else:
            return
        for word in body:
            name, eq, value = word.partition("=")
            if not eq:
                continue
            found = self._read(value)
            if not (
                settles and self._depth == 0
            ):  # it may not have run: what the name held before stays possible
                found = [*self._values.get(name, []), *found]
            self._values[name] = found[:_MAX_FORMS] if len(found) <= _MAX_FORMS else [None]

    def _read(self, value: str) -> list[str | None]:
        """The values of an assignment's right side; ``None`` for one whose folder is not known."""
        return [
            None if not v or v.startswith("$") or "`" in v or ".." in v else v
            for v in self._expand(value)
        ]

    def _expand(self, text: str) -> list[str]:
        """``text`` with each name replaced, once for every value it may hold; a name not known is left."""
        done = [text]
        for found in _VAR.finditer(text):
            values = self._of(found.group(1) or found.group(2))
            done = [d.replace(found.group(0), v or found.group(0), 1) for d in done for v in values]
            if len(done) > _MAX_FORMS:
                return [text]
        return done

    def _of(self, name: str) -> list[str | None]:
        if name in self._values:
            return self._values[name]
        if name in ("HOME", "TMPDIR"):
            return [os.environ.get(name) or None]
        return [None]

    def forms(self, words: list[str]) -> list[list[str]]:
        """The command once per value of the names at the head of a word; [] when none of them is known."""
        done = [words]
        for at, word in enumerate(words):
            if not word.startswith("$") or not _VAR.match(word):
                continue
            values = self._expand(word)
            done = [[*d[:at], v, *d[at + 1 :]] for d in done for v in values]
            if len(done) > _MAX_FORMS:
                return []
        return done if done != [words] else []


def _restore(words: list[str]) -> list[str]:
    return [w.replace(_LITERAL_DOLLAR, "$") for w in words]


def _strip_prefix(words: list[str]) -> list[str]:
    """Drop leading ``VAR=value`` assignments and the prefixes of ``_TRANSPARENT`` with the options they list."""
    i = 0
    while i < len(words):
        word = words[i]
        if _ASSIGNMENT.fullmatch(word):
            i += 1
            continue
        if word not in _TRANSPARENT:
            break
        flags, valued = _TRANSPARENT[word]
        j = i + 1
        while j < len(words) and words[j].startswith("-"):
            opt = words[j]
            if opt == "--":
                j += 1
                break
            if opt in flags:
                j += 1
            elif opt in valued:
                j += 2
            elif (
                opt.partition("=")[0] in valued
                or (not opt.startswith("--") and opt[:2] in valued)
                or (word == "nice" and opt[1:].isdigit())
            ):
                j += 1  # --unset=NAME, -uNAME, -n5, nice -5
            else:
                return words[i:]  # an option the list does not know: the prefix is not transparent
        i = j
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


def _classify_words(
    raw: list[str],
    base: str | None,
    nxt: list[str] | None,
    prev: list[str] | None = None,
    feeding: list[list[str]] | None = None,
) -> ShellAction:
    words, written = _split_redirects(raw)
    if not words:
        return _OTHER
    head = posixpath.basename(words[0])
    found = _ananke(words, base)
    if found is None:
        if head == "xargs":
            found = _xargs(words[1:], prev, base)
        elif head == "find":
            found = _find_exec(words, base)
        elif head == "git":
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
            piped = feeding if feeding and not _INPUTS.intersection(raw) else None
            found = _search(head, words[1:], base, piped)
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
    project, positional, target, other_commit, values = _ananke_args(args)
    where = _join(base, _expand(project)) if project else base
    if command == "miss":
        question = positional[0] if positional else ""
        if not question.strip() or len(question) > MAX_QUESTION_CHARS:
            return _OTHER  # the command itself refuses it (exit 2), so it unlocks nothing
        return ShellAction("miss", path=where, target=target)
    if command not in GRAPH_COMMANDS:
        return _OTHER
    pair = (values["--base"], values.get("--head", "")) if values.get("--base") else None
    named = ShellAction("graph", path=where, graph_command=command, asked=tuple(positional),
                        file=values.get("--path"), commit=values.get("--rev", ""), pair=pair,
                        slice=symbol_slice(command, values.get("--part"), values.get("--from")))  # fmt: skip
    if command == "outline" and positional and not other_commit:  # --rev: not the file on disk
        return _with(named, path=_join(where, _expand(positional[0])))
    return named


def symbol_slice(command: str, part: object, start: object) -> str:
    """``--part N`` or ``--from LINE`` as the guard's marks write it; "" for the first lines or another command."""
    if command != "symbol":
        return ""
    for word, value in (("--part", part), ("--from", start)):
        text = str(value) if value is not None else ""
        if re.fullmatch(r"[0-9]{1,9}", text) and int(text) > 0:
            return f"{word} {int(text)}"
    return ""


def _ananke_args(
    args: list[str],
) -> tuple[str | None, list[str], str | None, bool, dict[str, str]]:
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
    other = "--rev" in values or "--against" in values  # another commit's file, not the one on disk
    return values.get("--project"), positional, values.get("--target"), other, values


def _git_sub(words: list[str], base: str | None) -> tuple[str | None, str, list[str]] | None:
    """(folder, subcommand, its arguments) of a ``git`` command, or None (no subcommand, ``-C`` to a non-path)."""
    i = 1
    where = base
    while i < len(words) and words[i].startswith("-"):
        if words[i] == "-C" and i + 1 < len(words):
            if not _plain(words[i + 1]):
                return None
            where = _join(where, _expand(words[i + 1]))
            i += 2
        elif words[i] in ("-c", "--git-dir", "--work-tree", "--namespace"):
            i += 2
        else:
            i += 1
    return (where, words[i], words[i + 1 :]) if i < len(words) else None


def _git(words: list[str], base: str | None) -> ShellAction | None:
    found = _git_sub(words, base)
    if found is not None and found[1] == "grep":
        return _search("git-grep", found[2], found[0])
    return None


def _text_diff(words: list[str], base: str | None, nxt: list[str] | None) -> tuple[str, ...] | None:
    """The text diff this ``git`` command shows (``ShellAction.diff``), or None: another subcommand, only counts or
    names, a diff written to a file or piped into a search or a counter, or a word the shell still has to expand."""
    kept, written = _split_redirects(words)
    if written or (found := _git_sub(kept, base)) is None or found[1] not in ("diff", "show"):
        return None
    where, command, rest = found
    if not all(_plain(w) for w in rest) or (
        any(a.partition("=")[0] in _NO_PATCH for a in rest)
        and not any(_PATCH.fullmatch(a) for a in rest)
    ):
        return None
    shown = ""
    if nxt:
        head = posixpath.basename(nxt[0])
        if head in _RANGED_AFTER:
            span = _head_tail(head, nxt[1:], None).span
            shown = "" if span is None else str(span)
        elif head not in _READERS:
            return None
    return (where or "", command, shown, *rest)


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
            piped = _sed([*nxt[1:], path], None) if nhead == "sed" and path else None
            if piped is not None and piped.action == "ranged_read":
                return ShellAction("ranged_read", path=path, lines=piped.lines)
            return ShellAction("ranged_read", path=path)
        if nhead in _SEARCHERS:
            return None  # the search after it decides (``_fed``): the read rule for a code name, else a text search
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
    starts: list[int] = []
    ends: list[int] = []
    for match in found:
        first, last = match.group(1), match.group(3) or match.group(1)
        if first == "$":
            span += 1
            continue
        if last == "$":
            return (
                ShellAction("read", path=path)
                if int(first) <= 1
                else ShellAction("ranged_read", path=path, lines=(int(first), None))
            )
        span += max(0, int(last) - int(first) + 1)
        starts.append(int(first))
        ends.append(int(last))
    lines = (min(starts), max(ends)) if len(starts) == len(found) else None
    return ShellAction("ranged_read", path=path, span=span, lines=lines)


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
            ShellAction("read", path=path)
            if number <= 1
            else ShellAction("ranged_read", path=path, lines=(number, None))
        )
    if head == "head" and sign == "-":
        return ShellAction("read", path=path)
    lines = (1, number) if head == "head" else None  # tail: where it starts depends on the file
    return ShellAction("ranged_read", path=path, span=number, lines=lines)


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


def _search(
    head: str, args: list[str], base: str | None, feeding: list[list[str]] | None = None
) -> ShellAction:
    """A search; ``feeding``: the commands piping into it, when it stands on the reading side of a pipe."""
    short, long_names = {
        "rg": _RG_ARGS,
        "ag": _AG_ARGS,
        "ack": _AG_ARGS,
        "git-grep": _GIT_GREP_ARGS,
    }.get(head, _GREP_ARGS)
    patterns: list[str] = []
    filters: list[str] = []
    from_file = recursive = inverted = False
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
            elif name in ("--include", "--glob", "--iglob") and not value.startswith("!"):
                filters.append(value)
            elif name == "--type":
                filters.append(f"type:{value}")
            recursive |= name in _RECURSIVE or (name == "--directories" and value == "recurse")
            inverted |= name == "--invert-match"
        else:
            # a cluster of short flags; the first letter that takes a value eats the rest or the next word
            letters = arg[1:]
            for j, letter in enumerate(letters):
                if letter not in short:
                    recursive |= letter in "rR" and head != "rg"  # rg -r is --replace
                    inverted |= letter == "v"
                    continue
                value = letters[j + 1 :]
                if not value:
                    value = args[i] if i < len(args) else ""
                    i += 1
                if letter == "e":
                    patterns.append(value)
                elif letter == "f":
                    from_file = True
                elif head == "rg" and letter == "g" and not value.startswith("!"):
                    filters.append(value)
                elif head == "rg" and letter == "t":
                    filters.append(f"type:{value}")
                recursive |= letter == "d" and value == "recurse"
                break
    if not patterns and not from_file:
        if not operands:
            return _OTHER  # no pattern at all
        patterns.append(operands.pop(0))
    where = _join(base, _expand(operands[0])) if operands else base
    more = tuple(p for p in (_join(base, _expand(o)) for o in operands[1:]) if p)
    # several patterns are one per line, as grep itself reads a pattern holding newlines; from a file: unknown
    pattern = "\n".join(patterns) if patterns and not from_file else None
    if feeding is not None and head != "git-grep" and not recursive and operands in ([], ["-"]):
        # no file operand, no recursive flag: it reads the pipe, so what feeds the pipe decides
        if (
            inverted
        ):  # it prints the input minus some lines: no more than the producer alone would show
            return _alone(feeding, base)
        return _fed(
            feeding, base, ShellAction("search", path=base, pattern=pattern, filters=tuple(filters))
        )
    return ShellAction(
        "search", path=where, pattern=pattern, more_paths=more, filters=tuple(filters)
    )


# ``find P… -exec SEARCHER … {} +`` and ``find P… | xargs SEARCHER …`` (also ``git ls-files [P…] | xargs …``): the
# search runs on the producer's paths, with its ``-name``/``-iname`` globs as include filters. xargs options are a
# CLOSED list (flags, and options that take a value); an unlisted option, or another producer, leaves the paths
# unknown and the command is not taken as a search (stated in the docs).
_XARGS_FLAGS = frozenset({"-0", "-r", "-t", "-x", "--null", "--no-run-if-empty", "--verbose"})
_XARGS_VALUED = frozenset(
    {"-n", "-I", "-L", "-P", "-d", "-s", "-E", "--max-args", "--max-procs", "--delimiter"}
)


def _producer(words: list[str] | None, base: str | None) -> tuple[list[str], list[str]] | None:
    """(paths, -name globs) of a ``find`` or ``git ls-files`` command, or None for anything else."""
    if not words:
        return None
    head = posixpath.basename(words[0])
    if head == "git" and words[1:2] == ["ls-files"]:
        specs = [w for w in words[2:] if not w.startswith("-")]
        return [_join(base, s) or "." for s in specs if not any(c in s for c in "*?[")], [
            s for s in specs if any(c in s for c in "*?[")
        ]
    if head != "find":
        return None
    paths, globs = [], []
    i = 1
    while i < len(words) and not words[i].startswith(("-", "(", "!")):
        paths.append(_join(base, _expand(words[i])) or words[i])
        i += 1
    negated = any(w in ("!", "-not") for w in words[i:])
    for j in range(i, len(words) - 1):
        if words[j] in ("-name", "-iname") and not negated:
            globs.append(words[j + 1])
    return paths or [base or "."], globs


def _scoped(head: str, args: list[str], scope: tuple[list[str], list[str]]) -> ShellAction:
    found = _search(head, [a for a in args if a != "{}"], None)
    return _within(found, scope) if found.action == "search" else found


def _within(found: ShellAction, scope: tuple[list[str], list[str]]) -> ShellAction:
    paths, globs = scope
    return ShellAction("search", path=paths[0] if paths else None, pattern=found.pattern,
                       more_paths=tuple(paths[1:]), filters=found.filters + tuple(globs))  # fmt: skip


def _searcher(words: list[str]) -> tuple[str, list[str]] | None:
    if not words:
        return None
    head = posixpath.basename(words[0])
    if head in _SEARCHERS:
        return head, words[1:]
    if head == "git" and words[1:2] == ["grep"]:
        return "git-grep", words[2:]
    return None


def _xargs(args: list[str], prev: list[str] | None, base: str | None) -> ShellAction | None:
    i = 0
    while i < len(args) and args[i].startswith("-"):
        if args[i] in _XARGS_VALUED:
            i += 2
        elif args[i] in _XARGS_FLAGS or args[i].startswith(("--max-args=", "--delimiter=")):
            i += 1
        else:
            return None  # an option this does not know: the program is not known either
    run = _searcher(args[i:])
    scope = _producer(prev, base)
    return None if run is None or scope is None else _scoped(*run, scope)


def _find_exec(words: list[str], base: str | None) -> ShellAction | None:
    for flag in ("-exec", "-execdir"):
        if flag in words:
            start = words.index(flag) + 1
            stop = next((k for k in range(start, len(words)) if words[k] in (";", "+")), len(words))
            run = _searcher(words[start:stop])
            scope = _producer(words[: start - 1], base)
            if run is not None and scope is not None:
                return _scoped(*run, scope)
    return None


# A search with no file operand and no recursive flag on the reading side of a pipe reads the pipe (grep, egrep and
# fgrep always read their input then; rg, ag and ack read it only when it is a pipe, and search the working folder
# otherwise, so outside a pipe each keeps the search of the project). It is judged by what feeds the pipe: allowed,
# unless an earlier command of the pipeline is on this CLOSED list of commands that pass source text through, which
# keep their judgement. An input redirect (``<``, ``<<<``) is not a pipe.
_RECURSIVE = frozenset({"--recursive", "--dereference-recursive", "--recurse"})
_INPUTS = frozenset({"<", "<<", "<<<", "<<-", "<>", "<&"})
_PASSERS = _READERS | {"nl", "head", "tail", "sed", "awk", "gawk"}  # print a file they are given
# more commands that print a file into a pipe, with the options that take a value (the value is not a file);
# ``xxd -l``/``od -N`` print a counted number of bytes, a bounded read, and are not judged (as byte counts elsewhere)
_PRODUCERS: dict[str, frozenset[str]] = {
    "sort": frozenset({"-k", "-t", "-o", "-S", "-T", "--key", "--field-separator", "--output", "--buffer-size",
                       "--temporary-directory", "--parallel"}),
    "tac": frozenset({"-s", "--separator"}),
    "uniq": frozenset({"-f", "-s", "-w", "--skip-fields", "--skip-chars", "--check-chars"}),
    "cut": frozenset({"-b", "-c", "-d", "-f", "--bytes", "--characters", "--delimiter", "--fields",
                      "--output-delimiter"}),
    "strings": frozenset({"-n", "-t", "-e", "--bytes", "--radix", "--encoding"}),
    "xxd": frozenset({"-c", "-g", "-s", "-o", "-n", "-cols", "-groupsize", "-seek", "-offset", "-name"}),
    "od": frozenset({"-A", "-j", "-t", "-w", "--address-radix", "--skip-bytes", "--format", "--width"}),
    "tr": frozenset(),
}  # fmt: skip
_BOUNDED = frozenset({"-l", "-len", "-N", "--read-bytes"})
_NO_PATCH = frozenset({"--stat", "--numstat", "--shortstat", "--name-only", "--name-status", "--summary",
                       "--dirstat", "--compact-summary", "--raw", "-s", "--no-patch", "--quiet"})  # fmt: skip
_PATCH = re.compile(
    r"-p|-u|--patch|--patch-with-stat|--patch-with-raw|-U\d*|--unified(=\d+)?|-L.*|--cc"
)


def _alone(feeding: list[list[str]], base: str | None) -> ShellAction:
    """The pipeline before an inverted match, judged as if it ran alone (``git diff | grep -v X`` as ``git diff``,
    ``cat F | grep -v X`` by the read rule of F)."""
    for k, words in enumerate(feeding):
        nxt = feeding[k + 1] if k + 1 < len(feeding) else None
        found = _classify_words(words, base, nxt, feeding[k - 1] if k else None, feeding[:k])
        if found.action != "other":
            return found
    return _OTHER


def _fed(feeding: list[list[str]], base: str | None, found: ShellAction) -> ShellAction:
    for k, words in enumerate(feeding):
        head = posixpath.basename(words[0])
        if head in _PASSERS and (files := _passer_files(head, words[1:])):
            # a whole read through the pipe: the read rule of that file decides for a code name (core.search)
            return _with(found, path=_join(base, _expand(files[0])), piped_read=True)
        if head in _PRODUCERS and (files := _producer_files(head, words[1:])):
            return _with(found, path=_join(base, _expand(files[0])), piped_read=True)
        if head == "git" and (sub := _git_sub(words, base)) is not None:
            where, command, rest = sub
            shown = [a.partition(":")[2] for a in rest if ":" in a and not a.startswith("-")]
            if command in ("show", "cat-file") and shown and shown[0]:
                return _with(
                    found, path=_join(where, shown[0])
                )  # git show REV:path: a search of that path
            blamed = [a for a in rest if not a.startswith("-")]
            if command in ("blame", "annotate") and blamed:
                return _with(found, path=_join(where, blamed[-1]))
            if (
                any(_PATCH.fullmatch(a) for a in rest)
                or (
                    command in ("show", "diff")
                    and not any(a.partition("=")[0] in _NO_PATCH for a in rest)
                )
                or (command == "format-patch" and "--stdout" in rest)
            ):
                return _with(found, path=where)  # patch text: a search of the project, as before
        run, scope = None, None
        if head == "find":
            for flag in ("-exec", "-execdir"):
                if flag in words and words.index(flag) + 1 < len(words):
                    run, scope = (
                        words[words.index(flag) + 1],
                        _producer(words[: words.index(flag)], base),
                    )
        elif head == "xargs":
            rest = [a for a in words[1:] if a.startswith("-") or a.isdigit()]  # options, roughly
            run = words[1 + len(rest)] if len(words) > 1 + len(rest) else None
            scope = _producer(feeding[k - 1], base) if k else None
        if run is not None and posixpath.basename(run) in _PASSERS:
            return _within(found, scope) if scope is not None else found
    return _OTHER


def _producer_files(head: str, args: list[str]) -> list[str]:
    """The file a command of ``_PRODUCERS`` prints: after an input redirect ``<``, else its operands (``tr`` reads
    only its input; ``uniq``'s second operand is its output). None for a bounded byte count."""
    if any(a.partition("=")[0] in _BOUNDED or (a.startswith("-l") and head == "xxd") for a in args):
        return []
    if "<" in args and args.index("<") + 1 < len(args):
        return [args[args.index("<") + 1]]
    operands, i, takes = [], 0, _PRODUCERS[head]
    while i < len(args):
        arg = args[i]
        i += 1
        if arg in takes or arg in _REDIRECTS:
            i += 1  # an option's value, or the target of ``> out``, ``2> err``: not an input
        elif arg != "-" and not arg.startswith("-") and not arg.isdigit():
            operands.append(arg)
    if head == "tr":
        return []
    return operands[:1] if head == "uniq" else operands


def _passer_files(head: str, args: list[str]) -> list[str]:
    """The files a command of ``_PASSERS`` prints (its program or script is not one)."""
    if head in ("head", "tail"):
        path = _last_operand(args, takes_value={"-n", "-c", "--lines", "--bytes"})
        return [path] if path else []
    valued = {
        "sed": ("-e", "-f", "--expression", "--file"),
        "awk": ("-f", "-v", "-F"),
        "gawk": ("-f", "-v", "-F"),
    }
    takes = valued.get(head, ())
    operands, script_given, i = [], head not in valued, 0
    while i < len(args):
        arg = args[i]
        i += 1
        if arg in takes:
            script_given |= arg in ("-e", "-f", "--expression", "--file")
            i += 1
        elif not arg.startswith(("-", "+")) and "=" not in arg:
            operands.append(arg)
    return operands if script_given else operands[1:]
