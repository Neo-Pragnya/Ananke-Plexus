"""Every road that builds or loads the code graph leaves ``.ananke/context/names.txt`` (graph-first.md §3.1).

The guard tells a code name from plain text with that file, so a command that builds the graph but does not write
it leaves the guard blind in that worktree. The lists below are closed: a new ``ananke context`` command or a new
``ananke.context.*`` tool fails here until it is put in one of them, and one in the "builds" list fails until it
leaves the file.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from collections.abc import Iterator
from pathlib import Path

import pytest
from typer.testing import CliRunner

from ananke.plexus.guard.shell import GRAPH_COMMANDS

_HERE = Path(__file__).resolve().parent
_FIXTURE = _HERE.parent / "fixtures" / "graph_first" / "project"
_CHECKOUT_ANANKE = (
    Path(
        subprocess.run(
            ["git", "-C", str(_HERE), "rev-parse", "--path-format=absolute", "--git-common-dir"],
            capture_output=True,
            text=True,
            check=False,
        ).stdout.strip()
        or _HERE
    )
    / "ananke"
)

# ``ananke context CMD``: the arguments a run needs (``{root}`` and ``{cases}`` are filled in). Each must leave
# names.txt in a worktree that had none.
BUILDS: dict[str, list[str]] = {
    "map": [],
    "outline": ["larder/pricing.py"],
    "symbol": ["price_order"],
    "callers": ["price_order"],
    "ask": ["which code prices an order"],
    "eval": ["{cases}"],
    "observe": ["{cases}", "--budgets", "500"],
    "config": ["LARDER_DB_URL"],
    "tests": ["price_order"],
    "benchmark": [],
    "handlers": ["ValueError"],
    "inherits": ["Store"],
    "flow": ["price_order", "--returns"],
    "calls": ["--from", "price_order", "--to", "round"],
    "changed": ["--base", "HEAD"],
    "doc": ["README.md"],
}
# ``ananke context CMD`` that answers without keeping a graph, and why: not held to leave names.txt.
WITHOUT_GRAPH: dict[str, str] = {
    "literal": "reads the per-file facts (facts.json), never the graph",
    "constant": "reads the per-file facts (facts.json), never the graph",
    "table": "reads the per-file facts (facts.json); the graph only for a writer naming its table by a parameter",
    "attribute": "parses the Python files whose text has the word, never the graph",
    "fileops": "parses the Python files whose text names a callable of its table, never the graph",
    "params": "parses the Python files whose text has the word, never the graph",
    "refs": "builds the graph in memory through editing.references, which promises to write nothing",
    "replace": "as refs (dry run unless --write)",
    "insert": "as refs (dry run unless --write)",
    "rename": "as refs (dry run unless --write)",
}
# ``ananke context CMD`` that neither builds nor loads the graph, and why.
NO_GRAPH: dict[str, str] = {
    "enable": "writes assistant settings and instruction blocks",
    "disable": "undoes enable",
    "status": "reports which tools are installed",
    "pack": "packs chosen files with repomix",
    "export": "writes the clean tree of one commit and its marker (exports.py)",
    "miss": "records a miss in the board",
    "usage": "reads the board's ledger",
    "misses": "reads the board's misses (group: list, export)",
    "cache": "reports on, prunes or clears the shared fragment cache (group)",
    "evalset": "runs this build's commands in a clone outside the repository it reads (group: check, run)",
}
# ``ananke.context.*`` tools of the tool server: arguments, or ``None`` for a tool that builds no graph (miss,
# usage) or answers from the facts alone (literal, constant, table, as in WITHOUT_GRAPH).
TOOLS: dict[str, dict[str, object] | None] = {
    "map": {},
    "outline": {"path": "larder/pricing.py"},
    "symbol": {"name": "price_order"},
    "callers": {"name": "price_order"},
    "literal": None,
    "constant": None,
    "table": None,
    "config": {"key": "LARDER_DB_URL"},
    "tests": {"target": "price_order"},
    "handlers": {"exception": "ValueError"},
    "attribute": None,
    "fileops": None,
    "inherits": {"name": "Store"},
    "params": None,
    "flow": {"name": "price_order", "returns": True},
    "calls": {"from": ["price_order"], "to": "round"},
    "changed": {"base": "HEAD"},
    "ask": {"question": "which code prices an order"},
    "miss": None,
    "usage": None,
}


def _listing() -> list[str]:
    if not _CHECKOUT_ANANKE.is_dir():
        return []
    return sorted(
        # names only: the board there is shared with live hooks of other sessions, so its size and time move
        p.relative_to(_CHECKOUT_ANANKE).as_posix()
        for p in _CHECKOUT_ANANKE.rglob("*")
        if "cache" not in p.relative_to(_CHECKOUT_ANANKE).parts[:1]
        and not p.name.startswith("board.sqlite-")
    )


@pytest.fixture(autouse=True, scope="module")
def checkout_untouched() -> Iterator[None]:
    """Nothing here may write the checkout's own board or hooks (the shared cache is extended by any graph read)."""
    before = _listing()
    yield
    assert _listing() == before, f"{_CHECKOUT_ANANKE} changed during {__name__}"


