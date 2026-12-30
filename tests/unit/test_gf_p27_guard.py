"""P27: the guard starts with fewer files, opens the board without waiting for the disk, reads long quoted scripts in
linear time, and does not take a write through a shell variable to a file outside the repository for an edit of it.

Scratch repositories under ``tmp_path`` only; every name is invented.
"""

from __future__ import annotations

import dataclasses
import json
import sqlite3
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import pytest
from common_dir_guard import nothing_written_into

from ananke.plexus.board import store
from ananke.plexus.board.store import Board
from ananke.plexus.guard import core, shell
from ananke.plexus.guard.clients import parse
from ananke.plexus.guard.core import Decision, GuardEvent, GuardTimeout, decide

REPO = Path(__file__).resolve().parents[2]
HAS_SETCONFIG = hasattr(sqlite3.Connection, "setconfig")


@pytest.fixture(autouse=True)
def _nothing_written_into_the_checkout_s_common_dir() -> Any:
    with nothing_written_into(REPO):
        yield


@pytest.fixture
def garden(tmp_path: Path) -> Path:
    """A switched-on repository whose task holds src/bed.py only, beside a folder of notes."""
    root = tmp_path / "garden"
    (root / "src").mkdir(parents=True)
    (tmp_path / "notes").mkdir()
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    for name in ("bed", "pond"):
        (root / "src" / f"{name}.py").write_text("x = 1\n", encoding="utf-8")
    (root / ".ananke" / "context").mkdir(parents=True)
    (root / ".ananke" / "context" / "names.txt").write_text("water\n", encoding="utf-8")
    board = Board.open(root)
    assert board is not None
    with board:
        board.claim("T1", ["src/bed.py"], worktree=str(root))
    return root


def run(root: Path, command: str) -> Decision:
    return decide(parse("claude-code", {"session_id": "s", "cwd": str(root), "tool_name": "Bash",
                                        "tool_input": {"command": command}}))  # fmt: skip


# ── writes through a shell variable ─────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "command",
    [
        "S=OUT; echo hi > $S/a.txt",
        "S=OUT; D=$S/run; echo hi > $D/a.txt",
        'S=OUT; D="$S/run"\npython x.py > "$D/log" 2>&1',
        "echo hi > $HOME/a.txt",
        "echo hi > ${TMPDIR}/a.txt",
        "D=$(mktemp -d); echo hi > $D/a.txt",
        'T="$(mktemp)"; echo hi > "$T"',
        "for i in 1 2; do D=OUT/$i; echo hi > $D/a.txt; done",
        "for f in OUT/a OUT/b; do echo hi > $f; done",
        "if true; then S=OUT; else S=OUT/x; fi; echo > $S/a",
        "f() { local o=OUT/$1; echo hi | tee $o; }; f a",
    ],
)
def test_a_write_through_a_variable_outside_the_repository_is_allowed(
    garden: Path, monkeypatch: pytest.MonkeyPatch, command: str
) -> None:
    out = garden.parent / "notes"
    monkeypatch.setenv("HOME", str(out))
    monkeypatch.setenv("TMPDIR", str(out))
    assert run(garden, command.replace("OUT", str(out))).allow


@pytest.mark.parametrize(
    "command",
    [
        "echo hi > src/pond.py",
        "echo hi > $S/a.txt",  # not set in the line: not known
        "S=src; echo hi > $S/pond.py",
        "S=ROOT; D=$S/src; echo hi > $D/pond.py",
        "S=OUT; D=$S/../garden/src; echo hi > $D/pond.py",
        "if true; then S=OUT; else S=src; fi; echo > $S/pond.py",  # one of its values is inside
        "S=OUT; S=src; echo > $S/pond.py",
        "S=OUT; read S; echo > $S/a",
        "D=$(pwd)/x; echo hi > $D",
        "D=$(mktemp -d -p src); echo > $D/x",
        "S=OUT; D=$S/run; echo a > $D/a.txt; echo b > src/pond.py",  # a later write is inside
        "echo hi > '$HOME/a.txt'",  # quoted: a file of that very name, here
    ],
)
def test_a_write_that_may_be_inside_is_still_judged(garden: Path, command: str) -> None:
    out = garden.parent / "notes"
    decision = run(garden, command.replace("OUT", str(out)).replace("ROOT", str(garden)))
    assert not decision.allow
    assert decision.count == "edit_refused"


def test_a_write_through_a_variable_to_the_task_s_own_file_is_allowed(garden: Path) -> None:
    assert run(garden, f"S={garden}; D=$S/src; echo hi > $D/bed.py").allow


# ── long quoted texts ─────────────────────────────────────────────────────────────────────────────


def test_a_long_quoted_script_is_split_as_a_short_one_and_quickly() -> None:
    body = "a = 'b'; c = \\\"d\\\" | e\n" * 20
    words = shell._tokens(f'python -c "{body}" > out.txt; grep "$X" f')
    assert words[:2] == ["python", "-c"]
    assert words[2] == body.replace('\\"', '"')
    assert words[3:] == [">", "out.txt", ";", "grep", "$X", "f"]
    long = "python -c '" + "x = 1  # a note\n" * 12_000 + "'"
    started = time.process_time()
    assert shell.classify(long).action == "other"
    assert time.process_time() - started < core.BUDGET_SECONDS


# ── the board of a hook ───────────────────────────────────────────────────────────────────────────


def hook_board(root: Path) -> Board:
    board = Board.open(root, busy_timeout_ms=core.HOOK_BUSY_TIMEOUT_MS)
    assert board is not None
    return board


