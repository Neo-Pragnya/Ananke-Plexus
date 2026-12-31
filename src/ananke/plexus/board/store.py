"""The board's SQLite store (docs/reference/graph-first.md §1.2). Standard library only.

Location: ``<git common dir>/ananke/board.sqlite``, the same file from every worktree of a repository. WAL mode,
every write inside ``BEGIN IMMEDIATE``, busy timeout 2 s, schema version in ``PRAGMA user_version``.

Safety: opening never follows a symbolic link for the ``ananke`` folder or the database files, and creates nothing
outside ``<common dir>/ananke/`` (the common dir itself must already exist). Outside a git repository
:meth:`Board.open` returns ``None`` and writes nothing.

Times are Unix seconds (``float``). Paths are stored as given; callers pass repository-relative POSIX paths. In the
``ledger`` table an absent path is stored as ``''`` (so the counter key stays unique) and read back as ``None``.
"""

from __future__ import annotations

import json
import os
import sqlite3
import time
from collections.abc import Iterable, Iterator, Sequence
from contextlib import contextmanager, suppress
from pathlib import Path
from types import TracebackType

from ananke.plexus.records import record

TYPE_CHECKING = False  # true for a type checker (see ananke.plexus.records)
if TYPE_CHECKING:
    from typing import Any

SCHEMA_VERSION = 1
BUSY_TIMEOUT_MS = 2000
# Hooks leave the WAL to grow (about 9 kB a call); the one that finds it past this size checkpoints as it closes.
WAL_LIMIT_BYTES = 2 * 1024 * 1024
DEFAULT_LEASE_SECONDS = 4 * 3600
UNLOCK_SECONDS = 30 * 60
TASK_STATES = ("planned", "claimed", "released", "handed_over")
FOLDER = "ananke"
FILENAME = "board.sqlite"

_SCHEMA = f"""
CREATE TABLE IF NOT EXISTS plans (
    plan_id TEXT PRIMARY KEY,
    created_at REAL NOT NULL,
    source TEXT NOT NULL DEFAULT '',
    json TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS tasks (
    task_id TEXT PRIMARY KEY,
    plan_id TEXT,
    title TEXT NOT NULL DEFAULT '',
    worktree TEXT,
    branch TEXT NOT NULL DEFAULT '',
    state TEXT NOT NULL DEFAULT 'planned' CHECK (state IN {TASK_STATES!r})
);
CREATE INDEX IF NOT EXISTS tasks_worktree ON tasks (worktree);
CREATE TABLE IF NOT EXISTS claims (
    path TEXT PRIMARY KEY,
    task_id TEXT NOT NULL,
    mode TEXT NOT NULL DEFAULT 'own',
    lease_until REAL NOT NULL,
    claimed_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS claims_task ON claims (task_id);
CREATE TABLE IF NOT EXISTS watches (
    path TEXT NOT NULL,
    task_id TEXT NOT NULL,
    PRIMARY KEY (path, task_id)
);
CREATE TABLE IF NOT EXISTS ledger (
    day TEXT NOT NULL,
    session TEXT NOT NULL DEFAULT '',
    agent TEXT NOT NULL DEFAULT '',
    worktree TEXT NOT NULL DEFAULT '',
    event TEXT NOT NULL,
    name TEXT NOT NULL DEFAULT '',
    path TEXT NOT NULL DEFAULT '',
    count INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (day, session, agent, worktree, event, name, path)
);
CREATE TABLE IF NOT EXISTS misses (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    at REAL NOT NULL,
    session TEXT NOT NULL DEFAULT '',
    agent TEXT NOT NULL DEFAULT '',
    worktree TEXT NOT NULL DEFAULT '',
    question TEXT NOT NULL,
    ran TEXT,
    wanted TEXT,
    fallback TEXT,
    target TEXT,
    expect TEXT
);
CREATE TABLE IF NOT EXISTS unlocks (
    session TEXT NOT NULL,
    agent TEXT NOT NULL DEFAULT '',
    target TEXT NOT NULL,
    until REAL NOT NULL,
    PRIMARY KEY (session, agent, target)
);
CREATE TABLE IF NOT EXISTS outlined (
    session TEXT NOT NULL,
    agent TEXT NOT NULL DEFAULT '',
    path TEXT NOT NULL,
    at REAL NOT NULL,
    PRIMARY KEY (session, agent, path)
);
CREATE TABLE IF NOT EXISTS refusals (
    session TEXT NOT NULL,
    agent TEXT NOT NULL DEFAULT '',
    target TEXT NOT NULL,
    at REAL NOT NULL,
    PRIMARY KEY (session, agent)
);
"""
# Tables a board of the first build shape (before agent-keyed outlines) lacks; both hold per-session state only,
# so an old board gets them recreated in place (outline marks are lost, nothing else).
_SESSION_TABLES = ("outlined", "refusals")

