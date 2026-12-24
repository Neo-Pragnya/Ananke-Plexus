"""P15 C: how tests import a helper module that lives under the tests folder (graph-first.md §2.1).

``callers tests/helper.py`` (a module by its path) lists the import lines in every form siblings use: ``import
helper``, ``from helper import x``, ``from tests import helper``, ``from . import helper``. A project function of
the same name never hides the module a test file binds. Synthetic project in a scratch repository and HOME.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from ananke.plexus import context
from ananke.plexus.context import ContextError

_ENV = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid", "GIT_COMMITTER_NAME": "t",
        "GIT_COMMITTER_EMAIL": "t@example.invalid", "PATH": "/usr/bin:/bin:/usr/local/bin:/opt/homebrew/bin"}  # fmt: skip
USE = "\n\ndef test_{0}():\n    assert helper.make_kiln() == 3\n"
FILES = {
    "src/kiln/__init__.py": "",
    "src/kiln/fire.py": "def heat(x):\n    return x + 1\n\n\ndef helper(y):\n    return heat(y)\n",
    "src/kiln/use.py": "from kiln.fire import helper\n\n\ndef go():\n    return helper(2)\n",
    "src/kiln/other/helper.py": "def unrelated():\n    return 0\n",
    "src/kiln/other/__init__.py": "",
    "src/kiln/other/user.py": "from kiln.other import helper\n\n\ndef run():\n    return helper.unrelated()\n",
    "tests/helper.py": "def make_kiln():\n    return 3\n",
    "tests/test_one.py": "import helper" + USE.format("a"),
    "tests/test_two.py": "from helper import make_kiln\n\n\ndef test_b():\n    assert make_kiln() == 3\n",
    "tests/test_three.py": "from tests import helper" + USE.format("c"),
    "tests/test_four.py": "from . import helper" + USE.format("d"),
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
    root = tmp_path_factory.mktemp("helper") / "repo"
    for rel, text in FILES.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text, encoding="utf-8")
    _git(root, "init", "-q", "-b", "main")
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "init")
    return root


def test_a_module_by_its_path_lists_every_import_form(repo: Path) -> None:
    text = context.callers(repo, "tests/helper.py")["text"]
    assert text.startswith(
        "tests/helper.py is a module of this project, imported as helper, tests.helper"
    )
    for line in (
        "tests/test_one.py:1 (module level)  import helper",
        "tests/test_two.py:1 (module level)  from helper import make_kiln",
        "tests/test_three.py:1 (module level)  from tests import helper",
        "tests/test_four.py:1 (module level)  from . import helper",
        "tests/test_two.py:5 test_b  make_kiln",
    ):
        assert line in text
    # another module of the same short name is not this one
    assert "src/kiln/other/user.py" not in text and "src/kiln/use.py" not in text
    assert "imported in 4 Python files" in text


def test_a_namesake_function_does_not_hide_the_module_a_test_binds(repo: Path) -> None:
    text = context.callers(repo, "helper", path="tests/test_one.py")["text"]
    assert "tests/test_one.py:1 (module level)  import helper" in text
    assert "tests/helper.py" in text
    assert "also a function helper in src/kiln/fire.py" in text


def test_the_bare_name_points_at_the_module_too(repo: Path) -> None:
    text = context.callers(repo, "helper")["text"]
    assert "src/kiln/use.py:5 go (calls)" in text
    assert (
        "helper is also the name of 2 project modules: src/kiln/other/helper.py, tests/helper.py"
        in text
    )
    assert "ananke context callers src/kiln/other/helper.py" in text


def test_a_path_that_is_no_python_module_is_refused(repo: Path) -> None:
    with pytest.raises(ContextError) as caught:
        context.callers(repo, "tests/nothing.py")
    assert caught.value.code == "NOT_FOUND"
    assert "tests/nothing.py" in caught.value.message
