"""P27: ``calls`` for the rows of a table kept in the code, or given on standard input; ``super(X, self)`` read from the
class it names; definitions inside functions at a revision; writer facts kept per file.

Scratch repositories under ``tmp_path`` only; every name is invented.
"""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

import pytest
from common_dir_guard import nothing_written_into
from typer.testing import CliRunner

from ananke.plexus.cli.app import app

REPO = Path(__file__).resolve().parents[2]
runner = CliRunner()


@pytest.fixture(autouse=True)
def _nothing_written_into_the_checkout_s_common_dir() -> Any:
    with nothing_written_into(REPO):
        yield


def git(root: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-C", str(root), "-c", "user.email=t@example.com", "-c", "user.name=t", *args],
        capture_output=True,
        check=True,
    )


def a_repo(root: Path, files: dict[str, str]) -> Path:
    for rel, text in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text, encoding="utf-8")
    git(root, "init", "-q")
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "files")
    return root


def ask(root: Path, *args: str, code: int = 0, given: str | None = None) -> str:
    done = runner.invoke(app, ["context", *args, "--project", str(root)], input=given)
    assert done.exit_code == code, done.output
    return " ".join(done.output.split())


# ── calls: a closed table of rows ─────────────────────────────────────────────────────────────────

SHED = {
    "shed/__init__.py": "",
    "shed/tools.py": "import os\n\n\ndef hang(p):\n    os.replace(p, p)\n\n\ndef sweep(p):\n    return p\n",
    "shed/paint.py": "def hang(p):\n    return p\n",
    "shed/listed.py": (
        "WHY = 'text'\n"
        "HOOKS: dict[tuple[str, str, str], str] = {\n"
        "    ('tools', 'hang', 'os.replace'): 'kept',\n"
        "    ('tools', 'sweep', 'os.unlink'): 'stale',\n"
        "    ('tools', 'gone', 'os.unlink'): 'removed',\n"
        "    ('tools', WHY, 'os.unlink'): 'not written out',\n"
        "}\n"
        "PLAIN = frozenset({'hang', 'sweep'})\n"
        "COUNT = 3\n"
    ),
}


def test_calls_checks_the_rows_of_a_constant(tmp_path: Path) -> None:
    root = a_repo(tmp_path / "r", SHED)
    text = ask(root, "calls", "--from-constant", "HOOKS")
    assert "1 yes, 1 no, 1 not found" in text
    assert "yes tools.hang -> os.replace shed/tools.py:4 calls it at line 5" in text
    assert "no tools.sweep -> os.unlink" in text
    assert "tools.gone -> os.unlink" in text
    assert "1 row of HOOKS not written as strings: not checked" in text
    assert "shed/paint.py" not in text  # the row names its module


def test_calls_takes_names_alone_from_a_constant_and_refuses_what_is_no_table(
    tmp_path: Path,
) -> None:
    root = a_repo(tmp_path / "r", SHED)
    assert "1 yes, 2 no" in ask(root, "calls", "--from-constant", "PLAIN", "--to", "os.replace")
    assert "no row written as strings" in ask(root, "calls", "--from-constant", "COUNT", code=2)
    assert "no constant of that name" in ask(root, "calls", "--from-constant", "NOPE", code=2)


def test_calls_reads_rows_from_standard_input(tmp_path: Path) -> None:
    root = a_repo(tmp_path / "r", SHED)
    rows = "('tools', 'hang', 'os.replace'),\ntools sweep os.unlink\n"
    assert "1 yes, 1 no, 0 not found" in ask(root, "calls", "--from-file", "-", given=rows)
