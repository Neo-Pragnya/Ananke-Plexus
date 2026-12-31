"""Every command a refusal names runs as printed from the agent's own folder (docs/reference/graph-first.md §3.1).
Scratch repositories and made-up code only; the commands are real processes."""

from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from ananke.plexus import calls
from ananke.plexus.exports import export
from ananke.plexus.guard.clients import parse
from ananke.plexus.guard.core import decide

pytestmark = pytest.mark.skipif(os.name == "nt", reason="the commands are run by a POSIX shell")

KILN = """LIMIT = 3
SHELVES = {
    "top": 1,
}


def heat(k):
    a = k
    b = open("x")
    return a, b


def cool(k):
    return heat(k)


class Kiln:
    def close(self):
        x = LIMIT
        return SHELVES, x
"""
BIG = "".join(f"def part{i}():\n    return {i}\n\n\n" for i in range(120))
# what stands for something only the agent knows; every other command must run as printed
TEMPLATE = re.compile(r"PARAM|FUNCTION|NAME|A,B|<task-id>|<file>")


def git(root: Path, *args: str) -> str:
    argv = ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", *args]
    return subprocess.run(argv, cwd=root, check=True, capture_output=True, text=True).stdout.strip()


@pytest.fixture
def place(tmp_path: Path) -> Path:
    """A repository and an export of its first commit; the folder names hold a space."""
    root = tmp_path / "the shop"
    (root / "my src").mkdir(parents=True)
    for name, text in (
        ("kiln.py", KILN),
        ("my src/big one.py", BIG),
        ("door.py", "def open(x):\n    return x\n"),
        (".gitignore", ".ananke/\n"),
    ):
        (root / name).write_text(text)
    git(root, "init", "-q")
    git(root, "add", ".")
    git(root, "commit", "-qm", "1")
    (root / "my src" / "big one.py").write_text(BIG.replace("return", "yield"))
    git(root, "commit", "-qam", "2")
    tools = tmp_path / "bin"
    tools.mkdir()
    source = Path(calls.__file__).resolve().parents[2]
    (tools / "ananke").write_text(
        f"#!/bin/sh\nPYTHONPATH='{source}' exec {sys.executable} -c "
        "'from ananke.plexus.cli.entry import main; main()' \"$@\"\n"
    )
    (tools / "ananke").chmod(0o755)
    assert run(tmp_path, root, "ananke context map").returncode == 0
    export(root, "HEAD~1", tmp_path / "out")
    return tmp_path


def run(place: Path, cwd: Path, line: str) -> subprocess.CompletedProcess[str]:
    env = {**os.environ, "PATH": f"{place / 'bin'}{os.pathsep}{os.environ['PATH']}"}
    return subprocess.run(
        ["sh", "-c", line], cwd=cwd, env=env, capture_output=True, text=True, check=False
    )


def refusal(cwd: Path, tool: str, **given: Any) -> str:
    payload = {
        "session_id": "s",
        "agent_id": "a",
        "cwd": str(cwd),
        "tool_name": tool,
        "tool_input": given,
    }
    decision = decide(parse("claude-code", payload))
    assert not decision.allow, (tool, given)
    return decision.message


def commands(message: str) -> list[str]:
    named = re.findall(r"`(ananke [^`]+)`", message)
    named += re.findall(
        r"(?<!`)(ananke (?:context miss|work claim|work handover) .+?)(?:\s+—|\)|$)", message, re.M
    )
    return [c for c in named if not TEMPLATE.search(c)]


CASES: dict[str, Any] = {
    "whole read": ("Read", lambda r: {"file_path": str(r / "my src/big one.py")}),
    "whole read by cat": ("Bash", lambda r: {"command": f"cat '{r}/my src/big one.py'"}),
    "range in one definition": (
        "Read",
        lambda r: {"file_path": str(r / "kiln.py"), "offset": 8, "limit": 2},
    ),
    "function search": ("Grep", lambda r: {"pattern": "heat(", "path": str(r)}),
    "builtin search": ("Grep", lambda r: {"pattern": "open(", "path": str(r)}),
    "method search": ("Grep", lambda r: {"pattern": "def close", "path": str(r)}),
    "class search": ("Grep", lambda r: {"pattern": "class Kiln", "path": str(r)}),
    "constant search": ("Grep", lambda r: {"pattern": "SHELVES", "path": str(r), "-A": 3}),
}


@pytest.mark.parametrize("where", ["the root", "another folder", "a sub folder", "an export"])
@pytest.mark.parametrize("case", CASES)
def test_each_printed_command_runs_as_printed(place: Path, case: str, where: str) -> None:
    root = place / "the shop"
    target = place / "out" if where == "an export" else root
    cwd = {"the root": root, "another folder": place, "a sub folder": root / "my src"}.get(
        where, target
    )
    tool, given = CASES[case]
    message = refusal(cwd, tool, **given(target))
    named = commands(message)
    assert len(named) >= 2, message
    for command in named:
        done = run(place, cwd, command)
        assert done.returncode == 0, f"{command}\n{done.stdout[-300:]}{done.stderr[-300:]}"


@pytest.mark.parametrize("where", ["the root", "another folder"])
def test_the_diff_and_the_claim_refusals_too(place: Path, where: str) -> None:
    root = place / "the shop"
    cwd = root if where == "the root" else place
    messages = [refusal(cwd, "Bash", command=f"git -C '{root}' diff HEAD~1 HEAD")]
    assert run(place, root, "ananke work claim t1 --files kiln.py").returncode == 0
    messages.append(refusal(cwd, "Edit", file_path=str(root / "my src/big one.py")))
    for message in messages:
        assert commands(message), message
        for command in commands(message):
            done = run(place, cwd, command)
            assert done.returncode == 0, f"{command}\n{done.stdout[-300:]}{done.stderr[-300:]}"


def test_no_graph_yet(place: Path) -> None:
    root = place / "the shop"
    (root / ".ananke" / "context" / "names.txt").unlink()
    (root / "pyproject.toml").write_text('[tool.ananke.context]\nenforce = "deny"\n')
    message = refusal(place, "Grep", pattern="heat", path=str(root))
    for command in commands(message):
        assert run(place, place, command).returncode == 0, command


def test_the_whole_read_refusal_names_the_project_and_the_range(place: Path) -> None:
    root = place / "the shop"
    message = refusal(root, "Read", file_path=str(root / "my src/big one.py"))
    assert f"`ananke context outline 'my src/big one.py' --project '{root}'`" in message
    assert "a ranged read is allowed after the outline" in message
