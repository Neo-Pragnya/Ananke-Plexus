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

Objects are stored as Plexus canonical JSON under the digest the package gave them. Reading back a Dhrithi record
(``dhrithi.contract/1``, ``dhrithi.receipt/1``, ``dhrithi.decision/1``) checks it against that digest with
``dhrithi.artifact_digest``; any other object is checked by its owner when it is used (``samya_adapter.check_seal``
for a SAMYA result). Owner: **WP-A**.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import shutil
import tempfile
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pydantic import ValidationError as PydanticValidationError

from ananke.plexus.core.paths import UnsafeIdentifierError, safe_child
from ananke.plexus.tensegrity import _optional
from ananke.plexus.tensegrity.errors import (
    ExtraNotInstalledError,
    InvalidInputError,
    PackageError,
    SealMismatchError,
)
from ananke.plexus.tensegrity.models import (
    STORE_INDEX_SCHEMA,
    ArtifactKind,
    ArtifactPin,
    RecordCheck,
    ReleaseRecord,
    StoreIndexEntry,
    Verification,
    VerificationFinding,
    VerificationStatus,
    canonical_json,
    decision_span_id,
    worst_status,
)

try:
    import fcntl
except ImportError:  # Windows
    fcntl = None  # type: ignore[assignment]

STORE_DIR = Path(".ananke") / "tensegrity"
OBJECTS_DIR = STORE_DIR / "objects" / "sha256"
RECORDS_DIR = STORE_DIR / "records"
INDEX_FILE = STORE_DIR / "index.json"
DHRITHI_STORE_FILE = STORE_DIR / "dhrithi" / "evidence.sqlite"
RECORD_FILE = "record.json"
DHRITHI_MANIFEST_FILE = "dhrithi-manifest.json"

_SHA256 = re.compile(r"[0-9a-f]{64}")
_RESERVED_FILES = frozenset({RECORD_FILE, DHRITHI_MANIFEST_FILE})
_RECORD_PIN_NAME = "record"
"""The name ``record.json`` is listed under in every record's Dhrithi manifest."""
_DHRITHI_OBJECT_KINDS: Mapping[str, str] = {
    "dhrithi.contract/1": "contract_bundle",
    "dhrithi.receipt/1": "capability_receipt",
    "dhrithi.decision/1": "decision_event",
}
"""Dhrithi v1 records whose stored digest Dhrithi itself can check on read."""
_BYTE_DIGEST_KINDS = frozenset({"contract_bundle", "capability_receipt", "decision_event", "file"})
"""Pin kinds whose ``sha256`` is the digest a Dhrithi manifest lists for the file (canonical for the three JSON
kinds, raw bytes for ``file``), so a record's pin can be compared with its manifest entry."""


def _check_sha256(sha256: str) -> str:
    if not isinstance(sha256, str) or _SHA256.fullmatch(sha256) is None:
        raise InvalidInputError(f"not a lowercase hex SHA-256: {sha256!r}")
    return sha256


def _now() -> datetime:
    return datetime.now(tz=UTC).replace(microsecond=0)


def _atomic_write(path: Path, data: bytes) -> None:
    """Write ``data`` to ``path`` through a temporary file in the same folder, so a reader never sees half of it."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".tmp-")
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise


@contextmanager
def _file_lock(path: Path) -> Iterator[None]:
    """Exclusive across threads and processes (the same scheme as the app facade's run lock)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+b") as handle:
        if fcntl is not None:
            fcntl.flock(handle, fcntl.LOCK_EX)
        else:
            import msvcrt  # type: ignore[unreachable,unused-ignore]

            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_LOCK, 1)  # type: ignore[attr-defined,unused-ignore]
        try:
            yield
        finally:
            if fcntl is not None:
                fcntl.flock(handle, fcntl.LOCK_UN)
            else:
                handle.seek(0)  # type: ignore[unreachable,unused-ignore]
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)  # type: ignore[attr-defined,unused-ignore]


def _safe_file_name(record_dir: Path, name: str) -> Path:
    """``record_dir/name`` for a relative name made of safe components; reserved names are refused."""
    if not isinstance(name, str) or not name or name in _RESERVED_FILES or "\\" in name:
        raise InvalidInputError(f"not a file name a record directory can hold: {name!r}")
    target = record_dir
    try:
        for part in name.split("/"):
            target = safe_child(target, part)
    except UnsafeIdentifierError as exc:
        raise InvalidInputError(
            f"not a file name a record directory can hold: {name!r} ({exc})"
        ) from exc
    return target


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

    @property
    def _index_path(self) -> Path:
        return self.project_root / INDEX_FILE

    def object_path(self, sha256: str) -> Path:
        """``objects/sha256/<first two hex>/<sha256>.json``. Anything but a lowercase hex SHA-256 is refused with
        ``InvalidInputError``, so no digest can name a path outside the store."""
        digest = _check_sha256(sha256)
        return self.project_root / OBJECTS_DIR / digest[:2] / f"{digest}.json"

    def put_object(
        self, document: Mapping[str, Any], *, sha256: str, kind: ArtifactKind, name: str
    ) -> ArtifactPin:
        """Store a package record under the identity digest the package gave it (``result_sha256``,
        ``bundle_sha256``, ...). Idempotent: the same digest is written once. Returns the pin (path relative to
        the store root)."""
        path = self.object_path(sha256)
        if not path.is_file():
            try:
                data = canonical_json(dict(document)).encode("utf-8")
            except (TypeError, ValueError) as exc:
                raise InvalidInputError(f"the {kind} document is not JSON: {exc}") from exc
            _atomic_write(path, data)
        return ArtifactPin(
            name=name, kind=kind, sha256=sha256, path=path.relative_to(self.root).as_posix()
        )

    def get_object(self, sha256: str) -> dict[str, Any] | None:
        """The stored document, or None when absent.

        An object that is no longer JSON, or a Dhrithi record whose content no longer has the digest it is stored
        under (checked by ``dhrithi.artifact_digest``), raises ``SealMismatchError``. Reading a Dhrithi record back
        needs dhrithi (``ExtraNotInstalledError`` otherwise): it is never returned unchecked."""
        path = self.object_path(sha256)
        if not path.is_file():
            return None
        try:
            document = json.loads(path.read_bytes().decode("utf-8"))
        except (UnicodeDecodeError, ValueError) as exc:
            raise SealMismatchError(
                f"stored object {sha256} is not readable JSON: {exc}",
                expected=sha256,
                actual=None,
                path=str(path),
            ) from exc
        if not isinstance(document, dict):
            raise SealMismatchError(
                f"stored object {sha256} is not a JSON object",
                expected=sha256,
                actual=None,
                path=str(path),
            )
        kind = _DHRITHI_OBJECT_KINDS.get(str(document.get("schema")))
        if kind is not None:
            dhrithi = _optional.require("dhrithi")
            try:
                actual: str | None = dhrithi.artifact_digest(kind, document)
            except dhrithi.DhrithiError:
                actual = None
            if actual != sha256:
                raise SealMismatchError(
                    f"stored {kind} {sha256} no longer has that digest",
                    expected=sha256,
                    actual=actual,
                    path=str(path),
                )
        return document

    def record_dir(self, release_id: str, deployment_id: str, run_id: str) -> Path:
        """``records/<release_id>/<deployment_id>/<run_id>/`` (each part checked with ``core.paths.safe_child``)."""
        path = self.project_root / RECORDS_DIR
        try:
            for part in (release_id, deployment_id, run_id):
                path = safe_child(path, part)
        except UnsafeIdentifierError as exc:
            raise InvalidInputError(str(exc)) from exc
        return path

    def write_record(self, record: ReleaseRecord, files: Mapping[str, bytes]) -> Path:
        """Write a sealed record and its files into its record directory, then ``dhrithi-manifest.json`` (through
        ``dhrithi_adapter.build_manifest``), then add the index entry. ``files`` maps a file name in the record
        directory to its bytes and must cover every ``record.artifacts`` path. Returns the record directory.
        Raises ``SealMismatchError`` when ``record.seal_ok()`` is false.

        The directory is assembled in a staging folder and moved into place only when the manifest is written and
        every pin of a Dhrithi kind or ``file`` equals the digest Dhrithi lists for its file (else
        ``SealMismatchError``), so a half-written record is never visible. ``record.json`` is itself listed in the
        manifest (as ``file``, name ``record``). Rewriting the same sealed record is a no-op; a different record at
        the same ``(release_id, deployment_id, run_id)`` is refused with ``InvalidInputError``: history is never
        overwritten. Pins whose path is an object in this store (``objects/...``) need no file.
        """
        if not record.seal_ok():
            raise SealMismatchError(
                "the record's seal does not match its content; seal it with ReleaseRecord.sealed()",
                expected=record.record_sha256,
                actual=record.compute_seal(),
            )
        final = self.record_dir(record.release_id, record.deployment_id, record.run_id)
        targets = {name: _safe_file_name(final, name) for name in files}
        local: list[ArtifactPin] = []
        for pin in record.artifacts:
            if pin.path in files:
                local.append(pin)
            elif pin.path.startswith("objects/") and self._has_object(pin.sha256):
                continue
            else:
                raise InvalidInputError(
                    f"the record pins {pin.name!r} at {pin.path!r} but no file was given for it",
                    pin.path,
                )
        _optional.require("dhrithi")  # before anything is written
        existing = final / RECORD_FILE
        if existing.is_file():
            current = self.read_record(final)
            if current.record_sha256 != record.record_sha256:
                raise InvalidInputError(
                    f"a different record already exists at {final} ({current.record_sha256}); "
                    "use a new run id",
                    str(final),
                )
            self._add_index_entry(record, final, current.created_at)
            return final

        from ananke.plexus.tensegrity.dhrithi_adapter import build_manifest

        created_at = _now()
        final.parent.mkdir(parents=True, exist_ok=True)
        staging = Path(tempfile.mkdtemp(dir=final.parent, prefix=f".{record.run_id}.tmp-"))
        try:
            for name, data in files.items():
                target = staging / targets[name].relative_to(final)
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(bytes(data))
            envelope = record.model_copy(update={"created_at": created_at})
            record_bytes = (envelope.model_dump_json(indent=2) + "\n").encode("utf-8")
            (staging / RECORD_FILE).write_bytes(record_bytes)
            record_pin = ArtifactPin(
                name=_RECORD_PIN_NAME,
                kind="release_record",
                sha256=hashlib.sha256(record_bytes).hexdigest(),
                path=RECORD_FILE,
            )
            manifest_path = build_manifest(
                staging, f"record-{record.record_sha256}", [*local, record_pin]
            )
            listed = {
                a["path"]: a["sha256"]
                for a in json.loads(manifest_path.read_text(encoding="utf-8"))["artifacts"]
            }
            for pin in local:
                if pin.kind in _BYTE_DIGEST_KINDS and listed.get(pin.path) != pin.sha256:
                    raise SealMismatchError(
                        f"the file for {pin.name!r} does not have the digest the record pins",
                        expected=pin.sha256,
                        actual=listed.get(pin.path),
                        path=pin.path,
                    )
            if final.exists():
                shutil.rmtree(final)  # a leftover without record.json (checked above)
            os.replace(staging, final)
        except BaseException:
            shutil.rmtree(staging, ignore_errors=True)
            raise
        self._add_index_entry(record, final, created_at)
        return final

    def _has_object(self, sha256: str) -> bool:
        try:
            return self.object_path(sha256).is_file()
        except InvalidInputError:
            return False

    def read_record(self, record_dir: Path) -> ReleaseRecord:
        """Read ``record.json`` of a record directory (or the file itself). An absent, unreadable or invalid record
        raises ``InvalidInputError``; the seal is not checked here (see :func:`verify_record`)."""
        path = record_dir / RECORD_FILE if record_dir.is_dir() else record_dir
        try:
            return ReleaseRecord.model_validate_json(path.read_bytes())
        except FileNotFoundError as exc:
            raise InvalidInputError(f"no release record at {path}", str(path)) from exc
        except (OSError, PydanticValidationError) as exc:
            raise InvalidInputError(
                f"cannot read the release record {path}: {exc}", str(path)
            ) from exc

    def index(self) -> list[StoreIndexEntry]:
        """Every index entry, oldest first. An index file that is not a store index raises ``InvalidInputError``."""
        path = self._index_path
        if not path.is_file():
            return []
        try:
            data = json.loads(path.read_bytes().decode("utf-8"))
            if not isinstance(data, dict) or data.get("schema") != STORE_INDEX_SCHEMA:
                raise ValueError(f"not an {STORE_INDEX_SCHEMA} document")
            return [StoreIndexEntry.model_validate(e) for e in data.get("entries", [])]
        except (UnicodeDecodeError, ValueError, PydanticValidationError) as exc:
            raise InvalidInputError(
                f"cannot read the store index {path}: {exc}", str(path)
            ) from exc

    def _add_index_entry(
        self, record: ReleaseRecord, record_dir: Path, created_at: datetime | None
    ) -> None:
        entry = StoreIndexEntry(
            release_id=record.release_id,
            deployment_id=record.deployment_id,
            run_id=record.run_id,
            record_sha256=record.record_sha256,
            record_path=record_dir.relative_to(Path(os.path.realpath(self.root))).as_posix(),
            bundle_sha256=record.authority.bundle_sha256,
            receipt_sha256=record.authority.receipt_sha256,
            created_at=created_at,
        )
        with _file_lock(self.root / "index.lock"):
            entries = self.index()
            if any(
                (e.release_id, e.deployment_id, e.run_id, e.record_sha256)
                == (entry.release_id, entry.deployment_id, entry.run_id, entry.record_sha256)
                for e in entries
            ):
                return
            entries.append(entry)
            document = {
                "schema": STORE_INDEX_SCHEMA,
                "entries": [e.model_dump(mode="json") for e in entries],
            }
            _atomic_write(self._index_path, (json.dumps(document, indent=2) + "\n").encode("utf-8"))

    def resolve(
        self,
        *,
        release_id: str | None = None,
        deployment_id: str | None = None,
        bundle_sha256: str | None = None,
    ) -> list[StoreIndexEntry]:
        """Index entries matching every given key, newest first. A decision event resolves by its own
        ``bundle_sha256`` and ``deployment_id``, so an old deployment's event still finds the old release."""
        return [
            e
            for e in reversed(self.index())
            if (release_id is None or e.release_id == release_id)
            and (deployment_id is None or e.deployment_id == deployment_id)
            and (bundle_sha256 is None or e.bundle_sha256 == bundle_sha256)
        ]