_FOLLOWUPS = """
CREATE TABLE IF NOT EXISTS followups (
    session TEXT NOT NULL,
    agent TEXT NOT NULL DEFAULT '',
    target TEXT NOT NULL,
    worktree TEXT NOT NULL DEFAULT '',
    kind TEXT NOT NULL,
    path TEXT NOT NULL DEFAULT '',
    tool TEXT NOT NULL DEFAULT '',
    state TEXT NOT NULL,
    refused_at REAL NOT NULL,
    at REAL NOT NULL,
    way TEXT NOT NULL DEFAULT '',
    first INTEGER NOT NULL DEFAULT 0,
    last INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (session, agent, target)
)
"""
# Made on the first use, like ``followups``: a board of an older build has neither, and an older build ignores them.
_CALLS = """
CREATE TABLE IF NOT EXISTS calls (
    day TEXT NOT NULL,
    session TEXT NOT NULL DEFAULT '',
    agent TEXT NOT NULL DEFAULT '',
    worktree TEXT NOT NULL DEFAULT '',
    command TEXT NOT NULL,
    kind TEXT NOT NULL,
    answered INTEGER NOT NULL DEFAULT 0,
    failed INTEGER NOT NULL DEFAULT 0,
    tokens INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (day, session, agent, worktree, command)
)
"""
_AGENTS = """
CREATE TABLE IF NOT EXISTS agents (
    session TEXT NOT NULL,
    agent TEXT NOT NULL DEFAULT '',
    label TEXT NOT NULL DEFAULT '',
    worktree TEXT NOT NULL DEFAULT '',
    line_at REAL NOT NULL DEFAULT 0,
    PRIMARY KEY (session, agent)
)
"""
LEDGER_COLUMNS = ("day", "session", "agent", "worktree", "event", "name", "path", "count")


