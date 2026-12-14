"""The tensegrity store (feature D): content-addressed objects, record directories, the release index.

Layout and path-safety tests run without either package. Writing a record needs ``dhrithi`` (every record directory
gets a Dhrithi manifest), so those tests are marked ``tensegrity``. Fixtures are synthetic.
"""

from __future__ import annotations

import json
import os
import types
from pathlib import Path
from typing import Any

import pytest

from ananke.plexus.tensegrity import _optional
from ananke.plexus.tensegrity import models as m
from ananke.plexus.tensegrity.errors import (
    ExtraNotInstalledError,
    InvalidInputError,
    PackageName,
    SealMismatchError,
)
from ananke.plexus.tensegrity.store import (
    DHRITHI_MANIFEST_FILE,
    INDEX_FILE,
    RECORD_FILE,
    TensegrityStore,
)

GUIDE = Path(__file__).resolve().parents[1] / "fixtures" / "tensegrity" / "guide"
BUNDLE_SHA = "259b66771e8aa8cc1b08abb77c9967033f96b405f8a653c76dff8cb69d0e1ae7"
RECEIPT_SHA = "059d9659d976d796d0ffa06cb75f69e18150f52f2bf5a2708131f46372e24a5b"


def _pkg(name: PackageName) -> types.ModuleType:
    """The package, or a skip when it is missing or disabled by ANANKE_TENSEGRITY_DISABLE (a failure when
    ANANKE_REQUIRE_TENSEGRITY=1)."""
    if os.environ.get("ANANKE_REQUIRE_TENSEGRITY") == "1":
        return _optional.require(name)
    if name in _optional.disabled_packages():
        pytest.skip(f"{name} is disabled by ANANKE_TENSEGRITY_DISABLE")
    return pytest.importorskip(name)


def _read(rel: str) -> Any:
    return json.loads((GUIDE / rel).read_text(encoding="utf-8"))


def _bytes(rel: str) -> bytes:
    return (GUIDE / rel).read_bytes()


def _record(run_id: str = "run-1", **kw: Any) -> m.ReleaseRecord:
    """A minimal synthetic record pinning the guide bundle and receipt (sealed)."""
    base: dict[str, Any] = {
        "release_id": "guide-r7",
        "deployment_id": "guide-canary-01",
        "run_id": run_id,
        "requirement": m.RequirementRef(id="GUIDE-17"),
        "packages": [],
        "authority": m.AuthorityVerdict(
            availability="recorded",
            status="supported",
            release_id="guide-r7",
            deployment_id="guide-canary-01",
            bundle_sha256=BUNDLE_SHA,
            receipt_sha256=RECEIPT_SHA,
        ),
        "feasibility": m.FeasibilityVerdict(availability="not_requested"),
        "outcome": m.OutcomeVerdict(
            availability="not_requested", evidence_class="executed_fixture"
        ),
        "gate": m.GateOutcome(verdict="REVIEW", availability="recorded", status="inconclusive"),
        "artifacts": [
            m.ArtifactPin(
                name="bundle", kind="contract_bundle", sha256=BUNDLE_SHA, path="bundle.json"
            ),
            m.ArtifactPin(
                name="receipt", kind="capability_receipt", sha256=RECEIPT_SHA, path="receipt.json"
            ),
        ],
    }
    return m.ReleaseRecord(**(base | kw)).sealed()


def _files() -> dict[str, bytes]:
    return {
        "bundle.json": _bytes("wire/contract.json"),
        "receipt.json": _bytes("wire/receipt.json"),
    }


# ── layout and objects (no package needed) ──────────────────────────────────────────────────────


def test_store_lives_outside_the_evidence_folder(tmp_path: Path) -> None:
    store = TensegrityStore.for_project(tmp_path)
    assert store.root == tmp_path.resolve() / ".ananke" / "tensegrity"
    assert "evidence" not in store.root.relative_to(tmp_path.resolve()).parts
    assert store.object_path(BUNDLE_SHA) == (
        store.root / "objects" / "sha256" / "25" / f"{BUNDLE_SHA}.json"
    )
    assert not store.root.exists()


@pytest.mark.parametrize(
    "digest", ["../../../etc/passwd", "A" * 64, "a" * 63, "", "a" * 62 + "/x", "g" * 64]
)
def test_object_path_refuses_anything_but_a_sha256(tmp_path: Path, digest: str) -> None:
    store = TensegrityStore.for_project(tmp_path)
    with pytest.raises(InvalidInputError):
        store.object_path(digest)
    with pytest.raises(InvalidInputError):
        store.put_object({"a": 1}, sha256=digest, kind="file", name="x")


