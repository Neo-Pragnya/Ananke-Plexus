"""Authority and provenance (feature D, the Dhrithi adapter): DHR-PROVENANCE-AC01..03 (the Ananke release side)
and INT-ADLC-AC03.

Two synthetic releases of the guide contract: A (``guide-r7``, inclusive limit 3, deployment ``guide-canary-01``) and
B (``guide-r8``, limit 2, deployment ``guide-canary-02``). Every status and finding below is Dhrithi's, verbatim.
Package-dependent tests are marked ``tensegrity``.
"""

from __future__ import annotations

import copy
import json
import os
import shutil
import types
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from ananke.plexus.cli.app import app
from ananke.plexus.tensegrity import _optional
from ananke.plexus.tensegrity import models as m
from ananke.plexus.tensegrity.dhrithi_adapter import (
    authority,
    build_manifest,
    compile_bundle,
    sanitize_case,
    verify_manifest,
)
from ananke.plexus.tensegrity.errors import (
    ExtraNotInstalledError,
    InvalidInputError,
    PackageError,
    PackageName,
)
from ananke.plexus.tensegrity.store import (
    DHRITHI_MANIFEST_FILE,
    RECORD_FILE,
    TensegrityStore,
    verify_decision,
    verify_record,
)

GUIDE = Path(__file__).resolve().parents[1] / "fixtures" / "tensegrity" / "guide"
BUNDLE_A = "259b66771e8aa8cc1b08abb77c9967033f96b405f8a653c76dff8cb69d0e1ae7"
RECEIPT_A = "059d9659d976d796d0ffa06cb75f69e18150f52f2bf5a2708131f46372e24a5b"
EXPECTED = json.loads((GUIDE / "expected.json").read_text(encoding="utf-8"))

runner = CliRunner()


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


def _requirements_b() -> dict[str, Any]:
    req: dict[str, Any] = _read("dhrithi/requirements.json")
    req["sources"][0]["revision"] = "r8"
    req["obligations"][0]["bound"]["limit"] = 2
    return req


def _receipt(bundle_sha256: str, release_id: str, deployment_id: str) -> dict[str, Any]:
    receipt: dict[str, Any] = _read("wire/receipt.json")
    receipt.update(bundle_sha256=bundle_sha256, release_id=release_id, deployment_id=deployment_id)
    return receipt


def _encode(doc: Any) -> bytes:
    return (json.dumps(doc, indent=2, sort_keys=True) + "\n").encode("utf-8")


def _write_release(
    store: TensegrityStore,
    requirements: dict[str, Any],
    release_id: str,
    deployment_id: str,
    run_id: str,
    *,
    receipt: dict[str, Any] | None = None,
    bundle_doc: dict[str, Any] | None = None,
) -> Path:
    """Compile, assess and write one synthetic release record through the public API."""
    compiled = compile_bundle(requirements, release_id)
    receipt = receipt or _receipt(compiled.bundle_sha256, release_id, deployment_id)
    verdict = authority(
        requirements, receipt, release_id=release_id, deployment_id=deployment_id, store=store
    )
    assert verdict.receipt_sha256 is not None and verdict.bundle_sha256 is not None
    bundle = bundle_doc if bundle_doc is not None else compiled.bundle
    dhrithi = _pkg("dhrithi")
    bundle_sha = dhrithi.artifact_digest("contract_bundle", bundle)
    record = m.ReleaseRecord(
        release_id=release_id,
        deployment_id=deployment_id,
        run_id=run_id,
        requirement=m.RequirementRef(id="GUIDE-17"),
        packages=[],
        authority=verdict,
        feasibility=m.FeasibilityVerdict(availability="not_requested"),
        outcome=m.OutcomeVerdict(availability="not_requested", evidence_class="executed_fixture"),
        gate=m.GateOutcome(verdict="REVIEW", availability="recorded", status="inconclusive"),
        artifacts=[
            m.ArtifactPin(
                name="bundle", kind="contract_bundle", sha256=bundle_sha, path="bundle.json"
            ),
            m.ArtifactPin(
                name="receipt",
                kind="capability_receipt",
                sha256=verdict.receipt_sha256,
                path="receipt.json",
            ),
        ],
    ).sealed()
    return store.write_record(
        record, {"bundle.json": _encode(bundle), "receipt.json": _encode(receipt)}
    )


