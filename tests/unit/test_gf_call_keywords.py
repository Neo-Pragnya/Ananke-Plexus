"""P14 C: calls of a function with a given argument (``context callers NAME --with KW[=VALUE]``).

Synthetic project in a scratch repository and HOME. Only the calls passing that keyword (and value) are listed; the
first line says how many were filtered out; ``**kwargs`` and a value that is not a literal are "cannot tell"; a value
passed by position is matched from the definition's parameters.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
from typer.testing import CliRunner

from ananke.plexus import shapes
from ananke.plexus.cli.app import app
from ananke.plexus.context import ContextError

_ENV = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid", "GIT_COMMITTER_NAME": "t",
        "GIT_COMMITTER_EMAIL": "t@example.invalid", "PATH": "/usr/bin:/bin:/usr/local/bin:/opt/homebrew/bin"}  # fmt: skip
KIT = "def prepare(root, sprinklers=False, lights=False):\n    return root\n"
TESTS = """from gh.kit import prepare


def test_a():
    prepare("r", sprinklers=True)


def test_b():
    prepare("r", lights=True)


def test_c():
    prepare("r")


def test_d():
    prepare("r", True)


def test_e():
    opts = {"sprinklers": True}
    prepare("r", **opts)


def test_f(flag):
    prepare("r", sprinklers=flag)


def test_g():
    prepare("r", sprinklers=False)
"""
FILES = {"src/gh/__init__.py": "", "src/gh/kit.py": KIT, "tests/test_kit.py": TESTS}
T = "tests/test_kit.py"


def _git(root: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True,
                   env={**_ENV, "HOME": str(root)})  # fmt: skip


def make(root: Path, files: dict[str, str]) -> Path:
    for rel, text in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text, encoding="utf-8")
    _git(root, "init", "-q", "-b", "main")
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "init")
    return root


@pytest.fixture(autouse=True)
def scratch_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / "home").mkdir()
    monkeypatch.setenv("HOME", str(tmp_path / "home"))


@pytest.fixture(scope="module")
def repo(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return make(tmp_path_factory.mktemp("kw") / "repo", FILES)


def test_keyword_and_value(repo: Path) -> None:
    result = shapes.keyword_calls(repo, "prepare", "sprinklers=True")
    text = str(result["text"])
    first = text.splitlines()[0]
    assert first.startswith("2 calls of prepare pass sprinklers=True")
    assert "3 filtered out" in first and "2 cannot tell" in first
    assert f"{T}:5 test_a  sprinklers=True" in text
    assert f"{T}:17 test_d  by position 2 (from the definition src/gh/kit.py:1): True" in text
    assert f"{T}:22 test_e  **opts" in text
    assert f"{T}:26 test_f  sprinklers=flag (not a literal)" in text
    assert "test_b" not in text and "test_c" not in text and "test_g" not in text
    assert result["found"] is True


def test_keyword_only(repo: Path) -> None:
    text = str(shapes.keyword_calls(repo, "prepare", "sprinklers")["text"])
    assert text.splitlines()[0].startswith("4 calls of prepare pass sprinklers")
    assert "2 filtered out" in text and "1 cannot tell" in text
    assert "test_g" in text and "test_f" in text


def test_none_pass_it_says_what_was_looked_at(repo: Path) -> None:
    result = shapes.keyword_calls(repo, "prepare", "humidity")
    text = str(result["text"])
    assert result["found"] is False
    assert text.startswith("0 calls of prepare pass humidity")
    assert "looked at: 7 calls of prepare" in text


def test_positional_arguments_without_one_definition_are_said(tmp_path: Path) -> None:
    mix = "def mix(a, b=0):\n    return a\n"
    files = {
        "gh/one.py": mix,
        "gh/two.py": mix,
        "gh/use.py": "def go(mix):\n    mix(1, 2)\n    mix(1, b=3)\n",
    }
    root = make(tmp_path / "repo", files)
    text = str(shapes.keyword_calls(root, "mix", "b=3")["text"])
    assert text.startswith("1 call of mix passes b=3: 1 filtered out")
    assert "1 of the calls filtered out pass arguments by position, not matched to b" in text
    assert "gh/use.py:3 go  b=3" in text


def test_bad_keyword_is_refused(repo: Path) -> None:
    with pytest.raises(ContextError):
        shapes.keyword_calls(repo, "prepare", "not a word=1")


def test_cli_option(repo: Path) -> None:
    result = CliRunner().invoke(
        app,
        ["context", "callers", "prepare", "--with", "lights=True", "--project", str(repo)],
    )
    assert result.exit_code == 0, result.output
    assert result.output.startswith("1 call of prepare passes lights=True")
    assert "test_b" in result.output


def test_tool_surface(repo: Path) -> None:
    from ananke.plexus.mcp.tools import call_tool

    out = call_tool(repo, "ananke.context.callers", {"name": "prepare", "with": "lights=True"})
    assert out["ok"] is True and "test_b" in str(out["details"]["text"])  # type: ignore[index]
    plain = call_tool(repo, "ananke.context.callers", {"name": "prepare"})
    assert plain["ok"] is True and "test_c" in str(plain["details"]["text"])  # type: ignore[index]