def test_put_object_is_idempotent_and_returns_a_pin(tmp_path: Path) -> None:
    store = TensegrityStore.for_project(tmp_path)
    doc = {"schema": "synthetic/1", "value": 3}
    digest = "c" * 64
    pin = store.put_object(doc, sha256=digest, kind="samya_model", name="model")
    assert pin == m.ArtifactPin(
        name="model", kind="samya_model", sha256=digest, path=f"objects/sha256/cc/{digest}.json"
    )
    first = store.object_path(digest).read_bytes()
    again = store.put_object(
        {"schema": "synthetic/1", "value": 4}, sha256=digest, kind="samya_model", name="m"
    )
    assert again.path == pin.path
    assert store.object_path(digest).read_bytes() == first  # written once
    assert store.get_object(digest) == doc
    assert store.get_object("d" * 64) is None


def test_a_corrupt_object_is_a_seal_mismatch(tmp_path: Path) -> None:
    store = TensegrityStore.for_project(tmp_path)
    digest = "e" * 64
    store.put_object({"a": 1}, sha256=digest, kind="file", name="x")
    store.object_path(digest).write_bytes(b"{not json")
    with pytest.raises(SealMismatchError) as info:
        store.get_object(digest)
    assert info.value.expected == digest
    assert info.value.actual is None


def test_a_dhrithi_object_needs_dhrithi_to_be_read_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = TensegrityStore.for_project(tmp_path)
    store.object_path(BUNDLE_SHA).parent.mkdir(parents=True)
    store.object_path(BUNDLE_SHA).write_bytes(_bytes("wire/contract.json"))
    monkeypatch.setenv("ANANKE_TENSEGRITY_DISABLE", "dhrithi")
    with pytest.raises(ExtraNotInstalledError):
        store.get_object(BUNDLE_SHA)


@pytest.mark.parametrize(
    ("release", "deployment", "run"),
    [("../x", "d", "r"), ("r", "a/b", "r"), ("r", "d", ".."), ("", "d", "r"), ("r", "d", "-x")],
)
def test_record_dir_refuses_ids_that_leave_the_store(
    tmp_path: Path, release: str, deployment: str, run: str
) -> None:
    store = TensegrityStore.for_project(tmp_path)
    with pytest.raises(InvalidInputError):
        store.record_dir(release, deployment, run)


def test_record_dir_layout(tmp_path: Path) -> None:
    store = TensegrityStore.for_project(tmp_path)
    assert store.record_dir("guide-r7", "guide-canary-01", "run-1") == (
        store.root / "records" / "guide-r7" / "guide-canary-01" / "run-1"
    )


def test_index_is_empty_before_the_first_record(tmp_path: Path) -> None:
    store = TensegrityStore.for_project(tmp_path)
    assert store.index() == []
    assert store.resolve(release_id="guide-r7") == []


def test_an_unsealed_record_is_refused(tmp_path: Path) -> None:
    store = TensegrityStore.for_project(tmp_path)
    record = _record().model_copy(update={"record_sha256": "0" * 64})
    with pytest.raises(SealMismatchError) as info:
        store.write_record(record, _files())
    assert info.value.expected == "0" * 64
    assert info.value.actual == record.compute_seal()
    assert not store.root.exists()


def test_a_record_must_ship_every_file_it_pins(tmp_path: Path) -> None:
    store = TensegrityStore.for_project(tmp_path)
    with pytest.raises(InvalidInputError) as info:
        store.write_record(_record(), {"bundle.json": _bytes("wire/contract.json")})
    assert "receipt.json" in info.value.message


@pytest.mark.parametrize(
    "name", ["../escape.json", "/abs.json", "a/../../b.json", "record.json", ""]
)
def test_a_file_name_that_leaves_the_record_dir_is_refused(tmp_path: Path, name: str) -> None:
    store = TensegrityStore.for_project(tmp_path)
    with pytest.raises(InvalidInputError):
        store.write_record(_record(), {**_files(), name: b"{}"})


def test_index_file_that_is_not_an_index_is_invalid_input(tmp_path: Path) -> None:
    store = TensegrityStore.for_project(tmp_path)
    (tmp_path / INDEX_FILE).parent.mkdir(parents=True)
    (tmp_path / INDEX_FILE).write_text('{"schema": "something-else"}', encoding="utf-8")
    with pytest.raises(InvalidInputError):
        store.index()


# ── records (dhrithi) ───────────────────────────────────────────────────────────────────────────


