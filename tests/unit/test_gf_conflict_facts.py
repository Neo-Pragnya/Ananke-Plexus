"""P18: the fact questions (constant, literal, table, tests) and ``symbol``'s base side in a file holding merge
conflict markers. Each side is read on its own and every row says ``ours``, ``base``, ``theirs`` or ``outside the
conflict``; nothing comes back empty only because the file does not parse. Synthetic repository left in a real
conflicted merge (diff3 style, so the base lines are there too), scratch HOME."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from ananke.plexus import context, questions

_ENV = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid", "GIT_COMMITTER_NAME": "t",
        "GIT_COMMITTER_EMAIL": "t@example.invalid", "PATH": "/usr/bin:/bin:/usr/local/bin:/opt/homebrew/bin"}  # fmt: skip
BASE = (
    'TIMEOUT = 5\nGRADE = "plain"\n\n\n'
    "def heat(db):\n"
    '    db.execute("SELECT * FROM ovens")\n'
    "    return TIMEOUT\n\n\n"
    "def cool(db):\n"
    "    return GRADE\n"
)
OURS = BASE.replace('GRADE = "plain"', 'GRADE = "glazed"').replace(
    '    db.execute("SELECT * FROM ovens")\n',
    '    db.execute("INSERT INTO ovens VALUES (1)")\n    raise ValueError("too_hot")\n',
)
THEIRS = BASE.replace('GRADE = "plain"', 'GRADE = "matte"').replace(
    '    db.execute("SELECT * FROM ovens")\n', '    db.execute("DELETE FROM ovens")\n'
)
TEST = "from gh.kiln import heat\n\n\ndef test_heat_runs():\n    assert heat\n"


def _git(root: Path, *args: str, check: bool = True) -> None:
    subprocess.run(["git", "-C", str(root), *args], check=check, capture_output=True,
                   env={**_ENV, "HOME": str(root)})  # fmt: skip


def _write(root: Path, rel: str, text: str) -> None:
    (root / rel).parent.mkdir(parents=True, exist_ok=True)
    (root / rel).write_text(text, encoding="utf-8")


@pytest.fixture(autouse=True)
def scratch_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / "home").mkdir()
    monkeypatch.setenv("HOME", str(tmp_path / "home"))


@pytest.fixture(scope="module")
def repo(tmp_path_factory: pytest.TempPathFactory) -> Path:
    root = tmp_path_factory.mktemp("facts") / "repo"
    _write(root, "gh/__init__.py", "")
    _write(root, "gh/kiln.py", BASE)
    _write(root, "tests/test_kiln.py", TEST)
    _git(root, "init", "-q", "-b", "main")
    _git(root, "config", "merge.conflictStyle", "diff3")
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "init")
    _git(root, "checkout", "-q", "-b", "side")
    _write(root, "gh/kiln.py", THEIRS)
    _git(root, "commit", "-q", "-am", "side")
    _git(root, "checkout", "-q", "main")
    _write(root, "gh/kiln.py", OURS)
    _git(root, "commit", "-q", "-am", "main")
    _git(root, "merge", "side", check=False)
    text = (root / "gh" / "kiln.py").read_text(encoding="utf-8")
    assert "<<<<<<<" in text and "|||||||" in text
    return root


def _line(root: Path, needle: str) -> int:
    lines = (root / "gh" / "kiln.py").read_text(encoding="utf-8").splitlines()
    return next(i for i, text in enumerate(lines, 1) if needle in text)


def test_a_constant_outside_the_conflict_is_found_with_its_users(repo: Path) -> None:
    result = questions.constant(repo, "TIMEOUT")
    text = str(result["text"])
    assert result["found"] is True
    assert "gh/kiln.py:1 [outside the conflict] TIMEOUT = int 5" in text
    assert f"gh/kiln.py:{_line(repo, 'return TIMEOUT')} [outside the conflict] heat" in text


def test_a_constant_defined_inside_the_conflict_comes_once_per_side(repo: Path) -> None:
    text = str(questions.constant(repo, "GRADE")["text"])
    for side, word in (("ours", "glazed"), ("base", "plain"), ("theirs", "matte")):
        line = _line(repo, f'GRADE = "{word}"')
        assert f"gh/kiln.py:{line} [{side}] GRADE = str '{word}'" in text


def test_table_rows_say_their_side(repo: Path) -> None:
    result = questions.table(repo, "ovens")
    text = str(result["text"])
    assert f"gh/kiln.py:{_line(repo, 'INSERT INTO ovens')} [ours] heat  writes" in text
    assert f"gh/kiln.py:{_line(repo, 'DELETE FROM ovens')} [theirs] heat  writes" in text
    assert f"gh/kiln.py:{_line(repo, 'SELECT * FROM ovens')} [base] heat  reads" in text
    sides = {row["side"] for row in result["rows"]}
    assert sides == {"ours", "base", "theirs"}


def test_a_literal_on_one_side_says_so(repo: Path) -> None:
    text = str(questions.literal(repo, "too_hot")["text"])
    assert f"gh/kiln.py:{_line(repo, 'too_hot')} [ours] heat  raises" in text


def test_symbol_shows_the_base_side_when_the_markers_have_one(repo: Path) -> None:
    text = str(context.symbol(repo, "heat")["text"])
    assert "--- ours (HEAD):" in text
    assert "--- theirs (side):" in text
    assert "--- base:" in text
    assert 'db.execute("SELECT * FROM ovens")' in text


def test_tests_of_a_function_defined_in_the_conflicted_file(repo: Path) -> None:
    result = questions.tests(repo, "heat")
    text = str(result["text"])
    assert "no symbol, file or constant named" not in text
    assert "holds merge conflict markers" in text
    assert "tests/test_kiln.py" in text and "test_heat_runs" in text


def test_the_file_parses_again_after_the_merge_is_resolved(tmp_path: Path) -> None:
    root = tmp_path / "plain"
    _write(root, "gh/kiln.py", BASE)
    _git(root, "init", "-q", "-b", "main")
    text = str(questions.constant(root, "TIMEOUT")["text"])
    assert "gh/kiln.py:1 TIMEOUT = int 5" in text  # no side label outside a conflict