# ── verification ────────────────────────────────────────────────────────────────────────────────


def _plexus_finding(
    status: VerificationStatus,
    code: str,
    artifact: str,
    message: str,
    expected: dict[str, Any] | None = None,
    actual: dict[str, Any] | None = None,
) -> VerificationFinding:
    return VerificationFinding(
        source="plexus",
        status=status,
        code=code,
        artifact=artifact,
        message=message,
        expected=expected or {},
        actual=actual,
    )


def _tagged(
    findings: list[VerificationFinding], *, check: str, run_id: str | None
) -> list[VerificationFinding]:
    """The findings, each saying which check produced it and which record run it belongs to (kept when set)."""
    return [
        f.model_copy(update={"check": f.check or check, "run_id": f.run_id or run_id})
        for f in findings
    ]


def _once(findings: list[VerificationFinding]) -> list[VerificationFinding]:
    """Each finding once per (code, artifact, run): the first one is kept, verbatim."""
    seen: set[tuple[str, str, str | None]] = set()
    out: list[VerificationFinding] = []
    for f in findings:
        key = (f.code, f.artifact, f.run_id)
        if key not in seen:
            seen.add(key)
            out.append(f)
    return out


def _locate(target: Path, store: TensegrityStore | None) -> Path:
    """An absolute path for ``target``: as given, else under the project root, else under the store root (the form
    index entries use)."""
    candidates = [target] if target.is_absolute() else [Path.cwd() / target]
    if store is not None and not target.is_absolute():
        candidates += [store.project_root / target, store.root / target]
    for candidate in candidates:
        if candidate.exists():
            return candidate.resolve()
    raise InvalidInputError(f"no release record at {target}", str(target))


