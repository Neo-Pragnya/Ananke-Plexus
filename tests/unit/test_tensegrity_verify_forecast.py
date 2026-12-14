"""``verify_record`` on a record made by ``record_release`` with a pinned SAMYA forecast (real samya and dhrithi).

The forecast is pinned as ``forecast.json`` (kind ``samya_result``) in the record directory and listed in the Dhrithi
manifest. A clean record verifies; changed forecast bytes are an ``integrity_conflict`` from both Dhrithi (the file
digest) and SAMYA (the result seal); a forecast that is sealed but not the one pinned is an ``integrity_conflict``
too; a missing forecast is ``missing_evidence``.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from tensegrity_record_support import DEPLOYMENT_ID, GUIDE, RELEASE_ID, candidate, pkg

from ananke.plexus.tensegrity import _optional
from ananke.plexus.tensegrity import models as m
from ananke.plexus.tensegrity.record import record_release
from ananke.plexus.tensegrity.samya_adapter import forecast
from ananke.plexus.tensegrity.store import TensegrityStore, verify_record

pytestmark = pytest.mark.tensegrity


@pytest.fixture(autouse=True)
def _enabled(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(_optional.DISABLE_ENV, raising=False)
    pkg("samya")
    pkg("dhrithi")


def _record(root: Path) -> tuple[Path, m.ArtifactPin, m.RecordOutcome]:
    case = root / "case.json"
    case.write_text(json.dumps(candidate("recovered")), encoding="utf-8")
    request = m.RecordRequest(
        release_id=RELEASE_ID,
        deployment_id=DEPLOYMENT_ID,
        requirement_id="GUIDE-17",
        run_id="run-a",
        requirements=str(GUIDE / "dhrithi" / "requirements.json"),
        receipt=str(GUIDE / "wire" / "receipt.json"),
        decisions=[str(GUIDE / "wire" / "decision.json")],
        model=str(GUIDE / "samya" / "model.json"),
        scenario=str(GUIDE / "samya" / "scenario-r7.json"),
        trace=str(GUIDE / "traces" / "recovered.json"),
        case=str(case),
    )
    out = record_release(request, project=root)
    (pin,) = [a for a in out.record.artifacts if a.kind == "samya_result"]
    assert (pin.name, pin.path) == ("forecast", "forecast.json")
    assert pin.sha256 == out.record.feasibility.result_sha256
    return root / out.record_dir, pin, out


def test_a_clean_record_with_a_pinned_forecast_verifies(tmp_path: Path) -> None:
    record_dir, _, out = _record(tmp_path)
    assert out.record.feasibility.seal_verified is True
    result = verify_record(record_dir, store=TensegrityStore.for_project(tmp_path))
    assert (result.status, result.record_seal, result.dhrithi_status, result.samya_status) == (
        "verified",
        "verified",
        "verified",
        "verified",
    )
    assert result.findings == []


def test_changed_forecast_bytes_are_an_integrity_conflict(tmp_path: Path) -> None:
    record_dir, pin, _ = _record(tmp_path)
    path = record_dir / pin.path
    text = path.read_text(encoding="utf-8")
    changed = text.replace('"recovered": 15', '"recovered": 16', 1)
    assert changed != text
    path.write_text(changed, encoding="utf-8")
    result = verify_record(record_dir, store=TensegrityStore.for_project(tmp_path))
    assert result.status == "integrity_conflict"
    assert (result.dhrithi_status, result.samya_status) == (
        "integrity_conflict",
        "integrity_conflict",
    )
    codes = {(f.source, f.code, f.artifact) for f in result.findings}
    assert ("dhrithi", "digest_mismatch", "forecast") in codes
    assert ("samya", "validation.result_digest_mismatch", "forecast") in codes


def test_a_validly_sealed_forecast_that_is_not_the_pinned_one_is_an_integrity_conflict(
    tmp_path: Path,
) -> None:
    record_dir, pin, _ = _record(tmp_path)
    other = TensegrityStore.for_project(tmp_path)
    r6 = forecast(
        json.loads((GUIDE / "samya" / "model.json").read_text(encoding="utf-8")),
        json.loads((GUIDE / "samya" / "scenario-r6.json").read_text(encoding="utf-8")),
        store=other,
    )
    assert r6.result_sha256 and r6.result_sha256 != pin.sha256
    document = other.get_object(r6.result_sha256)
    assert document is not None
    (record_dir / pin.path).write_text(json.dumps(document), encoding="utf-8")
    result = verify_record(record_dir, store=other)
    assert (result.status, result.samya_status) == ("integrity_conflict", "integrity_conflict")
    (samya,) = [f for f in result.findings if f.source == "samya"]
    assert samya.code == "result_mismatch"
    assert samya.expected == {"result_sha256": pin.sha256}
    assert samya.actual == {"result_sha256": r6.result_sha256}


def test_a_missing_forecast_is_missing_evidence(tmp_path: Path) -> None:
    record_dir, pin, _ = _record(tmp_path)
    store = TensegrityStore.for_project(tmp_path)
    (record_dir / pin.path).unlink()
    store.object_path(pin.sha256).unlink()
    result = verify_record(record_dir, store=store)
    assert result.status == "missing_evidence"
    assert (result.dhrithi_status, result.samya_status) == ("missing_evidence", None)
    (finding,) = result.findings
    assert (finding.source, finding.code, finding.artifact) == (
        "dhrithi",
        "artifact_missing",
        "forecast",
    )


# ── a pinned forecast that cannot be seal-checked (samya missing or disabled) ──────────────────


def test_a_pinned_forecast_without_samya_is_missing_evidence_not_verified(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    record_dir, pin, _ = _record(tmp_path)
    monkeypatch.setenv(_optional.DISABLE_ENV, "samya")
    result = verify_record(record_dir, store=TensegrityStore.for_project(tmp_path))
    assert (result.status, result.record_seal, result.dhrithi_status, result.samya_status) == (
        "missing_evidence",
        "verified",
        "verified",
        "missing_evidence",
    )
    (finding,) = result.findings
    assert (finding.source, finding.status, finding.code, finding.artifact) == (
        "plexus",
        "missing_evidence",
        "extra_missing",
        pin.name,
    )
    assert finding.expected == {
        "extra": "samya",
        "hint": 'pip install "ananke-plexus[samya]"',
        "result_sha256": pin.sha256,
    }


def test_cli_verify_without_samya_exits_1_on_a_pinned_forecast(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from typer.testing import CliRunner

    from ananke.plexus.cli.app import app

    record_dir, _, _ = _record(tmp_path)
    monkeypatch.setenv(_optional.DISABLE_ENV, "samya")
    result = CliRunner().invoke(
        app, ["tensegrity", "verify", str(record_dir), "--project", str(tmp_path), "--json"]
    )
    assert result.exit_code == 1, result.output
    data = json.loads(result.output)
    assert (data["status"], data["samya_status"]) == ("missing_evidence", "missing_evidence")
    assert [f["code"] for f in data["findings"]] == ["extra_missing"]


def test_a_record_without_a_forecast_still_verifies_without_samya(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    request = m.RecordRequest(
        release_id=RELEASE_ID,
        deployment_id=DEPLOYMENT_ID,
        requirement_id="GUIDE-17",
        run_id="run-no-forecast",
        requirements=str(GUIDE / "dhrithi" / "requirements.json"),
        receipt=str(GUIDE / "wire" / "receipt.json"),
    )
    out = record_release(request, project=tmp_path)
    assert not [a for a in out.record.artifacts if a.kind == "samya_result"]
    monkeypatch.setenv(_optional.DISABLE_ENV, "samya")
    result = verify_record(tmp_path / out.record_dir, store=TensegrityStore.for_project(tmp_path))
    assert (result.status, result.samya_status, result.findings) == ("verified", None, [])
