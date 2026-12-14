"""The lifecycle state file ``.ananke/state/lifecycle.json`` (Confluence upserts, adapter telemetry).

Writes are atomic (temporary file, then replace). PR creation and issue transitions moved to the operation journal
(:mod:`ananke.plexus.lifecycle.operations`); :func:`legacy_result` lets them honour an entry an older Plexus wrote
here.
"""

import json
from pathlib import Path
from typing import cast

from ananke.plexus.lifecycle.operations import write_json_atomic

STORE_FILE = "lifecycle.json"


def _path(repository_root: Path) -> Path:
    path = repository_root / ".ananke" / "state" / STORE_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def read_store(repository_root: Path) -> dict[str, object]:
    path = _path(repository_root)
    if not path.exists():
        return {"operations": {}}
    parsed = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(parsed, dict):
        return {"operations": {}}
    return cast(dict[str, object], parsed)


def write_store(repository_root: Path, payload: dict[str, object]) -> Path:
    path = _path(repository_root)
    write_json_atomic(path, payload, sort_keys=False)
    return path


def legacy_result(repository_root: Path, idem_key: str, kind: str) -> dict[str, object] | None:
    """The ``result`` an older Plexus stored under ``idem_key`` for an operation of ``kind``
    (``create_pr`` | ``issue_transition``), or None."""
    path = repository_root / ".ananke" / "state" / STORE_FILE
    if not idem_key or not path.exists():
        return None
    try:
        parsed = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    operations = parsed.get("operations") if isinstance(parsed, dict) else None
    entry = operations.get(idem_key) if isinstance(operations, dict) else None
    if not isinstance(entry, dict) or entry.get("kind") != kind:
        return None
    result = entry.get("result")
    return cast(dict[str, object], result) if isinstance(result, dict) else None
