"""Pins the two packages and the latest release records into an evidence bundle.

``evidence/bundle.py`` calls :func:`write_run_evidence` from a second guarded block next to the registry one and
adds the file's SHA-256 to ``manifest.json["files"]`` under :data:`PINS_FILE`. It needs neither package: package
identity comes from ``_optional.probe_all()`` (metadata only) and records from the store index. Evidence must never
fail because of this block.

With nothing to pin (neither package installed and no store index) no file is written, so an evidence bundle is
byte for byte what it was before this hook existed.
"""

from __future__ import annotations

from pathlib import Path

from ananke.plexus.tensegrity import _optional
from ananke.plexus.tensegrity.models import StoreIndexEntry, TensegrityPins
from ananke.plexus.tensegrity.store import INDEX_FILE, TensegrityStore

PINS_FILE = "tensegrity-pins.json"


def _latest(entries: list[StoreIndexEntry]) -> list[StoreIndexEntry]:
    """The newest entry per ``(release_id, deployment_id)`` (the index is oldest first), sorted by that pair."""
    latest: dict[tuple[str, str], StoreIndexEntry] = {}
    for entry in entries:
        latest[(entry.release_id, entry.deployment_id)] = entry
    return [latest[key] for key in sorted(latest)]


def write_run_evidence(project_root: Path, bundle_dir: Path) -> Path | None:
    """Write ``tensegrity-pins.json`` (``models.TensegrityPins``) into ``bundle_dir``; return its path, or None when
    there is nothing to pin (neither package installed and no records in the store).

    A package that is installed but disabled by ``ANANKE_TENSEGRITY_DISABLE`` is still pinned, with
    ``disabled: true``: it is present in the environment the evidence describes.
    """
    packages = _optional.probe_all()
    records: list[StoreIndexEntry] = []
    if (project_root / INDEX_FILE).is_file():
        records = _latest(TensegrityStore.for_project(project_root).index())
    if not records and not any(p.installed for p in packages):
        return None
    pins = TensegrityPins(packages=packages, records=records)
    bundle_dir.mkdir(parents=True, exist_ok=True)
    path = bundle_dir / PINS_FILE
    path.write_text(pins.model_dump_json(indent=2) + "\n", encoding="utf-8")
    return path


__all__ = ["PINS_FILE", "write_run_evidence"]
