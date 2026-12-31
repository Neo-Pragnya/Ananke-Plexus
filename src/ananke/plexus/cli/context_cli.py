"""``ananke context``: spend fewer tokens on a repository."""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path
from typing import Any, Literal

import typer

context_app = typer.Typer(
    help="Spend fewer tokens on a repository: a small map, and the right tool for each question"
)
_PROJECT = typer.Option(Path("."), "--project", help="Repository root")


def _fail(exc: Exception) -> typer.Exit:
    typer.echo(f"error: {exc}", err=True)
    return typer.Exit(2)


@context_app.command("map")
def map_(
    project: Path = _PROJECT,
    budget: int = typer.Option(1500, "--budget", help="Most tokens the map may use"),
    refresh: bool = typer.Option(
        False, "--refresh", help="Rebuild even if the sources haven't changed"
    ),
    as_json: bool = typer.Option(False, "--json"),
    rank: bool = typer.Option(
        False, "--rank", help="Order files and symbols by importance, from the seeds if given"
    ),
    seed: list[str] = typer.Option([], "--seed", help="A file or symbol to rank from (repeat)"),
) -> None:
    """A small picture of the repository, rebuilt only when its sources change."""
    from ananke.plexus.context import ContextError, repo_map

    try:
        if rank or seed:
            from ananke.plexus.ranking import ranked_map

            result = ranked_map(project, seeds=list(seed), budget=budget, refresh=refresh)
        else:
            result = repo_map(project, budget=budget, refresh=refresh)
    except ContextError as exc:
        raise _fail(exc) from exc
    typer.echo(json.dumps(result, indent=1) if as_json else result["map"])


def _text(result: dict[str, object], as_json: bool) -> None:
    typer.echo(json.dumps(result, indent=1) if as_json else result["text"], nl=as_json)


_JSON = typer.Option(False, "--json")
_REV = typer.Option(
    None,
    "--rev",
    help="As it is at this commit (HEAD, MERGE_HEAD, a branch, tag or commit id); read-only, nothing checked out",
)
_AGAINST = typer.Option(
    None,
    "--against",
    help="Also at this commit: the rows only at --rev (or the working tree), only here, and in both",
)


def _at(project: Path, command: str, subject: str, rev: str | None, against: str | None,
        run: Any, *, own_rev: bool = False) -> dict[str, object]:  # fmt: skip
    """The command at ``--rev`` (and ``--against``) through ``revs.answer``; the working tree without them."""
    from ananke.plexus.revs import answer

    return answer(project, command, subject, rev, against, run, own_rev=own_rev)


@context_app.command("outline")
def outline(
    path: str,
    project: Path = _PROJECT,
    signatures: bool = typer.Option(False, "--signatures", help="Add each function's signature"),
    rev: str | None = _REV,
    against: str | None = _AGAINST,
    as_json: bool = _JSON,
) -> None:
    """What's in a file, for a fraction of the cost of reading it. Always current.

    A file holding merge conflict markers gives the outline of each side."""
    from ananke.plexus.context import ContextError
    from ananke.plexus.context import outline as run

    try:
        result = _at(project, "outline", f"outline {path}", rev, against,
                     lambda w: run(project, path, signatures=signatures, rev=w), own_rev=True)  # fmt: skip
        _text(result, as_json)
    except ContextError as exc:
        raise _fail(exc) from exc


@context_app.command("symbol")
def symbol(
    name: str,
    project: Path = _PROJECT,
    path: str | None = typer.Option(None, "--path", help="Only in this file"),
    history: bool = typer.Option(
        False,
        "--history",
        help="The commits where its own text changed (from git, at most 20 listed)",
    ),
    part: int | None = typer.Option(
        None, "--part", help="Of a definition cut at 400 lines: its Nth 400 lines"
    ),
    start: int | None = typer.Option(
        None, "--from", help="Of a long definition: from this line of the file on, 400 lines"
    ),
    rev: str | None = _REV,
    against: str | None = _AGAINST,
    as_json: bool = _JSON,
) -> None:
    """One function, method or class with its source. Always current.

    In a file holding merge conflict markers, the source of each side. A definition over 400 lines is cut, with the
    command for its next lines."""
    from ananke.plexus.context import ContextError
    from ananke.plexus.context import symbol as run

    try:
        if history:
            if part is not None or start is not None:
                raise ContextError("INVALID_REQUEST", "--history takes neither --part nor --from")
            from ananke.plexus.defhistory import symbol_history

            _answer(symbol_history(project, name, path=path, rev=rev), as_json)
            return
        result = _at(project, "symbol", f"symbol {name}", rev, against,
                     lambda w: run(project, name, path=path, rev=w, part=part, start=start),
                     own_rev=True)  # fmt: skip
        _text(result, as_json)
    except ContextError as exc:
        raise _fail(exc) from exc


