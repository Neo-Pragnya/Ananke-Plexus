"""P15 B: every use of an attribute or method name on any object, grouped by file (``attribute .NAME``,
``callers .NAME``; graph-first.md §2.1). Synthetic project in a scratch repository and HOME; neutral names.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
from typer.testing import CliRunner

from ananke.plexus import context, shapes
from ananke.plexus.cli.app import app

_ENV = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid", "GIT_COMMITTER_NAME": "t",
        "GIT_COMMITTER_EMAIL": "t@example.invalid", "PATH": "/usr/bin:/bin:/usr/local/bin:/opt/homebrew/bin"}  # fmt: skip
FILES = {
    "src/yard/__init__.py": "",
    "src/yard/store.py": """class Store:
    def __init__(self, opener):
        self.link = opener()

    def batch(self):
        return self.link

    def close(self):
        self.link.close()
        self.link = None
""",
    "src/yard/board.py": """class Board:
    def __init__(self, store):
        self.store = store

    def flush(self):
        with self.store.batch():
            self.store.link.write(1)
""",
    "src/yard/cli.py": """def main(s):
    s.batch()
    print(s.link)
    return getattr(s, "link")
""",
    "tests/test_store.py": """def test_open(store):
    assert store.link is not None
""",
    "docs/notes.md": "the link of a store\n",
}


def _git(root: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True,
                   env={**_ENV, "HOME": str(root)})  # fmt: skip


@pytest.fixture(autouse=True)
def scratch_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / "home").mkdir()
    monkeypatch.setenv("HOME", str(tmp_path / "home"))


@pytest.fixture(scope="module")
def repo(tmp_path_factory: pytest.TempPathFactory) -> Path:
    root = tmp_path_factory.mktemp("uses") / "repo"
    for rel, text in FILES.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text, encoding="utf-8")
    _git(root, "init", "-q", "-b", "main")
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "init")
    return root


def test_every_use_of_a_bare_attribute_grouped_by_file(repo: Path) -> None:
    result = shapes.attribute(repo, ".link")
    text = result["text"]
    first = text.splitlines()[0]
    assert first.startswith(".link: 8 uses in 4 files (5 reads, 2 writes, 1 getattr/setattr)")
    assert "on any object" in first and "looked at: 4 Python files" in first
    assert "src/yard/store.py (4: 2 reads, 2 writes)" in text
    assert "3 write self.link = …  Store.__init__" in text
    assert "9 read self.link  Store.close" in text
    assert "7 read self.store.link  Board.flush" in text
    assert "4 getattr getattr(s, 'link')  main" in text
    assert "tests/test_store.py (1: 1 read)" in text
    assert "1 non-Python file mentions link (not read)" in text
    assert result["found"] is True and result["uses"] == 8


def test_a_method_name_counts_its_calls_on_any_receiver(repo: Path) -> None:
    text = shapes.attribute(repo, ".batch")["text"]
    assert text.startswith(".batch: 2 uses in 2 files (2 calls")
    assert "6 call self.store.batch()  Board.flush" in text
    assert "2 call s.batch()  main" in text


def test_callers_with_a_leading_dot_gives_the_same_answer(repo: Path) -> None:
    assert context.callers(repo, ".link")["text"] == shapes.attribute(repo, ".link")["text"]
    narrowed = context.callers(repo, ".link", outside="src/yard/store.py")["text"]
    assert "src/yard/store.py" not in narrowed.split("\n", 1)[1]
    assert narrowed.startswith(".link: 4 uses in 3 files")


def test_the_plain_command_points_at_the_grouped_one_when_nothing_assigns(repo: Path) -> None:
    text = shapes.attribute(repo, "batch")["text"]
    assert "no assignment of batch found" in text
    assert "ananke context attribute .batch" in text


def test_nothing_found_says_what_was_looked_at(repo: Path) -> None:
    result = shapes.attribute(repo, ".nowhere_name")
    assert result["found"] is False
    assert result["text"].startswith("no use of .nowhere_name found (looked at: 0 Python files")


def test_cli_and_tool(repo: Path) -> None:
    from ananke.plexus.mcp.tools import call_tool

    out = CliRunner().invoke(app, ["context", "callers", ".link", "--project", str(repo)])
    assert out.exit_code == 0 and out.output.startswith(".link: 8 uses")
    tool = call_tool(repo, "ananke.context.attribute", {"name": ".batch"})
    assert str(tool["details"]["text"]).startswith(".batch: 2 uses")  # type: ignore[index]