def _event(**changes: Any) -> dict[str, Any]:
    event: dict[str, Any] = _read("wire/decision.json")
    event.update(changes)
    return event


def _two_releases(tmp_path: Path) -> tuple[TensegrityStore, Path, Path, str]:
    store = TensegrityStore.for_project(tmp_path)
    dir_a = _write_release(
        store, _read("dhrithi/requirements.json"), "guide-r7", "guide-canary-01", "run-a"
    )
    bundle_b = compile_bundle(_requirements_b(), "guide-r8").bundle_sha256
    dir_b = _write_release(store, _requirements_b(), "guide-r8", "guide-canary-02", "run-b")
    return store, dir_a, dir_b, bundle_b


# ── the adapter: compile and coverage, verbatim ─────────────────────────────────────────────────


@pytest.mark.tensegrity
def test_compile_bundle_returns_dhrithis_bundle_and_digest() -> None:
    _pkg("dhrithi")
    compiled = compile_bundle(_read("dhrithi/requirements.json"), "guide-r7")
    assert compiled.bundle_sha256 == BUNDLE_A == EXPECTED["authority"]["bundle_sha256"]
    assert compiled.bundle == _read("wire/contract.json")


@pytest.mark.tensegrity
def test_authority_is_dhrithis_coverage_verbatim(tmp_path: Path) -> None:
    _pkg("dhrithi")
    store = TensegrityStore.for_project(tmp_path)
    verdict = authority(
        _read("dhrithi/requirements.json"),
        _read("wire/receipt.json"),
        release_id="guide-r7",
        deployment_id="guide-canary-01",
        events=[_read("wire/decision.json")],
        store=store,
    )
    exp = EXPECTED["authority"]
    assert verdict.availability == "recorded"
    assert verdict.evidence_class == "capability_claim"
    assert verdict.status == exp["status"] == "supported"
    assert verdict.bundle_sha256 == exp["bundle_sha256"]
    assert verdict.receipt_sha256 == exp["receipt_sha256"]
    assert (verdict.preventive_covered, verdict.preventive_total) == (1, 1)
    assert (verdict.observational_covered, verdict.observational_total) == (0, 1)
    assert [r.exercised for r in verdict.rules] == exp["exercised"]
    assert verdict.exercised == 1
    assert verdict.unmatched_events == 0
    assert verdict.evidence == exp["evidence"]
    assert verdict.rules[0].assessment == "supported"
    assert verdict.rules[0].source_id == "GUIDE-17@r7"
    assert store.get_object(BUNDLE_A) == _read("wire/contract.json")
    assert store.get_object(RECEIPT_A) == _read("wire/receipt.json")


@pytest.mark.tensegrity
def test_authority_without_events_leaves_exercised_unknown() -> None:
    _pkg("dhrithi")
    verdict = authority(
        _read("wire/contract.json"),  # an already compiled bundle is taken as is
        _read("wire/receipt.json"),
        release_id="guide-r7",
        deployment_id="guide-canary-01",
    )
    assert verdict.status == "supported"
    assert verdict.bundle_sha256 == BUNDLE_A
    assert verdict.exercised is None
    assert verdict.unmatched_events is None
    assert [r.exercised for r in verdict.rules] == [None]


@pytest.mark.tensegrity
def test_authority_keeps_an_identity_mismatch_and_its_reasons() -> None:
    _pkg("dhrithi")
    verdict = authority(
        _read("dhrithi/requirements.json"),
        _read("wire/receipt.json"),
        release_id="guide-r7",
        deployment_id="guide-canary-09",
    )
    assert verdict.availability == "recorded"
    assert verdict.status == "identity_mismatch"
    assert [r.model_dump() for r in verdict.reasons] == [
        {
            "code": "identity_mismatch",
            "field": "deployment_id",
            "expected": "guide-canary-09",
            "found": "guide-canary-01",
        }
    ]
    assert m.authority_check_status(verdict) == "fail"


@pytest.mark.tensegrity
def test_authority_unsupported_receipt_major_is_a_status_with_unknown_counts() -> None:
    _pkg("dhrithi")
    receipt = _read("wire/receipt.json") | {"schema": "dhrithi.receipt/2"}
    verdict = authority(
        _read("dhrithi/requirements.json"),
        receipt,
        release_id="guide-r7",
        deployment_id="guide-canary-01",
    )
    assert verdict.status == "unsupported_major"
    assert verdict.preventive_covered is None and verdict.preventive_total is None
    assert m.authority_check_status(verdict) == "unknown"


