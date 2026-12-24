"""The board as the guard uses it (docs/reference/graph-first.md §1.2): a fast open, agent-keyed outline marks and
the last refusal, and a board of the first build shape brought up to date. Scratch repositories only."""

from __future__ import annotations

import os
import sqlite3
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path

import pytest

from ananke.plexus.board.store import SCHEMA_VERSION, Board, BoardError

_HERE = Path(__file__).resolve().parent
_CHECKOUT_BOARD = (
    Path(
        subprocess.run(
            ["git", "-C", str(_HERE), "rev-parse", "--path-format=absolute", "--git-common-dir"],
            capture_output=True,
            text=True,
            check=False,
        ).stdout.strip()
        or _HERE
    )
    / "ananke"
)


def _listing() -> list[str]:
    if not _CHECKOUT_BOARD.is_dir():
        return []
    # entry names only, as the first-use tests do: live hooks of other sessions write the checkout's board while
    # the suite runs, so its size and time move (and its -wal/-shm files come and go); the shared parse cache is
    # extended by any graph read
    return sorted(
        p.relative_to(_CHECKOUT_BOARD).as_posix()
        for p in _CHECKOUT_BOARD.rglob("*")
        if "cache" not in p.relative_to(_CHECKOUT_BOARD).parts[:1]
        and not p.name.startswith("board.sqlite-")
    )


@pytest.fixture(autouse=True, scope="module")
def checkout_board_untouched() -> Iterator[None]:
    """Fails the module if anything here opened or wrote the checkout's own board."""
    before = _listing()
    yield
    assert _listing() == before, f"{_CHECKOUT_BOARD} changed during {__name__}"


def repo(path: Path) -> Path:
    path.mkdir(parents=True)
    subprocess.run(["git", "init", "-q", str(path)], check=True)
    return path


def test_outside_git_is_none_and_writes_nothing(tmp_path: Path) -> None:
    assert Board.open(tmp_path, busy_timeout_ms=100) is None
    assert list(tmp_path.iterdir()) == []


def test_hook_busy_timeout_and_no_write_on_a_current_board(tmp_path: Path) -> None:
    root = repo(tmp_path / "r")
    made = Board.open(root)
    assert made is not None
    made.close()
    board = Board.open(root, create=False, busy_timeout_ms=100)
    assert board is not None
    with board:
        assert board._conn.execute("PRAGMA busy_timeout").fetchone()[0] == 100
        assert not board._conn.in_transaction
        assert board.user_version() == SCHEMA_VERSION and board.journal_mode() == "wal"


def test_outline_marks_are_per_agent(tmp_path: Path) -> None:
    board = Board.open(repo(tmp_path / "r"))
    assert board is not None
    with board:
        board.mark_outlined("s", "a.py", agent="sub", now=1.0)
        assert board.outlined("s", "a.py", agent="sub")
        assert not board.outlined("s", "a.py")
        board.mark_outlined("s", "a.py", now=2.0)
        assert board.outlined("s", "a.py")
        columns = [r[1] for r in board._conn.execute("PRAGMA table_info(outlined)")]
        assert columns == ["session", "agent", "path", "at"]


def test_last_refusal_is_per_agent_and_replaced(tmp_path: Path) -> None:
    board = Board.open(repo(tmp_path / "r"))
    assert board is not None
    with board:
        assert board.last_refusal("s") is None
        board.set_last_refusal("s", "a.py", now=1.0)
        board.set_last_refusal("s", "Board", agent="sub", now=2.0)
        board.set_last_refusal("s", "b.py", now=3.0)
        assert board.last_refusal("s") == "b.py"
        assert board.last_refusal("s", agent="sub") == "Board"
        assert board._conn.execute("SELECT COUNT(*) FROM unlocks").fetchone()[0] == 0


def test_a_board_of_the_first_build_shape_gets_its_session_tables_recreated(tmp_path: Path) -> None:
    root = repo(tmp_path / "r")
    board = Board.open(root)
    assert board is not None
    with board:
        board.add_miss(question="kept", session="s")
        board._conn.execute("DROP TABLE outlined")
        board._conn.execute("DROP TABLE refusals")
        board._conn.execute(
            "CREATE TABLE outlined (session TEXT NOT NULL, path TEXT NOT NULL, at REAL NOT NULL, "
            "PRIMARY KEY (session, path))"
        )
        board._conn.execute("INSERT INTO outlined VALUES ('s', 'a.py', 1.0)")
    again = Board.open(root, create=False)
    assert again is not None
    with again:
        assert again.user_version() == SCHEMA_VERSION
        assert [m["question"] for m in again.misses()] == ["kept"]  # other data stays
        assert not again.outlined("s", "a.py")  # marks of the old shape are gone, as documented
        again.mark_outlined("s", "a.py", agent="x")
        again.set_last_refusal("s", "a.py")
        assert again.outlined("s", "a.py", agent="x") and again.last_refusal("s") == "a.py"


@pytest.mark.skipif(sys.platform == "win32", reason="symbolic links")
def test_a_linked_board_folder_is_refused(tmp_path: Path) -> None:
    root = repo(tmp_path / "r")
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    os.symlink(elsewhere, root / ".git" / "ananke")
    with pytest.raises(BoardError) as caught:
        Board.open(root, busy_timeout_ms=100)
    assert caught.value.code == "BOARD_UNSAFE"
    assert list(elsewhere.iterdir()) == []


def test_a_path_with_uri_characters_opens(tmp_path: Path) -> None:
    root = repo(tmp_path / "odd ?#% name")
    board = Board.open(root)
    assert board is not None
    board.close()
    with sqlite3.connect(root / ".git" / "ananke" / "board.sqlite") as db:
        assert db.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION
