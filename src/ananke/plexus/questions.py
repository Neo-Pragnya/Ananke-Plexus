"""The new ``ananke context`` questions: literal, constant, table, config, tests.

docs/reference/graph-first.md §2.1. Frozen in wave 0; built in wave 1 (P2 Facts).

Every function returns a result dict with at least:

- ``"found"`` (bool): ``False`` makes the command exit 1 (nothing found / no such constant / no such table / no
  test reaches it);
- ``"text"`` (str): the rendered answer, ending with the cost line ``(~N tokens; reading the files would be ~M)``;
- ``"rows"`` (list of dicts): resolved answers, each with ``symbol``, ``path``, ``line`` and a ``role`` or
  ``evidence``; ``"mentions"`` (list of ``"path:line"``) for text-only matches where the command has them.

Usage errors raise :class:`ananke.plexus.context.ContextError` (exit 2), as ``outline``/``symbol``/``callers`` do.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Literal

_SPEC = "docs/reference/graph-first.md"

LiteralMatch = Literal["exact", "prefix", "contains"]


def literal(
    root: Path, text: str, *, path: str | None = None, match: LiteralMatch = "contains"
) -> dict[str, Any]:
    """``context literal TEXT [--path P] [--exact|--prefix]``: every symbol that raises, compares, passes or registers
    the string, with its role and ``path:line``; then text-only mentions."""
    raise NotImplementedError(f"{_SPEC} §2.1: context literal (P2 Facts)")


def constant(
    root: Path, name: str, *, path: str | None = None, candidates: bool = False
) -> dict[str, Any]:
    """``context constant NAME [--path P] [--candidates]``: definition, members, resolved users, and with
    ``candidates`` the same-shape literals of the package that are not listed."""
    raise NotImplementedError(f"{_SPEC} §2.1: context constant (P2 Facts)")


def table(root: Path, name: str) -> dict[str, Any]:
    """``context table NAME``: symbols that read and write the SQL table, with evidence."""
    raise NotImplementedError(f"{_SPEC} §2.1: context table (P2 Facts)")


def config(root: Path, key: str) -> dict[str, Any]:
    """``context config KEY``: symbols that read the config key or environment variable."""
    raise NotImplementedError(f"{_SPEC} §2.1: context config (P2 Facts)")


def tests(root: Path, target: str, *, depth: int = 2) -> dict[str, Any]:
    """``context tests NAME|FILE [--depth 2]``: test functions that reach the symbol or file through calls/imports,
    nearest first, with the chain."""
    raise NotImplementedError(f"{_SPEC} §2.1: context tests (P2 Facts)")
