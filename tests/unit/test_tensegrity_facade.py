"""The app-facade run kind ``tensegrity.record`` (DHR-BIND-AC03 and the idempotent submit the facade gives every kind).

``record_release`` itself is covered in ``test_tensegrity_record.py``; here a stand-in with the same signature
counts executions, so a second execution would be visible.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from tensegrity_record_support import DEPLOYMENT_ID, RELEASE_ID, authority_supported, metrics_for

from ananke.plexus.app import AppFacade
from ananke.plexus.tensegrity import _optional
from ananke.plexus.tensegrity import models as m
from ananke.plexus.tensegrity import record as rec

PARAMS: dict[str, Any] = {
    "release_id": RELEASE_ID,
    "deployment_id": DEPLOYMENT_ID,
    "requirement_id": "GUIDE-17",
    "requirements": "inputs/requirements.json",
    "receipt": "inputs/receipt.json",
    "decisions": ["inputs/decision.json"],
}


@pytest.fixture
def calls(monkeypatch: pytest.MonkeyPatch) -> list[m.RecordRequest]:
    seen: list[m.RecordRequest] = []

    def fake(request: m.RecordRequest, *, project: Path) -> m.RecordOutcome:
        seen.append(request)
        record = m.ReleaseRecord(
            release_id=request.release_id,
            deployment_id=request.deployment_id,
            run_id=request.run_id or "",
            requirement=m.RequirementRef(id=request.requirement_id),
            packages=[],
            authority=authority_supported(),
            feasibility=m.FeasibilityVerdict(availability="not_requested"),
            outcome=m.OutcomeVerdict(
                availability="recorded",
                status="pass",
                evidence_class="executed_fixture",
                metrics=metrics_for("recovered"),
            ),
            gate=m.GateOutcome(verdict="PASS", availability="recorded", status="pass"),
        ).sealed()
        folder = (
            f".ananke/tensegrity/records/{record.release_id}/{record.deployment_id}/{record.run_id}"
        )
        return m.RecordOutcome(
            record=record, record_dir=folder, manifest_path=folder + "/dhrithi-manifest.json"
        )

    monkeypatch.setattr(rec, "record_release", fake)
    return seen


def _events(app: AppFacade, run_id: str) -> list[str]:
    return [e["type"] for e in app.stream_events(run_id)["events"]]


def test_the_facade_offers_the_tensegrity_record_kind(tmp_path: Path) -> None:
    assert "tensegrity.record" in AppFacade(tmp_path).capabilities()["run_kinds"]


def test_dhr_bind_ac03_a_record_read_twice_by_run_id_executes_once(
    tmp_path: Path, calls: list[m.RecordRequest]
) -> None:
    """DHR-BIND-AC03: a read-only result retrieved twice by run id returns the same result, executed once."""
    app = AppFacade(tmp_path)
    run = app.submit_run(app.prepare_run("tensegrity.record", PARAMS), "record-guide-r7")
    run_id = run["run_id"]
    assert run["state"] == "succeeded" and run["complete"] is True
    first, second = app.get_run(run_id), app.get_run(run_id)
    assert first == second
    data = app.read_artifact(run_id, "release-record.json")
    assert app.read_artifact(run_id, "release-record.json") == data
    record = m.ReleaseRecord.model_validate_json(data)
    assert record.seal_ok() and record.run_id == run_id, "the record's run id is the facade run id"
    # submitting the same request with the same key returns the same run, without executing again
    again = app.submit_run(app.prepare_run("tensegrity.record", PARAMS), "record-guide-r7")
    assert again["run_id"] == run_id and again == app.get_run(run_id)
    assert len(calls) == 1
    assert _events(app, run_id).count("run.running") == 1
    assert _events(app, run_id) == [
        "run.queued",
        "run.running",
        "artifact.registered",
        "run.succeeded",
    ]
    ref = app.list_artifacts(run_id)[0]
    assert ref["producer"] == "ananke.tensegrity.record"
    assert f"record:{record.record_sha256}" in ref["input_refs"]


def test_relative_paths_are_read_from_the_workspace(
    tmp_path: Path, calls: list[m.RecordRequest]
) -> None:
    app = AppFacade(tmp_path)
    app.submit_run(app.prepare_run("tensegrity.record", PARAMS), "k")
    (request,) = calls
    assert request.receipt == str(app.workspace / "inputs/receipt.json")
    assert request.decisions == [str(app.workspace / "inputs/decision.json")]


def test_a_different_request_under_the_same_key_is_refused(
    tmp_path: Path, calls: list[m.RecordRequest]
) -> None:
    from ananke.plexus.app import AppError

    app = AppFacade(tmp_path)
    app.submit_run(app.prepare_run("tensegrity.record", PARAMS), "k")
    with pytest.raises(AppError) as info:
        app.submit_run(
            app.prepare_run("tensegrity.record", PARAMS | {"release_id": "guide-r8"}), "k"
        )
    assert info.value.code == "IDEMPOTENCY_CONFLICT" and len(calls) == 1


def test_invalid_parameters_fail_the_run_with_a_typed_warning(tmp_path: Path) -> None:
    app = AppFacade(tmp_path)
    run = app.submit_run(app.prepare_run("tensegrity.record", {"release_id": "x"}), "bad")
    assert run["state"] == "failed"
    assert run["warnings"][0]["code"] == "INVALID_REQUEST"


def test_without_dhrithi_the_run_fails_with_extra_not_installed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(_optional.DISABLE_ENV, "dhrithi")
    app = AppFacade(tmp_path)
    run = app.submit_run(app.prepare_run("tensegrity.record", PARAMS), "no-dhrithi")
    assert run["state"] == "failed"
    warning = run["warnings"][0]
    assert (
        warning["code"] == "EXTRA_NOT_INSTALLED" and "ananke-plexus[dhrithi]" in warning["message"]
    )
    assert json.loads(json.dumps(run))["artifact_refs"] == []
