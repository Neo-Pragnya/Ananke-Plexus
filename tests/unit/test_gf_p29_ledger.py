"""Every ``ananke`` process counts itself, and the ledger knows the agent (docs/reference/graph-first.md §2.2).
Scratch repositories and made-up code only; the calls are real processes started by a real shell."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from ananke.plexus import calls, usage
from ananke.plexus.board.store import Board, board_path
from ananke.plexus.guard.clients import parse
from ananke.plexus.guard.core import agent_label, decide

pytestmark = pytest.mark.skipif(os.name == "nt", reason="the forms are a POSIX shell's")

KILN = "LIMIT = 3\n\n\ndef heat(k):\n    a = k\n    return a\n\n\ndef cool(k):\n    b = heat(k)\n    return b\n"


def _env(**more: str) -> dict[str, str]:
    drop = (*calls.SESSION_VARIABLES, "ANANKE_AGENT")
    env = {k: v for k, v in os.environ.items() if k not in drop}
    return {**env, "GIT_CONFIG_GLOBAL": "/dev/null", **more}


@pytest.fixture
def shop(tmp_path: Path) -> Path:
    root = tmp_path / "shop"
    root.mkdir()
    (root / "kiln.py").write_text(KILN)
    (root / "notes.txt").write_text("a\n")
    tools = tmp_path / "bin"
    tools.mkdir()
    source = Path(calls.__file__).resolve().parents[2]
    (tools / "ananke").write_text(
        f"#!/bin/sh\nPYTHONPATH={source} exec {sys.executable} -c "
        "'from ananke.plexus.cli.entry import main; main()' \"$@\"\n"
    )
    (tools / "ananke").chmod(0o755)
    (root / "sym.sh").write_text('#!/bin/sh\nfor n in "$@"; do ananke context symbol "$n"; done\n')
    git = ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid"]
    for args in (["init", "-q"], ["add", "."], ["commit", "-qm", "1"]):
        subprocess.run([*git, *args], cwd=root, check=True, env=_env())
    return root


def hook(shop: Path, line: str, *, session: str = "s", agent: str = "") -> bool:
    payload = {"session_id": session, "agent_id": agent, "cwd": str(shop), "tool_name": "Bash",
               "tool_input": {"command": line}}  # fmt: skip
    return decide(parse("claude-code", payload)).allow


def run(shop: Path, line: str, *, session: str = "s", agent: str = "", hooked: bool = True) -> str:
    """One shell line as a client does it: the hook first, then the shell."""
    if hooked:
        hook(shop, line, session=session, agent=agent)
    path = f"{shop.parent / 'bin'}{os.pathsep}{os.environ['PATH']}"
    done = subprocess.run(["sh", "-c", line], cwd=shop, env=_env(PATH=path, ANANKE_SESSION=session),
                          capture_output=True, text=True, check=False)  # fmt: skip
    return done.stdout


def read(shop: Path, *, agent: str = "", offset: int = 1, limit: int = 1) -> bool:
    payload = {"session_id": "s", "agent_id": agent, "cwd": str(shop), "tool_name": "Read",
               "tool_input": {"file_path": str(shop / "kiln.py"), "offset": offset, "limit": limit}}  # fmt: skip
    return decide(parse("claude-code", payload)).allow


def groups(shop: Path) -> dict[str, dict[str, Any]]:
    return {g["group"]: g for g in usage.report(shop, by="agent")["groups"]}


@pytest.mark.parametrize(
    ("line", "expected"),
    [
        ("ananke context symbol heat && ananke context callers heat", {"symbol": 1, "callers": 1}),
        (
            "ananke context symbol heat; ananke context symbol cool; ananke context map",
            {"symbol": 2, "map": 1},
        ),
        ("for n in heat cool; do ananke context symbol $n --project .; done", {"symbol": 2}),
        ("sh sym.sh heat cool", {"symbol": 2}),
        ("ananke context outline kiln.py | head -1", {"outline": 1}),
        ("ananke context symbol heat | cat | wc -l", {"symbol": 1}),
        ("cat notes.txt; ananke context symbol heat", {"symbol": 1}),
        ("false && ananke context symbol heat", {}),
    ],
)
def test_the_ledger_equals_the_calls_that_ran(
    shop: Path, line: str, expected: dict[str, int]
) -> None:
    run(shop, "ananke context map")  # builds the graph
    before = groups(shop)[""]["graph_calls"]
    run(shop, line)
    after = groups(shop)[""]["graph_calls"]
    grown = {k: n - before.get(k, 0) for k, n in after.items() if k != "total"}
    assert {k: n for k, n in grown.items() if n} == expected
    assert after["total"] - before["total"] == sum(expected.values())


def test_a_refused_call_is_failed_and_tokens_are_what_was_printed(shop: Path) -> None:
    printed = run(shop, "ananke context symbol heat")
    run(shop, "ananke context symbol heat --no-such-option")
    group = groups(shop)[""]
    assert group["graph_calls"]["total"] == 1 and group["failed_calls"] == 1
    assert group["answered_tokens"] == (len(printed) + 3) // 4 > 0


def test_the_first_calls_in_a_fresh_repository_are_counted(shop: Path) -> None:
    """No hook and no graph built before: the first answered question makes the board (P30)."""
    assert not board_path(shop).exists()
    run(shop, "ananke context constant LIMIT; ananke context usage", hooked=False)  # reads no graph
    run(shop, "ananke context outline kiln.py", hooked=False)
    (group,) = groups(shop).values()
    assert group["graph_calls"] == {"total": 2, "outline": 1, "constant": 1}
    assert group["failed_calls"] == 0


def test_a_call_that_fails_in_a_fresh_repository_makes_no_board(shop: Path) -> None:
    run(shop, "ananke context outline nothing.py; ananke --version", hooked=False)
    assert not board_path(shop).exists()


def test_the_tool_servers_questions_are_named(shop: Path) -> None:
    run(shop, "ananke context symbol heat")
    payload = {"session_id": "s", "cwd": str(shop), "tool_name": "mcp__ananke__ananke_context_symbol",
               "tool_input": {"name": "heat"}}  # fmt: skip
    assert decide(parse("claude-code", payload)).allow
    (group,) = groups(shop).values()
    assert group["graph_calls"]["total"] == 2 and group["tool_server_calls"] == {"symbol": 1}
    assert "1 of them through the tool server: symbol 1" in usage.report(shop, by="agent")["text"]


def test_labelled_agents_are_told_apart_in_calls_and_in_reads(shop: Path) -> None:
    run(shop, "ananke context map", agent="id1")
    run(shop, "export ANANKE_AGENT=kiln-1; ananke context symbol heat", agent="id1")
    run(shop, "ananke context symbol cool", agent="id1")  # said once: the guard remembers
    run(shop, "ANANKE_AGENT=glaze.2 ananke context callers heat", agent="id2")
    assert read(shop, agent="id1") and read(shop, agent="id1") and read(shop, agent="id2")
    found = groups(shop)
    assert found["kiln-1"]["graph_calls"] == {"total": 2, "symbol": 2}
    assert found["kiln-1"]["ranged_reads"] == 2 and found["glaze.2"]["ranged_reads"] == 1
    assert found["glaze.2"]["graph_calls"] == {"total": 1, "callers": 1}
    text = usage.report(shop, agent="kiln-1")["text"]
    assert text.startswith("agent kiln-1 [main; ") and text.count("\n") == 1
    assert "no usage recorded for agent nobody" in usage.report(shop, agent="nobody")["text"]


def test_a_label_said_alone_is_kept_and_other_lines_write_nothing(shop: Path) -> None:
    run(shop, "ananke context map")
    before = usage.report(shop)["groups"]
    assert hook(shop, "ls -la", agent="id9") and usage.report(shop)["groups"] == before
    assert hook(shop, "export ANANKE_AGENT='kiln-9'", agent="id9")
    read(shop, agent="id9")
    assert groups(shop)["kiln-9"]["ranged_reads"] == 1


def test_without_a_label_a_call_belongs_to_the_agent_of_the_last_line(shop: Path) -> None:
    run(shop, "ananke context map", agent="id1")
    run(shop, "ananke context symbol heat", agent="id2")
    run(shop, "ananke context symbol heat", session="other", agent="id3")
    run(shop, "sh sym.sh cool", agent="id2")  # no graph line to the guard: the session's last one
    found = groups(shop)
    assert found["id2"]["graph_calls"]["total"] == 2 and found["id3"]["graph_calls"]["total"] == 1


def test_the_label_decides_nothing(shop: Path) -> None:
    """Two agents that give one label keep their own marks: what one asked unlocks nothing for the other."""
    run(shop, "ananke context map")
    hook(shop, "ANANKE_AGENT=same ananke context symbol heat", agent="id1")
    hook(shop, "export ANANKE_AGENT=same", agent="id2")
    assert read(shop, agent="id1", offset=5) is True
    assert read(shop, agent="id2", offset=5) is False


def test_labels_are_letters_digits_dash_underscore_dot() -> None:
    assert agent_label("w-1_a.B") == "w-1_a.B" and agent_label("x" * 80)
    for bad in (None, "", "a b", "x" * 81, "a;b", "\u00e4", "a/b", "a\nb"):
        assert agent_label(bad) == ""


def test_the_calls_table_holds_command_names_only(shop: Path) -> None:
    run(shop, "ananke context literal SECRET_TEXT; ananke context symbol heat; ananke work list")
    run(shop, "ananke context miss MY_QUESTION")
    board = Board.open(shop, create=False)
    assert board is not None
    with board:
        rows = board.calls()
    assert {r["command"] for r in rows} == {"literal", "symbol", "work list", "miss"}
    assert "SECRET" not in json.dumps(rows) and "MY_QUESTION" not in json.dumps(rows)
    group = groups(shop)[""]
    assert group["misses"] == 1 and group["other_commands"] == 1


def test_a_broken_board_stops_nothing(shop: Path) -> None:
    run(shop, "ananke context map")
    path = board_path(shop)
    assert path is not None
    path.write_bytes(b"not a database" * 100)
    assert "def heat" in run(shop, "ananke context symbol heat")
