"""P18: ``callers NAME --path P`` for a name from outside the project (a standard-library function by dotted name):
P may be a folder (uses under it only), and a file or folder with no use says so plainly, never "no symbol named".
Also: a name bound by ``import ... as`` answers with what it is bound to. Synthetic repository, scratch HOME."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from ananke.plexus import context

SVC = "import json\nimport os\n\n\ndef load(t):\n    os.chmod(t, 0o600)\n    return json.loads(t)\n"
MORE = "import json\n\n\ndef other(t):\n    return json.loads(t)\n"
TEST = 'from json import loads\n\n\ndef test_x():\n    assert loads("1") == 1\n'
HELP = "def tidy_up(x):\n    return x\n"
ALIAS = (
    "from yard.help import tidy_up as _tidy\n\n\ndef first(x):\n    return _tidy(x)\n\n\n"
    "def second(x):\n    return _tidy(_tidy(x))\n"
)


@pytest.fixture(autouse=True)
def scratch_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / "home").mkdir()
    monkeypatch.setenv("HOME", str(tmp_path / "home"))


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    for rel, text in {
        "src/yard/__init__.py": "",
        "src/yard/svc.py": SVC,
        "src/yard/more.py": MORE,
        "src/yard/help.py": HELP,
        "src/yard/alias.py": ALIAS,
        "tests/test_svc.py": TEST,
    }.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text, encoding="utf-8")
    subprocess.run(["git", "init", "-q", "-b", "main", str(root)], check=True, capture_output=True)
    return root


def test_uses_of_a_library_function_under_a_folder_only(repo: Path) -> None:
    text = str(context.callers(repo, "json.loads", path="tests")["text"])
    assert "tests/test_svc.py:5 test_x  loads" in text
    assert "src/yard" not in text


def test_uses_under_a_source_folder_leave_the_tests_out(repo: Path) -> None:
    text = str(context.callers(repo, "json.loads", path="src/yard")["text"])
    assert "src/yard/svc.py:7 load  json.loads" in text
    assert "src/yard/more.py:5 other  json.loads" in text
    assert "tests/" not in text


def test_a_file_with_no_use_of_a_library_function_says_none(repo: Path) -> None:
    result = context.callers(repo, "os.chmod", path="src/yard/more.py")
    text = str(result["text"])
    assert "no symbol named" not in text
    assert "0 uses of os.chmod in src/yard/more.py" in text
    assert result["source_uses"] == 0


def test_a_folder_with_no_use_says_none(repo: Path) -> None:
    text = str(context.callers(repo, "os.chmod", path="tests")["text"])
    assert "0 uses of os.chmod in tests" in text


def test_a_name_bound_by_import_as_is_answered_through_its_binding(repo: Path) -> None:
    text = str(context.symbol(repo, "_tidy")["text"])
    assert (
        "_tidy is bound by an import in src/yard/alias.py:1: from yard.help import tidy_up as _tidy"
        in text
    )
    assert "src/yard/help.py:1-2 function tidy_up" in text
    calls = str(context.callers(repo, "_tidy")["text"])
    assert "_tidy is bound by an import in src/yard/alias.py:1" in calls
    assert "src/yard/alias.py:5 first" in calls
    assert "src/yard/alias.py:9 second" in calls


PHRASES = (
    "def check(p):\n"
    '    if p == "refused":\n'
    '        return "own"\n'
    '    fail(p, "a side file that is not its own is refused")\n\n\n'
    "def fail(p, why):\n"
    "    raise ValueError(why)\n"
)


def test_a_phrase_passed_as_an_argument_comes_first_not_its_words(repo: Path) -> None:
    from ananke.plexus import questions

    (repo / "src/yard/phrases.py").write_text(PHRASES, encoding="utf-8")
    result = questions.literal(repo, "side file that is not its own")
    text = str(result["text"])
    first = text.splitlines()[0]
    assert "(one of its words)" not in first
    assert "src/yard/phrases.py:4 check  argument" in text.splitlines()[1]