@pytest.mark.tensegrity
def test_authority_unsupported_bundle_major_is_dhrithis_status() -> None:
    _pkg("dhrithi")
    bundle = _read("wire/contract.json") | {"schema": "dhrithi.contract/2"}
    verdict = authority(
        bundle, _read("wire/receipt.json"), release_id="guide-r7", deployment_id="guide-canary-01"
    )
    # dhrithi 0.1.1 reports an unsupported bundle major as a coverage status, not an exception
    assert (verdict.availability, verdict.status) == ("recorded", "unsupported_major")
    assert verdict.bundle_sha256 is None
    assert verdict.preventive_total is None
    assert [(r.code, r.field) for r in verdict.reasons] == [
        ("unsupported_major", "$.bundle.schema")
    ]


@pytest.mark.tensegrity
def test_authority_refuses_a_malformed_receipt_with_the_dhrithi_code() -> None:
    _pkg("dhrithi")
    with pytest.raises(PackageError) as info:
        authority(
            _read("dhrithi/requirements.json"),
            {"schema": "dhrithi.receipt/1"},
            release_id="guide-r7",
            deployment_id="guide-canary-01",
        )
    assert info.value.package == "dhrithi"
    assert info.value.code


@pytest.mark.tensegrity
def test_authority_refuses_a_bundle_compiled_for_another_release() -> None:
    _pkg("dhrithi")
    with pytest.raises(InvalidInputError):
        authority(
            _read("wire/contract.json"),
            _read("wire/receipt.json"),
            release_id="guide-r8",
            deployment_id="guide-canary-01",
        )