def _check_record(
    record_dir: Path, store: TensegrityStore | None, manifest: dict[str, Any] | None
) -> tuple[ReleaseRecord | None, VerificationStatus, list[VerificationFinding]]:
    """Plexus's checks of its own record: present, readable, sealed, in agreement with the index, the manifest id
    and the manifest's digests of its pinned files, and pinned objects present and intact."""
    path = record_dir / RECORD_FILE
    if not path.is_file():
        return (
            None,
            "missing_evidence",
            [
                _plexus_finding(
                    "missing_evidence", "record_missing", RECORD_FILE, f"no {RECORD_FILE}"
                )
            ],
        )
    try:
        record = ReleaseRecord.model_validate_json(path.read_bytes())
    except (OSError, PydanticValidationError) as exc:
        return (
            None,
            "invalid_evidence",
            [_plexus_finding("invalid_evidence", "record_invalid", RECORD_FILE, str(exc)[:500])],
        )
    findings: list[VerificationFinding] = []
    statuses: list[VerificationStatus] = ["verified"]

    def add(f: VerificationFinding) -> None:
        findings.append(f)
        statuses.append(f.status)

    if not record.seal_ok():
        add(
            _plexus_finding(
                "integrity_conflict",
                "seal_mismatch",
                RECORD_FILE,
                "the record's content does not match its record_sha256",
                {"record_sha256": record.record_sha256},
                {"record_sha256": record.compute_seal()},
            )
        )
    if store is not None:
        try:
            same_run = [
                e
                for e in store.index()
                if (e.release_id, e.deployment_id, e.run_id)
                == (record.release_id, record.deployment_id, record.run_id)
            ]
        except InvalidInputError as exc:
            add(_plexus_finding("invalid_evidence", "index_unreadable", "index.json", exc.message))
            same_run = []
        if same_run and all(e.record_sha256 != record.record_sha256 for e in same_run):
            add(
                _plexus_finding(
                    "integrity_conflict",
                    "index_mismatch",
                    RECORD_FILE,
                    "the store index holds another seal for this release, deployment and run",
                    {"record_sha256": same_run[-1].record_sha256},
                    {"record_sha256": record.record_sha256},
                )
            )
    if manifest is not None:
        expected_id = f"record-{record.record_sha256}"
        if manifest.get("manifest_id") != expected_id:
            add(
                _plexus_finding(
                    "integrity_conflict",
                    "manifest_record_mismatch",
                    DHRITHI_MANIFEST_FILE,
                    "the manifest was not written for this record",
                    {"manifest_id": expected_id},
                    {"manifest_id": manifest.get("manifest_id")},
                )
            )
        listed = {a.get("path"): a.get("sha256") for a in manifest.get("artifacts", [])}
        for pin in record.artifacts:
            if pin.path.startswith("objects/"):
                continue
            if pin.path not in listed:
                add(
                    _plexus_finding(
                        "missing_evidence",
                        "pin_not_in_manifest",
                        pin.name,
                        "the record pins a file the manifest does not list",
                        pin.model_dump(),
                    )
                )
            elif pin.kind in _BYTE_DIGEST_KINDS and listed[pin.path] != pin.sha256:
                add(
                    _plexus_finding(
                        "integrity_conflict",
                        "pin_mismatch",
                        pin.name,
                        "the manifest lists another digest than the record pins",
                        {"sha256": pin.sha256},
                        {"sha256": listed[pin.path]},
                    )
                )
    if store is not None:
        for pin in record.artifacts:
            if not pin.path.startswith("objects/"):
                continue
            try:
                found = store.get_object(pin.sha256)
            except SealMismatchError as exc:
                add(
                    _plexus_finding(
                        "integrity_conflict",
                        "object_mismatch",
                        pin.name,
                        exc.message,
                        {"sha256": exc.expected},
                        {"sha256": exc.actual},
                    )
                )
                continue
            if found is None:
                add(
                    _plexus_finding(
                        "missing_evidence",
                        "object_missing",
                        pin.name,
                        "the pinned object is not in the store",
                        pin.model_dump(),
                    )
                )
    return record, worst_status(*statuses), findings


