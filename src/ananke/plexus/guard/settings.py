"""The guard's settings (docs/reference/graph-first.md §1.3). Standard library only.

Read from ``pyproject.toml`` ``[tool.ananke.context]`` and then ``.ananke/config.toml`` ``[context]`` (the second
wins key by key). A file that is missing or not valid TOML, or a value of the wrong type, gives the default: the
guard never fails because of its settings.
"""

from __future__ import annotations

from pathlib import Path

from ananke.plexus.records import record

TYPE_CHECKING = False  # true for a type checker (see ananke.plexus.records)
if TYPE_CHECKING:
    from typing import Any

MODES = ("deny", "advise", "off")
DEFAULT_SUFFIXES = (".py", ".ts", ".tsx", ".js", ".jsx", ".rs", ".go", ".java", ".sql")


@record
class Settings:
    read_limit: int = 200
    enforce: str = "deny"
    source_suffixes: tuple[str, ...] = DEFAULT_SUFFIXES
    claim_lease: str = "4h"
    exempt: tuple[str, ...] = ()
    explicit: bool = (
        False  # ``enforce`` is named (with a valid mode) in pyproject.toml or .ananke/config.toml
    )


def _table(path: Path, keys: tuple[str, ...]) -> dict[str, Any]:
    try:
        raw = path.read_bytes()
    except OSError:
        return {}
    if keys[0] == "tool" and b"tool.ananke" not in raw:
        return {}  # most pyproject files: skip the parse
    try:
        import tomllib

        data: Any = tomllib.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return {}
    for key in keys:
        data = data.get(key) if isinstance(data, dict) else None
    return data if isinstance(data, dict) else {}


def _words(value: object) -> tuple[str, ...] | None:
    if isinstance(value, str):
        return tuple(value.split())
    if isinstance(value, list) and all(isinstance(v, str) for v in value):
        return tuple(value)
    return None


def load(root: Path) -> Settings:
    """The settings of the worktree at ``root``."""
    merged = {
        **_table(root / "pyproject.toml", ("tool", "ananke", "context")),
        **_table(root / ".ananke" / "config.toml", ("context",)),
    }
    base = Settings()
    limit = merged.get("read_limit")
    enforce = merged.get("enforce")
    suffixes = _words(merged.get("source_suffixes"))
    exempt = _words(merged.get("exempt"))
    lease = merged.get("claim_lease")
    return Settings(
        read_limit=limit
        if isinstance(limit, int) and not isinstance(limit, bool) and limit > 0
        else base.read_limit,
        enforce=enforce if enforce in MODES else base.enforce,
        source_suffixes=tuple(s if s.startswith(".") else "." + s for s in suffixes)
        if suffixes
        else base.source_suffixes,
        claim_lease=lease if isinstance(lease, str) and lease else base.claim_lease,
        exempt=exempt if exempt is not None else base.exempt,
        explicit=enforce in MODES,
    )
