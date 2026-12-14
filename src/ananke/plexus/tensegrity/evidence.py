"""Pins the two packages and the latest release records into an evidence bundle.

``evidence/bundle.py`` calls :func:`write_run_evidence` from a second guarded block next to the registry one and
adds the file's SHA-256 to ``manifest.json["files"]`` under :data:`PINS_FILE`. It needs neither package: package
identity comes from ``_optional.probe_all()`` (metadata only) and records from the store index. Evidence must never
fail because of this block.

Owner: **WP-B** (this file and the ``evidence/bundle.py`` hook). Body raises ``NotImplementedError`` until then.
"""

from __future__ import annotations

from pathlib import Path

PINS_FILE = "tensegrity-pins.json"


def write_run_evidence(project_root: Path, bundle_dir: Path) -> Path | None:
    """Write ``tensegrity-pins.json`` (``models.TensegrityPins``) into ``bundle_dir``; return its path, or None when
    there is nothing to pin (neither package installed and no records in the store)."""
    raise NotImplementedError("WP-B: evidence.write_run_evidence")


__all__ = ["PINS_FILE", "write_run_evidence"]