@context_app.command("callers")
def callers(
    name: str,
    project: Path = _PROJECT,
    path: str | None = typer.Option(
        None,
        "--path",
        help="Only the symbol in this file; for a library name (json.loads), its uses in this file or folder",
    ),
    outside: str | None = typer.Option(
        None, "--outside", help="Leave out uses in this file or folder (its own uses, say)"
    ),
    with_: str | None = typer.Option(
        None, "--with", help="Only the calls passing this keyword: KW or KW=VALUE (a literal)"
    ),
    args: bool = typer.Option(False, "--args", help="Every call, with its arguments as written"),
    rev: str | None = _REV,
    against: str | None = _AGAINST,
    as_json: bool = _JSON,
) -> None:
    """What calls or inherits from a symbol, and text matches the graph couldn't resolve. Always current.

    ``.NAME`` (a leading dot): every use of that attribute or method on any object, grouped by file."""
    from ananke.plexus.context import ContextError
    from ananke.plexus.context import callers as run

    try:
        if with_ is not None:
            from ananke.plexus.shapes import keyword_calls

            result = _at(project, "callers", f"callers {name}", rev, against,
                         lambda _w: keyword_calls(project, name, with_, path=path, outside=outside))  # fmt: skip
            _answer(result, as_json)
            return
        if args:
            from ananke.plexus.shapes import call_lines

            result = _at(project, "callers", f"callers {name}", rev, against,
                         lambda _w: call_lines(project, name, path=path, outside=outside))  # fmt: skip
            _answer(result, as_json)
            return
        result = _at(project, "callers", f"callers {name}", rev, against,
                     lambda _w: run(project, name, path=path, outside=outside))  # fmt: skip
        _text(result, as_json)
    except ContextError as exc:
        raise _fail(exc) from exc


@context_app.command("enable")
def enable(
    project: Path = _PROJECT,
    client: list[str] = typer.Option(
        [],
        "--client",
        help="claude-code, codex, copilot, kiro, cursor, amazon-q or all (repeat). Default: detect",
    ),
    session_map: bool = typer.Option(
        False,
        "--session-map/--no-session-map",
        help="Claude Code: also load the map at the start of every session, which costs its tokens each time",
    ),
    local: bool = typer.Option(
        False,
        "--local",
        help="Keep it to yourself: nothing goes in a commit, and tracked files are left alone",
    ),
    dry_run: bool = typer.Option(
        False, "--dry-run", help="Say what would change, and change nothing"
    ),
    hooks: bool = typer.Option(
        False, "--hooks", help="Add the ananke-guard hook in each assistant that offers hooks"
    ),
    tool_server: bool = typer.Option(
        False, "--tool-server", help="Add an ananke tool-server entry for each assistant"
    ),
    git_hooks: bool = typer.Option(
        False, "--git-hooks", help="Add pre-commit and pre-push checks against the task's claim"
    ),
    enforce: bool = typer.Option(
        False,
        "--enforce",
        help="All of --hooks, --tool-server and --git-hooks, and instructions that name the read rule",
    ),
    user: bool = typer.Option(
        False, "--user", help="Write the assistants' user-level files instead of the project's"
    ),
    project_hooks: bool = typer.Option(
        False,
        "--project-hooks",
        help="With --hooks: write the project hook even when a user-level hook already runs ananke-guard",
    ),
) -> None:
    """Make this project use the graph by default, for the assistants you use."""
    from ananke.plexus.context import ContextError
    from ananke.plexus.context import enable as run

    try:
        typer.echo(
            json.dumps(
                run(
                    project,
                    clients=list(client),
                    session_map=session_map,
                    local=local,
                    dry_run=dry_run,
                    hooks=hooks,
                    tool_server=tool_server,
                    git_hooks=git_hooks,
                    enforce=enforce,
                    user=user,
                    project_hooks=project_hooks,
                ),
                indent=1,
            )
        )
    except ContextError as exc:
        raise _fail(exc) from exc


@context_app.command("disable")
def disable(
    project: Path = _PROJECT,
    dry_run: bool = typer.Option(
        False, "--dry-run", help="Say what would be removed, and remove nothing"
    ),
    user: bool = typer.Option(
        False, "--user", help="Also take ananke's entries out of the assistants' user-level files"
    ),
) -> None:
    """Remove exactly what enable added, for every assistant."""
    from ananke.plexus.context import ContextError
    from ananke.plexus.context import disable as run

    try:
        typer.echo(json.dumps(run(project, dry_run=dry_run, user=user), indent=1))
    except ContextError as exc:
        raise _fail(exc) from exc


