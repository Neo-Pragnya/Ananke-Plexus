"""``ananke-guard CLIENT``: the hook that keeps reading graph-first (docs/reference/graph-first.md §3.1).

Standard library and ``sqlite3`` only: no pydantic, no typer, no ``ananke.plexus.graph``. It reads the client's hook
JSON on stdin, decides (:func:`ananke.plexus.guard.core.decide`), writes the client's answer
(:mod:`ananke.plexus.guard.clients`) and counts in the board. Fails open: anything that goes wrong gives the client's
allow answer and exit 0, and a ``hook_failure`` count when the board can be written.
"""

from __future__ import annotations

import time

# as early as the package allows: the 120 ms CPU budget and the 1.5 s wall cap (core.arm) count from here
_STARTED = time.monotonic()
_STARTED_CPU = time.process_time()

import json  # noqa: E402
import sys  # noqa: E402
from collections.abc import Mapping, Sequence  # noqa: E402
from contextlib import suppress  # noqa: E402

TYPE_CHECKING = False  # true for a type checker; typing itself is one more file at every start
if TYPE_CHECKING:
    from typing import Any

_SPEC = "docs/reference/graph-first.md"
MAX_INPUT_BYTES = 16 * 1024 * 1024
USAGE = (
    "usage: ananke-guard CLIENT < hook.json\n"
    "CLIENT: claude-code, codex, copilot, kiro or cursor. Reads the client's pre-tool hook JSON on stdin and\n"
    "answers in the client's own form. Installed by `ananke context enable --hooks`.\n"
)


def _record_failure(client: str, payload: Mapping[str, Any], exc: BaseException) -> None:
    """Count ``hook_failure`` in the board of the repository the event was about, if that board can be written."""
    try:
        import os

        from ananke.plexus.board.store import Board
        from ananke.plexus.guard.core import (
            HOOK_BUSY_TIMEOUT_MS,
            NAMES_FILE,
            find_root,
            worktree_id,
        )

        cwd = ""
        session = agent = ""
        if isinstance(payload, Mapping):
            for key in ("cwd", "Cwd"):
                if isinstance(payload.get(key), str):
                    cwd = payload[key]
            for key in ("session_id", "sessionId", "conversation_id"):
                if isinstance(payload.get(key), str):
                    session = payload[key]
            for key in ("agent_id", "agentId"):
                if isinstance(payload.get(key), str):
                    agent = payload[key]
        root = find_root(cwd or os.getcwd())
        if root is None:
            return
        board = Board.open(
            root, create=(root / NAMES_FILE).is_file(), busy_timeout_ms=HOOK_BUSY_TIMEOUT_MS
        )
        if board is None:
            return
        with board:
            board.count(
                day=time.strftime("%Y-%m-%d"),
                session=session,
                agent=agent,
                worktree=worktree_id(root),
                event="hook_failure",
                name=type(exc).__name__,
            )
    except Exception:  # noqa: S110 - failing to count a failure must not fail the hook
        pass


def main(argv: Sequence[str] | None = None) -> int:
    """Console script ``ananke-guard``. ``argv`` is ``[CLIENT]``; returns the process exit status."""
    args = list(sys.argv[1:] if argv is None else argv)
    if args and args[0] in ("-h", "--help"):
        sys.stdout.write(USAGE)
        return 0
    client = args[0] if args else "claude-code"
    payload: Any = {}
    decision: Any = None
    try:
        try:
            from ananke.plexus.guard import clients, core

            # as a console script the budget counts from the package import; called as a function, from the call
            if argv is None:
                core.arm(_STARTED, _STARTED_CPU)
            else:
                core.arm(time.monotonic(), time.process_time())
            raw = sys.stdin.buffer.read(MAX_INPUT_BYTES)
            payload = json.loads(raw.decode("utf-8", "replace")) if raw.strip() else {}
            decision = core.decide(clients.parse(client, payload))
        except Exception as exc:
            decision = None
            _record_failure(client, payload, exc)  # still under the wall cap's timer
        from ananke.plexus.guard import clients, core

        core.disarm()
        answer = clients.answer(client, decision if decision is not None else core.ALLOW)
    except Exception:
        return 0
    finally:
        with suppress(Exception):
            sys.modules["ananke.plexus.guard.core"].disarm()
    if answer.stdout:
        sys.stdout.write(answer.stdout if answer.stdout.endswith("\n") else answer.stdout + "\n")
    if answer.stderr:
        sys.stderr.write(answer.stderr)
    return answer.exit_code


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
