"""Misses and the usage ledger: ``ananke context miss | misses | usage``.

docs/reference/graph-first.md §2.2. Frozen in wave 0; built in wave 1 (P4 Guard). Data lives in the board
(:mod:`ananke.plexus.board.store`). The ledger is not a transcript: counts, command names, repository-relative paths.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date
from pathlib import Path
from typing import Any, Literal

_SPEC = "docs/reference/graph-first.md"

GroupBy = Literal["session", "agent", "worktree", "day"]
MAX_QUESTION_CHARS = 400


def record_miss(
    root: Path,
    question: str,
    *,
    ran: str | None = None,
    wanted: str | None = None,
    fallback: str | None = None,
    target: str | None = None,
    expect: Sequence[str] = (),
    session: str = "",
    agent: str = "",
) -> dict[str, Any]:
    """Record a miss in the board. Returns ``{"id", "target", "text"}``; ``text`` is the line the command prints.

    Raises ``ContextError`` (exit 2) when ``question`` is empty or longer than MAX_QUESTION_CHARS."""
    raise NotImplementedError(f"{_SPEC} §2.2: context miss (P4 Guard)")


def misses(root: Path, *, since: date | None = None) -> list[dict[str, Any]]:
    """``context misses [--since DATE]``: recorded misses, oldest first, question text as written."""
    raise NotImplementedError(f"{_SPEC} §2.2: context misses (P4 Guard)")


def export_misses(root: Path, out: Path, *, labelled_only: bool = False) -> int:
    """``context misses export OUT.json``: write misses as eval cases (``{"question", "expect", "class": "miss"}``);
    returns how many were written."""
    raise NotImplementedError(f"{_SPEC} §2.2: context misses export (P4 Guard)")


def report(root: Path, *, by: GroupBy = "session", since: date | None = None) -> dict[str, Any]:
    """``context usage [--by ...] [--since DATE]``: per group, graph calls by command, reads, searches, misses, hook
    failures and the graph share. Returns ``{"groups": [...], "text": str}``."""
    raise NotImplementedError(f"{_SPEC} §2.2: context usage (P4 Guard)")