@context_app.command("status")
def status(
    project: Path = _PROJECT,
    guard: bool = typer.Option(
        False,
        "--guard",
        help="Instead: is the guard switched on here, by which source, and which hooks run it (changes nothing)",
    ),
) -> None:
    """Which tools are ready, what each is for, and how to get the missing ones."""
    if guard:
        from ananke.plexus.context_enable import guard_status

        typer.echo(guard_status(project)["text"], nl=False)
        return
    from ananke.plexus.context import status as read

    typer.echo(json.dumps(read(project), indent=1))


@context_app.command("pack")
def pack(
    include: list[str] = typer.Option(
        ..., "--include", help="Files to pack, such as 'src/**/*.py' (repeat)"
    ),
    project: Path = _PROJECT,
    compress: bool = typer.Option(True, "--compress/--no-compress"),
    output: Path | None = typer.Option(None, "--output"),
) -> None:
    """Pack chosen files with repomix, compressed."""
    from ananke.plexus.context import ContextError
    from ananke.plexus.context import pack as run

    try:
        typer.echo(
            json.dumps(
                run(project, include=list(include), compress=compress, output=output), indent=1
            )
        )
    except ContextError as exc:
        raise _fail(exc) from exc


@context_app.command("benchmark")
def benchmark(project: Path = _PROJECT) -> None:
    """What a first look costs here, each way."""
    from ananke.plexus.context import benchmark as run

    typer.echo(json.dumps(run(project), indent=1))


@context_app.command("ask")
def ask(
    question: str,
    budget: int = typer.Option(2000, "--budget", help="Most tokens to return"),
    project: Path = _PROJECT,
    as_json: bool = typer.Option(False, "--json"),
    seed: list[str] = typer.Option(
        [], "--seed", help="A file or symbol the task starts from; ranks from it (repeat)"
    ),
) -> None:
    """The code a question is about, within a token budget: the best matching symbols with their source, then what
    calls them and what they call. Kept for this snapshot of the repository, so asking again is free."""
    from ananke.plexus.retrieval import ask as run
    from ananke.plexus.retrieval import to_text

    if not 100 <= budget <= 50_000:
        typer.echo("budget must be between 100 and 50000", err=True)
        raise typer.Exit(2)
    if seed:
        from ananke.plexus.ranking import ask_seeded

        out = ask_seeded(project, question, seeds=list(seed), budget=budget)
    else:
        out = run(project, question, budget=budget)
    typer.echo(json.dumps(out, indent=1) if as_json else to_text(out), nl=not as_json)
    if not out["plan"]:
        raise typer.Exit(1)


@context_app.command("eval")
def evaluate(
    cases: Path,
    budget: int = typer.Option(2000, "--budget", help="Token budget per question"),
    project: Path = _PROJECT,
    by_class: bool = typer.Option(
        False, "--by-class", help='Add recall per "class" of question (key by_class)'
    ),
    gate: float | None = typer.Option(
        None, "--gate", help="Exit 1 when overall recall is below this (0 to 1)"
    ),
    gate_class: list[str] = typer.Option(
        [], "--gate-class", help="CLASS=RECALL: exit 1 when that class is below it (repeat)"
    ),
) -> None:
    """Recall and token cost on a list of questions ([{"question": ..., "expect": ["symbol", ...]}]), against
    reading every file that contains one of the question's words."""
    from ananke.plexus.retrieval import by_class as group
    from ananke.plexus.retrieval import evaluate as run
    from ananke.plexus.retrieval import gate_failures

    class_gates = _class_gates(gate_class)
    try:
        data = json.loads(cases.read_text(encoding="utf-8"))
        if not isinstance(data, list) or not all(
            isinstance(c, dict) and c.get("question") for c in data
        ):
            raise ValueError("not a list of questions")
    except (OSError, ValueError) as exc:
        typer.echo(
            f'{cases}: expected a JSON list of {{"question": ..., "expect": [...]}} ({exc})',
            err=True,
        )
        raise typer.Exit(2) from exc
    result = run(project, data, budget=budget)
    groups = group(data, result["questions"])
    if by_class:
        result["by_class"] = groups
    typer.echo(json.dumps(result, indent=1))
    failures = gate_failures(result["recall"], groups, gate, class_gates)
    for failure in failures:
        typer.echo(f"error: {failure} (GATE_FAILED)", err=True)
    if failures:
        raise typer.Exit(1)


def _class_gates(raw: list[str]) -> dict[str, float]:
    gates: dict[str, float] = {}
    for item in raw:
        name, sep, value = item.partition("=")
        try:
            if not sep or not name:
                raise ValueError(item)
            gates[name] = float(value)
        except ValueError as exc:
            typer.echo(
                f"error: --gate-class takes CLASS=RECALL, got {item!r} (INVALID_REQUEST)", err=True
            )
            raise typer.Exit(2) from exc
    return gates