def test_the_adapter_without_dhrithi_raises_the_typed_error(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("ANANKE_TENSEGRITY_DISABLE", "dhrithi")
    with pytest.raises(ExtraNotInstalledError):
        compile_bundle({}, "guide-r7")
    with pytest.raises(ExtraNotInstalledError):
        authority({}, {}, release_id="r", deployment_id="d")
    with pytest.raises(ExtraNotInstalledError):
        sanitize_case({})
    with pytest.raises(ExtraNotInstalledError):
        verify_manifest(tmp_path)
    with pytest.raises(ExtraNotInstalledError):
        verify_record(tmp_path)


@pytest.mark.tensegrity
def test_sanitize_case_keeps_dhrithis_digest_and_takes_a_case_as_is() -> None:
    _pkg("dhrithi")
    candidate = {
        "schema": "dhrithi.regression-candidate/1",
        "candidate_id": "recovered",
        "synthetic_request": "Find guide section G-17",
        "incident": {
            "incident_ids": ["synthetic-recovered"],
            "run_id": "run-recovered",
            "release_id": "guide-r7",
            "bundle_sha256": BUNDLE_A,
        },
        "raw": _read("lab/cases/recovered.json"),
    }
    case = sanitize_case(candidate)
    assert case.case_id == "recovered"
    assert case.input_sha256 == EXPECTED["cases"]["recovered"]["case_input_sha256"]
    assert case.dropped_fields == ["$.raw.expected", "$.raw.id", "$.raw.native_expected"]
    again = sanitize_case(case.document)
    assert again == case
    with pytest.raises(PackageError) as info:
        sanitize_case({"schema": "dhrithi.regression-candidate/1"})
    assert info.value.code == "missing_field"


# ── manifests ───────────────────────────────────────────────────────────────────────────────────


@pytest.mark.tensegrity
def test_build_manifest_refuses_a_path_that_leaves_the_record_dir(tmp_path: Path) -> None:
    _pkg("dhrithi")
    (tmp_path / "outside.json").write_text("{}", encoding="utf-8")
    record_dir = tmp_path / "rec"
    record_dir.mkdir()
    pin = m.ArtifactPin(name="o", kind="file", sha256="0" * 64, path="../outside.json")
    with pytest.raises(PackageError) as info:
        build_manifest(record_dir, "record-x", [pin])
    assert info.value.code == "unsafe_path"
    os.symlink(tmp_path / "outside.json", record_dir / "link.json")
    pin = m.ArtifactPin(name="o", kind="file", sha256="0" * 64, path="link.json")
    with pytest.raises(PackageError) as info:
        build_manifest(record_dir, "record-x", [pin])
    assert info.value.code == "invalid_request"
    assert not (record_dir / DHRITHI_MANIFEST_FILE).exists()


@pytest.mark.tensegrity
def test_verify_manifest_without_a_manifest_is_a_package_error(tmp_path: Path) -> None:
    _pkg("dhrithi")
    with pytest.raises(PackageError) as info:
        verify_manifest(tmp_path)
    assert info.value.code == "invalid_request"


# ── DHR-PROVENANCE-AC01, INT-ADLC-AC03 ─────────────────────────────────────────────────────────


@pytest.mark.tensegrity
def test_dhr_provenance_ac01_old_deployment_event_resolves_its_own_bundle_and_receipt(
    tmp_path: Path,
) -> None:
    _pkg("dhrithi")
    store, dir_a, _, bundle_b = _two_releases(tmp_path)
    # a third attempt from deployment A, uploaded after B went live: admissible under A's limit 3 only
    event = _event(
        event_id="evt-late-a",
        current=2,
        requested_increment=1,
        action="admit_before_dispatch",
    )
    result = verify_decision(event, store=store)
    assert result.status == "verified", result.findings
    assert (result.release_id, result.deployment_id) == ("guide-r7", "guide-canary-01")
    assert result.target == "dhrithi:fixture-runtime:evt-late-a"
    assert result.dhrithi_status == "verified"
    assert result.record_seal == "verified"
    assert result.record_sha256 == store.read_record(dir_a).record_sha256
    # the newest release does not capture the old deployment's event
    assert store.resolve(deployment_id="guide-canary-01", bundle_sha256=bundle_b) == []


@pytest.mark.tensegrity
def test_dhr_provenance_ac01_the_old_rule_judges_the_old_event(tmp_path: Path) -> None:
    _pkg("dhrithi")
    store, _, _, _ = _two_releases(tmp_path)
    # claimed admitted at 3 + 1 under A's inclusive limit 3: replay under A refuses it
    event = _event(
        event_id="evt-bad-a", current=3, requested_increment=1, action="reject_before_dispatch"
    )
    assert verify_decision(event, store=store).status == "verified"
    # deployment A's event judged by B's limit 2: the bound rule (A's, limit 3) contradicts it
    lying = _event(
        event_id="evt-lie",
        current=2,
        requested_increment=1,
        limit_inclusive=2,
        action="reject_before_dispatch",
    )
    result = verify_decision(lying, store=store)
    assert result.status == "integrity_conflict"
    assert "decision_rule_mismatch" in [f.code for f in result.findings]
    assert all(f.source in {"dhrithi", "plexus"} for f in result.findings)


@pytest.mark.tensegrity
def test_int_adlc_ac03_old_incident_after_the_fix_still_resolves_its_historical_digests(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _pkg("dhrithi")
    store, dir_a, _, bundle_b = _two_releases(tmp_path)
    incident = tmp_path / "incident.json"
    incident.write_text(json.dumps(_event(event_id="evt-incident")), encoding="utf-8")
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)
    result = runner.invoke(
        app,
        ["tensegrity", "verify", "--decision", str(incident), "--project", str(tmp_path), "--json"],
    )
    assert result.exit_code == 0, result.output
    data = json.loads(result.output)
    assert data["status"] == "verified"
    assert (data["release_id"], data["deployment_id"]) == ("guide-r7", "guide-canary-01")
    record = store.read_record(dir_a)
    assert record.authority.bundle_sha256 == BUNDLE_A != bundle_b
    assert record.authority.receipt_sha256 == RECEIPT_A
    assert data["record_sha256"] == record.record_sha256


# ── DHR-PROVENANCE-AC02 ─────────────────────────────────────────────────────────────────────────


@pytest.mark.tensegrity
def test_dhr_provenance_ac02_mutated_limit_in_a_stored_bundle_is_an_integrity_conflict(
    tmp_path: Path,
) -> None:
    _pkg("dhrithi")
    store, dir_a, _, _ = _two_releases(tmp_path)
    bundle = json.loads((dir_a / "bundle.json").read_text(encoding="utf-8"))
    bundle["rules"][0]["limit_inclusive"] = 4
    (dir_a / "bundle.json").write_bytes(_encode(bundle))
    result = verify_record(dir_a, store=store)
    assert result.status == "integrity_conflict"
    assert result.dhrithi_status == "integrity_conflict"
    assert result.record_seal == "verified"
    codes = [f.code for f in result.findings if f.source == "dhrithi"]
    assert "digest_mismatch" in codes
    assert "receipt_bundle_mismatch" in codes


@pytest.mark.tensegrity
def test_dhr_provenance_ac02_receipt_keeping_the_old_digest_is_detected_though_both_are_schema_valid(
    tmp_path: Path,
) -> None:
    dhrithi = _pkg("dhrithi")
    store = TensegrityStore.for_project(tmp_path)
    mutated = _read("wire/contract.json")
    mutated["rules"][0]["limit_inclusive"] = 4
    assert dhrithi.validate(mutated, "contract").valid
    receipt = _read("wire/receipt.json")  # still names the limit-3 digest
    assert dhrithi.validate(receipt, "receipt").valid
    record_dir = _write_release(
        store,
        _read("dhrithi/requirements.json"),
        "guide-r7",
        "guide-canary-01",
        "run-mutated",
        receipt=receipt,
        bundle_doc=mutated,
    )
    result = verify_record(record_dir, store=store)
    assert result.status == "integrity_conflict"
    mismatch = next(f for f in result.findings if f.code == "receipt_bundle_mismatch")
    assert mismatch.source == "dhrithi"
    assert mismatch.status == "integrity_conflict"
    assert mismatch.expected["sha256"] == BUNDLE_A
    assert mismatch.actual == {"sha256": dhrithi.artifact_digest("contract_bundle", mutated)}


# ── DHR-PROVENANCE-AC03 ─────────────────────────────────────────────────────────────────────────


@pytest.mark.tensegrity
def test_dhr_provenance_ac03_absent_bundle_is_missing_evidence_with_its_expected_identity(
    tmp_path: Path,
) -> None:
    _pkg("dhrithi")
    store, dir_a, _, _ = _two_releases(tmp_path)
    (dir_a / "bundle.json").unlink()
    result = verify_record(dir_a, store=store)
    assert result.status == "missing_evidence"
    missing = next(f for f in result.findings if f.code == "artifact_missing")
    assert missing.status == "missing_evidence"
    assert missing.expected == {
        "kind": "contract_bundle",
        "name": "bundle",
        "path": "bundle.json",
        "sha256": BUNDLE_A,
    }
    assert missing.actual is None
    # the decision path reports the same missing bundle, never a pass
    decision = verify_decision(_event(event_id="evt-after-loss"), store=store)
    assert decision.status == "missing_evidence"
    assert "artifact_missing" in [f.code for f in decision.findings]


@pytest.mark.tensegrity
def test_dhr_provenance_ac03_no_record_for_the_events_identity_is_missing_evidence(
    tmp_path: Path,
) -> None:
    _pkg("dhrithi")
    store = TensegrityStore.for_project(tmp_path)
    result = verify_decision(_event(), store=store)
    assert result.status == "missing_evidence"
    (finding,) = result.findings
    assert (finding.source, finding.code) == ("plexus", "release_not_found")
    assert finding.expected == {
        "bundle_sha256": BUNDLE_A,
        "deployment_id": "guide-canary-01",
        "release_id": "guide-r7",
    }


# ── verify: hostile inputs, statuses verbatim ───────────────────────────────────────────────────


@pytest.mark.tensegrity
def test_verify_record_from_a_different_working_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _pkg("dhrithi")
    _, dir_a, _, _ = _two_releases(tmp_path)
    copy_dir = tmp_path / "archive" / "release-a"
    shutil.copytree(dir_a, copy_dir)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)
    result = verify_record(copy_dir)
    assert result.status == "verified"
    assert result.manifest_id == f"record-{result.record_sha256}"
    cli = runner.invoke(
        app,
        ["tensegrity", "verify", str(dir_a / RECORD_FILE), "--project", str(tmp_path), "--json"],
    )
    assert cli.exit_code == 0, cli.output
    assert json.loads(cli.output)["dhrithi_status"] == "verified"
    rel = runner.invoke(
        app,
        [
            "tensegrity",
            "verify",
            "records/guide-r7/guide-canary-01/run-a",
            "--project",
            str(tmp_path),
            "--json",
        ],
    )
    assert rel.exit_code == 0, rel.output


