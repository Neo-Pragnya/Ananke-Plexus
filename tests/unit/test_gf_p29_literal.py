"""``context literal``: strings a search line by line cannot see, and the options in any place
(docs/reference/graph-first.md §2.1). Made-up code only."""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

import pytest
import typer
from typer.testing import CliRunner

from ananke.plexus.cli.app import app
from ananke.plexus.cli.context_cli import context_app
from ananke.plexus.questions import literal
from ananke.plexus.strings import spans

KILN = '''"""Kilns and the
firing of pots."""


def fire(name, heat):
    """Heat one kiln until the glaze
    has settled for good."""
    if heat > 9:
        raise ValueError("the kiln door is open and "
                         "the shelf is too hot")
    if heat < 0:
        raise ValueError(f"kiln {name} is too cold to fire at {heat} degrees")
    print("glaze %s must dry for a day" % name)
    print("say \\"no water\\" twice")
    return " ".join(["the pots", "are done"])
'''
TEST = '''def test_fire():
    """A pot that breaks is thrown away."""
    assert fire("k", 10) == "a broken shelf stops the firing"
    text = ("one long expected "
            "answer in a test")
'''


@pytest.fixture
def shop(tmp_path: Path) -> Path:
    (tmp_path / "tests").mkdir()
    (tmp_path / "kiln.py").write_text(KILN)
    (tmp_path / "tests" / "test_kiln.py").write_text(TEST)
    (tmp_path / "notes.md").write_text("The cellar is dry in winter.\n")
    for args in (["init", "-q"], ["add", "."]):
        subprocess.run(["git", *args], cwd=tmp_path, check=True)
    return tmp_path


@pytest.mark.parametrize(
    ("text", "row"),
    [
        ("is open and the shelf", ("kiln.py", "fire", False, False)),  # adjacent literals
        ("the kiln door is open and the shelf is too hot", ("kiln.py", "fire", False, False)),
        ("is too cold to fire", ("kiln.py", "fire", True, False)),  # a fixed part
        ("kiln k7 is too cold to fire at 3 degrees", ("kiln.py", "fire", True, False)),
        ("kiln {name} is too cold", ("kiln.py", "fire", True, False)),
        ("glaze red must dry for a day", ("kiln.py", "fire", True, False)),
        ('say "no water" twice', ("kiln.py", "fire", False, False)),  # written with escapes
        ("the pots are done", ("kiln.py", "fire", False, False)),
        ("a broken shelf stops", ("tests/test_kiln.py", "test_fire", False, True)),
        ("long expected answer in a test", ("tests/test_kiln.py", "test_fire", False, True)),
    ],
)
def test_a_string_is_found_however_it_is_written(shop: Path, text: str, row: Any) -> None:
    got = literal(shop, text)
    assert [(r["path"], r["symbol"], bool(r.get("partial")), r["test"]) for r in got["rows"]] == [
        row
    ], got["text"]
    assert ("(partial)" in got["text"]) is row[2] and ("  (test)" in got["text"]) is row[3]
    assert "searched: Python strings and docstrings, tests included" in got["text"]


@pytest.mark.parametrize(
    ("text", "where"),
    [
        ("until the glaze has settled", "kiln.py:6  (docstring of fire)"),  # wrapped
        ("Kilns and the firing", "kiln.py:1  (docstring of the module)"),
        ("Heat one kiln", "kiln.py:6  (docstring of fire)"),
        ("breaks is thrown away", "tests/test_kiln.py:2  (docstring of test_fire)"),
    ],
)
def test_a_docstring_is_found_and_says_so(shop: Path, text: str, where: str) -> None:
    got = literal(shop, text)
    assert where in got["text"] and got["rows"] == [] and got["found"], got["text"]


def test_a_phrase_of_a_document_is_a_mention(shop: Path) -> None:
    got = literal(shop, "cellar is dry")
    assert got["mentions"] == ["notes.md:1"] and got["match"] == "contains"