# ── graph-first questions, misses and usage (docs/reference/graph-first.md §2.1-2.2) ─────────────────────────────
# Thin delegates: the work is in ananke.plexus.questions and ananke.plexus.usage.


def _answer(result: dict[str, object], as_json: bool) -> None:
    """Print a question's answer; exit 1 when it found nothing."""
    _text(result, as_json)
    if not result.get("found"):
        raise typer.Exit(1)


@context_app.command("literal")
def literal(
    words: list[str] = typer.Argument(
        ..., metavar="TEXT", help="The text; words are joined by one space"
    ),
    project: Path = _PROJECT,
    path: str | None = typer.Option(None, "--path", help="Only in this file or folder"),
    exact: bool = typer.Option(False, "--exact", help="The whole string, not a part of it"),
    prefix: bool = typer.Option(False, "--prefix", help="Strings that start with TEXT"),
    history: bool = typer.Option(
        False, "--history", help="The commits where its count in tracked files changed (from git)"
    ),
    rev: str | None = _REV,
    as_json: bool = _JSON,
) -> None:
    """Code that raises, compares, passes or registers a string, such as an error reason or an event type."""
    from ananke.plexus.context import ContextError
    from ananke.plexus.questions import literal as run

    text = " ".join(words)
    if exact and prefix:
        typer.echo("error: use --exact or --prefix, not both (INVALID_REQUEST)", err=True)
        raise typer.Exit(2)
    try:
        if history:
            from ananke.plexus.questions import literal_history

            _answer(literal_history(project, text, path=path, rev=rev), as_json)
            return
        match: Literal["exact", "prefix", "contains"] = (
            "exact" if exact else "prefix" if prefix else "contains"
        )
        result = _at(project, "literal", f"literal {text}", rev, None,
                     lambda _w: run(project, text, path=path, match=match))  # fmt: skip
    except ContextError as exc:
        raise _fail(exc) from exc
    _answer(result, as_json)


@context_app.command("constant")
def constant(
    name: str,
    project: Path = _PROJECT,
    path: str | None = typer.Option(None, "--path", help="Only the constant in this file"),
    candidates: bool = typer.Option(
        False, "--candidates", help="Also strings of the same shape in this package that it lacks"
    ),
    key: str | None = typer.Option(
        None, "--key", help="One entry or row: by key, or by its first element"
    ),
    value: str | None = typer.Option(
        None, "--value", help="Only the entries whose value holds this text"
    ),
    keys: bool = typer.Option(False, "--keys", help="The keys (or members) alone, bounded"),
    full: bool = typer.Option(False, "--full", help="The whole value as written, within --budget"),
    budget: int | None = typer.Option(
        None, "--budget", help="With --full: about how many tokens (default 2500)"
    ),
    start: int = typer.Option(1, "--from", help="With --full: the first row to show"),
    rev: str | None = _REV,
    as_json: bool = _JSON,
) -> None:
    """Where an upper-case constant is defined, its members, entries and who uses it; --keys, --key, --value: of its entries."""
    from ananke.plexus.context import ContextError
    from ananke.plexus.questions import constant as run

    try:
        result = _at(project, "constant", f"constant {name}", rev, None,
                     lambda _w: run(project, name, path=path, candidates=candidates, key=key,
                                    value=value, keys=keys, full=full, budget=budget,
                                    start=start))  # fmt: skip
    except ContextError as exc:
        raise _fail(exc) from exc
    _answer(result, as_json)


@context_app.command("inherits")
def inherits(
    name: str = typer.Argument(
        ..., help="CLASS, CLASS.METHOD, or .METHOD (every class that defines it)"
    ),
    project: Path = _PROJECT,
    path: str | None = typer.Option(None, "--path", help="Only the class in this file or folder"),
    rev: str | None = _REV,
    as_json: bool = _JSON,
) -> None:
    """A class's bases (library ones named, marked external), method order and subclasses at every level.

    CLASS.METHOD: what it overrides, who overrides it, and where its super() call goes for each class below."""
    from ananke.plexus.context import ContextError
    from ananke.plexus.inheritance import inherits as run

    try:
        result = _at(project, "inherits", f"inherits {name}", rev, None,
                     lambda _w: run(project, name, path=path))  # fmt: skip
    except ContextError as exc:
        raise _fail(exc) from exc
    _answer(result, as_json)


@context_app.command("params")
def params(
    name: str = typer.Argument(..., help="A parameter name"),
    project: Path = _PROJECT,
    annotation: str | None = typer.Option(
        None, "--annotation", help="Only when its annotation holds this text"
    ),
    default: str | None = typer.Option(
        None, "--default", help="Only when its default holds this text"
    ),
    path: str | None = typer.Option(None, "--path", help="Only in this file or folder"),
    rev: str | None = _REV,
    as_json: bool = _JSON,
) -> None:
    """Which functions and methods take a parameter of this name, and which calls pass it by keyword."""
    from ananke.plexus.context import ContextError
    from ananke.plexus.params import params as run

    try:
        result = _at(project, "params", f"params {name}", rev, None,
                     lambda _w: run(project, name, annotation=annotation, default=default, path=path))  # fmt: skip
    except ContextError as exc:
        raise _fail(exc) from exc
    _answer(result, as_json)