@pytest.mark.tensegrity
def test_a_tampered_record_is_a_seal_conflict(tmp_path: Path) -> None:
    _pkg("dhrithi")
    store, dir_a, _, _ = _two_releases(tmp_path)
    data = json.loads((dir_a / RECORD_FILE).read_text(encoding="utf-8"))
    data["gate"]["verdict"] = "PASS"
    (dir_a / RECORD_FILE).write_text(json.dumps(data), encoding="utf-8")
    result = verify_record(dir_a, store=store)
    assert result.record_seal == "integrity_conflict"
    assert result.status == "integrity_conflict"
    assert "digest_mismatch" in [f.code for f in result.findings]  # record.json is in the manifest
    cli = runner.invoke(app, ["tensegrity", "verify", str(dir_a), "--project", str(tmp_path)])
    assert cli.exit_code == 1


@pytest.mark.tensegrity
def test_a_record_resealed_after_tampering_disagrees_with_the_index(tmp_path: Path) -> None:
    _pkg("dhrithi")
    store, dir_a, _, _ = _two_releases(tmp_path)
    record = store.read_record(dir_a)
    forged = record.model_copy(
        update={"gate": record.gate.model_copy(update={"verdict": "PASS"})}
    ).sealed()
    (dir_a / RECORD_FILE).write_text(forged.model_dump_json(), encoding="utf-8")
    result = verify_record(dir_a, store=store)
    assert result.record_seal == "integrity_conflict"
    assert "index_mismatch" in [f.code for f in result.findings if f.source == "plexus"]


