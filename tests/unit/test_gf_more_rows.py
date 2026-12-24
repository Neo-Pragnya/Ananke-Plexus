"""P16 E: two question forms from the misses, rebuilt on made-up code. ``context table T --limit N`` shows rows past
the first 20 (text and JSON); ``context callers NAME --args`` shows every call with its arguments as written.

Synthetic project in a scratch repository and HOME."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest
from typer.testing import CliRunner

from ananke.plexus import questions, shapes
from ananke.plexus.cli.app import app
from ananke.plexus.context import ContextError

_ENV = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid", "GIT_COMMITTER_NAME": "t",
        "GIT_COMMITTER_EMAIL": "t@example.invalid", "PATH": "/usr/bin:/bin:/usr/local/bin:/opt/homebrew/bin"}  # fmt: skip
DB = """import sqlite3


def _conn(path, role):
    return sqlite3.connect(path if role == "writer" else f"file:{path}?mode=ro", uri=True)
"""
READERS = "from yard.db import _conn\n\n" + "".join(
    f'def read_{i}(path):\n    c = _conn(path, role="reader")\n'
    f'    return c.execute("SELECT label FROM bins WHERE id = {i}").fetchall()\n\n'
    for i in range(30)
) + 'def write_one(path, label):\n    c = _conn(path, "writer")\n    c.execute("INSERT INTO bins (label) VALUES (?)", (label,))\n'  # fmt: skip
FILES = {"src/yard/__init__.py": "", "src/yard/db.py": DB, "src/yard/readers.py": READERS}


def _git(root: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True,
                   env={**_ENV, "HOME": str(root)})  # fmt: skip


@pytest.fixture(autouse=True)
def scratch_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / "home").mkdir()
    monkeypatch.setenv("HOME", str(tmp_path / "home"))


@pytest.fixture(scope="module")
def repo(tmp_path_factory: pytest.TempPathFactory) -> Path:
    root = tmp_path_factory.mktemp("rows") / "repo"
    for rel, text in FILES.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text, encoding="utf-8")
    _git(root, "init", "-q", "-b", "main")
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "init")
    return root


def test_table_stops_at_20_rows_and_names_the_option(repo: Path) -> None:
    got = questions.table(repo, "bins", mode="reads")
    assert len(got["rows"]) == 20 and got["total_rows"] == 30
    assert "... and 10 more (--limit 30 shows them all)" in got["text"]


def test_table_limit_shows_every_reader_in_text_and_json(repo: Path) -> None:
    got = questions.table(repo, "bins", mode="reads", limit=40)
    assert len(got["rows"]) == 30 and "more" not in got["text"]
    out = CliRunner().invoke(app, ["context", "table", "bins", "--reads", "--limit", "25", "--json",
                                   "--project", str(repo)])  # fmt: skip
    assert out.exit_code == 0, out.output
    data = json.loads(out.output)
    assert (len(data["rows"]), data["total_rows"]) == (25, 30)


@pytest.mark.parametrize("limit", [0, -1, 1001])
def test_table_limit_out_of_range_is_refused(repo: Path, limit: int) -> None:
    with pytest.raises(ContextError, match="limit is a number of rows from 1 to 1000"):
        questions.table(repo, "bins", limit=limit)


def test_callers_args_lists_every_call_with_its_arguments(repo: Path) -> None:
    got = shapes.call_lines(repo, "_conn")
    lines = got["text"].splitlines()
    assert lines[0].startswith("31 calls of _conn, with the arguments as written")
    assert "src/yard/readers.py:4 read_0  _conn(path, role='reader')" in lines
    assert "... and 11 more" in got["text"]
    assert got["calls"] == 31


def test_callers_args_on_the_command_line_and_outside(repo: Path) -> None:
    out = CliRunner().invoke(app, ["context", "callers", "_conn", "--args", "--outside", "src/yard/readers.py",
                                   "--project", str(repo)])  # fmt: skip
    assert out.exit_code == 1, out.output  # nothing found: exit 1, as every question
    assert out.output.startswith("0 calls of _conn")
    assert "leaving out src/yard/readers.py" in out.output
    out = CliRunner().invoke(
        app, ["context", "callers", "write_one", "--args", "--project", str(repo)]
    )
    assert out.output.startswith("0 calls of write_one")
