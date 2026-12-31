"""Every ``ananke`` process counts itself (docs/reference/graph-first.md §2.2, "Who counts what").

The console scripts run their command inside :func:`counted`: when the process ends, one row of the board's ``calls``
table is raised: day, session, agent, worktree, command, kind, how many answered or failed, and about how many tokens
were printed. A chain, a loop, a wrapper script and a pipe are therefore counted call by call, whoever started them;
the guard hook counts the shell *line* only, under another name, so no call is counted twice.

Standard library only, and nothing here may change what the command does: a board that cannot be opened or is busy
loses the count, never the answer. No graph is built and no argument is stored: the command's name only.
"""

from __future__ import annotations

import os
import sys
import time
from collections.abc import Iterator, Sequence
from contextlib import contextmanager, suppress
from pathlib import Path

from ananke.plexus.guard.core import AGENT_VARIABLE, agent_label

TYPE_CHECKING = False  # true for a type checker (see ananke.plexus.records)
if TYPE_CHECKING:
    from typing import Any

_SPEC = "docs/reference/graph-first.md"

SESSION_VARIABLES = (
    "ANANKE_SESSION",
    "CLAUDE_CODE_SESSION_ID",
)  # the session id, where a client exports it
LINE_SECONDS = (
    120.0  # without a session id: how long a hook's line stands for the commands it started
)


def environment_session() -> str:
    return next((v for k in SESSION_VARIABLES if (v := os.environ.get(k, "").strip())), "")


def caller(board: Any, worktree: str) -> tuple[str, str]:
    """(session, agent) of this process: the label of ``ANANKE_AGENT``; without one, the agent whose graph command
    the guard saw last in this worktree (in this session, when the client exports its id); else ``""``."""
    session, label = environment_session(), agent_label(os.environ.get(AGENT_VARIABLE))
    since = 0.0 if session else time.time() - LINE_SECONDS
    seen = board.last_line(worktree=worktree, session=session or None, since=since)
    if seen is None:
        return session, label
    return session or seen["session"], label or seen["label"] or seen["agent"]


def _asked(args: Sequence[str]) -> tuple[str, str, str]:
    """(command, kind, project) of a command line; the command is one or two words, never an argument."""
    from ananke.plexus.guard.shell import GRAPH_COMMANDS, _ananke_args

    words = [a for a in args if a]
    if not words or words[0].startswith("-"):
        return "", "", "."
    project = _ananke_args(list(words[1:]))[0] or "."
    if words[0] == "context" and len(words) > 1:
        if words[1] in GRAPH_COMMANDS:
            return words[1], "graph", project
        if words[1] == "miss":
            return "miss", "miss", project
    group = (
        len(words) > 1 and words[0] in ("context", "work") and words[1].replace("-", "").isalpha()
    )
    return " ".join(words[: 2 if group else 1]), "other", project


def append(args: Sequence[str], *, answered: bool, characters: int) -> None:
    """Raise this process's row, in a git repository. A graph question that was answered makes the board where there is
    none yet; one that failed, or another command, makes it only where the graph was built before."""
    command, kind, project = _asked(args)
    if not command or "--help" in args:
        return
    from ananke.plexus.board.store import Board
    from ananke.plexus.guard.core import NAMES_FILE, find_root, worktree_id
    from ananke.plexus.guard.settings import load

    root = find_root(Path(os.path.expanduser(project)))
    if root is None or load(root).enforce == "off":
        return
    create = kind != "other" and (answered or (root / NAMES_FILE).is_file())
    board = Board.open(root, create=create, busy_timeout_ms=BUSY_MS)
    if board is None:
        return
    with board:
        worktree = worktree_id(root)
        session, agent = caller(board, worktree)
        board.add_call(
            day=time.strftime("%Y-%m-%d"),
            session=session,
            agent=agent,
            worktree=worktree,
            command=command,
            kind=kind,
            answered=answered,
            tokens=(characters + 3) // 4,
        )


BUSY_MS = 1000  # a busy board: wait this long, then lose the count


@contextmanager
def counted(args: Sequence[str]) -> Iterator[None]:
    """Run one command line of ``ananke`` and count it as it ends, also when it exits by ``SystemExit``."""
    printed = 0
    stream = sys.stdout
    write = getattr(stream, "write", None)
    if list(args[:1]) == ["context"] and write is not None:

        def counting(text: str) -> int:
            nonlocal printed
            printed += len(text)
            return int(write(text) or 0)

        with suppress(AttributeError, TypeError):  # a stream that takes no attribute: tokens stay 0
            stream.write = counting  # type: ignore[method-assign]
    status: object = 0
    try:
        yield
    except SystemExit as exc:
        status = exc.code
        raise
    except BaseException:
        status = 2
        raise
    finally:
        with suppress(Exception):  # the answer is out: a count that fails is lost, not an error
            append(args, answered=status in (None, 0, 1), characters=printed)