@pytest.mark.tensegrity
def test_missing_or_unreadable_parts_are_statuses_not_exceptions(tmp_path: Path) -> None:
    _pkg("dhrithi")
    store, dir_a, dir_b, _ = _two_releases(tmp_path)
    (dir_a / DHRITHI_MANIFEST_FILE).unlink()
    result = verify_record(dir_a, store=store)
    assert result.dhrithi_status == "missing_evidence"
    assert result.status == "missing_evidence"
    assert "manifest_missing" in [f.code for f in result.findings]
    (dir_b / DHRITHI_MANIFEST_FILE).write_text('{"a": 1, "a": 2}', encoding="utf-8")
    result = verify_record(dir_b, store=store)
    assert result.dhrithi_status == "invalid_evidence"
    assert result.findings[0].source == "dhrithi"
    (dir_b / RECORD_FILE).unlink()
    result = verify_record(dir_b, store=store)
    assert result.record_seal == "missing_evidence"


@pytest.mark.tensegrity
def test_verify_record_refuses_a_target_that_does_not_exist(tmp_path: Path) -> None:
    _pkg("dhrithi")
    with pytest.raises(InvalidInputError):
        verify_record(tmp_path / "nowhere", store=TensegrityStore.for_project(tmp_path))


@pytest.mark.tensegrity
def test_a_malformed_decision_is_invalid_evidence_with_dhrithis_issues(tmp_path: Path) -> None:
    _pkg("dhrithi")
    store, _, _, _ = _two_releases(tmp_path)
    result = verify_decision({"schema": "dhrithi.decision/1", "producer": "p"}, store=store)
    assert result.status == "invalid_evidence"
    assert result.findings
    assert {f.source for f in result.findings} == {"dhrithi"}
    assert "missing_field" in [f.code for f in result.findings]


@pytest.mark.tensegrity
def test_verifier_digest_only_receipt_join_is_checked_through_coverage(tmp_path: Path) -> None:
    """Dhrithi 0.1.1's verifier joins a receipt to a bundle by digest only (its open question 20): a receipt for
    another release naming A's digest still verifies there. Plexus takes release and subject agreement from
    ``assess_coverage`` instead, and reports it as Dhrithi's own ``identity_mismatch``."""
    _pkg("dhrithi")
    store = TensegrityStore.for_project(tmp_path)
    wrong_release = _receipt(BUNDLE_A, "guide-r8", "guide-canary-01")
    record_dir = _write_release(
        store,
        _read("dhrithi/requirements.json"),
        "guide-r7",
        "guide-canary-01",
        "run-oq20",
        receipt=wrong_release,
    )
    assert verify_record(record_dir, store=store).dhrithi_status == "verified"
    assert store.read_record(record_dir).authority.status == "identity_mismatch"
    result = verify_decision(_event(event_id="evt-oq20"), store=store)
    assert result.status == "integrity_conflict"
    finding = next(f for f in result.findings if f.code == "identity_mismatch")
    assert finding.source == "dhrithi"
    assert finding.expected == {"field": "release_id", "value": "guide-r7"}
    assert finding.actual == {"value": "guide-r8"}


