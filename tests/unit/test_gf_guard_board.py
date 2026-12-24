"""The guard's fast board opener keeps every safety rule of ``Board.open`` (docs/reference/graph-first.md §1.2)."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

from ananke.plexus.board.store import SCHEMA_VERSION, Board, BoardError
from ananke.plexus.guard.board import _uri_path, open_board


def repo(path: Path) -> Path:
    path.mkdir(parents=True)
    subprocess.run(["git", "init", "-q", str(path)], check=True)
    return path


def test_outside_git_is_none_and_writes_nothing(tmp_path: Path) -> None:
    assert open_board(tmp_path) is None
    assert list(tmp_path.iterdir()) == []


def test_without_create_and_no_board_is_none(tmp_path: Path) -> None:
    root = repo(tmp_path / "r")
    assert open_board(root, create=False) is None
    assert not (root / ".git" / "ananke").exists()


def test_creates_the_same_board_as_board_open(tmp_path: Path) -> None:
    root = repo(tmp_path / "r")
    board = open_board(root)
    assert board is not None
    with board:
        assert board.user_version() == SCHEMA_VERSION
        assert board.journal_mode() == "wal"
        board.count(
            day="d", session="s", agent="", worktree="main", event="graph_call", name="outline"
        )
    other = Board.open(root, create=False)
    assert other is not None
    with other:
        assert other.counters()[0]["count"] == 1


def test_a_board_made_by_board_open_is_opened_without_a_write(tmp_path: Path) -> None:
    root = repo(tmp_path / "r")
    made = Board.open(root)
    assert made is not None
    made.close()
    board = open_board(root, create=False)
    assert board is not None
    with board:
        assert board._conn.execute("PRAGMA busy_timeout").fetchone()[0] == 100
        assert not board._conn.in_transaction


@pytest.mark.skipif(sys.platform == "win32", reason="symbolic links")
def test_a_linked_board_folder_is_refused(tmp_path: Path) -> None:
    root = repo(tmp_path / "r")
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    os.symlink(elsewhere, root / ".git" / "ananke")
    with pytest.raises(BoardError) as caught:
        open_board(root)
    assert caught.value.code == "BOARD_UNSAFE"
    assert list(elsewhere.iterdir()) == []


@pytest.mark.skipif(sys.platform == "win32", reason="symbolic links")
def test_a_linked_database_file_is_refused(tmp_path: Path) -> None:
    root = repo(tmp_path / "r")
    (root / ".git" / "ananke").mkdir()
    target = tmp_path / "x.sqlite"
    target.write_bytes(b"")
    os.symlink(target, root / ".git" / "ananke" / "board.sqlite")
    with pytest.raises(BoardError):
        open_board(root)


def test_uri_path_escapes_what_sqlite_needs() -> None:
    assert _uri_path("/a b/c%d?e#f") == "/a b/c%25d%3fe%23f"


def test_a_path_with_uri_characters_opens(tmp_path: Path) -> None:
    root = repo(tmp_path / "odd ?#% name")
    board = open_board(root)
    assert board is not None
    board.close()
    assert (root / ".git" / "ananke" / "board.sqlite").is_file()
