"""The guard under load (docs/reference/graph-first.md §3.1): its budget is its own CPU time, a wall-clock cap ends a
hung wait, and every time-out is counted once and shown apart from hook failures (§2.2)."""

from __future__ import annotations

import io
import json
import signal
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

import pytest

from ananke.plexus.board.store import Board
from ananke.plexus.context_enable import guard_status
from ananke.plexus.guard import clients, core, main
from ananke.plexus.usage import report

BIG = "".join(f"def f{i}():\n    return {i}\n\n" for i in range(120))
READ = {"session_id": "s", "tool_name": "Read", "tool_input": {"file_path": "big.py"}}


def make_repo(root: Path) -> Path:
    root.mkdir(parents=True)
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    (root / "big.py").write_text(BIG, encoding="utf-8")
    (root / ".ananke" / "context").mkdir(parents=True)
    (root / ".ananke" / "context" / "names.txt").write_text("Board\n", encoding="utf-8")
    return root


def run_main(monkeypatch: pytest.MonkeyPatch, root: Path) -> tuple[int, str]:
    payload = {**READ, "cwd": str(root)}
    stdin = io.TextIOWrapper(io.BytesIO(json.dumps(payload).encode()), encoding="utf-8")
    err = io.StringIO()
    monkeypatch.setattr(sys, "stdin", stdin)
    monkeypatch.setattr(sys, "stdout", io.StringIO())
    monkeypatch.setattr(sys, "stderr", err)
    return main(["claude-code"]), err.getvalue()


def timeouts(root: Path) -> int:
    board = Board.open(root, create=False)
    if board is None:
        return 0
    with board:
        rows = board.counters(event="hook_failure", name="GuardTimeout")
    return sum(int(r["count"]) for r in rows)


def slow_parse(monkeypatch: pytest.MonkeyPatch, work: object) -> None:
    parse = clients.parse

    def slow(client: str, payload: object) -> object:
        work()  # type: ignore[operator]
        return parse(client, payload)  # type: ignore[arg-type]

    monkeypatch.setattr(clients, "parse", slow)


def burn(seconds: float) -> None:
    end = time.process_time() + seconds
    while time.process_time() < end:
        pass


def test_the_budget_and_the_cap_are_constants() -> None:
    assert (core.BUDGET_SECONDS, core.WALL_CAP_SECONDS) == (0.120, 1.5)


