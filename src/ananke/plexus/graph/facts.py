"""Per-file facts beyond symbols and calls: literals, constants, config reads, SQL tables, registrations.

docs/reference/graph-first.md §1.1. Frozen in wave 0: the data classes, their JSON form and the signatures below.
The extraction itself (``extract``, ``is_test_path``) is built in wave 1 (P2 Facts). Standard library only, so a
fragment can carry :class:`FileFacts` without importing pydantic.
"""

from __future__ import annotations

import ast
from dataclasses import asdict, dataclass, field
from typing import Any

_SPEC = "docs/reference/graph-first.md"

# Bump when ``extract`` changes what it produces; it is part of the fragment cache's extractor stamp (§1.1).
FACTS_VERSION = "0"

# ``LiteralUse.role``: "raises" | "compares" | "keyword:<name>" | "dict:<key>" | "decorator" | "match"
LITERAL_ROLES = ("raises", "compares", "keyword", "dict", "decorator", "match")
MAX_LITERAL_CHARS = 200
MAX_MEMBERS = 500


@dataclass(frozen=True)
class LiteralUse:
    """A string constant in one of the roles of §1.1 (never an f-string or a concatenation)."""

    text: str  # at most MAX_LITERAL_CHARS
    role: str  # see LITERAL_ROLES; "keyword:<name>" and "dict:<key>" carry the name
    symbol: str  # qualified name of the enclosing function/method/class; "" at module level
    line: int


@dataclass(frozen=True)
class ConstantDef:
    """A module-level assignment to an upper-case name."""

    name: str
    line: int
    members: tuple[
        str, ...
    ] = ()  # string/name members of a list, tuple, set, frozenset, or dict keys


@dataclass(frozen=True)
class ConstantUse:
    """A name or ``module.NAME`` attribute that may refer to a constant (resolved later, through imports)."""

    name: str  # as written: "KINDS" or "kinds.KINDS"
    symbol: str
    line: int


@dataclass(frozen=True)
class ConfigRead:
    """``os.environ[...]``, ``os.environ.get``, ``os.getenv``, or ``.get("key")`` on ``*settings``/``*config``."""

    key: str
    symbol: str
    line: int


@dataclass(frozen=True)
class TableUse:
    """A SQL table read or written by a symbol (from ``intel.data_model``)."""

    name: str
    mode: str  # "reads" | "writes"
    symbol: str
    line: int
    evidence: str = ""  # short text, e.g. "SELECT ... FROM items"


@dataclass(frozen=True)
class Registration:
    """A function registered by a decorator call or placed in a dict table."""

    kind: str  # "decorator" | "dict"
    registry: str  # decorator callee as written ("app.route") or the dict's name ("HANDLERS")
    key: str | None  # the literal key it is registered under, when there is one
    target: str  # the registered function as written
    line: int
    symbol: str = ""  # owner of the dict or decorated function's scope; "" at module level


@dataclass(frozen=True)
class FileFacts:
    """Everything :func:`extract` finds in one file. Ordered by line within each tuple."""

    path: str  # repository-relative POSIX path
    literals: tuple[LiteralUse, ...] = ()
    constants: tuple[ConstantDef, ...] = ()
    constant_uses: tuple[ConstantUse, ...] = ()
    configs: tuple[ConfigRead, ...] = ()
    tables: tuple[TableUse, ...] = ()
    registrations: tuple[Registration, ...] = ()
    version: str = field(default=FACTS_VERSION)

    def to_json(self) -> dict[str, Any]:
        """A JSON-ready dict (tuples become lists)."""
        return asdict(self)

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> FileFacts:
        def rows(key: str, kind: type[Any]) -> tuple[Any, ...]:
            out = []
            for item in data.get(key, ()):
                values = dict(item)
                if "members" in values:
                    values["members"] = tuple(values["members"])
                out.append(kind(**values))
            return tuple(out)

        return cls(
            path=str(data["path"]),
            literals=rows("literals", LiteralUse),
            constants=rows("constants", ConstantDef),
            constant_uses=rows("constant_uses", ConstantUse),
            configs=rows("configs", ConfigRead),
            tables=rows("tables", TableUse),
            registrations=rows("registrations", Registration),
            version=str(data.get("version", FACTS_VERSION)),
        )


def extract(tree: ast.Module, rel: str) -> FileFacts:
    """The facts of one parsed Python file. Pure: no file access, no graph."""
    raise NotImplementedError(f"{_SPEC} §1.1: graph.facts.extract (P2 Facts)")


def is_test_path(rel: str) -> bool:
    """Whether a repository-relative path holds tests (``tests/``, ``test_*.py``, ``*_test.py``, ``conftest.py``)."""
    raise NotImplementedError(f"{_SPEC} §1.1: graph.facts.is_test_path (P2 Facts)")
