"""The planner: files each task will touch, conflicts, waves and chains; and the work tools' entry point.

docs/reference/graph-first.md §2.3. Frozen in wave 0; built in wave 2 (P5 Work). Claims are stored in the board
(:mod:`ananke.plexus.board.store`).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

_SPEC = "docs/reference/graph-first.md"


@dataclass(frozen=True)
class TaskSpec:
    """One task of the input file: ``{"id", "title", "seeds", "edits"?, "shared"?}``."""

    id: str
    title: str = ""
    seeds: tuple[str, ...] = ()  # paths or symbol names
    edits: tuple[str, ...] = ()  # declared edits
    shared: tuple[str, ...] = ()  # files the task may share without conflict (e.g. CHANGELOG.md)


@dataclass(frozen=True)
class PlannedTask:
    id: str
    edits: tuple[str, ...]  # declared edits plus the top files above 0.3
    watch: tuple[str, ...]  # the rest of the reach
    scores: Mapping[str, float] = field(default_factory=dict)  # path → score


@dataclass(frozen=True)
class Conflict:
    a: str
    b: str
    files: tuple[str, ...]
    declared: bool = False  # both tasks declared these edits: no wave can hold both (exit 1)


@dataclass(frozen=True)
class Plan:
    tasks: tuple[PlannedTask, ...]
    conflicts: tuple[Conflict, ...]
    waves: tuple[tuple[str, ...], ...]  # task ids per wave; no two conflicting tasks in one wave
    chains: tuple[tuple[str, ...], ...]  # conflicting tasks in order

    def to_json(self) -> dict[str, Any]:
        raise NotImplementedError(f"{_SPEC} §2.3: Plan.to_json (P5 Work)")


def load_tasks(path: Path) -> list[TaskSpec]:
    """Read ``TASKS.(json|yaml)``. Raises ``ContextError`` (exit 2) on input errors."""
    raise NotImplementedError(f"{_SPEC} §2.3: work plan input (P5 Work)")


def plan(root: Path, tasks: Sequence[TaskSpec], top: int = 8, depth: int = 1) -> Plan:
    """Score every file per task (seed files, graph reach, co-change), predict edits, find conflicts, colour waves."""
    raise NotImplementedError(f"{_SPEC} §2.3: work plan (P5 Work)")


def work_tool(root: Path, name: str, args: Mapping[str, object]) -> dict[str, object]:
    """The tool server's ``ananke.work.<name>`` tools (plan, list, check; claim, release, handover with
    ``--allow-mutations``). Returns the tool-result dict (``ok``, ``summary``, ``details``)."""
    raise NotImplementedError(f"{_SPEC} §2.3: tool ananke.work.{name} (P5 Work)")
