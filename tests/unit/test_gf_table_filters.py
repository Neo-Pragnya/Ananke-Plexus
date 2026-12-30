"""P14 D: ``context table T --verb VERB --column COLUMN``, from the SQL evidence the facts already keep.

Synthetic project in a scratch repository and HOME. A column named after the 120 characters of evidence is known from the
names kept beside it (P27; "cannot tell" before); one past those too is "cannot tell", never dropped as not matching.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
from typer.testing import CliRunner

from ananke.plexus import questions
from ananke.plexus.cli.app import app
from ananke.plexus.context import ContextError

_ENV = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid", "GIT_COMMITTER_NAME": "t",
        "GIT_COMMITTER_EMAIL": "t@example.invalid", "PATH": "/usr/bin:/bin:/usr/local/bin:/opt/homebrew/bin"}  # fmt: skip
LONG = ", ".join(f"a_rather_long_column_name_{i} = ?" for i in range(4))
PLOTS = f"""def weigh(conn, plot):
    conn.execute("UPDATE plots SET yield_kg = ? WHERE id = ?", (1, plot))


def tag(conn, plot):
    conn.execute("UPDATE plots SET label = ? WHERE id = ?", ("x", plot))


def plant(conn):
    conn.execute("INSERT INTO plots (id, label) VALUES (?, ?)", (1, "a"))


def count(conn):
    return conn.execute("SELECT yield_kg FROM plots").fetchone()


def wide(conn):
    conn.execute("UPDATE plots SET {LONG}, yield_kg = ? WHERE id = ?", (1, 2, 3, 4, 5, 6))
"""
FILES = {"src/gh/__init__.py": "", "src/gh/plots.py": PLOTS}


def _git(root: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True,
                   env={**_ENV, "HOME": str(root)})  # fmt: skip


@pytest.fixture(autouse=True)
def scratch_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / "home").mkdir()
    monkeypatch.setenv("HOME", str(tmp_path / "home"))


@pytest.fixture(scope="module")
def repo(tmp_path_factory: pytest.TempPathFactory) -> Path:
    root = tmp_path_factory.mktemp("tables") / "repo"
    for rel, text in FILES.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text, encoding="utf-8")
    _git(root, "init", "-q", "-b", "main")
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "init")
    return root


def _symbols(result: dict[str, object]) -> set[str]:
    return {str(r["symbol"]) for r in result["rows"]}  # type: ignore[union-attr]


def test_verb_and_column(repo: Path) -> None:
    result = questions.table(repo, "plots", verb="update", column="yield_kg")
    text = str(result["text"])
    assert _symbols(result) == {"weigh", "wide"}
    assert "3 rows left out (another verb, or the column is not in the statement)" in text
    assert "cannot tell" not in text  # wide names it after the cut
    assert "SQL evidence kept" in text  # what the filter looked at


def test_verb_only_and_column_only(repo: Path) -> None:
    assert _symbols(questions.table(repo, "plots", verb="INSERT")) == {"plant"}
    assert _symbols(questions.table(repo, "plots", column="label")) == {"tag", "plant"}


def test_filter_leaving_nothing_is_said(repo: Path) -> None:
    result = questions.table(repo, "plots", verb="delete")
    assert result["found"] is False
    assert "no DELETE of plots" in str(result["text"])


def test_unknown_verb_is_refused(repo: Path) -> None:
    with pytest.raises(ContextError):
        questions.table(repo, "plots", verb="frobnicate")


def test_cli_options(repo: Path) -> None:
    result = CliRunner().invoke(
        app,
        [
            "context",
            "table",
            "plots",
            "--verb",
            "update",
            "--column",
            "label",
            "--project",
            str(repo),
        ],
    )
    assert result.exit_code == 0, result.output
    assert "tag" in result.output and "weigh" not in result.output


def test_tool_surface(repo: Path) -> None:
    from ananke.plexus.mcp.tools import call_tool

    out = call_tool(repo, "ananke.context.table", {"name": "plots", "verb": "insert"})
    assert out["ok"] is True and "plant" in str(out["details"]["text"])  # type: ignore[index]