class BoardError(Exception):
    """The board can't be opened or a write was refused. ``code`` is stable for scripts."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@record
class Claim:
    path: str
    task_id: str
    mode: str
    lease_until: float
    claimed_at: float
    worktree: str | None  # from the task the claim belongs to


@record
class ClaimResult:
    ok: bool
    claimed: tuple[str, ...]  # what this call holds now (empty when refused)
    conflicts: tuple[Claim, ...]  # live claims of other tasks that refused it


def _git_common_dir(root: Path) -> Path | None:
    import subprocess  # only with GIT_DIR/GIT_COMMON_DIR or an odd layout: keeps hook start-up light

    try:
        done = subprocess.run(  # noqa: S603 - fixed argv
            ["git", "-C", str(root), "rev-parse", "--path-format=absolute", "--git-common-dir"],  # noqa: S607
            capture_output=True,
            timeout=10,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if done.returncode != 0:
        return None
    text = done.stdout.decode("utf-8", "replace").strip()
    return Path(text) if text else None


def common_dir(root: Path) -> Path | None:
    """The repository's common git folder (shared by all worktrees), or ``None`` outside git.

    Found without starting git when the layout is the usual one (a ``.git`` folder, or a ``.git`` file naming the
    worktree's git dir, whose ``commondir`` names the shared one); with ``GIT_DIR`` or ``GIT_COMMON_DIR`` set, git
    itself is asked.
    """
    if os.environ.get("GIT_DIR") or os.environ.get("GIT_COMMON_DIR"):
        return _git_common_dir(root)
    here = Path(os.path.abspath(root))
    for folder in (here, *here.parents):
        marker = folder / ".git"
        if marker.is_dir():
            return Path(os.path.realpath(marker))
        if marker.is_file():
            try:
                first = marker.read_text(encoding="utf-8").splitlines()[0]
            except (OSError, IndexError, UnicodeDecodeError):
                return _git_common_dir(root)
            if not first.startswith("gitdir:"):
                return _git_common_dir(root)
            gitdir = Path(first.removeprefix("gitdir:").strip())
            if not gitdir.is_absolute():
                gitdir = folder / gitdir
            pointer = gitdir / "commondir"
            if pointer.is_file():
                try:
                    shared = Path(pointer.read_text(encoding="utf-8").strip())
                except (OSError, UnicodeDecodeError):
                    return _git_common_dir(root)
                gitdir = shared if shared.is_absolute() else gitdir / shared
            return Path(os.path.realpath(gitdir)) if gitdir.is_dir() else None
    return None


def board_path(root: Path) -> Path | None:
    """Where the board of ``root``'s repository lives (it may not exist yet)."""
    common = common_dir(root)
    return None if common is None else common / FOLDER / FILENAME


def _refuse_link(path: Path) -> None:
    if path.is_symlink():
        raise BoardError("BOARD_UNSAFE", f"{path} is a symbolic link; the board is not opened")


def _create_file(path: Path) -> None:
    flags = os.O_RDWR | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(path, flags, 0o600)
    except FileExistsError:
        return  # another process made it first: checked again below
    os.close(fd)


class Board:
    """An open board. Use as a context manager, or call :meth:`close`."""

    def __init__(self, path: Path, conn: sqlite3.Connection, *, brief: bool = False) -> None:
        self.path = path
        self._conn = conn
        self._brief = brief  # a hook's connection: closing it does not checkpoint (see close)

    # ── opening ─────────────────────────────────────────────────────────────────────────────────

    @classmethod
    def open(
        cls, root: Path, *, create: bool = True, busy_timeout_ms: int = BUSY_TIMEOUT_MS
    ) -> Board | None:
        """Open (and with ``create``, make) the board of ``root``'s repository; ``None`` outside git.

        Raises :class:`BoardError` when the folder or a database file is a symbolic link, or the schema is newer
        than this version understands. ``busy_timeout_ms`` applies after opening (a hook passes a short one, so it
        never waits long behind another writer; opening itself always allows the full 2 s).
        """
        common = common_dir(root)
        if common is None or not common.is_dir():
            return None
        folder = common / FOLDER
        _refuse_link(folder)
        if not folder.exists():
            if not create:
                return None
            with suppress(FileExistsError):
                folder.mkdir(mode=0o700)
            _refuse_link(folder)
        if not folder.is_dir():
            raise BoardError("BOARD_UNSAFE", f"{folder} is not a folder; the board is not opened")
        path = folder / FILENAME
        for suffix in ("", "-wal", "-shm", "-journal"):
            _refuse_link(path.with_name(FILENAME + suffix))
        if not path.exists():
            if not create:
                return None
            _create_file(path)
        _refuse_link(path)
        if not path.is_file():
            raise BoardError("BOARD_UNSAFE", f"{path} is not a file; the board is not opened")
        resolved = path.resolve()
        # not Path.as_uri(): on current Pythons it imports urllib.request (about 16 ms of a hook's start)
        uri_path = str(resolved).replace("%", "%25").replace("?", "%3f").replace("#", "%23")
        uri = "file:" + uri_path + "?mode=rw"
        brief = busy_timeout_ms < BUSY_TIMEOUT_MS and hasattr(sqlite3.Connection, "setconfig")
        conn = _connect_alone(uri) if brief else None
        if conn is None:
            conn = sqlite3.connect(
                uri, uri=True, timeout=BUSY_TIMEOUT_MS / 1000, isolation_level=None
            )
        try:
            if brief:
                # a hook's short-lived connection: closing it does not checkpoint and delete the WAL, which takes
                # an exclusive lock that every hook opening the board then waits on (P16: up to seconds when many
                # agents run at once). A longer-lived connection checkpoints, and so does close() past WAL_LIMIT.
                _checkpoint_on_close(conn, False)
            conn.row_factory = sqlite3.Row
            conn.execute(f"PRAGMA busy_timeout = {BUSY_TIMEOUT_MS}")
            _enable_wal(conn)
            conn.execute("PRAGMA synchronous = NORMAL")
            board = cls(resolved, conn, brief=brief)
            if board.user_version() != SCHEMA_VERSION or not board._session_tables_current():
                board._migrate()  # no write lock on every open once the schema is current
            if busy_timeout_ms != BUSY_TIMEOUT_MS:
                conn.execute(f"PRAGMA busy_timeout = {int(busy_timeout_ms)}")
        except sqlite3.OperationalError as exc:
            conn.close()
            raise BoardError("BOARD_BUSY", f"{resolved} could not be opened: {exc}") from exc
        except BaseException:
            conn.close()
            raise
        return board

    def _migrate(self) -> None:
        with self._write() as db:
            version = int(db.execute("PRAGMA user_version").fetchone()[0])
            if version > SCHEMA_VERSION:
                raise BoardError(
                    "BOARD_TOO_NEW",
                    f"{self.path} has schema {version}; this Ananke understands up to {SCHEMA_VERSION}",
                )
            if version == SCHEMA_VERSION and not self._session_tables_current():
                for table in _SESSION_TABLES:
                    db.execute(
                        f"DROP TABLE IF EXISTS {table}"
                    )  # first build shape: recreated below
            for statement in _SCHEMA.split(";"):
                if statement.strip():
                    db.execute(statement)
            if version < SCHEMA_VERSION:
                db.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")

    def _session_tables_current(self) -> bool:
        """True when ``outlined`` has its ``agent`` column and ``refusals`` exists (the current shape)."""
        columns = {row[1] for row in self._conn.execute("PRAGMA table_info(outlined)")}
        has_refusals = self._conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'refusals'"
        ).fetchone()
        return "agent" in columns and has_refusals is not None

    def close(self) -> None:
        if self._brief:
            with suppress(OSError):
                # hooks alone never reset the WAL: past the limit one of them checkpoints as it closes
                if os.stat(f"{self.path}-wal").st_size > WAL_LIMIT_BYTES:
                    _checkpoint_on_close(self._conn, True)
        self._conn.close()

    def __enter__(self) -> Board:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self.close()

    @contextmanager
    def _write(self) -> Iterator[sqlite3.Connection]:
        """One transaction that takes the write lock up front, so readers never upgrade into a deadlock."""
        self._conn.execute("BEGIN IMMEDIATE")
        try:
            yield self._conn
        except BaseException:
            self._conn.execute("ROLLBACK")
            raise
        self._conn.execute("COMMIT")

    def user_version(self) -> int:
        return int(self._conn.execute("PRAGMA user_version").fetchone()[0])

    def journal_mode(self) -> str:
        return str(self._conn.execute("PRAGMA journal_mode").fetchone()[0]).lower()

    # ── plans and tasks ─────────────────────────────────────────────────────────────────────────

    def add_plan(
        self, plan_id: str, *, source: str, plan_json: str, now: float | None = None
    ) -> None:
        with self._write() as db:
            db.execute(
                "INSERT INTO plans (plan_id, created_at, source, json) VALUES (?, ?, ?, ?) "
                "ON CONFLICT (plan_id) DO UPDATE SET created_at = excluded.created_at, "
                "source = excluded.source, json = excluded.json",
                (plan_id, _now(now), source, plan_json),
            )

    def plan(self, plan_id: str) -> dict[str, Any] | None:
        row = self._conn.execute("SELECT * FROM plans WHERE plan_id = ?", (plan_id,)).fetchone()
        return dict(row) if row else None

    def add_task(
        self,
        task_id: str,
        *,
        plan_id: str | None = None,
        title: str = "",
        branch: str = "",
        worktree: str | None = None,
        state: str = "planned",
    ) -> None:
        _check_state(state)
        with self._write() as db:
            db.execute(
                "INSERT INTO tasks (task_id, plan_id, title, worktree, branch, state) VALUES (?, ?, ?, ?, ?, ?) "
                "ON CONFLICT (task_id) DO UPDATE SET plan_id = excluded.plan_id, title = excluded.title, "
                "worktree = excluded.worktree, branch = excluded.branch, state = excluded.state",
                (task_id, plan_id, title, worktree, branch, state),
            )

    def task(self, task_id: str) -> dict[str, Any] | None:
        row = self._conn.execute("SELECT * FROM tasks WHERE task_id = ?", (task_id,)).fetchone()
        return dict(row) if row else None

    def tasks(self) -> list[dict[str, Any]]:
        return [dict(r) for r in self._conn.execute("SELECT * FROM tasks ORDER BY task_id")]

    def task_for_worktree(self, worktree: str) -> dict[str, Any] | None:
        """The live (claimed or handed over) task bound to a worktree, if any."""
        row = self._conn.execute(
            "SELECT * FROM tasks WHERE worktree = ? AND state IN ('claimed', 'handed_over') "
            "ORDER BY task_id LIMIT 1",
            (worktree,),
        ).fetchone()
        return dict(row) if row else None

    # ── claims ──────────────────────────────────────────────────────────────────────────────────

    def claim(
        self,
        task_id: str,
        paths: Iterable[str],
        *,
        worktree: str | None = None,
        lease_seconds: float = DEFAULT_LEASE_SECONDS,
        mode: str = "own",
        now: float | None = None,
    ) -> ClaimResult:
        """Claim every path for the task, or none: refused when any path has a live claim of another task.

        Re-claiming a path the task already holds renews its lease. The task is created (state ``claimed``) or
        moved to ``claimed``, and bound to ``worktree`` when one is given.
        """
        if not task_id:
            raise BoardError("INVALID_REQUEST", "a claim needs a task id")
        wanted = tuple(sorted(set(paths)))
        if not wanted or not all(isinstance(p, str) and p for p in wanted):
            raise BoardError("INVALID_REQUEST", "a claim needs at least one non-empty path")
        at = _now(now)
        with self._write() as db:
            conflicts = []
            for path in wanted:
                row = db.execute(
                    "SELECT c.*, t.worktree FROM claims c LEFT JOIN tasks t USING (task_id) "
                    "WHERE c.path = ? AND c.lease_until > ? AND c.task_id != ?",
                    (path, at, task_id),
                ).fetchone()
                if row:
                    conflicts.append(_claim(row))
            if conflicts:
                return ClaimResult(False, (), tuple(conflicts))
            db.execute(
                "INSERT INTO tasks (task_id, worktree, state) VALUES (?, ?, 'claimed') "
                "ON CONFLICT (task_id) DO UPDATE SET state = 'claimed', "
                "worktree = COALESCE(excluded.worktree, tasks.worktree)",
                (task_id, worktree),
            )
            for path in wanted:
                # an expired claim of another task is free: replace it outright
                db.execute(
                    "DELETE FROM claims WHERE path = ? AND task_id != ? AND lease_until <= ?",
                    (path, task_id, at),
                )
                db.execute(
                    "INSERT INTO claims (path, task_id, mode, lease_until, claimed_at) VALUES (?, ?, ?, ?, ?) "
                    "ON CONFLICT (path) DO UPDATE SET mode = excluded.mode, lease_until = excluded.lease_until",
                    (path, task_id, mode, at + lease_seconds, at),
                )
        return ClaimResult(True, wanted, ())

    def release(self, task_id: str, paths: Sequence[str] | None = None) -> int:
        """Free the task's claims (all, or only ``paths``). Returns how many were freed.

        When the task holds nothing afterwards, its state becomes ``released``.
        """
        with self._write() as db:
            if paths is None:
                freed = db.execute("DELETE FROM claims WHERE task_id = ?", (task_id,)).rowcount
            else:
                freed = sum(
                    db.execute(
                        "DELETE FROM claims WHERE task_id = ? AND path = ?", (task_id, p)
                    ).rowcount
                    for p in set(paths)
                )
            left = db.execute(
                "SELECT COUNT(*) FROM claims WHERE task_id = ?", (task_id,)
            ).fetchone()[0]
            if not left:
                db.execute("UPDATE tasks SET state = 'released' WHERE task_id = ?", (task_id,))
        return int(freed)

    def handover(self, task_id: str, worktree: str) -> int:
        """Bind the task, and so its claims, to another worktree in one transaction. Returns the claims moved."""
        with self._write() as db:
            moved = db.execute(
                "UPDATE tasks SET worktree = ?, state = 'handed_over' WHERE task_id = ?",
                (worktree, task_id),
            ).rowcount
            if not moved:
                raise BoardError("NO_SUCH_TASK", f"no task {task_id} on the board")
            count = db.execute(
                "SELECT COUNT(*) FROM claims WHERE task_id = ?", (task_id,)
            ).fetchone()[0]
        return int(count)

    def renew(
        self,
        *,
        worktree: str | None = None,
        task_id: str | None = None,
        lease_seconds: float = DEFAULT_LEASE_SECONDS,
        now: float | None = None,
    ) -> int:
        """Extend the live claims of a task, or of every task bound to a worktree. A lease never shortens."""
        if (worktree is None) == (task_id is None):
            raise BoardError("INVALID_REQUEST", "renew needs exactly one of worktree or task_id")
        at = _now(now)
        with self._write() as db:
            arg: str | None
            if task_id is not None:
                where, arg = "task_id = ?", task_id
            else:
                where, arg = "task_id IN (SELECT task_id FROM tasks WHERE worktree = ?)", worktree
            return int(
                db.execute(
                    f"UPDATE claims SET lease_until = MAX(lease_until, ?) "  # noqa: S608 - fixed text
                    f"WHERE lease_until > ? AND {where}",
                    (at + lease_seconds, at, arg),
                ).rowcount
            )

    def claims(self, *, task_id: str | None = None, now: float | None = None) -> list[Claim]:
        """Live claims, by path."""
        sql = (
            "SELECT c.*, t.worktree FROM claims c LEFT JOIN tasks t USING (task_id) "
            "WHERE c.lease_until > ?"
        )
        args: list[Any] = [_now(now)]
        if task_id is not None:
            sql += " AND c.task_id = ?"
            args.append(task_id)
        return [_claim(r) for r in self._conn.execute(sql + " ORDER BY c.path", args)]

    def holder(self, path: str, *, now: float | None = None) -> Claim | None:
        row = self._conn.execute(
            "SELECT c.*, t.worktree FROM claims c LEFT JOIN tasks t USING (task_id) "
            "WHERE c.path = ? AND c.lease_until > ?",
            (path, _now(now)),
        ).fetchone()
        return _claim(row) if row else None

    def watch(self, task_id: str, paths: Iterable[str]) -> None:
        with self._write() as db:
            db.executemany(
                "INSERT OR IGNORE INTO watches (path, task_id) VALUES (?, ?)",
                [(p, task_id) for p in sorted(set(paths))],
            )

    def watches(self, *, task_id: str | None = None) -> list[tuple[str, str]]:
        sql, args = "SELECT path, task_id FROM watches", []
        if task_id is not None:
            sql, args = sql + " WHERE task_id = ?", [task_id]
        return [(r[0], r[1]) for r in self._conn.execute(sql + " ORDER BY path, task_id", args)]

    # ── ledger ──────────────────────────────────────────────────────────────────────────────────

    def count(
        self,
        *,
        day: str,
        session: str,
        agent: str,
        worktree: str,
        event: str,
        name: str = "",
        path: str | None = None,
        n: int = 1,
    ) -> None:
        """Add ``n`` to one counter (created at 0)."""
        with self._write() as db:
            db.execute(
                "INSERT INTO ledger (day, session, agent, worktree, event, name, path, count) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT (day, session, agent, worktree, event, name, path) "
                "DO UPDATE SET count = count + excluded.count",
                (day, session, agent, worktree, event, name, path or "", n),
            )

    # refusals and what followed them (P28)

    def open_followup(
        self, *, session: str, agent: str, worktree: str, target: str, kind: str, path: str = "",
        tool: str = "", span: tuple[int, int] = (0, 0), now: float | None = None,
    ) -> None:  # fmt: skip
        """Remember a refusal until a graph answer, a miss or a plain read of the same target settles it.
        ``span``: the lines of a refused definition."""
        with self._write() as db:
            db.execute(
                _FOLLOWUPS
            )  # here, not in _SCHEMA: a board made by an older version keeps its number
            db.execute(
                "INSERT INTO followups (session, agent, target, worktree, kind, path, tool, state, refused_at, at, "
                "way, first, last) VALUES (?, ?, ?, ?, ?, ?, ?, 'open', ?, 0, '', ?, ?) ON CONFLICT (session, agent, target) DO UPDATE "
                "SET worktree = excluded.worktree, kind = excluded.kind, path = excluded.path, tool = excluded.tool, "
                "refused_at = excluded.refused_at, first = excluded.first, last = excluded.last, way = CASE state WHEN 'around' THEN way ELSE '' END, state = CASE state WHEN 'around' THEN state ELSE 'open' END",
                (session, agent, target, worktree, kind, path, tool, _now(now), *span),
            )

    def settle_followup(
        self, session: str, agent: str, target: str, state: str, *, way: str = "", now: float | None = None
    ) -> None:  # fmt: skip
        with self._write() as db:
            db.execute(
                "UPDATE followups SET state = ?, way = ?, at = ? WHERE session = ? AND agent = ? AND target = ?",
                (state, way, _now(now), session, agent, target),
            )

    def followups(self, **where: str) -> list[dict[str, Any]]:
        """Rows filtered by equality on ``session``, ``agent`` or ``state``; none on a board without the table."""
        if set(where) - {"session", "agent", "state"}:
            raise BoardError("INVALID_REQUEST", f"cannot filter follow-ups on {sorted(where)}")
        sql = "SELECT * FROM followups"
        if where:
            sql += " WHERE " + " AND ".join(f"{k} = ?" for k in sorted(where))
        try:
            rows = self._conn.execute(
                sql + " ORDER BY refused_at, target", [where[k] for k in sorted(where)]
            ).fetchall()
        except sqlite3.OperationalError as exc:
            if "no such table" in str(exc):
                return []
            raise
        return [dict(r) for r in rows]

    # calls the processes counted themselves, and who the guard saw (ananke.plexus.calls)

    def _rows(self, sql: str, values: Sequence[object] = ()) -> list[dict[str, Any]]:
        """Rows of a table made on its first use; none when it is not there yet."""
        try:
            return [dict(r) for r in self._conn.execute(sql, tuple(values))]
        except sqlite3.OperationalError as exc:
            if "no such table" in str(exc):
                return []
            raise

    def add_call(self, *, day: str, session: str, agent: str, worktree: str, command: str, kind: str,
                 answered: bool = True, tokens: int = 0) -> None:  # fmt: skip
        """One ``ananke`` process: raise its counter."""
        with self._write() as db:
            db.execute(_CALLS)
            db.execute(
                "INSERT INTO calls (day, session, agent, worktree, command, kind, answered, failed, tokens) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT (day, session, agent, worktree, command) DO UPDATE SET "
                "answered = answered + excluded.answered, failed = failed + excluded.failed, "
                "tokens = tokens + excluded.tokens",
                (
                    day,
                    session,
                    agent,
                    worktree,
                    command,
                    kind,
                    int(answered),
                    int(not answered),
                    tokens,
                ),
            )

    def calls(self) -> list[dict[str, Any]]:
        return self._rows("SELECT * FROM calls ORDER BY day, session, agent, worktree, command")

    def set_label(self, session: str, agent: str, label: str) -> None:
        with self._write() as db:
            db.execute(_AGENTS)
            db.execute(
                "INSERT INTO agents (session, agent, label) VALUES (?, ?, ?) "
                "ON CONFLICT (session, agent) DO UPDATE SET label = excluded.label",
                (session, agent, label),
            )

    def label(self, session: str, agent: str) -> str:
        rows = self._rows(
            "SELECT label FROM agents WHERE session = ? AND agent = ?", (session, agent)
        )
        return str(rows[0]["label"]) if rows else ""

    def labels(self) -> dict[tuple[str, str], str]:
        rows = self._rows("SELECT session, agent, label FROM agents WHERE label <> ''")
        return {(r["session"], r["agent"]): r["label"] for r in rows}

    def mark_line(
        self, session: str, agent: str, worktree: str, *, now: float | None = None
    ) -> None:
        """The guard saw this agent start a graph command in ``worktree``."""
        with self._write() as db:
            db.execute(_AGENTS)
            db.execute(
                "INSERT INTO agents (session, agent, worktree, line_at) VALUES (?, ?, ?, ?) "
                "ON CONFLICT (session, agent) DO UPDATE SET worktree = excluded.worktree, line_at = excluded.line_at",
                (session, agent, worktree, _now(now)),
            )

    def last_line(
        self, *, worktree: str, session: str | None = None, since: float = 0.0
    ) -> dict[str, Any] | None:
        """The agent of the newest :meth:`mark_line` in ``worktree`` (of ``session``, when given)."""
        rows = self._rows(
            "SELECT * FROM agents WHERE worktree = ? AND line_at > ? AND (? IS NULL OR session = ?) "
            "ORDER BY line_at DESC LIMIT 1",
            (worktree, since, session, session),
        )
        return rows[0] if rows else None

    def counters(self, **where: str) -> list[dict[str, Any]]:
        """Counter rows, filtered by equality on any of ``day``, ``session``, ``agent``, ``worktree``, ``event``,
        ``name``."""
        unknown = set(where) - set(LEDGER_COLUMNS[:6])
        if unknown:
            raise BoardError("INVALID_REQUEST", f"cannot filter the ledger on {sorted(unknown)}")
        sql = "SELECT * FROM ledger"
        if where:
            sql += " WHERE " + " AND ".join(f"{k} = ?" for k in sorted(where))
        rows = self._conn.execute(
            sql + " ORDER BY day, session, event, name, path", [where[k] for k in sorted(where)]
        )
        return [{**dict(r), "path": r["path"] or None} for r in rows]

    # ── misses, unlocks, outlines ───────────────────────────────────────────────────────────────

    def add_miss(
        self,
        *,
        question: str,
        session: str = "",
        agent: str = "",
        worktree: str = "",
        ran: str | None = None,
        wanted: str | None = None,
        fallback: str | None = None,
        target: str | None = None,
        expect: Sequence[str] | None = None,
        now: float | None = None,
    ) -> int:
        """Record a miss; returns its id."""
        with self._write() as db:
            cursor = db.execute(
                "INSERT INTO misses (at, session, agent, worktree, question, ran, wanted, fallback, target, expect) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    _now(now),
                    session,
                    agent,
                    worktree,
                    question,
                    ran,
                    wanted,
                    fallback,
                    target,
                    json.dumps(list(expect)) if expect is not None else None,
                ),
            )
        return int(cursor.lastrowid or 0)

    def misses(self, *, since: float | None = None) -> list[dict[str, Any]]:
        rows = self._conn.execute(
            "SELECT * FROM misses WHERE at >= ? ORDER BY id", (since or 0.0,)
        ).fetchall()
        out = []
        for row in rows:
            item = dict(row)
            item["expect"] = json.loads(item["expect"]) if item["expect"] else None
            out.append(item)
        return out

    def add_unlock(
        self,
        *,
        session: str,
        target: str,
        agent: str = "",
        until: float | None = None,
        now: float | None = None,
    ) -> None:
        """Unlock ``target`` for a session (default: for 30 minutes)."""
        end = until if until is not None else _now(now) + UNLOCK_SECONDS
        with self._write() as db:
            db.execute(
                "INSERT INTO unlocks (session, agent, target, until) VALUES (?, ?, ?, ?) "
                "ON CONFLICT (session, agent, target) DO UPDATE SET until = MAX(until, excluded.until)",
                (session, agent, target, end),
            )

    def unlocked(
        self, session: str, target: str, *, agent: str | None = None, now: float | None = None
    ) -> bool:
        sql = "SELECT 1 FROM unlocks WHERE session = ? AND target = ? AND until > ?"
        args: list[Any] = [session, target, _now(now)]
        if agent is not None:
            sql += " AND agent = ?"
            args.append(agent)
        return self._conn.execute(sql + " LIMIT 1", args).fetchone() is not None

    def mark_outlined(
        self, session: str, path: str, *, agent: str = "", now: float | None = None
    ) -> None:
        """Record that ``agent`` (``""``: the session's main agent) fetched the outline of ``path``."""
        with self._write() as db:
            db.execute(
                "INSERT INTO outlined (session, agent, path, at) VALUES (?, ?, ?, ?) "
                "ON CONFLICT (session, agent, path) DO UPDATE SET at = excluded.at",
                (session, agent, path, _now(now)),
            )

    def outlined(self, session: str, path: str, *, agent: str = "") -> bool:
        return (
            self._conn.execute(
                "SELECT 1 FROM outlined WHERE session = ? AND agent = ? AND path = ?",
                (session, agent, path),
            ).fetchone()
            is not None
        )

    def slices(self, session: str, path: str, *, agent: str = "") -> list[str]:
        """What was asked under this mark: "" for the mark itself, and what follows a blank after it."""
        rows = self._conn.execute(
            "SELECT path FROM outlined WHERE session = ? AND agent = ? "
            "AND (path = ? OR (path > ? AND path < ?))",
            (session, agent, path, f"{path} ", f"{path}!"),
        )
        return [str(row[0])[len(path) + 1 :] for row in rows]

    def set_last_refusal(
        self, session: str, target: str, *, agent: str = "", now: float | None = None
    ) -> None:
        """Remember what the guard last refused for this agent, which ``miss`` without ``--target`` unlocks."""
        with self._write() as db:
            db.execute(
                "INSERT INTO refusals (session, agent, target, at) VALUES (?, ?, ?, ?) "
                "ON CONFLICT (session, agent) DO UPDATE SET target = excluded.target, at = excluded.at",
                (session, agent, target, _now(now)),
            )

    def last_refusal(self, session: str, *, agent: str = "") -> str | None:
        row = self._conn.execute(
            "SELECT target FROM refusals WHERE session = ? AND agent = ?", (session, agent)
        ).fetchone()
        return str(row[0]) if row else None