@context_app.command("flow")
def flow(
    name: str = typer.Argument(
        ..., help="FUNCTION.PARAM (where its value comes from), or FUNCTION with --returns"
    ),
    project: Path = _PROJECT,
    returns: bool = typer.Option(
        False, "--returns", help="Where its result goes at each call site"
    ),
    depth: int = typer.Option(
        1, "--depth", help="Follow parameters and returns again, up to 3 hops"
    ),
    path: str | None = typer.Option(None, "--path", help="Only the definition in this file"),
    forward: bool = typer.Option(
        False, "--forward", help="Where the parameter's value goes: the functions it is passed to"
    ),
    tables: bool = typer.Option(
        False, "--tables", help="With --forward: the SQL tables each function reached writes"
    ),
    check: str | None = typer.Option(
        None,
        "--check",
        help="With --forward: whether each function reached calls this (as `calls --to`)",
    ),
    rev: str | None = _REV,
    as_json: bool = _JSON,
) -> None:
    """One hop of value flow at each resolved call site: what is passed as a parameter, or what is done with the
    result (bound, passed on, returned, compared, discarded); dynamic forms are "cannot tell". With --forward, the
    functions a parameter's value is passed on to (derived when changed on the way)."""
    from ananke.plexus.context import ContextError
    from ananke.plexus.flow import flow as run

    try:
        result = _at(project, "flow", f"flow {name}", rev, None,
                     lambda _w: run(project, name, returns=returns, depth=depth, path=path, forward=forward,
                                    tables=tables, check=check))  # fmt: skip
    except ContextError as exc:
        raise _fail(exc) from exc
    _answer(result, as_json)


@context_app.command("calls")
def calls(
    to: str | None = typer.Option(
        None,
        "--to",
        help="The call checked: name, module.name or .method (or per line in --from-file)",
    ),
    names: str | None = typer.Option(None, "--from", help="Comma-separated functions to check"),
    from_file: str | None = typer.Option(
        None,
        "--from-file",
        help="One function per line, optionally followed by its own call; - reads standard input",
    ),
    from_constant: str | None = typer.Option(
        None,
        "--from-constant",
        help='The rows of a constant: ("module", "function", "call") keys or members',
    ),
    from_class: str | None = typer.Option(None, "--from-class", help="Every method of this class"),
    project: Path = _PROJECT,
    path: str | None = typer.Option(None, "--path", help="Only definitions in this file"),
    rev: str | None = _REV,
    as_json: bool = _JSON,
) -> None:
    """Yes or no per function: does its body call --to (with the lines), in one bounded table."""
    from ananke.plexus.context import ContextError
    from ananke.plexus.flow import calls as run

    listed = names.split(",") if names else None
    text = None
    if from_file == "-":
        from_file, text = None, typer.get_text_stream("stdin").read()
    try:
        result = _at(project, "calls", f"calls --to {to or '(per line)'}", rev, None,
                     lambda _w: run(project, to, names=listed, from_file=from_file, from_class=from_class,
                                    path=path, from_constant=from_constant, text=text))  # fmt: skip
    except ContextError as exc:
        raise _fail(exc) from exc
    _answer(result, as_json)


@context_app.command("table")
def table(
    name: str,
    project: Path = _PROJECT,
    writes: bool = typer.Option(False, "--writes", help="Only the code that writes the table"),
    reads: bool = typer.Option(False, "--reads", help="Only the code that reads it"),
    verb: str | None = typer.Option(
        None, "--verb", help="Only statements of this verb (UPDATE, ...)"
    ),
    column: str | None = typer.Option(None, "--column", help="Only statements naming this column"),
    limit: int | None = typer.Option(
        None, "--limit", help="Show up to N rows (default 20, at most 1000)"
    ),
    history: bool = typer.Option(
        False, "--history", help="The commits where its CREATE TABLE statement changed (from git)"
    ),
    rev: str | None = _REV,
    as_json: bool = _JSON,
) -> None:
    """Code that reads and writes a SQL table, with the evidence."""
    from ananke.plexus.context import ContextError
    from ananke.plexus.questions import table as run

    if history:
        from ananke.plexus.defhistory import table_history

        try:
            _answer(table_history(project, name, rev=rev), as_json)
        except ContextError as exc:
            raise _fail(exc) from exc
        return
    if writes and reads:
        typer.echo("error: use --writes or --reads, not both (INVALID_REQUEST)", err=True)
        raise typer.Exit(2)
    try:
        mode: Literal["both", "writes", "reads"] = (
            "writes" if writes else "reads" if reads else "both"
        )
        result = _at(project, "table", f"table {name}", rev, None,
                     lambda _w: run(project, name, mode=mode, verb=verb, column=column, limit=limit))  # fmt: skip
    except ContextError as exc:
        raise _fail(exc) from exc
    _answer(result, as_json)