def _git(cwd: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-C", str(cwd), *args],
        check=True,
        capture_output=True,
        env={**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid",
             "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.invalid"},
    )  # fmt: skip


@pytest.fixture(scope="module")
def template(tmp_path_factory: pytest.TempPathFactory) -> Path:
    root = tmp_path_factory.mktemp("names-roads") / "repo"
    shutil.copytree(_FIXTURE, root)
    _git(root, "init", "-q", "-b", "main")
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "init")
    return root


@pytest.fixture
def fresh(template: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A clone with no ``.ananke/`` (a new worktree), a scratch HOME, and the case and snippet files beside it."""
    root = tmp_path / "repo"
    subprocess.run(
        ["git", "clone", "-q", str(template), str(root)], check=True, capture_output=True
    )
    assert not (root / ".ananke").exists()
    (tmp_path / "cases.json").write_text(
        '[{"question": "which code prices an order", "expect": ["price_order"]}]', encoding="utf-8"
    )
    (tmp_path / "snippet.py").write_text(
        "def price_order(order):\n    return 0\n", encoding="utf-8"
    )
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    return root


def _names(root: Path) -> Path:
    return root / ".ananke" / "context" / "names.txt"


def test_every_context_command_is_listed() -> None:
    from ananke.plexus.cli.app import app  # noqa: F401 - registers the cache group on the context app
    from ananke.plexus.cli.context_cli import context_app

    commands = {c.name or c.callback.__name__ for c in context_app.registered_commands}  # type: ignore[union-attr]
    commands |= {g.name for g in context_app.registered_groups if g.name}
    listed = [set(BUILDS), set(WITHOUT_GRAPH), set(NO_GRAPH)]
    every: set[str] = set().union(*listed)
    unlisted = commands - every
    assert not unlisted, (
        f"put {sorted(unlisted)} in BUILDS (and make it leave names.txt) or another list"
    )
    assert sum(len(x) for x in listed) == len(every), "a command is in two lists"
    assert every == commands, "a listed command no longer exists"


def test_the_guards_graph_commands_all_build() -> None:
    """A command the guard counts as a graph call builds the graph (and leaves names.txt) or reads the facts."""
    assert set(GRAPH_COMMANDS) <= set(BUILDS) | {
        "literal",
        "constant",
        "table",
        "attribute",
        "fileops",
        "params",
    }


@pytest.mark.parametrize("command", sorted(BUILDS))
def test_command_leaves_names_txt(fresh: Path, command: str) -> None:
    from ananke.plexus.cli.app import app

    fill = {
        "{root}": str(fresh),
        "{cases}": str(fresh.parent / "cases.json"),
        "{snippet}": str(fresh.parent / "snippet.py"),
    }
    args = [fill.get(a, a) for a in BUILDS[command]]
    result = CliRunner().invoke(app, ["context", command, *args, "--project", str(fresh)])
    assert result.exit_code in (0, 1), result.output
    assert _names(fresh).is_file(), (
        f"`ananke context {command}` built the graph but left no names.txt"
    )
    assert "price_order" in _names(fresh).read_text(encoding="utf-8").split()


def test_every_context_tool_is_listed() -> None:
    from ananke.plexus.mcp.jsonrpc import TOOL_SPECS

    tools = {
        n.removeprefix("ananke.context.") for n in TOOL_SPECS if n.startswith("ananke.context.")
    }
    assert tools == set(TOOLS), f"list {sorted(tools ^ set(TOOLS))} in TOOLS"


@pytest.mark.parametrize("tool", sorted(t for t, a in TOOLS.items() if a is not None))
def test_tool_leaves_names_txt(fresh: Path, tool: str) -> None:
    from ananke.plexus.mcp.tools import call_tool

    args = TOOLS[tool]
    assert args is not None
    out = call_tool(fresh, f"ananke.context.{tool}", dict(args))
    assert out.get("ok"), out
    assert _names(fresh).is_file(), (
        f"tool ananke.context.{tool} built the graph but left no names.txt"
    )


def test_names_written_on_a_kept_graph_hold_the_constants_too(fresh: Path) -> None:
    """A graph kept from an earlier build (names.txt since removed) writes the same names a build does."""
    from ananke.plexus.context import fresh_graph

    fresh_graph(fresh)
    built = _names(fresh).read_text(encoding="utf-8")
    _names(fresh).unlink()
    fresh_graph(fresh)  # served from graph.json
    assert _names(fresh).read_text(encoding="utf-8") == built
    assert "SUPPORTED_UNITS" in built.split()