@pytest.mark.tensegrity
def test_verify_decision_reads_an_unsafe_index_path_as_invalid_evidence(tmp_path: Path) -> None:
    _pkg("dhrithi")
    store, _, _, _ = _two_releases(tmp_path)
    index_path = store.root / "index.json"
    index = json.loads(index_path.read_text(encoding="utf-8"))
    for entry in index["entries"]:
        entry["record_path"] = "../../../outside"
    index_path.write_text(json.dumps(index), encoding="utf-8")
    result = verify_decision(_event(), store=store)
    assert result.status == "invalid_evidence"
    assert [f.code for f in result.findings] == ["unsafe_record_path"]


@pytest.mark.tensegrity
def test_verify_status_values_are_dhrithis(tmp_path: Path) -> None:
    dhrithi = _pkg("dhrithi")
    _, dir_a, _, _ = _two_releases(tmp_path)
    direct = dhrithi.verify(dir_a / DHRITHI_MANIFEST_FILE)
    ours = verify_manifest(dir_a)
    assert ours.status == str(direct.status)
    assert ours.manifest_id == direct.manifest_id
    assert [f.code for f in ours.findings] == direct.codes()
    (dir_a / "receipt.json").unlink()
    direct = dhrithi.verify(dir_a / DHRITHI_MANIFEST_FILE)
    ours = verify_manifest(dir_a)
    assert (ours.status, [f.code for f in ours.findings]) == (str(direct.status), direct.codes())
    assert copy.deepcopy(ours.findings[0].expected) == dict(direct.findings[0].expected)


# ── verify --decision: every matching record, findings once, paths as given ──────────────────────


def _two_records_of_one_release(tmp_path: Path) -> tuple[TensegrityStore, Path, Path]:
    """guide-r7 at guide-canary-01 recorded twice (run-recovered, then run-late), with run-recovered's bundle limit
    raised from 3 to 4 afterwards: the older record is bad, the newer one is clean."""
    store = TensegrityStore.for_project(tmp_path)
    requirements = _read("dhrithi/requirements.json")
    recovered = _write_release(store, requirements, "guide-r7", "guide-canary-01", "run-recovered")
    late = _write_release(store, requirements, "guide-r7", "guide-canary-01", "run-late")
    bundle = json.loads((recovered / "bundle.json").read_text(encoding="utf-8"))
    bundle["rules"][0]["limit_inclusive"] = 4
    (recovered / "bundle.json").write_bytes(_encode(bundle))
    return store, recovered, late


def _finding_keys(findings: list[dict[str, Any]]) -> list[tuple[Any, ...]]:
    return [(f["code"], f["artifact"], f["run_id"]) for f in findings]


@pytest.mark.tensegrity
def test_verify_decision_checks_every_record_of_the_bundle_and_deployment(tmp_path: Path) -> None:
    _pkg("dhrithi")
    _store, recovered, _late = _two_records_of_one_release(tmp_path)
    event_file = tmp_path / "decision.json"
    event_file.write_text(json.dumps(_event()), encoding="utf-8")
    # the directory form already says the older record is bad
    direct = runner.invoke(
        app, ["tensegrity", "verify", str(recovered), "--project", str(tmp_path), "--json"]
    )
    assert direct.exit_code == 1, direct.output
    assert json.loads(direct.output)["status"] == "integrity_conflict"

    cli = runner.invoke(
        app,
        [
            "tensegrity",
            "verify",
            "--decision",
            str(event_file),
            "--project",
            str(tmp_path),
            "--json",
        ],
    )
    assert cli.exit_code == 1, cli.output
    data = json.loads(cli.output)
    assert data["status"] == "integrity_conflict"
    assert data["dhrithi_status"] == "integrity_conflict"
    assert [(r["run_id"], r["status"]) for r in data["records"]] == [
        ("run-late", "verified"),
        ("run-recovered", "integrity_conflict"),
    ]
    assert all(r["release_id"] == "guide-r7" for r in data["records"])
    # the top-level record is the one that decides the status
    assert data["record_sha256"] == data["records"][1]["record_sha256"]
    assert data["findings"], data
    assert {f["run_id"] for f in data["findings"]} == {"run-recovered"}

    human = runner.invoke(
        app, ["tensegrity", "verify", "--decision", str(event_file), "--project", str(tmp_path)]
    )
    assert human.exit_code == 1
    assert "run-late" in human.output and "run-recovered" in human.output