@context_app.command("attribute")
def attribute(
    name: str,
    project: Path = _PROJECT,
    cls: str | None = typer.Option(None, "--class", help="Only this class's attribute"),
    path: str | None = typer.Option(
        None, "--path", help="Only in this file (and its module level)"
    ),
    rev: str | None = _REV,
    as_json: bool = _JSON,
) -> None:
    """Where an attribute gets its value: assignments with the value, the default, then its reads.

    ``.NAME`` (a leading dot): every use of that attribute or method on any object, grouped by file."""
    from ananke.plexus.context import ContextError
    from ananke.plexus.shapes import attribute as run

    try:
        result = _at(project, "attribute", f"attribute {name}", rev, None,
                     lambda _w: run(project, name, cls=cls, path=path))  # fmt: skip
    except ContextError as exc:
        raise _fail(exc) from exc
    _answer(result, as_json)


@context_app.command("handlers")
def handlers(
    exception: str,
    project: Path = _PROJECT,
    path: str | None = typer.Option(None, "--path", help="Only in this file"),
    broad: bool = typer.Option(False, "--broad", help="Also list bare except and except Exception"),
    rev: str | None = _REV,
    as_json: bool = _JSON,
) -> None:
    """Which except clauses catch an exception, and what each does with it."""
    from ananke.plexus.context import ContextError
    from ananke.plexus.shapes import handlers as run

    try:
        result = _at(project, "handlers", f"handlers {exception}", rev, None,
                     lambda _w: run(project, exception, path=path, broad=broad))  # fmt: skip
    except ContextError as exc:
        raise _fail(exc) from exc
    _answer(result, as_json)


@context_app.command("fileops")
def fileops(
    path: str | None = typer.Argument(
        None, help="Only in this file or folder (default: everything)"
    ),
    project: Path = _PROJECT,
    kind: list[str] = typer.Option(
        [], "--kind", help="Only this kind: open, remove, rename, mode, truncate (repeat)"
    ),
    writes: bool = typer.Option(
        False, "--writes", help="Leave out opens whose literal mode proves them read-only"
    ),
    rev: str | None = _REV,
    as_json: bool = _JSON,
) -> None:
    """Every call of a file-system operation from a closed table (open, create, remove, rename, chmod, truncate),
    grouped by kind.

    Functions are resolved by import binding and the builtin open by scope; method forms such as .write_text are
    matched by name on any receiver."""
    from ananke.plexus.context import ContextError
    from ananke.plexus.fileops import fileops as run

    try:
        result = _at(project, "fileops", f"fileops {path or '.'}", rev, None,
                     lambda _w: run(project, path, kinds=list(kind), writes=writes))  # fmt: skip
    except ContextError as exc:
        raise _fail(exc) from exc
    _answer(result, as_json)


@context_app.command("config")
def config(key: str, project: Path = _PROJECT, as_json: bool = _JSON) -> None:
    """Code that reads a config key or an environment variable."""
    from ananke.plexus.context import ContextError
    from ananke.plexus.questions import config as run

    try:
        result = run(project, key)
    except ContextError as exc:
        raise _fail(exc) from exc
    _answer(result, as_json)


@context_app.command("tests")
def tests(
    target: str | None = typer.Argument(None, help="A symbol name or a file"),
    mentions: str | None = typer.Option(
        None, "--mentions", help="Instead: the tests whose source holds this name, word or path"
    ),
    project: Path = _PROJECT,
    depth: int = typer.Option(2, "--depth", help="Most calls or imports between test and target"),
    path: str | None = typer.Option(None, "--path", help="Only the symbol defined in this file"),
    rev: str | None = _REV,
    as_json: bool = _JSON,
) -> None:
    """Tests and fixtures that reach a symbol or file, nearest first, with the fixtures in force."""
    from ananke.plexus.context import ContextError
    from ananke.plexus.mentions import mentioning_tests
    from ananke.plexus.questions import tests as run

    if (target is None) == (mentions is None):
        typer.echo("error: give a symbol or file, or --mentions TEXT (INVALID_REQUEST)", err=True)
        raise typer.Exit(2)
    try:
        if mentions is not None:
            asked = mentions
            _answer(_at(project, "tests", f"tests --mentions {asked}", rev, None,
                        lambda _w: mentioning_tests(project, asked, path=path)), as_json)  # fmt: skip
            return
        target = str(target)
        result = _at(project, "tests", f"tests {target}", rev, None,
                     lambda _w: run(project, target, depth=depth, path=path))  # fmt: skip
    except ContextError as exc:
        raise _fail(exc) from exc
    _answer(result, as_json)