def test_a_wait_past_the_budget_in_wall_time_is_not_a_time_out(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = make_repo(tmp_path / "r")
    slow_parse(
        monkeypatch, lambda: time.sleep(0.4)
    )  # waits, as for a busy core or disk: little CPU
    code, err = run_main(monkeypatch, root)
    assert code == 2 and err.startswith("ananke: big.py has 360 lines.")
    assert timeouts(root) == 0


def test_cpu_work_past_the_budget_times_out_and_allows(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = make_repo(tmp_path / "r")
    monkeypatch.setattr(core, "WALL_CAP_SECONDS", 60.0)  # only the CPU budget can end it here
    slow_parse(monkeypatch, lambda: burn(0.25))
    code, err = run_main(monkeypatch, root)
    assert (code, err) == (0, "")
    assert timeouts(root) == 1


def test_the_wall_cap_ends_a_hung_wait_with_an_allow(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = make_repo(tmp_path / "r")
    monkeypatch.setattr(core, "WALL_CAP_SECONDS", 0.3)
    slow_parse(monkeypatch, lambda: time.sleep(30))  # a hung lock or disk
    handler = signal.getsignal(signal.SIGALRM)
    started = time.monotonic()
    code, err = run_main(monkeypatch, root)
    assert (code, err) == (0, "")
    assert time.monotonic() - started < 10
    assert timeouts(root) == 1
    assert (
        signal.getsignal(signal.SIGALRM) is handler
    )  # the timer is gone and the handler given back
    assert signal.getitimer(signal.ITIMER_REAL) == (0.0, 0.0)


def test_each_time_out_is_counted_once(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = make_repo(tmp_path / "r")
    monkeypatch.setattr(core, "WALL_CAP_SECONDS", 60.0)
    slow_parse(monkeypatch, lambda: burn(0.2))
    for _ in range(3):
        assert run_main(monkeypatch, root) == (0, "")
    assert timeouts(root) == 3
    board = Board.open(root, create=False)
    assert board is not None
    with board:
        assert {r["event"] for r in board.counters()} == {
            "hook_failure"
        }  # nothing else counted for them


def test_a_check_past_the_cap_times_out_and_disarm_clears_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    core.arm(time.monotonic() - 2.0, time.process_time())
    try:
        with pytest.raises(core.GuardTimeout, match="wall-clock cap"):
            core.check_budget()
    finally:
        core.disarm()
    core.check_budget()  # no deadline: a library call is never stopped


def _count(root: Path, session: str, event: str, name: str = "", n: int = 1) -> None:
    board = Board.open(root, create=True)
    assert board is not None
    with board:
        for _ in range(n):
            board.count(day=time.strftime("%Y-%m-%d"), session=session, agent="", worktree="w",
                        event=event, name=name)  # fmt: skip


def test_usage_shows_time_outs_per_session_and_in_total_apart_from_hook_failures(
    tmp_path: Path,
) -> None:
    root = make_repo(tmp_path / "r")
    _count(root, "s1", "hook_failure", "GuardTimeout", 2)
    _count(root, "s1", "hook_failure", "ValueError")
    _count(root, "s1", "read_refused", n=5)
    _count(root, "s2", "graph_call", "outline", 2)
    got = report(root)
    s1, s2 = got["groups"]
    assert (s1["timeouts"], s1["hook_failures"], s2["timeouts"]) == (2, 1, 0)
    assert "  misses 0, hook failures 1, time-outs 2 (allowed)" in got["text"]
    assert "  misses 0, hook failures 0, time-outs 0 (allowed)" in got["text"]
    assert got["total"] == {"calls": 10, "timeouts": 2, "hook_failures": 1, "timeout_share": 0.2}
    assert (
        "total: guard calls counted 10: time-outs 2 (allowed, 20.00 % of calls), hook failures 1\n"
        in got["text"]
    )


def test_status_guard_shows_the_time_outs_and_their_share(tmp_path: Path) -> None:
    root = make_repo(tmp_path / "r")
    assert (
        "time-outs" not in guard_status(root)["text"]
    )  # no board: nothing to say, and none is made
    assert Board.open(root, create=False) is None
    _count(root, "s1", "hook_failure", "GuardTimeout")
    _count(root, "s1", "ranged_read", n=3)
    text = guard_status(root)["text"]
    assert (
        "guard calls counted 4: time-outs 1 (allowed, 25.00 % of calls), hook failures 0\n" in text
    )


def test_a_hook_connection_does_not_checkpoint_on_close(tmp_path: Path) -> None:
    """The last connection to close checkpoints and deletes the WAL under an exclusive lock that every hook opening
    the board waits on; a hook's connection leaves that to commits and to longer-lived connections."""
    from ananke.plexus.board.store import board_path

    root = make_repo(tmp_path / "r")
    hook = Board.open(root, create=True, busy_timeout_ms=core.HOOK_BUSY_TIMEOUT_MS)
    assert hook is not None
    with hook:
        hook.count(
            day="2026-01-01", session="s", agent="", worktree="w", event="ranged_read", name=""
        )
    wal = board_path(root).with_name(board_path(root).name + "-wal")
    if hasattr(sqlite3.Connection, "setconfig"):
        assert wal.is_file()
    else:  # Python 3.11 cannot ask SQLite for this: a hook's connection checkpoints on close, as before
        assert not wal.exists()
    full = Board.open(root, create=False)
    assert full is not None
    full.close()
    assert not wal.exists()  # a longer-lived connection checkpoints on close, as before
    assert timeouts(root) == 0