def tick(board: Board, name: str = "n") -> None:
    board.count(day="2026-01-01", session="s", agent="", worktree="w", event="e", name=name)


@pytest.mark.skipif(not HAS_SETCONFIG, reason="Python 3.11 keeps SQLite's own way of closing")
def test_a_hook_alone_on_the_board_does_not_touch_the_shared_memory_file(garden: Path) -> None:
    with hook_board(garden) as board:
        tick(board)
    shared = store.board_path(garden).with_name("board.sqlite-shm")
    shared.write_bytes(b"left behind")
    with hook_board(garden) as board:
        tick(board)
    assert shared.read_bytes() == b"left behind"
    with Board.open(garden) as board:  # type: ignore[union-attr]
        assert [r["count"] for r in board.counters(event="e")] == [2]


def test_a_hook_beside_an_open_board_counts_and_neither_loses_a_row(garden: Path) -> None:
    longer = Board.open(garden)
    assert longer is not None
    with longer:
        tick(longer)
        with hook_board(garden) as board:
            tick(board)
        tick(longer)
        assert [r["count"] for r in longer.counters(event="e")] == [3]


def test_hooks_running_at_once_lose_no_count(garden: Path) -> None:
    code = (
        "import sys; from pathlib import Path; from ananke.plexus.board.store import Board\n"
        "for _ in range(15):\n"
        "    b = Board.open(Path(sys.argv[1]), busy_timeout_ms=1900)\n"
        "    b.count(day='d', session='s', agent='', worktree='w', event='e', name='n'); b.close()\n"
    )
    both = [subprocess.Popen([sys.executable, "-c", code, str(garden)]) for _ in range(2)]
    assert [p.wait(timeout=60) for p in both] == [0, 0]
    with Board.open(garden) as board:  # type: ignore[union-attr]
        assert [r["count"] for r in board.counters(event="e")] == [30]


@pytest.mark.skipif(not HAS_SETCONFIG, reason="Python 3.11 checkpoints on every close")
def test_hooks_alone_keep_the_log_file_bounded(
    garden: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(store, "WAL_LIMIT_BYTES", 60_000)
    wal = store.board_path(garden).with_name("board.sqlite-wal")
    sizes = []
    for i in range(30):
        with hook_board(garden) as board:
            tick(board, f"n{i}")
        sizes.append(wal.stat().st_size if wal.exists() else 0)
    assert 0 in sizes  # one of them put the log into the database
    assert max(sizes) < 120_000
    with Board.open(garden) as board:  # type: ignore[union-attr]
        assert len(board.counters(event="e")) == 30


def test_a_wait_while_closing_does_not_undo_a_refusal(
    garden: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def late(self: Board) -> None:
        self._conn.close()
        raise GuardTimeout("late")

    monkeypatch.setattr(Board, "close", late)
    assert not run(garden, "echo hi > src/pond.py").allow


def test_a_failed_decision_closes_its_board(garden: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    closed: list[int] = []
    whole = Board.close
    monkeypatch.setattr(Board, "close", lambda self: (closed.append(1), whole(self))[1])
    monkeypatch.setattr(Board, "counters", lambda *a, **k: 1 / 0)
    (garden / ".ananke" / "context" / "names.txt").unlink()
    (garden / ".ananke" / "config.toml").write_text('[context]\nenforce = "deny"\n')
    with pytest.raises(ZeroDivisionError):
        decide(GuardEvent("claude-code", "Grep", "search", str(garden), pattern="water"))
    assert closed == [1]


# ── what a start loads ────────────────────────────────────────────────────────────────────────────


def test_the_guard_starts_without_dataclasses_inspect_and_typing(garden: Path) -> None:
    probe = (
        "import sys, json, io\nbefore = set(sys.modules)\n"
        "from ananke.plexus.guard import main\n"
        "sys.stdin = io.TextIOWrapper(io.BytesIO(sys.argv[1].encode()))\n"
        "main(['claude-code'])\n"
        "print(json.dumps(sorted(set(sys.modules) - before)))"
    )
    payload = {"session_id": "s", "cwd": str(garden), "tool_name": "Grep",
               "tool_input": {"pattern": "water", "path": str(garden / "src")}}  # fmt: skip
    done = subprocess.run(
        [sys.executable, "-S", "-c", probe, json.dumps(payload)],
        capture_output=True, text=True, check=True, cwd=garden,
        env={"PYTHONPATH": str(REPO / "src"), "PATH": "/usr/bin:/bin"},
    )  # fmt: skip
    loaded = set(json.loads(done.stdout.strip().splitlines()[-1]))
    assert "ananke.plexus.board.store" in loaded  # the call went all the way to a decision
    assert not loaded & {"dataclasses", "inspect", "ast", "typing", "ananke.plexus.fileops"}


def test_a_record_behaves_as_a_frozen_dataclass() -> None:
    one = GuardEvent("claude-code", "Read", "read", "/x", path="a.py")
    assert one == GuardEvent(
        client="claude-code", tool="Read", action="read", cwd="/x", path="a.py"
    )
    assert one.raw == {} and one.raw is not GuardEvent("c", "t", "read", "/x").raw
    assert dataclasses.replace(one, path="b.py").path == "b.py"
    assert dataclasses.asdict(Decision(True))["mode"] == "deny"
    assert hash(Decision(True)) == hash(Decision(True)) and "allow=True" in repr(Decision(True))
    for wrong in (
        lambda: Decision(),
        lambda: Decision(True, alow=1),
        lambda: Decision(True, allow=1),
    ):
        with pytest.raises(TypeError):
            wrong()
    with pytest.raises(AttributeError):
        one.path = "c.py"  # type: ignore[misc]