@context_app.command("changed")
def changed(
    base: str = typer.Option(..., "--base", help="The commit the change starts from"),
    head: str | None = typer.Option(
        None, "--head", help="The commit it ends at (default: the working tree)"
    ),
    project: Path = _PROJECT,
    only: str | None = typer.Option(
        None, "--only", help="One definition (NAME, Class.method) or one file, with longer lists"
    ),
    budget: int | None = typer.Option(
        None, "--budget", help="About how many tokens (default 2500)"
    ),
    tests_to_run: bool = typer.Option(
        False,
        "--tests-to-run",
        help="Only the test files the change reaches, one per line; after a tab, why, where "
        "only a fixture or a string leads to it",
    ),
    as_json: bool = _JSON,
) -> None:
    """A change between two commits: for each definition what it does now and no longer does, its callers (and those
    that no longer fit), new refusals with the writes before them, readers of what it changed, and its tests."""
    from ananke.plexus.changed import changed as run
    from ananke.plexus.context import ContextError

    try:
        result = run(project, base, head, only=only, budget=budget, tests_to_run=tests_to_run)
    except ContextError as exc:
        raise _fail(exc) from exc
    _answer(result, as_json)


@context_app.command("doc")
def doc(
    page: str = typer.Argument(..., help="A Markdown page, or a folder with --all"),
    project: Path = _PROJECT,
    every: bool = typer.Option(False, "--all", help="Every Markdown page of the folder, in short"),
    since: str | None = typer.Option(
        None, "--since", help="Only names whose definition changed since this commit"
    ),
    classes: bool = typer.Option(
        False, "--all-classes", help="List every class, not only those that are mostly right"
    ),
    rev: str | None = _REV,
    budget: int | None = typer.Option(
        None, "--budget", help="About how many tokens (default 1500; 4000 with --all)"
    ),
    as_json: bool = _JSON,
) -> None:
    """The code names, options and stated values a page writes, against the code: names not found, another signature
    or value, unknown options; a count of the rest (found elsewhere, texts no source holds, cannot tell). It says
    nothing about the prose."""
    from ananke.plexus.context import ContextError
    from ananke.plexus.docpage import doc as run

    try:
        result = _at(project, "doc", f"doc {page}", rev, None,
                     lambda _w: run(project, page, every=every, since=since, head=rev,
                                    budget=budget, classes=classes))  # fmt: skip
    except ContextError as exc:
        raise _fail(exc) from exc
    _answer(result, as_json)


@context_app.command("export")
def export_(
    rev: str = typer.Option(..., "--rev", help="The commit to write out"),
    to: Path = typer.Option(..., "--to", help="A new or empty folder outside the work tree"),
    project: Path = _PROJECT,
    as_json: bool = _JSON,
) -> None:
    """The clean tree of one commit in a folder, with a marker naming the repository and the commit, so the guard can
    say which graph command answers for a file there."""
    from ananke.plexus.context import ContextError
    from ananke.plexus.exports import export

    try:
        result = export(project, rev, to)
    except ContextError as exc:
        raise _fail(exc) from exc
    _text(result, as_json)


@context_app.command("miss")
def miss(
    question: str,
    project: Path = _PROJECT,
    ran: str | None = typer.Option(None, "--ran", help="The graph command you tried"),
    wanted: str | None = typer.Option(None, "--wanted", help="What a good answer would hold"),
    fallback: str | None = typer.Option(None, "--fallback", help="What you will run instead"),
    target: str | None = typer.Option(
        None, "--target", help="The file or name to unlock for this session"
    ),
    expect: list[str] = typer.Option(
        [], "--expect", help="A symbol the answer should name (repeat)"
    ),
) -> None:
    """Record that the graph could not answer; the read or search it was about is then allowed."""
    from ananke.plexus.context import ContextError
    from ananke.plexus.usage import record_miss

    try:
        result = record_miss(
            project,
            question,
            ran=ran,
            wanted=wanted,
            fallback=fallback,
            target=target,
            expect=list(expect),
        )
    except ContextError as exc:
        raise _fail(exc) from exc
    typer.echo(str(result["text"]))


misses_app = typer.Typer(help="Questions the graph could not answer, as agents recorded them")
context_app.add_typer(misses_app, name="misses")


def _since(raw: str | None) -> date | None:
    if raw is None:
        return None
    try:
        return date.fromisoformat(raw)
    except ValueError as exc:
        typer.echo("error: --since takes a date such as 2026-12-01 (INVALID_REQUEST)", err=True)
        raise typer.Exit(2) from exc


