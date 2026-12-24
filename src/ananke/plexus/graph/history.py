"""Files that change together, mined from git history, extended incrementally.

docs/reference/graph-first.md §1.1 (``co_changes``). Frozen in wave 0; built in wave 1 (P3 Ranking). Kept in
``<git common dir>/ananke/cache/v1/history/<head>.json``, merged at query time, never written into ``graph.json``.
"""

from __future__ import annotations

from pathlib import Path

_SPEC = "docs/reference/graph-first.md"


def mine(root: Path) -> Path | None:
    """Mine (or extend from the last mined commit) the co-change counts; the history file, or ``None`` outside git."""
    raise NotImplementedError(f"{_SPEC} §1.1: graph.history.mine (P3 Ranking)")


def cochange(root: Path, path: str, top: int) -> list[tuple[str, float]]:
    """The ``top`` files most often changed with ``path``: (path, share of ``path``'s commits that also changed it),
    highest share first."""
    raise NotImplementedError(f"{_SPEC} §1.1: graph.history.cochange (P3 Ranking)")