@pytest.mark.tensegrity
def test_verify_decision_run_id_restricts_the_check_to_one_record(tmp_path: Path) -> None:
    _pkg("dhrithi")
    _two_records_of_one_release(tmp_path)
    event_file = tmp_path / "decision.json"
    event_file.write_text(json.dumps(_event()), encoding="utf-8")
    base = ["tensegrity", "verify", "--decision", str(event_file), "--project", str(tmp_path)]
    late = runner.invoke(app, [*base, "--run-id", "run-late", "--json"])
    assert late.exit_code == 0, late.output
    assert [r["run_id"] for r in json.loads(late.output)["records"]] == ["run-late"]
    bad = runner.invoke(app, [*base, "--run-id", "run-recovered", "--json"])
    assert bad.exit_code == 1
    assert json.loads(bad.output)["status"] == "integrity_conflict"
    none = runner.invoke(app, [*base, "--run-id", "run-nope", "--json"])
    assert none.exit_code == 1
    data = json.loads(none.output)
    assert data["status"] == "missing_evidence"
    assert [f["code"] for f in data["findings"]] == ["release_not_found"]
    assert data["findings"][0]["expected"]["run_id"] == "run-nope"
    # --run-id belongs to --decision only
    usage = runner.invoke(
        app,
        ["tensegrity", "verify", "records/x", "--run-id", "run-late", "--project", str(tmp_path)],
    )
    assert usage.exit_code == 2


@pytest.mark.tensegrity
def test_one_matching_record_lists_one_run_and_keeps_the_top_level_fields(tmp_path: Path) -> None:
    _pkg("dhrithi")
    store, dir_a, _, _ = _two_releases(tmp_path)
    result = verify_decision(_event(), store=store)
    assert result.status == "verified"
    (only,) = result.records
    assert (only.run_id, only.status, only.record_seal) == ("run-a", "verified", "verified")
    assert only.record_sha256 == result.record_sha256 == store.read_record(dir_a).record_sha256
    assert result.manifest_id == only.manifest_id == f"record-{result.record_sha256}"
    assert verify_record(dir_a, store=store).records == []


@pytest.mark.tensegrity
def test_verify_decision_reports_each_finding_once_and_sources_the_coverage_check(
    tmp_path: Path,
) -> None:
    _pkg("dhrithi")
    store, recovered, _ = _two_records_of_one_release(tmp_path)
    result = verify_decision(_event(), store=store, run_id="run-recovered")
    keys = _finding_keys([f.model_dump() for f in result.findings])
    assert len(keys) == len(set(keys)), keys
    codes = [f.code for f in result.findings]
    assert {"receipt_bundle_mismatch", "bundle_missing"} <= set(codes)
    # the record check and Dhrithi's join report the same facts about the same event under the same names
    assert codes.count("receipt_bundle_mismatch") == 1, codes
    assert codes.count("bundle_missing") == 1, codes
    direct = verify_record(recovered, store=store)
    assert all(f.check == "record" for f in direct.findings)
    direct_keys = {(f.code, f.artifact) for f in direct.findings}
    for f in result.findings:
        # what the directory form shows is labelled as the record check; the rest says where it comes from
        if (f.code, f.artifact) in direct_keys:
            assert f.check == "record", f
        else:
            assert f.check in {"decision_join", "assess_coverage"}, f
    for f in (f for f in result.findings if f.code == "identity_mismatch"):
        assert (f.source, f.check) == ("dhrithi", "assess_coverage")
        assert "verify --decision" in f.message and "open question 20" in f.message


@pytest.mark.tensegrity
def test_verify_record_heading_prints_the_path_as_given(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _pkg("dhrithi")
    _two_releases(tmp_path)
    monkeypatch.chdir(tmp_path)
    given = ".ananke/tensegrity/records/guide-r7/guide-canary-01/run-a"
    result = runner.invoke(app, ["tensegrity", "verify", given], env={"COLUMNS": "200"})
    assert result.exit_code == 0, result.output
    heading = result.output.splitlines()[0]
    shown = str(Path(given))  # the path as given, with the platform's own separator
    assert heading.endswith(f"{shown}: verified"), heading
    assert str(tmp_path) not in result.output