@misses_app.callback(invoke_without_command=True)
def misses(
    ctx: typer.Context,
    project: Path = _PROJECT,
    since: str | None = typer.Option(None, "--since", help="Only from this date (YYYY-MM-DD)"),
    unrecorded: bool = typer.Option(
        False,
        "--unrecorded",
        help="Refusals worked around with a plain read, with no miss recorded",
    ),
    as_json: bool = _JSON,
) -> None:
    """List recorded misses (question text as the agent wrote it), or the refusals nobody recorded one for."""
    if ctx.invoked_subcommand is not None:
        return
    from ananke.plexus.usage import misses as run

    if unrecorded:
        from ananke.plexus.usage import unrecorded as around

        found = around(project, since=_since(since))
        if as_json:
            typer.echo(json.dumps(found, indent=1))
            return
        for row in found:
            where = f" in {row['path']}" if row["path"] and row["path"] != row["target"] else ""
            answered = ", after a graph answer" if row["after_graph"] else ""
            typer.echo(
                f"{row['at']}  [{row['worktree']}] agent {row['agent'] or '-'}: {row['refused']} of {row['target']}"
                f"{where} refused, then {row['then'].replace('_', ' ')}{answered}"
            )
        typer.echo(f"{len(found)} refusals worked around with no miss recorded")
        return

    rows = run(project, since=_since(since))
    if as_json:
        typer.echo(json.dumps(rows, indent=1, default=str))
        return
    for row in rows:
        target = f"  [{row['target']}]" if row.get("target") else ""
        typer.echo(f"#{row.get('id')}  {row.get('question')}{target}")


@misses_app.command("export")
def misses_export(
    out: Path,
    project: Path = _PROJECT,
    labelled_only: bool = typer.Option(
        False, "--labelled-only", help="Only misses recorded with --expect"
    ),
) -> None:
    """Write misses as eval cases ({"question", "expect", "class": "miss"})."""
    from ananke.plexus.usage import export_misses

    written = export_misses(project, out, labelled_only=labelled_only)
    typer.echo(f"{written} cases written to {out}")


@context_app.command("usage")
def usage(
    project: Path = _PROJECT,
    by: str = typer.Option("session", "--by", help="session, agent, worktree or day"),
    agent: str | None = typer.Option(
        None, "--agent", help="One agent's line for a hand-back: its ANANKE_AGENT label, or its id"
    ),
    since: str | None = typer.Option(None, "--since", help="Only from this date (YYYY-MM-DD)"),
    as_json: bool = _JSON,
) -> None:
    """Graph calls, reads, searches, misses and the graph share, per group."""
    from ananke.plexus.usage import report

    if by not in ("session", "agent", "worktree", "day"):
        typer.echo("error: --by takes session, agent, worktree or day (INVALID_REQUEST)", err=True)
        raise typer.Exit(2)
    _text(report(project, by=by, since=_since(since), agent=agent), as_json)  # type: ignore[arg-type]


evalset_app = typer.Typer(
    help="Score this build on a question set kept outside any repository (a gate before a build goes live)"
)
context_app.add_typer(evalset_app, name="evalset")
_SET = typer.Option(..., "--set", help="The question set (JSONL), kept outside any repository")


@evalset_app.command("check")
def evalset_check(set_path: Path = _SET) -> None:
    """Check a set's form without running it."""
    from ananke.plexus.evalset import SetError, load

    try:
        qs = load(set_path)
    except SetError as exc:
        typer.echo(f"error: {exc}", err=True)
        raise typer.Exit(2) from exc
    typer.echo(
        f"set ok: {len(qs.questions)} questions, threshold {qs.threshold:.2f}, {qs.seconds}s each"
    )


@evalset_app.command("run")
def evalset_run(
    set_path: Path = _SET,
    repo: Path = typer.Option(..., "--repo", help="The repository to answer from (only read)"),
    rev: str | None = typer.Option(
        None, "--rev", help="At this commit (default: the set's rev, else HEAD)"
    ),
    build: str | None = typer.Option(None, "--build", help="A label for this build in the report"),
    work: Path | None = typer.Option(
        None, "--work", help="Keep the clone here between runs (outside the repository)"
    ),
    as_json: bool = _JSON,
) -> None:
    """Answer every question in a clone at the commit; exit 1 below the set's threshold."""
    from ananke.plexus.evalset import SetError, report, run

    try:
        result = run(set_path, repo, rev=rev, build=build, work=work)
    except SetError as exc:
        typer.echo(f"error: {exc}", err=True)
        raise typer.Exit(2) from exc
    typer.echo(json.dumps(result, indent=1) if as_json else report(result), nl=as_json)
    if not result["passed"]:
        raise typer.Exit(1)
