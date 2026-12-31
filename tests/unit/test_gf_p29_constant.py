"""``context constant --full`` and ``--key`` for rows of a table (docs/reference/graph-first.md §2.1). Made-up code only."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
from typer.testing import CliRunner

from ananke.plexus.cli.app import app
from ananke.plexus.context import ContextError
from ananke.plexus.questions import constant

HEAD = '''"""Glazes."""
from pots import Glaze

# not part of it
GLAZES = {
    # the reds
    "ember": Glaze(
        cone=6,
        note="a long note that stands here only to be cut when an entry is squeezed on one line of an answer, "
             "since such a line holds a hundred and sixty characters at the most",
    ),
    "moss": Glaze(cone=5),  # green
}
TOUCHES = (
    ("kiln.py", "fire", "write", 3),
    ("shelf.py", "stack", "read", 1),
    ("kiln.py", "cool", "read", 2),
)
WHEELS = [Glaze("ash", 4), Glaze("salt", 9)]
FLAT = {"a": 1, "b": 2}
MERGED = GLAZES | {
    "x": 1
}
'''


@pytest.fixture
def shop(tmp_path: Path) -> Path:
    rows = "".join(f'    ("row{i}", {i}, "word{i}"),\n' for i in range(300))
    (tmp_path / "glazes.py").write_text(HEAD + f"MANY = (\n{rows})\n")
    git = ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid"]
    for args in (["init", "-q"], ["add", "."], ["commit", "-qm", "1"]):
        subprocess.run([*git, *args], cwd=tmp_path, check=True)
    return tmp_path


def test_full_is_the_value_as_written(shop: Path) -> None:
    text = constant(shop, "GLAZES", full=True)["text"]
    for part in ("rows 1-2 of 2 (lines 7-12)", "    # the reds", "        cone=6,", "characters at the most",
                 '"moss": Glaze(cone=5),  # green'):  # fmt: skip
        assert part in text, text
    assert "not part of it" not in text and "used by" not in text and "more rows" not in text


def test_full_is_cut_at_whole_rows_and_the_next_command_gives_the_rest(shop: Path) -> None:
    seen: list[str] = []
    args = ["constant", "MANY", "--full", "--budget", "900"]
    for _ in range(20):
        done = CliRunner().invoke(app, ["context", *args, "--project", str(shop)])
        assert done.exit_code == 0, done.output
        seen += [line for line in done.output.splitlines() if line.startswith('    ("row')]
        more = next((x for x in done.output.splitlines() if "more rows: " in x), None)
        if more is None:
            break
        args = [*more.partition("ananke context ")[2].split(), "--budget", "900"]
    assert seen == [f'    ("row{i}", {i}, "word{i}"),' for i in range(300)]


def test_a_row_larger_than_the_budget_is_still_given(shop: Path) -> None:
    text = constant(shop, "GLAZES", full=True, budget=1)["text"]
    assert (
        "cone=6" in text
        and "... 1 more rows: ananke context constant GLAZES --path glazes.py --full --from 2"
        in text
    )


def test_a_value_that_is_no_collection_is_given_by_lines(shop: Path) -> None:
    text = constant(shop, "MERGED", full=True)["text"]
    assert "lines 1-3 of 3" in text and "MERGED = GLAZES | {" in text and '    "x": 1' in text


def test_rows_on_one_line_are_shown_once(shop: Path) -> None:
    text = constant(shop, "FLAT", full=True)["text"]
    assert text.count('FLAT = {"a": 1, "b": 2}') == 1 and "rows 1-2 of 2" in text


@pytest.mark.parametrize(
    ("name", "key", "parts"),
    [
        (
            "TOUCHES",
            "kiln.py",
            ['("kiln.py", "fire", "write", 3)', '("kiln.py", "cool", "read", 2)'],
        ),
        ("WHEELS", "salt", ['Glaze("salt", 9)']),
        ("GLAZES", "ember", ["cone=6", "characters at the most"]),  # one line would cut it
        ("MANY", "row217", ['("row217", 217, "word217")']),
    ],
)
def test_one_row_by_key_or_first_element(shop: Path, name: str, key: str, parts: list[str]) -> None:
    got = constant(shop, name, key=key)
    assert got["found"] and all(p in got["text"] for p in parts), got["text"]
    assert "shelf.py" not in got["text"] and "word218" not in got["text"]


def test_keys_gives_the_keys_alone(shop: Path) -> None:
    many = ", ".join(f'"w{i}": "{i} pots"' for i in range(320))
    (shop / "glazes.py").write_text("BIG = {" + many + "}\n")
    text = constant(shop, "BIG", keys=True)["text"]
    assert "  320 keys: w0, w1, " in text and ", w299\n  ... and 20 more (--full" in text
    assert "pots" not in text and "w300" not in text


def test_a_short_entry_and_a_missing_key_answer_as_before(shop: Path) -> None:
    assert "  a: 1\n" in constant(shop, "FLAT", key="a")["text"]
    missing = constant(shop, "TOUCHES", key="none.py")
    assert not missing["found"] and "no entry with key none.py" in missing["text"]


def test_full_at_a_commit_and_the_options_that_do_not_go_together(shop: Path) -> None:
    (shop / "glazes.py").write_text("GLAZES = {}\n")
    done = CliRunner().invoke(
        app,
        [
            "context",
            "constant",
            "GLAZES",
            "--full",
            "--rev",
            "HEAD",
            "--budget",
            "1",
            "--project",
            str(shop),
        ],
    )
    assert "cone=6" in done.output and "--rev HEAD --full --from 2" in done.output
    for bad in (
        {"budget": 5},
        {"start": 2},
        {"full": True, "keys": True},
        {"full": True, "start": 0},
    ):
        with pytest.raises(ContextError):
            constant(shop, "GLAZES", **bad)  # type: ignore[arg-type]
