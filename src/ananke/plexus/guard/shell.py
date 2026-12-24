"""Shell command classification for the guard (docs/reference/graph-first.md §3.1, steps 3-6). Standard library only.

Frozen in wave 0; built in wave 1 (P4 Guard). Recognises common read and search forms; it is not a sandbox.
"""

from __future__ import annotations

from dataclasses import dataclass

_SPEC = "docs/reference/graph-first.md"


@dataclass(frozen=True)
class ShellAction:
    """What a shell command line does, as far as the guard cares."""

    action: str  # a guard.core.ACTIONS value: read, ranged_read, search, graph, miss, other
    path: str | None = None  # file read, when one
    pattern: str | None = None  # search pattern, when one
    graph_command: str | None = None  # "outline", "symbol", ... for ``ananke context ...``
    target: str | None = None  # ``--target`` of ``ananke context miss``


def classify(command: str) -> ShellAction:
    """Classify one shell command line (the first command of a pipeline or ``&&`` chain that matters)."""
    raise NotImplementedError(f"{_SPEC} §3.1: guard.shell.classify (P4 Guard)")