@pytest.mark.tensegrity
def test_write_record_writes_files_record_manifest_and_index(tmp_path: Path) -> None:
    _pkg("dhrithi")
    store = TensegrityStore.for_project(tmp_path)
    record = _record()
    record_dir = store.write_record(record, _files())
    assert record_dir == store.record_dir("guide-r7", "guide-canary-01", "run-1")
    assert {p.name for p in record_dir.iterdir()} == {
        "bundle.json",
        "receipt.json",
        RECORD_FILE,
        DHRITHI_MANIFEST_FILE,
    }
    assert (record_dir / "bundle.json").read_bytes() == _bytes("wire/contract.json")
    manifest = json.loads((record_dir / DHRITHI_MANIFEST_FILE).read_text(encoding="utf-8"))
    assert manifest["schema"] == "dhrithi.manifest/1"
    assert manifest["manifest_id"] == f"record-{record.record_sha256}"
    kinds = {a["name"]: (a["kind"], a["sha256"]) for a in manifest["artifacts"]}
    assert kinds["bundle"] == ("contract_bundle", BUNDLE_SHA)
    assert kinds["receipt"] == ("capability_receipt", RECEIPT_SHA)
    assert kinds["record"][0] == "file"
    receipt = next(a for a in manifest["artifacts"] if a["name"] == "receipt")
    assert receipt["depends_on"] == [{"name": "bundle", "sha256": BUNDLE_SHA}]
    stored = store.read_record(record_dir)
    assert stored.seal_ok() and stored.record_sha256 == record.record_sha256
    assert stored.created_at is not None
    assert store.read_record(record_dir / RECORD_FILE) == stored
    (entry,) = store.index()
    assert entry == m.StoreIndexEntry(
        release_id="guide-r7",
        deployment_id="guide-canary-01",
        run_id="run-1",
        record_sha256=record.record_sha256,
        record_path="records/guide-r7/guide-canary-01/run-1",
        bundle_sha256=BUNDLE_SHA,
        receipt_sha256=RECEIPT_SHA,
        created_at=stored.created_at,
    )
    index = json.loads((tmp_path / INDEX_FILE).read_text(encoding="utf-8"))
    assert index["schema"] == "ananke.tensegrity.store-index/1"


@pytest.mark.tensegrity
def test_rewriting_the_same_record_is_idempotent_and_another_is_refused(tmp_path: Path) -> None:
    _pkg("dhrithi")
    store = TensegrityStore.for_project(tmp_path)
    store.write_record(_record(), _files())
    store.write_record(_record(), _files())
    assert len(store.index()) == 1
    other = _record(requirement=m.RequirementRef(id="GUIDE-18"))
    with pytest.raises(InvalidInputError):
        store.write_record(other, _files())


@pytest.mark.tensegrity
def test_resolve_matches_every_key_newest_first(tmp_path: Path) -> None:
    _pkg("dhrithi")
    store = TensegrityStore.for_project(tmp_path)
    store.write_record(_record("run-1"), _files())
    store.write_record(_record("run-2"), _files())
    assert [e.run_id for e in store.index()] == ["run-1", "run-2"]
    assert [e.run_id for e in store.resolve(release_id="guide-r7")] == ["run-2", "run-1"]
    assert [
        e.run_id for e in store.resolve(bundle_sha256=BUNDLE_SHA, deployment_id="guide-canary-01")
    ] == ["run-2", "run-1"]
    assert store.resolve(deployment_id="guide-canary-02") == []
    assert store.resolve(bundle_sha256="f" * 64) == []


@pytest.mark.tensegrity
def test_a_pinned_file_that_does_not_match_its_pin_is_refused(tmp_path: Path) -> None:
    _pkg("dhrithi")
    store = TensegrityStore.for_project(tmp_path)
    files = {**_files(), "receipt.json": _bytes("wire/decision.json")}
    with pytest.raises(SealMismatchError) as info:
        store.write_record(_record(), files)
    assert info.value.expected == RECEIPT_SHA
    assert store.index() == []


@pytest.mark.tensegrity
def test_read_record_refuses_a_missing_or_malformed_record(tmp_path: Path) -> None:
    _pkg("dhrithi")
    store = TensegrityStore.for_project(tmp_path)
    with pytest.raises(InvalidInputError):
        store.read_record(tmp_path / "nowhere")
    record_dir = store.write_record(_record(), _files())
    (record_dir / RECORD_FILE).write_text('{"schema": 1}', encoding="utf-8")
    with pytest.raises(InvalidInputError):
        store.read_record(record_dir)


@pytest.mark.tensegrity
def test_evidence_pruning_cannot_reach_the_store(tmp_path: Path) -> None:
    _pkg("dhrithi")
    from ananke.plexus.evidence.retention import prune_evidence

    store = TensegrityStore.for_project(tmp_path)
    record_dir = store.write_record(_record(), _files())
    (tmp_path / ".ananke" / "evidence").mkdir(parents=True)
    prune_evidence(tmp_path, older_than="0m", apply=True)
    assert (record_dir / RECORD_FILE).is_file()
    assert len(store.index()) == 1
