"""Per-file graph fragments in a content-keyed cache shared by every worktree of a repository.

docs/reference/graph-first.md §1.1. Frozen in wave 0: :class:`Fragment` and the signatures below; built in wave 1
(P1 Cache). Location: ``<git common dir>/ananke/cache/v1/files/<aa>/<blob>-<stamp>.json``
(:func:`ananke.plexus.board.store.common_dir` finds the common dir).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ananke.plexus.graph.facts import FileFacts
from ananke.plexus.graph.models import GraphEdge, GraphNode

_SPEC = "docs/reference/graph-first.md"
CACHE_VERSION = "v1"


@dataclass
class Fragment:
    """One file's share of the graph, before resolution. Immutable once written: same key, same bytes."""

    path: str  # repository-relative POSIX path
    blob: str  # git blob hash of the file's bytes (``git hash-object`` semantics)
    stamp: str  # extractor stamp (Ananke version, extractor versions, FACTS_VERSION)
    nodes: list[GraphNode] = field(default_factory=list)
    edges: list[GraphEdge] = field(default_factory=list)  # edges that need no other file
    # unresolved references as written (call chains, bases, imports); the shape is P1's to choose
    references: list[dict[str, Any]] = field(default_factory=list)
    facts: FileFacts | None = None


def blob_hash(data: bytes) -> str:
    """The git blob hash of ``data`` (sha1 of ``b"blob <len>\\0" + data``), so an uncommitted edit gets its own key."""
    raise NotImplementedError(f"{_SPEC} §1.1: graph.fragments.blob_hash (P1 Cache)")


def load_or_parse(root: Path, rel: str, blob: str) -> Fragment:
    """The fragment of ``rel`` whose bytes hash to ``blob``: from the shared cache, or parsed and written there."""
    raise NotImplementedError(f"{_SPEC} §1.1: graph.fragments.load_or_parse (P1 Cache)")


def cache_status(root: Path) -> dict[str, Any]:
    """``ananke context cache status``: where the cache is, fragment count, size, writable or not."""
    raise NotImplementedError(f"{_SPEC} §1.1: context cache status (P1 Cache)")


def cache_prune(root: Path, *, older_than_days: int = 30) -> dict[str, Any]:
    """``ananke context cache prune``: drop fragments not used for ``older_than_days``."""
    raise NotImplementedError(f"{_SPEC} §1.1: context cache prune (P1 Cache)")


def cache_clear(root: Path) -> dict[str, Any]:
    """``ananke context cache clear``: remove the whole shared cache of this repository."""
    raise NotImplementedError(f"{_SPEC} §1.1: context cache clear (P1 Cache)")
