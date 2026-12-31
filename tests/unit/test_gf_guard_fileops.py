"""P17 step 3: a refused search for a builtin's or a file operation's name names `callers NAME` and `fileops`;
`callers <builtin>` and `fileops` count as graph calls. Synthetic names, scratch repository and HOME."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

from ananke.plexus.calls import append
from ananke.plexus.guard.clients import parse
from ananke.plexus.guard.core import decide as _decide
from ananke.plexus.guard.shell import classify
from ananke.plexus.usage import report

_ENV = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid", "GIT_COMMITTER_NAME": "t",
        "GIT_COMMITTER_EMAIL": "t@example.invalid"}  # fmt: skip
BUILTIN_LINE = (
    "open is also a Python builtin: `ananke context callers open` lists its calls by scope"
)
FILEOPS_LINE = "Every file operation (open, create, remove, rename, chmod, truncate): `ananke context fileops` (a PATH after it narrows)."


@pytest.fixture(autouse=True)
def scratch_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / "home").mkdir()
    monkeypatch.setenv("HOME", str(tmp_path / "home"))


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    (root / "src").mkdir(parents=True)
    (root / "src" / "vault.py").write_text(
        "class Vault:\n    def open(self):\n        return self\n\n    def unlink(self):\n        return None\n\n"
        "    def seal_box(self):\n        return None\n",
        encoding="utf-8",
    )
    for args in (["init", "-q", "-b", "main"], ["add", "-A"], ["commit", "-q", "-m", "i"]):
        subprocess.run(["git", "-C", str(root), *args], check=True, env={**os.environ, **_ENV})
    (root / ".ananke" / "context").mkdir(parents=True)
    (root / ".ananke" / "context" / "names.txt").write_text(
        "Vault\nopen\nunlink\nseal_box\n", encoding="utf-8"
    )
    return root


def _decide_bash(root: Path, command: str) -> tuple[bool, str]:
    payload = {
        "tool_name": "Bash",
        "tool_input": {"command": command},
        "session_id": "s1",
        "cwd": str(root),
    }
    got = _decide(parse("claude-code", payload))
    return got.allow, got.message


def test_a_refused_search_for_open_names_both_forms(repo: Path) -> None:
    allow, message = _decide_bash(repo, 'grep -rn "open(" src')
    assert not allow
    assert BUILTIN_LINE in message and FILEOPS_LINE in message
    assert (
        message.index("is a symbol here")
        < message.index(BUILTIN_LINE)
        < message.index("If that does not answer")
    )


def test_a_file_operation_that_is_no_builtin_names_fileops_only(repo: Path) -> None:
    allow, message = _decide_bash(repo, "grep -rn 'unlink(' src")
    assert not allow and FILEOPS_LINE in message and "is also a Python builtin" not in message


def test_other_names_keep_their_refusal_text(repo: Path) -> None:
    allow, message = _decide_bash(repo, "grep -rn seal_box src")
    assert not allow
    assert "is also a Python builtin" not in message and "fileops" not in message


def test_builtin_callers_and_fileops_are_graph_calls(repo: Path) -> None:
    for command in ("ananke context fileops", "ananke context fileops src --kind remove --writes",
                    "ananke context callers open", "ananke context fileops src --rev main"):  # fmt: skip
        found = classify(command)
        assert found.action == "graph" and found.graph_command == command.split()[2], command
    assert _decide_bash(repo, "ananke context fileops src --kind remove")[0]
    assert _decide_bash(repo, "ananke context callers open")[0]
    for command in ("fileops", "callers"):  # the processes those lines start count themselves
        append(["context", command, "x", "--project", str(repo)], answered=True, characters=0)
    text = str(report(repo)["text"])
    assert "graph calls 2 (callers 1, fileops 1)" in text, text
