"""Lexical candidates (BM25) and seeded ranking (personalized PageRank) within a token budget.

docs/reference/graph-first.md §2.1 (``ask --seed``, ``map --rank``). Frozen in wave 0; built in wave 1 (P3 Ranking).
No model, no embedding, no download.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ananke.plexus.graph.models import GraphSnapshot

_SPEC = "docs/reference/graph-first.md"

# Edges the seeded walk follows by default (§2.1).
DEFAULT_EDGES: tuple[str, ...] = (
    "calls",
    "imports",
    "inherits",
    "uses_literal",
    "uses_constant",
    "reads_config",
    "reads_table",
    "writes_table",
    "registers",
)


@dataclass(frozen=True)
class Ranked:
    node_id: str
    name: str
    path: str
    score: float  # higher is more relevant; comparable only within one call
    tokens: int  # estimated cost of showing this node's source


def bm25(docs: Mapping[str, str], query: str, *, top: int) -> list[tuple[str, float]]:
    """The ``top`` documents (id → text over names, docstrings, literals, constants) for ``query``, best first."""
    raise NotImplementedError(f"{_SPEC} §2.1: ranking.bm25 (P3 Ranking)")


def rank(
    graph: GraphSnapshot,
    seeds: Mapping[str, float],
    *,
    budget: int,
    edges: Collection[str] = DEFAULT_EDGES,
) -> list[Ranked]:
    """Nodes ranked by personalized PageRank from ``seeds`` (node id → weight) over ``edges``, best first, cut where
    the running sum of ``Ranked.tokens`` would pass ``budget``."""
    raise NotImplementedError(f"{_SPEC} §2.1: ranking.rank (P3 Ranking)")


def ask_seeded(
    root: Path, question: str, *, seeds: Sequence[str], budget: int = 2000
) -> dict[str, Any]:
    """``context ask QUESTION --seed NAME|FILE ...``: the same result shape as ``retrieval.ask``."""
    raise NotImplementedError(f"{_SPEC} §2.1: context ask --seed (P3 Ranking)")


def ranked_map(
    root: Path, *, seeds: Sequence[str] = (), budget: int = 1500, refresh: bool = False
) -> dict[str, Any]:
    """``context map --rank [--seed ...]``: the same result shape as ``context.repo_map`` (key ``"map"``), files and
    symbols ordered by importance, Rust crates listed."""
    raise NotImplementedError(f"{_SPEC} §2.1: context map --rank (P3 Ranking)")
