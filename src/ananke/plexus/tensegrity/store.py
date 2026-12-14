"""The tensegrity store: content-addressed package records and release records, outside ``.ananke/evidence/``.

Layout under the project root (all paths fixed by this contract)::

    .ananke/tensegrity/
      objects/sha256/<aa>/<digest>.json   package records by their own identity digest (never recomputed here)
      records/<release_id>/<deployment_id>/<run_id>/
          record.json                     the ReleaseRecord (sealed)
          dhrithi-manifest.json           dhrithi.build_manifest over the files below
          bundle.json receipt.json decision-*.json forecast.json trace.json case.json   (those that exist)
      index.json                          ananke.tensegrity.store-index/1: list of StoreIndexEntry
      dhrithi/evidence.sqlite             the Dhrithi EvidenceStore decisions are imported into

It lives outside ``.ananke/evidence/`` so age-based evidence pruning can never break historical resolution.
Writes to ``index.json`` are atomic (write to a temporary file, then replace) under a file lock.

Owner: **WP-A**. Every body here raises ``NotImplementedError("WP-A")`` until WP-A lands; signatures are frozen.
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any

from ananke.plexus.tensegrity.models import (
    ArtifactKind,
    ArtifactPin,
    ReleaseRecord,
    StoreIndexEntry,
    Verification,
)

STORE_DIR = Path(".ananke") / "tensegrity"
OBJECTS_DIR = STORE_DIR / "objects" / "sha256"
RECORDS_DIR = STORE_DIR / "records"
INDEX_FILE = STORE_DIR / "index.json"
DHRITHI_STORE_FILE = STORE_DIR / "dhrithi" / "evidence.sqlite"
RECORD_FILE = "record.json"
DHRITHI_MANIFEST_FILE = "dhrithi-manifest.json"


class TensegrityStore:
    """The store of one project. Construct with the project root; nothing is created until the first write."""

    def __init__(self, project_root: Path) -> None:
        self.project_root = project_root
        self.root = project_root / STORE_DIR

    @classmethod
    def for_project(cls, project_root: Path) -> TensegrityStore:
        """The store of ``project_root`` (resolved to an absolute path, so later ``chdir`` does not matter)."""
        return cls(project_root.resolve())

    @property
    def dhrithi_store_path(self) -> Path:
        """Where the Dhrithi ``EvidenceStore`` SQLite file lives (``.ananke/tensegrity/dhrithi/evidence.sqlite``)."""
        return self.project_root / DHRITHI_STORE_FILE

    def object_path(self, sha256: str) -> Path:
        """``objects/sha256/<first two hex>/<sha256>.json``."""
        raise NotImplementedError("WP-A: store.TensegrityStore.object_path")

    def put_object(
        self, document: Mapping[str, Any], *, sha256: str, kind: ArtifactKind, name: str
    ) -> ArtifactPin:
        """Store a package record under the identity digest the package gave it (``result_sha256``,
        ``bundle_sha256``, ...). Idempotent: the same digest is written once. Returns the pin (path relative to
        the store root)."""
        raise NotImplementedError("WP-A: store.TensegrityStore.put_object")

    def get_object(self, sha256: str) -> dict[str, Any] | None:
        """The stored document, or None when absent."""
        raise NotImplementedError("WP-A: store.TensegrityStore.get_object")

    def record_dir(self, release_id: str, deployment_id: str, run_id: str) -> Path:
        """``records/<release_id>/<deployment_id>/<run_id>/`` (each part checked with ``core.paths.safe_child``)."""
        raise NotImplementedError("WP-A: store.TensegrityStore.record_dir")

    def write_record(self, record: ReleaseRecord, files: Mapping[str, bytes]) -> Path:
        """Write a sealed record and its files into its record directory, then ``dhrithi-manifest.json`` (through
        ``dhrithi_adapter.build_manifest``), then add the index entry. ``files`` maps a file name in the record
        directory to its bytes and must cover every ``record.artifacts`` path. Returns the record directory.
        Raises ``SealMismatchError`` when ``record.seal_ok()`` is false."""
        raise NotImplementedError("WP-A: store.TensegrityStore.write_record")

    def read_record(self, record_dir: Path) -> ReleaseRecord:
        """Read ``record.json`` of a record directory (or the file itself)."""
        raise NotImplementedError("WP-A: store.TensegrityStore.read_record")

    def index(self) -> list[StoreIndexEntry]:
        """Every index entry, oldest first."""
        raise NotImplementedError("WP-A: store.TensegrityStore.index")

    def resolve(
        self,
        *,
        release_id: str | None = None,
        deployment_id: str | None = None,
        bundle_sha256: str | None = None,
    ) -> list[StoreIndexEntry]:
        """Index entries matching every given key, newest first. A decision event resolves by its own
        ``bundle_sha256`` and ``deployment_id``, so an old deployment's event still finds the old release."""
        raise NotImplementedError("WP-A: store.TensegrityStore.resolve")


def verify_record(target: Path, *, store: TensegrityStore | None = None) -> Verification:
    """Verify a record directory (or its ``record.json``) offline, from any working directory.

    Checks the record seal (Plexus), the Dhrithi manifest with ``dhrithi.verify`` (statuses and findings verbatim)
    and, when a forecast is pinned, its seal with ``samya_adapter.check_seal``. Needs ``dhrithi``; without
    ``samya`` a pinned forecast gives ``samya_status=None`` and a ``plexus`` finding ``extra_missing``.
    """
    raise NotImplementedError("WP-A: store.verify_record")


def verify_decision(event: Mapping[str, Any], *, store: TensegrityStore) -> Verification:
    """Resolve the release a decision event belongs to by the event's ``bundle_sha256`` and ``deployment_id``,
    then :func:`verify_record` it and check the event replays under that bundle (Dhrithi join). No match is
    ``missing_evidence`` with a finding naming the expected identity."""
    raise NotImplementedError("WP-A: store.verify_decision")


__all__ = [
    "DHRITHI_MANIFEST_FILE",
    "DHRITHI_STORE_FILE",
    "INDEX_FILE",
    "OBJECTS_DIR",
    "RECORDS_DIR",
    "RECORD_FILE",
    "STORE_DIR",
    "TensegrityStore",
    "verify_decision",
    "verify_record",
]