def test_what_is_not_there_is_not_found_and_a_file_without_a_tree_is_told(shop: Path) -> None:
    (shop / "broken.py").write_text("def (:\n    'glaze never melts at noon'\n")
    subprocess.run(["git", "add", "."], cwd=shop, check=True)
    got = literal(shop, "glaze never burns at noon")
    assert not got["rows"] and not got["mentions"]
    assert "cannot tell: not readable as Python: broken.py" in got["text"], got["text"]


@pytest.mark.parametrize(
    ("query", "text", "want"),
    [
        ("kiln k1 is hot", "kiln \0 is hot", True),
        ("k1 is hot now", "kiln \0 is hot now", True),
        ("kiln k1 is", "kiln \0 is hot", True),
        ("kiln k1 is cold", "kiln \0 is hot", False),
        ("a quite different long sentence is hot", "kiln \0 is hot", False),
        ("anything at all", "\0", False),
        ("plain", "plain", False),
    ],
)
def test_a_gap_stands_for_a_value_and_half_the_words_must_be_fixed(
    query: str, text: str, want: bool
) -> None:
    assert spans(query, text) is want


# ── the options, in any place ───────────────────────────────────────────────────────────────────────────────────

_VALUES = {"--project": ".", "--rev": "HEAD", "--path": "kiln.py", "--json": None}


def _commands() -> list[tuple[str, Any]]:
    group: Any = typer.main.get_command(context_app)  # typer may carry its own click
    return sorted(group.commands.items())


@pytest.mark.parametrize(("name", "command"), _commands(), ids=[n for n, _ in _commands()])
def test_common_options_parse_before_and_after_the_positionals(name: str, command: Any) -> None:
    """The class, not one command: every ``context`` subcommand takes ``--project``, and what it has of ``--rev``,
    ``--path`` and ``--json``, on either side of its positionals."""
    if hasattr(command, "commands"):
        assert name in {"cache", "evalset", "misses"}
        return
    known = {o for p in command.params if p.param_type_name == "option" for o in p.opts}
    words = [
        "x"
        for p in command.params
        if p.param_type_name == "argument"
        for _ in range(max(1, p.nargs))
    ]
    needed: list[str] = []
    for p in command.params:
        if p.param_type_name == "option" and p.required:
            needed += [p.opts[0], "x"]
    assert "--project" in known, name
    for option, value in _VALUES.items():
        if option not in known:
            continue
        given = [option] if value is None else [option, value]
        for args in (
            [*given, *words, *needed],
            [*words, *given, *needed],
            [*words, *needed, *given],
        ):
            ctx = command.make_context(name, list(args), resilient_parsing=False)
            assert not ctx.args, (name, args)


@pytest.mark.parametrize("name", ["literal", "symbol", "constant", "callers", "tests"])
def test_a_question_takes_rev_path_and_json(name: str) -> None:
    command = dict(_commands())[name]
    known = {o for p in command.params if p.param_type_name == "option" for o in p.opts}
    assert {"--project", "--rev", "--path", "--json"} <= known


def test_the_match_said_is_the_match_asked_also_beside_a_constant(shop: Path) -> None:
    (shop / "kinds.py").write_text('KINDS = ("ember_glow", "ash")\n')
    got = literal(shop, "ember_glow")
    assert got["constants"] and got["match"] == "contains"


def test_unquoted_words_are_one_text(shop: Path) -> None:
    """A script that passes its text without quotes used to be refused as "unexpected extra argument"."""
    args = ["context", "literal", "is", "too", "cold", "--project", str(shop)]
    done = CliRunner().invoke(app, args)
    assert done.exit_code == 0 and 'literal "is too cold"' in done.output


def test_literal_runs_from_another_folder_with_project_last(shop: Path, tmp_path: Path) -> None:
    for args in (
        ["literal", "is too cold", "--project", str(shop)],
        ["literal", "--project", str(shop), "is too cold"],
    ):
        done = CliRunner().invoke(app, ["context", *args])
        assert done.exit_code == 0 and "kiln.py" in done.output, done.output
