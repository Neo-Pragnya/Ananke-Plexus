"""Per-client hook adapters (docs/reference/graph-first.md §3.2). Standard library only.

Frozen in wave 0: :func:`parse` (client payload → :class:`GuardEvent`) and :func:`answer` (Decision → what the
client understands). Built in wave 1 (P4 Guard).
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from ananke.plexus.guard.core import Decision, GuardEvent

_SPEC = "docs/reference/graph-first.md"

CLIENTS = ("claude-code", "codex", "copilot", "kiro", "cursor")


@dataclass(frozen=True)
class Answer:
    exit_code: int
    stdout: str = ""
    stderr: str = ""


def parse(client: str, payload: Mapping[str, Any]) -> GuardEvent:
    """The client's hook JSON as a :class:`GuardEvent` (shell commands classified by :mod:`.shell`)."""
    raise NotImplementedError(f"{_SPEC} §3.2: guard.clients.parse (P4 Guard)")


def answer(client: str, decision: Decision) -> Answer:
    """The decision in the client's refusal channel (exit 2 + stderr, or a JSON permission decision)."""
    raise NotImplementedError(f"{_SPEC} §3.2: guard.clients.answer (P4 Guard)")
