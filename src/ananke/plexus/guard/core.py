"""The guard's decision (docs/reference/graph-first.md §3.1). Standard library only.

Frozen in wave 0: :class:`GuardEvent`, :class:`Decision`, :func:`decide`. Built in wave 1 (P4 Guard).
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

_SPEC = "docs/reference/graph-first.md"

# GuardEvent.action, after the client adapter and the shell classifier have run:
ACTIONS = (
    "read",  # whole-file read (Read without a range, cat, less, bat)
    "ranged_read",  # Read with a range, head, tail, sed -n a,bp, awk 'NR>=..'
    "search",  # Grep tool, grep, rg, git grep, ag
    "edit",  # Edit, Write, MultiEdit, NotebookEdit, apply_patch, create
    "graph",  # ananke context outline|symbol|callers|literal|... (shell or tool server)
    "miss",  # ananke context miss ...
    "other",
)
# Decision.mode
MODES = ("deny", "advise", "off")


@dataclass(frozen=True)
class GuardEvent:
    """One hook call, normalised across clients."""

    client: str  # claude-code, codex, copilot, kiro, cursor
    tool: str  # the client's tool name as sent ("Read", "Bash", "mcp__ananke__...")
    action: str  # one of ACTIONS
    cwd: str  # where the client runs; the worktree is found from it
    session: str = ""
    agent: str = ""
    path: str | None = None  # target file as given (made repository-relative by decide)
    pattern: str | None = None  # search pattern
    command: str | None = None  # the shell command line, for shell tools
    graph_command: str | None = None  # "outline", "symbol", ... for action "graph"
    target: str | None = None  # ``--target`` of a miss
    raw: Mapping[str, Any] = field(default_factory=dict)  # the client's payload, never stored


@dataclass(frozen=True)
class Decision:
    """What the guard answers. ``message`` is the exact refusal text of §3.1, or a hint on an allow."""

    allow: bool
    message: str = ""
    count: str = ""  # ledger event, e.g. "graph_call", "whole_read_refused", "hook_failure"
    count_name: str = ""  # ledger name, e.g. the graph command or the tool
    mode: str = "deny"  # MODES: in "advise" a refusal is recorded and shown but ``allow`` is True


def decide(event: GuardEvent) -> Decision:
    """Apply the decision order of §3.1. Never raises to the caller's harm: the caller allows on any exception."""
    raise NotImplementedError(f"{_SPEC} §3.1: guard.core.decide (P4 Guard)")