def _checkpoint_on_close(conn: sqlite3.Connection, wanted: bool) -> None:
    with suppress(AttributeError, sqlite3.Error):  # Python 3.11: SQLite's own way, always
        conn.setconfig(sqlite3.SQLITE_DBCONFIG_NO_CKPT_ON_CLOSE, not wanted)  # type: ignore[attr-defined,unused-ignore]


def _connect_alone(uri: str) -> sqlite3.Connection | None:
    """A connection that has the board to itself for a hook's few milliseconds, or ``None`` when another connection
    is open, or the database is new.

    SQLite keeps the index of the WAL in a shared file, ``-shm``, and the first connection to a database truncates
    the one left behind. On macOS that waits until the old pages are on the disk: 5 ms at rest, and on a busy
    machine up to 2 s, past the guard's wall cap. In exclusive locking mode the index is in memory and the file is
    not touched. When another connection is open this one cannot be alone, and need not be: the first has already
    paid. A connection that arrives meanwhile waits on its busy timeout, which every opening sets to 2 s."""
    conn = sqlite3.connect(uri, uri=True, timeout=0, isolation_level=None)
    try:
        _checkpoint_on_close(conn, False)
        conn.execute("PRAGMA locking_mode = EXCLUSIVE")
        if str(conn.execute("PRAGMA journal_mode").fetchone()[0]).lower() == "wal":
            conn.execute("PRAGMA user_version").fetchone()  # takes the lock
            conn.execute(
                "PRAGMA wal_autocheckpoint = 0"
            )  # no disk flush in a commit; see Board.close
            return conn
    except sqlite3.OperationalError:
        pass
    except BaseException:
        conn.close()
        raise
    conn.close()
    return None


def _enable_wal(conn: sqlite3.Connection) -> None:
    """Switch to WAL (it persists in the file). SQLite does not wait on its busy timeout while another connection
    switches the journal mode of a new database, so this retries for up to the same 2 s."""
    deadline = time.monotonic() + BUSY_TIMEOUT_MS / 1000
    while True:
        try:
            if str(conn.execute("PRAGMA journal_mode").fetchone()[0]).lower() == "wal":
                return
            conn.execute("PRAGMA journal_mode = WAL")
            return
        except sqlite3.OperationalError as exc:
            text = str(exc).lower()
            if ("locked" not in text and "busy" not in text) or time.monotonic() > deadline:
                raise
            time.sleep(0.01)


def _now(now: float | None) -> float:
    return time.time() if now is None else float(now)


def _check_state(state: str) -> None:
    if state not in TASK_STATES:
        raise BoardError("INVALID_REQUEST", f"task state must be one of {', '.join(TASK_STATES)}")


def _claim(row: sqlite3.Row) -> Claim:
    return Claim(
        path=row["path"],
        task_id=row["task_id"],
        mode=row["mode"],
        lease_until=row["lease_until"],
        claimed_at=row["claimed_at"],
        worktree=row["worktree"],
    )
