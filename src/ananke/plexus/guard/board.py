"""Opening the board fast enough for a hook. Standard library only.

:meth:`ananke.plexus.board.store.Board.open` is correct but costs a hook about 16 ms more than it needs on current
Pythons: ``Path.as_uri()`` imports ``urllib.request`` (and with it ``http.client``, ``email`` and ``ssl``), and every
open takes the write lock to check the schema. :func:`open_board` is the same open, with the same safety checks (it
calls the store's own helpers: no symbolic link for ``ananke/`` or any database file, nothing created outside
``<common dir>/ananke/``), but builds the file URI itself and migrates only when the schema version is
behind. A short busy timeout keeps a hook from waiting behind another writer.

Until the store gains the same two changes (a patch for the board's owner), the guard opens the board here.
"""

from __future__ import annotations

import sqlite3
from contextlib import suppress
from pathlib import Path

from ananke.plexus.board import store

HOOK_BUSY_TIMEOUT_MS = 100


def _uri_path(path: str) -> str:
    """The path part of an SQLite ``file:`` URI: ``%``, ``?`` and ``#`` escaped (all SQLite needs)."""
    return path.replace("%", "%25").replace("?", "%3f").replace("#", "%23")


def open_board(root: Path, *, create: bool = True) -> store.Board | None:
    """``Board.open`` for a hook; ``None`` outside git (or, without ``create``, when there is no board yet)."""
    common = store.common_dir(root)
    if common is None or not common.is_dir():
        return None
    folder = common / store.FOLDER
    store._refuse_link(folder)
    if not folder.exists():
        if not create:
            return None
        with suppress(FileExistsError):
            folder.mkdir(mode=0o700)
        store._refuse_link(folder)
    if not folder.is_dir():
        raise store.BoardError("BOARD_UNSAFE", f"{folder} is not a folder; the board is not opened")
    path = folder / store.FILENAME
    for suffix in ("", "-wal", "-shm", "-journal"):
        store._refuse_link(path.with_name(store.FILENAME + suffix))
    if not path.exists():
        if not create:
            return None
        store._create_file(path)
    store._refuse_link(path)
    if not path.is_file():
        raise store.BoardError("BOARD_UNSAFE", f"{path} is not a file; the board is not opened")
    resolved = path.resolve()
    conn = sqlite3.connect(
        "file:" + _uri_path(str(resolved)) + "?mode=rw",
        uri=True,
        timeout=store.BUSY_TIMEOUT_MS / 1000,
        isolation_level=None,
    )
    try:
        conn.row_factory = sqlite3.Row
        conn.execute(f"PRAGMA busy_timeout = {store.BUSY_TIMEOUT_MS}")
        store._enable_wal(conn)
        conn.execute("PRAGMA synchronous = NORMAL")
        board = store.Board(resolved, conn)
        if board.user_version() != store.SCHEMA_VERSION:
            board._migrate()  # creates the tables, or refuses a newer schema
        conn.execute(f"PRAGMA busy_timeout = {HOOK_BUSY_TIMEOUT_MS}")
    except sqlite3.OperationalError as exc:
        conn.close()
        raise store.BoardError("BOARD_BUSY", f"{resolved} could not be opened: {exc}") from exc
    except BaseException:
        conn.close()
        raise
    return board
