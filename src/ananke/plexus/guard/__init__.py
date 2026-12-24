"""``ananke-guard CLIENT``: the hook that keeps reading graph-first (docs/reference/graph-first.md §3.1).

Standard library and ``sqlite3`` only: no pydantic, no typer, no ``ananke.plexus.graph``. It reads the client's hook
JSON on stdin, decides (:func:`ananke.plexus.guard.core.decide`), writes the client's answer
(:mod:`ananke.plexus.guard.clients`) and counts in the board. Fails open. Built in wave 1 (P4 Guard).
"""

from __future__ import annotations

from collections.abc import Sequence

_SPEC = "docs/reference/graph-first.md"


def main(argv: Sequence[str] | None = None) -> int:
    """Console script ``ananke-guard``. ``argv`` is ``[CLIENT]``; returns the process exit status."""
    raise NotImplementedError(f"{_SPEC} §3.1: ananke-guard (P4 Guard)")