def _load_pinned(
    record_dir: Path, pin: ArtifactPin, store: TensegrityStore | None
) -> dict[str, Any] | None:
    path = record_dir / pin.path
    if path.is_file():
        try:
            data = json.loads(path.read_bytes().decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            return None
        return data if isinstance(data, dict) else None
    if store is not None and pin.path.startswith("objects/"):
        with contextlib.suppress(SealMismatchError, InvalidInputError):
            return store.get_object(pin.sha256)
    return None


def _check_samya(
    record: ReleaseRecord, record_dir: Path, store: TensegrityStore | None
) -> tuple[VerificationStatus | None, list[VerificationFinding]]:
    pins = [p for p in record.artifacts if p.kind == "samya_result"]
    if not pins:
        return None, []
    from ananke.plexus.tensegrity.samya_adapter import check_seal

    status: VerificationStatus | None = None
    findings: list[VerificationFinding] = []
    for pin in pins:
        document = _load_pinned(record_dir, pin, store)
        if document is None:
            continue  # absent or unreadable: the manifest check already reports it
        try:
            seal = check_seal(document)
        except ExtraNotInstalledError as exc:
            # the forecast's seal was not checked: never report the record as verified
            findings.append(
                _plexus_finding(
                    "missing_evidence",
                    "extra_missing",
                    pin.name,
                    f"the pinned forecast's seal was not checked: {exc.message}",
                    {"extra": exc.extra, "hint": exc.hint, "result_sha256": pin.sha256},
                )
            )
            return "missing_evidence", findings
        status = worst_status(status, seal.status)
        if seal.status != "verified":
            findings.append(
                VerificationFinding(
                    source="samya",
                    status=seal.status,
                    code=seal.error_code or "seal_mismatch",
                    artifact=pin.name,
                    message=seal.error_message or "samya does not verify the stored result's seal",
                    expected={"result_sha256": pin.sha256},
                    actual={"result_sha256": seal.result_sha256},
                )
            )
        elif seal.result_sha256 != pin.sha256:
            status = "integrity_conflict"
            findings.append(
                VerificationFinding(
                    source="samya",
                    status="integrity_conflict",
                    code="result_mismatch",
                    artifact=pin.name,
                    message="the stored result is sealed, but not with the digest the record pins",
                    expected={"result_sha256": pin.sha256},
                    actual={"result_sha256": seal.result_sha256},
                )
            )
    return status, findings


def verify_record(target: Path, *, store: TensegrityStore | None = None) -> Verification:
    """Verify a record directory (or its ``record.json``) offline, from any working directory.

    Checks the record seal (Plexus), the Dhrithi manifest with ``dhrithi.verify`` (statuses and findings verbatim)
    and, when a forecast is pinned, its seal with ``samya_adapter.check_seal``. Needs ``dhrithi`` (every check of a
    Dhrithi record goes through it, so it raises ``ExtraNotInstalledError`` rather than skip one). Without ``samya``
    (missing or disabled) a pinned forecast cannot be seal-checked: ``samya_status`` is ``missing_evidence``, so the
    overall status is at best ``missing_evidence``, with a ``plexus`` finding ``extra_missing`` naming the extra and
    its install command. A record that pins no forecast does not need samya.

    ``record_seal`` is Plexus's verdict on its own record: the seal, and (when they can be read) agreement with the
    store index, with the manifest id ``record-<record_sha256>``, with the digests the manifest lists for the pinned
    files, and pinned store objects present and intact. A missing or unreadable part is a status and a finding,
    never an exception; only a ``target`` that does not exist raises ``InvalidInputError``. A relative ``target``
    is tried against the working directory, then the project root and the store root.
    """
    _optional.require("dhrithi")
    from ananke.plexus.tensegrity.dhrithi_adapter import verify_manifest

    path = _locate(target, store)
    record_dir = path if path.is_dir() else path.parent
    findings: list[VerificationFinding] = []

    dhrithi_status: VerificationStatus
    manifest_id: str | None = None
    manifest: dict[str, Any] | None = None
    manifest_path = record_dir / DHRITHI_MANIFEST_FILE
    if not manifest_path.is_file():
        dhrithi_status = "missing_evidence"
        manifest_findings = [
            _plexus_finding(
                "missing_evidence",
                "manifest_missing",
                DHRITHI_MANIFEST_FILE,
                f"no {DHRITHI_MANIFEST_FILE}",
            )
        ]
    else:
        try:
            checked = verify_manifest(record_dir)
        except PackageError as exc:
            dhrithi_status = "invalid_evidence"
            manifest_findings = [
                VerificationFinding(
                    source="dhrithi",
                    status="invalid_evidence",
                    code=exc.code,
                    artifact=DHRITHI_MANIFEST_FILE,
                    message=exc.message,
                )
            ]
        else:
            dhrithi_status = checked.status
            manifest_id = checked.manifest_id
            manifest_findings = list(checked.findings)
            manifest = json.loads(manifest_path.read_bytes().decode("utf-8"))

    record, record_seal, record_findings = _check_record(record_dir, store, manifest)
    findings = record_findings + manifest_findings
    samya_status: VerificationStatus | None = None
    if record is not None:
        samya_status, samya_findings = _check_samya(record, record_dir, store)
        findings += samya_findings
    findings = _once(
        _tagged(findings, check="record", run_id=None if record is None else record.run_id)
    )
    return Verification(
        status=worst_status(record_seal, dhrithi_status, samya_status),
        target=str(record_dir),
        release_id=None if record is None else record.release_id,
        deployment_id=None if record is None else record.deployment_id,
        record_sha256=None if record is None else record.record_sha256,
        record_seal=record_seal,
        dhrithi_status=dhrithi_status,
        samya_status=samya_status,
        manifest_id=manifest_id,
        findings=findings,
    )


def _event_pin_name(record: ReleaseRecord, event: dict[str, Any]) -> str:
    """The name the record pins this very event under (so a finding about it reads the same in the record check
    and the join), else ``decision``."""
    dhrithi = _optional.require("dhrithi")
    try:
        digest = dhrithi.artifact_digest("decision_event", event)
    except dhrithi.DhrithiError:
        return "decision"
    return next(
        (p.name for p in record.artifacts if p.kind == "decision_event" and p.sha256 == digest),
        "decision",
    )


def _decision_join(
    record_dir: Path, record: ReleaseRecord, event: dict[str, Any]
) -> tuple[
    VerificationStatus | None,
    list[VerificationFinding],
    dict[str, Any] | None,
    list[dict[str, Any]],
]:
    """Dhrithi's own join of the event to the record's bundle and receipts: a scratch folder holding copies of them
    and the event, a manifest from ``dhrithi.build_manifest``, then ``dhrithi.verify``. Returns the status, its
    findings, and the bundle and receipts read (for the coverage check). Skipped (None) when the record holds no
    readable bundle or receipt: the record check has already reported that."""
    from ananke.plexus.tensegrity.dhrithi_adapter import build_manifest, verify_manifest

    bundles = [
        p
        for p in record.artifacts
        if p.kind == "contract_bundle" and (record_dir / p.path).is_file()
    ]
    receipts = [
        p
        for p in record.artifacts
        if p.kind == "capability_receipt" and (record_dir / p.path).is_file()
    ]
    if not bundles or not receipts:
        return None, [], None, []
    bundle_pin = next((b for b in bundles if b.sha256 == event.get("bundle_sha256")), bundles[0])
    bundle_doc = _load_pinned(record_dir, bundle_pin, None)
    receipt_docs = [
        d for d in (_load_pinned(record_dir, r, None) for r in receipts) if d is not None
    ]
    with tempfile.TemporaryDirectory(prefix="ananke-decision-join-") as tmp:
        folder = Path(tmp)
        pins: list[ArtifactPin] = []
        for i, pin in enumerate([*bundles, *receipts]):
            name = f"{pin.kind}-{i}.json"
            shutil.copyfile(record_dir / pin.path, folder / name)
            pins.append(ArtifactPin(name=pin.name, kind=pin.kind, sha256=pin.sha256, path=name))
        (folder / "decision.json").write_text(json.dumps(event), encoding="utf-8")
        pins.append(
            ArtifactPin(
                name=_event_pin_name(record, event),
                kind="decision_event",
                sha256="0" * 64,
                path="decision.json",
            )
        )
        try:
            build_manifest(folder, "decision-join", pins)
            joined = verify_manifest(folder)
        except PackageError as exc:
            return (
                "invalid_evidence",
                [
                    VerificationFinding(
                        source="dhrithi",
                        status="invalid_evidence",
                        code=exc.code,
                        artifact="decision",
                        message=exc.message,
                    )
                ],
                bundle_doc,
                receipt_docs,
            )
    return joined.status, list(joined.findings), bundle_doc, receipt_docs


def _coverage_identity(
    bundle: dict[str, Any] | None, receipts: list[dict[str, Any]], event: dict[str, Any]
) -> tuple[VerificationStatus | None, list[VerificationFinding]]:
    """Release and subject agreement between the bundle, the receipt of the event's deployment and the event, from
    ``dhrithi.assess_coverage``: Dhrithi 0.1.1's verifier joins a receipt to a bundle by digest only (its open
    question 20), so this is where an ``identity_mismatch`` shows. Each mismatch reason is a ``dhrithi`` finding."""
    if bundle is None:
        return None, []
    deployment = event.get("deployment_id")
    own = [r for r in receipts if r.get("deployment_id") == deployment]
    if not own:
        return None, []  # the join reports receipt_missing
    dhrithi = _optional.require("dhrithi")
    try:
        report = dhrithi.assess_coverage(bundle, own[0], deployment, [event])
    except dhrithi.DhrithiError as exc:
        err = PackageError.wrap("dhrithi", exc)
        return "invalid_evidence", [
            VerificationFinding(
                source="dhrithi",
                status="invalid_evidence",
                code=err.code,
                artifact="receipt",
                message=err.message,
            )
        ]
    findings = [
        VerificationFinding(
            source="dhrithi",
            status="integrity_conflict",
            code=reason.code,
            artifact="receipt",
            message=(
                "assess_coverage (run by verify --decision only, because Dhrithi's verifier joins a receipt to a "
                f"bundle by digest alone, its open question 20): {reason.field} is {reason.found!r}, "
                f"the bundle has {reason.expected!r}"
            ),
            check="assess_coverage",
            expected={"field": reason.field, "value": reason.expected},
            actual={"value": reason.found},
        )
        for reason in report.reasons
        if reason.code == "identity_mismatch"
    ]
    return ("integrity_conflict" if findings else "verified"), findings


def _check_entry(
    entry: StoreIndexEntry, event: dict[str, Any], store: TensegrityStore
) -> tuple[RecordCheck, list[VerificationFinding]]:
    """One matching record: :func:`verify_record`, then the Dhrithi join and the coverage identity check. Every
    finding carries the record's run and the check that produced it."""
    identity = {
        "bundle_sha256": event["bundle_sha256"],
        "deployment_id": event["deployment_id"],
        "release_id": event["release_id"],
    }

    def unresolved(
        status: VerificationStatus, finding: VerificationFinding
    ) -> tuple[RecordCheck, list[VerificationFinding]]:
        check = RecordCheck(
            run_id=entry.run_id,
            release_id=entry.release_id,
            record_path=entry.record_path,
            record_sha256=entry.record_sha256,
            status=status,
            record_seal=status,
        )
        return check, _tagged([finding], check="resolve", run_id=entry.run_id)

    records_root = Path(os.path.realpath(store.project_root / RECORDS_DIR))
    record_dir = Path(os.path.realpath(store.root / entry.record_path))
    if not record_dir.is_relative_to(records_root) or record_dir == records_root:
        return unresolved(
            "invalid_evidence",
            _plexus_finding(
                "invalid_evidence",
                "unsafe_record_path",
                "index.json",
                "the index entry names a path outside the store's records",
                {"record_path": entry.record_path},
            ),
        )
    if not record_dir.is_dir():
        return unresolved(
            "missing_evidence",
            _plexus_finding(
                "missing_evidence",
                "record_missing",
                entry.record_path,
                "the index names a record directory that is not there",
                identity | {"record_sha256": entry.record_sha256},
            ),
        )
    base = verify_record(record_dir, store=store)
    findings = _tagged(base.findings, check="record", run_id=entry.run_id)
    join_status: VerificationStatus | None = None
    coverage_status: VerificationStatus | None = None
    try:
        record = store.read_record(record_dir)
    except InvalidInputError:
        record = None
    if record is not None:
        join_status, join_findings, bundle_doc, receipt_docs = _decision_join(
            record_dir, record, event
        )
        findings += _tagged(join_findings, check="decision_join", run_id=entry.run_id)
        coverage_status, coverage_findings = _coverage_identity(bundle_doc, receipt_docs, event)
        findings += _tagged(coverage_findings, check="assess_coverage", run_id=entry.run_id)
    dhrithi_status = worst_status(base.dhrithi_status, join_status, coverage_status)
    check = RecordCheck(
        run_id=entry.run_id,
        release_id=entry.release_id,
        record_path=entry.record_path,
        record_sha256=base.record_sha256,
        status=worst_status(base.record_seal, dhrithi_status, base.samya_status),
        record_seal=base.record_seal,
        dhrithi_status=dhrithi_status,
        samya_status=base.samya_status,
        manifest_id=base.manifest_id,
    )
    return check, findings


def _worst_present(*statuses: VerificationStatus | None) -> VerificationStatus | None:
    """The worst of the statuses given, or None when every one is None (unlike :func:`worst_status`)."""
    return worst_status(*statuses) if any(s is not None for s in statuses) else None


def verify_decision(
    event: Mapping[str, Any], *, store: TensegrityStore, run_id: str | None = None
) -> Verification:
    """Resolve every record a decision event belongs to by the event's ``bundle_sha256`` and ``deployment_id``
    (only ``run_id``'s when given), then for each: :func:`verify_record` it and check the event replays under its
    bundle (Dhrithi join). No match is ``missing_evidence`` with a ``release_not_found`` finding naming the expected
    identity.

    The event is first validated by ``dhrithi.validate`` (an invalid one is ``invalid_evidence`` with Dhrithi's
    issues). The join is Dhrithi's verifier over the record's bundle, its receipts and the event; release and
    subject agreement come from ``dhrithi.assess_coverage`` (see :func:`_coverage_identity`). A record's
    ``dhrithi_status`` is the worst of its manifest check, the join and that coverage check.

    ``records`` lists each record checked (newest first) with its own statuses; every finding carries its record's
    ``run_id`` and the ``check`` that produced it, once per (code, artifact, run). The top-level statuses are the
    worst across the records, and ``release_id``, ``record_sha256`` and ``manifest_id`` are those of the first
    record with the worst status, so one older bad record is never hidden behind a newer good one. ``target`` is
    the event's span id ``dhrithi:<producer>:<event_id>``.
    """
    dhrithi = _optional.require("dhrithi")
    if not isinstance(event, Mapping):
        raise InvalidInputError("a decision event must be a JSON object")
    doc = dict(event)
    producer, event_id = doc.get("producer"), doc.get("event_id")
    target = (
        decision_span_id(producer, event_id)
        if isinstance(producer, str) and isinstance(event_id, str)
        else "decision"
    )
    try:
        report = dhrithi.validate(doc, "decision")
    except dhrithi.DhrithiError as exc:
        raise PackageError.wrap("dhrithi", exc) from exc
    if not report.valid:
        return Verification(
            status="invalid_evidence",
            target=target,
            dhrithi_status="invalid_evidence",
            findings=[
                VerificationFinding(
                    source="dhrithi",
                    status="invalid_evidence",
                    code=issue.code,
                    artifact="decision",
                    message=issue.message,
                    expected={"path": issue.path},
                    check="resolve",
                )
                for issue in report.issues
            ],
        )
    identity: dict[str, Any] = {
        "bundle_sha256": doc["bundle_sha256"],
        "deployment_id": doc["deployment_id"],
        "release_id": doc["release_id"],
    }
    entries = store.resolve(bundle_sha256=doc["bundle_sha256"], deployment_id=doc["deployment_id"])
    if run_id is not None:
        identity["run_id"] = run_id
        entries = [e for e in entries if e.run_id == run_id]
    paths: set[str] = set()
    matching: list[StoreIndexEntry] = []
    for entry in entries:  # newest first; one check per record directory
        if entry.record_path not in paths:
            paths.add(entry.record_path)
            matching.append(entry)
    if not matching:
        message = "no release record in the store for the event's bundle digest and deployment"
        return Verification(
            status="missing_evidence",
            target=target,
            release_id=doc["release_id"],
            deployment_id=doc["deployment_id"],
            record_seal="missing_evidence",
            findings=[
                _plexus_finding(
                    "missing_evidence",
                    "release_not_found",
                    "decision",
                    message if run_id is None else f"{message} with run id {run_id!r}",
                    identity,
                ).model_copy(update={"check": "resolve"})
            ],
        )
    checks: list[RecordCheck] = []
    findings: list[VerificationFinding] = []
    for entry in matching:
        check, entry_findings = _check_entry(entry, doc, store)
        checks.append(check)
        findings += entry_findings
    status = worst_status(*(c.status for c in checks))
    decider = next(c for c in checks if c.status == status)
    return Verification(
        status=status,
        target=target,
        release_id=decider.release_id,
        deployment_id=doc["deployment_id"],
        record_sha256=decider.record_sha256,
        record_seal=_worst_present(*(c.record_seal for c in checks)),
        dhrithi_status=_worst_present(*(c.dhrithi_status for c in checks)),
        samya_status=_worst_present(*(c.samya_status for c in checks)),
        manifest_id=decider.manifest_id,
        findings=_once(findings),
        records=checks,
    )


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
