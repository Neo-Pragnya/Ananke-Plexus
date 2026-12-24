"""P14 E: a file holding merge conflict markers answers per side: each use row says ``ours``, ``theirs`` or
``outside the conflict``. Synthetic repository with a real merge conflict, scratch HOME."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from ananke.plexus import context

_ENV = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid", "GIT_COMMITTER_NAME": "t",
        "GIT_COMMITTER_EMAIL": "t@example.invalid", "PATH": "/usr/bin:/bin:/usr/local/bin:/opt/homebrew/bin"}  # fmt: skip
HELPERS = "def tidy(x):\n    return x\n\n\ndef fold(x):\n    return x\n"
BASE = "from gh.helpers import tidy, fold\n\n\ndef grind(a):\n    b = tidy(a)\n    return b\n\n\ndef sift(a):\n    return fold(a)\n"
THEIRS = BASE.replace("b = tidy(a)", "b = fold(tidy(a))").replace("def sift(a):\n    return fold(a)",
                                                                   "def sift(a):\n    return _spare(a)\n\n\ndef _spare(a):\n    return a")  # fmt: skip
OURS = BASE.replace("    b = tidy(a)\n    return b", "    b = tidy(a) + 1\n    return tidy(b)")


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
    root = tmp_path_factory.mktemp("sides") / "repo"
    _write(root, "gh/__init__.py", "")
    _write(root, "gh/helpers.py", HELPERS)
    _write(root, "gh/mill.py", BASE)
    _git(root, "init", "-q", "-b", "main")
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "init")
    _git(root, "checkout", "-q", "-b", "side")
    _write(root, "gh/mill.py", THEIRS)
    _git(root, "commit", "-q", "-am", "side")
    _git(root, "checkout", "-q", "main")
    _write(root, "gh/mill.py", OURS)
    _git(root, "commit", "-q", "-am", "main")
    _git(root, "merge", "side", check=False)
    assert "<<<<<<<" in (root / "gh" / "mill.py").read_text(encoding="utf-8")
    return root


def _line(root: Path, needle: str) -> int:
    lines = (root / "gh" / "mill.py").read_text(encoding="utf-8").splitlines()
    return next(i for i, text in enumerate(lines, 1) if needle in text)


def test_uses_in_a_conflicted_file_say_their_side(repo: Path) -> None:
    text = str(context.callers(repo, "tidy", path="gh/mill.py")["text"])
    assert f"gh/mill.py:{_line(repo, 'b = tidy(a) + 1')} grind  by name  [ours]" in text
    assert f"gh/mill.py:{_line(repo, 'return tidy(b)')} grind  by name  [ours]" in text
    assert f"gh/mill.py:{_line(repo, 'fold(tidy(a))')} grind  by name  [theirs]" in text
    assert "gh/mill.py:1 (module level)  from gh.helpers  [outside the conflict]" in text


def test_name_defined_in_the_conflicted_file_per_side(repo: Path) -> None:
    text = str(context.callers(repo, "_spare")["text"])
    assert (
        f"gh/mill.py:{_line(repo, 'return _spare(a)')} sift  by name  [outside the conflict]"
        in text
    )  # merged cleanly


def test_project_wide_rows_also_say_the_side(repo: Path) -> None:
    text = str(context.callers(repo, "fold")["text"])
    assert f"gh/mill.py:{_line(repo, 'fold(tidy(a))')} grind (called, by name) [theirs]" in text


def test_resolved_file_rows_have_no_side(repo: Path) -> None:
    _write(repo, "gh/other.py", "from gh.helpers import tidy\n\n\ndef use():\n    return tidy(1)\n")
    text = str(context.callers(repo, "tidy")["text"])
    row = next(r for r in text.splitlines() if r.startswith("gh/other.py:5"))
    assert "[" not in row
