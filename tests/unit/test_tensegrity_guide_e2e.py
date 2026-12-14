"""The guide scenario end to end on the real path: real samya and dhrithi, WP-A's adapter, store and evaluators,
WP-B's forecast, record, gate, pins and replay, the CLI and the app facade.

Nothing is faked here. While WP-A's functions still raise ``NotImplementedError`` the whole module skips with a
reason naming them; it runs as soon as the WP-A and WP-B branches meet. Expected values come from ``expected.json``
(real package output on the synthetic guide fixtures).
"""

from __future__ import annotations

import json
import shutil
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from tensegrity_record_support import (
    DEPLOYMENT_ID,
    GUIDE,
    RELEASE_ID,
    candidate,
    expected,
    native_score,
    pkg,
    read,
    trace,
)
from typer.testing import CliRunner

from ananke.plexus.tensegrity import _optional
from ananke.plexus.tensegrity import models as m

pytestmark = pytest.mark.tensegrity


def _wp_a_missing() -> list[str]:
    """WP-A functions this test needs that still raise NotImplementedError."""
    from ananke.plexus.evals.context import EvaluationContext
    from ananke.plexus.evals.models.case import EvalCase
    from ananke.plexus.tensegrity import dhrithi_adapter, evaluators, store

    probes: dict[str, Callable[[], object]] = {
        "dhrithi_adapter.compile_bundle": lambda: dhrithi_adapter.compile_bundle(
            read("dhrithi/requirements.json"), RELEASE_ID
        ),
        "dhrithi_adapter.sanitize_case": lambda: dhrithi_adapter.sanitize_case(
            candidate("recovered")
        ),
        "dhrithi_adapter.verify_manifest": lambda: dhrithi_adapter.verify_manifest(
            Path("/nonexistent")
        ),
        "evaluators.metric_verdict": lambda: evaluators.metric_verdict(
            native_score("recovered"), metric_id="outcome.x", mandatory=True
        ),
        "evaluators.CausalRecoveryEvaluator": lambda: evaluators.CausalRecoveryEvaluator().evaluate(
            case=EvalCase(id="x", input=None),
            trace=trace("recovered"),
            context=EvaluationContext(project_root=Path(".")),
        ),
        "store.TensegrityStore.object_path": lambda: store.TensegrityStore(Path(".")).object_path(
            "0" * 64
        ),
        "store.verify_record": lambda: store.verify_record(Path("/nonexistent")),
    }
    missing = []
    for name, probe in probes.items():
        try:
            probe()
        except NotImplementedError:
            missing.append(name)
        except Exception:  # noqa: S110 - any other outcome means the function is implemented
            pass
    return missing


@pytest.fixture(scope="module", autouse=True)
def _real_path() -> None:
    pkg("samya")
    pkg("dhrithi")
    import os

    saved = os.environ.pop(_optional.DISABLE_ENV, None)
    try:
        missing = _wp_a_missing()
    finally:
        if saved is not None:
            os.environ[_optional.DISABLE_ENV] = saved
    if missing:
        pytest.skip(
            "needs WP-A (Dhrithi adapter, store, evaluators); still NotImplementedError: "
            + ", ".join(missing)
        )


@pytest.fixture(autouse=True)
def _enabled(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(_optional.DISABLE_ENV, raising=False)


# guide case or perturbation → (lab candidate, trace, model, scenario)
SCENARIOS: dict[str, tuple[str, str, str, str]] = {
    "recovered": ("recovered", "recovered", "model", "scenario-r7"),
    "late": ("late", "late", "model", "scenario-r7"),
    "stale": ("stale", "stale", "model", "scenario-r6"),
    "unrecovered": ("unrecovered", "unrecovered", "model", "scenario-r7"),
    "headroom6": ("recovered", "recovered", "model-headroom6", "scenario-r7"),
    "trace-r6": ("recovered-trace-r6", "recovered-trace-r6", "model", "scenario-r7"),
    "incomplete": ("recovered-incomplete", "recovered-incomplete", "model", "scenario-r7"),
}


def _request(project: Path, label: str, **kw: Any) -> m.RecordRequest:
    case, trace_name, model, scenario = SCENARIOS[label]
    case_path = project / "inputs" / f"{label}-candidate.json"
    case_path.parent.mkdir(parents=True, exist_ok=True)
    case_path.write_text(json.dumps(candidate(case)), encoding="utf-8")
    base: dict[str, Any] = {
        "release_id": RELEASE_ID,
        "deployment_id": DEPLOYMENT_ID,
        "requirement_id": "GUIDE-17",
        "run_id": f"run-{label}",
        "requirements": str(GUIDE / "dhrithi" / "requirements.json"),
        "receipt": str(GUIDE / "wire" / "receipt.json"),
        "decisions": [str(GUIDE / "wire" / "decision.json")],
        "model": str(GUIDE / "samya" / f"{model}.json"),
        "scenario": str(GUIDE / "samya" / f"{scenario}.json"),
        "trace": str(GUIDE / "traces" / f"{trace_name}.json"),
        "case": str(case_path),
    }
    return m.RecordRequest(**(base | kw))


def _record(project: Path, label: str, **kw: Any) -> m.RecordOutcome:
    from ananke.plexus.tensegrity.record import record_release

    return record_release(_request(project, label, **kw), project=project)


def _digest(model: Any) -> str:
    return m.canonical_sha256(model.model_dump(mode="json"))


def test_guide_scenario_records_three_verdicts_per_case(tmp_path: Path) -> None:
    """INT-GUIDE-AC01..AC04 and INT-PROMISE-AC01..AC03 on the real path."""
    want = expected()
    records = {label: _record(tmp_path, label).record for label in SCENARIOS}
    gates = {label: r.gate.verdict for label, r in records.items()}
    assert gates == {
        "recovered": "PASS",
        "late": "BLOCK",
        "stale": "BLOCK",
        "unrecovered": "BLOCK",
        "headroom6": "PASS",
        "trace-r6": "BLOCK",
        "incomplete": "REVIEW",
    }
    for label, record in records.items():
        assert record.seal_ok()
        assert record.authority.status == "supported"
        assert record.authority.bundle_sha256 == want["authority"]["bundle_sha256"]
        assert record.authority.exercised == 1
        case = SCENARIOS[label][0]
        assert record.outcome.case_input_sha256 == want["cases"][case]["case_input_sha256"]
        oracle = next(
            mv for mv in record.outcome.metrics if mv.metric_id == "outcome.domain_oracle"
        )
        assert oracle.reasons == want["cases"][case]["domain_oracle"]["reasons"]
        native = next(
            mv for mv in record.outcome.metrics if mv.metric_id == "outcome.failure_recognition"
        )
        assert native.source_status == want["cases"][case]["native_failure_recognition"]
    # INT-PROMISE-AC02: the stale mirror recovers zero, decided by the closed mask
    stale = records["stale"].feasibility
    assert (stale.recovered, stale.unmet, stale.decided_by) == (0, 30, "ineligible")
    # INT-GUIDE-AC03: only the shared headroom changed → the forecast moves, the observed verdicts do not
    base, headroom = records["recovered"], records["headroom6"]
    assert (headroom.feasibility.recovered, headroom.feasibility.unmet) == (6, 24)
    assert _digest(base.outcome) == _digest(headroom.outcome)
    # only the trace revision changed → the outcome moves, the forecast does not
    r6 = records["trace-r6"]
    assert base.feasibility.result_sha256 == r6.feasibility.result_sha256
    assert _digest(base.outcome) != _digest(r6.outcome)
    # INT-PROMISE-AC03 / INT-GUIDE-AC04: incomplete keeps the forecast and is inconclusive
    inc = records["incomplete"]
    assert inc.feasibility.result_sha256 == base.feasibility.result_sha256
    assert inc.outcome.status == "inconclusive" and inc.outcome.trace_complete is False
    assert inc.gate.missing == ["outcome.domain_oracle"]


def test_without_samya_the_record_has_feasibility_extra_missing_and_the_same_gate(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with_samya = _record(tmp_path, "recovered").record
    monkeypatch.setenv(_optional.DISABLE_ENV, "samya")
    without = _record(tmp_path, "recovered", run_id="run-recovered-without-samya").record
    assert without.feasibility.availability == "extra_missing"
    assert without.feasibility.route_mask == {"mirror": True}
    assert _digest(without.gate) == _digest(with_samya.gate)
    assert _digest(without.outcome) == _digest(with_samya.outcome)


def test_records_verify_and_hostile_edits_are_caught(tmp_path: Path) -> None:
    from ananke.plexus.tensegrity.store import verify_record

    out = _record(tmp_path, "recovered")
    folder = tmp_path / out.record_dir
    assert (tmp_path / out.manifest_path).is_file()
    clean = verify_record(folder)
    assert clean.status == "verified" and clean.samya_status == "verified"

    tampered = tmp_path / "tampered"
    shutil.copytree(folder, tampered)
    forecast = json.loads((tampered / "forecast.json").read_text(encoding="utf-8"))
    forecast["recovered"] = 30
    (tampered / "forecast.json").write_text(json.dumps(forecast), encoding="utf-8")
    assert verify_record(tampered).status == "integrity_conflict"

    gone = tmp_path / "gone"
    shutil.copytree(folder, gone)
    (gone / "trace.json").unlink()
    assert verify_record(gone).status == "missing_evidence"


def test_run_evidence_pins_the_packages_and_the_latest_record(tmp_path: Path) -> None:
    from ananke.plexus.evidence.bundle import create_evidence_bundle
    from ananke.plexus.tensegrity.evidence import PINS_FILE

    record = _record(tmp_path, "recovered").record
    bundle = create_evidence_bundle(tmp_path, {"lint": "pass"})
    manifest = json.loads((bundle / "manifest.json").read_text(encoding="utf-8"))
    assert PINS_FILE in manifest["files"]
    pins = m.TensegrityPins.model_validate_json((bundle / PINS_FILE).read_text(encoding="utf-8"))
    assert [p.name for p in pins.packages] == ["samya", "dhrithi"]
    assert all(p.installed and p.in_range and p.files_sha256 for p in pins.packages)
    assert [r.record_sha256 for r in pins.records] == [record.record_sha256]


def test_paired_replay_on_the_real_path(tmp_path: Path) -> None:
    from ananke.plexus.tensegrity.replay import paired_replay
    from ananke.plexus.tensegrity.store import TensegrityStore

    result = paired_replay(
        candidate("stale"),
        trace("stale"),
        trace("recovered"),
        baseline_events=read("lab/cases/stale.json")["events"],
        fixed_events=read("lab/cases/recovered.json")["events"],
        model=read("samya/model.json"),
        baseline_scenario=read("samya/scenario-r7.json"),
        fixed_scenario=read("samya/scenario-r6.json"),
        store=TensegrityStore.for_project(tmp_path),
    )
    assert result.case_input_sha256 == expected()["cases"]["stale"]["case_input_sha256"]
    assert (result.baseline.outcome.status, result.fixed.outcome.status) == ("fail", "pass")
    c = result.forecast_comparison
    assert c is not None and c.same_model and c.deltas == {"recovered": -15, "unmet": 15}


def test_cli_record_and_forecast(tmp_path: Path) -> None:
    from ananke.plexus.cli.app import app

    runner = CliRunner()
    base = [
        "tensegrity",
        "record",
        "--release-id",
        RELEASE_ID,
        "--deployment-id",
        DEPLOYMENT_ID,
        "--requirement-id",
        "GUIDE-17",
        "--requirements",
        str(GUIDE / "dhrithi" / "requirements.json"),
        "--receipt",
        str(GUIDE / "wire" / "receipt.json"),
        "--decision",
        str(GUIDE / "wire" / "decision.json"),
        "--model",
        str(GUIDE / "samya" / "model.json"),
        "--scenario",
        str(GUIDE / "samya" / "scenario-r7.json"),
        "--project",
        str(tmp_path),
        "--json",
    ]
    case = tmp_path / "late-candidate.json"
    case.write_text(json.dumps(candidate("late")), encoding="utf-8")
    passed = runner.invoke(
        app, [*base, "--trace", str(GUIDE / "traces" / "recovered.json"), "--run-id", "r1"]
    )
    assert passed.exit_code == 0, passed.output
    blocked = runner.invoke(
        app,
        [
            *base,
            "--trace",
            str(GUIDE / "traces" / "late.json"),
            "--case",
            str(case),
            "--run-id",
            "r2",
        ],
    )
    assert blocked.exit_code == 1, blocked.output
    assert json.loads(blocked.stdout)["record"]["gate"]["verdict"] == "BLOCK"
    forecast = runner.invoke(
        app,
        [
            "tensegrity",
            "forecast",
            "--model",
            str(GUIDE / "samya" / "model.json"),
            "--scenario",
            str(GUIDE / "samya" / "scenario-r6.json"),
            "--project",
            str(tmp_path),
            "--json",
        ],
    )
    assert forecast.exit_code == 0, forecast.output
    assert json.loads(forecast.stdout)["recovered"] == 0


def test_facade_tensegrity_record_on_the_real_path(tmp_path: Path) -> None:
    from ananke.plexus.app import AppFacade

    inputs = tmp_path / "inputs"
    inputs.mkdir()
    for rel in ("dhrithi/requirements.json", "wire/receipt.json", "wire/decision.json"):
        shutil.copy(GUIDE / rel, inputs / Path(rel).name)
    shutil.copy(GUIDE / "traces" / "recovered.json", inputs / "trace.json")
    app = AppFacade(tmp_path)
    params = {
        "release_id": RELEASE_ID,
        "deployment_id": DEPLOYMENT_ID,
        "requirement_id": "GUIDE-17",
        "requirements": "inputs/requirements.json",
        "receipt": "inputs/receipt.json",
        "decisions": ["inputs/decision.json"],
        "trace": "inputs/trace.json",
    }
    run = app.submit_run(app.prepare_run("tensegrity.record", params), "guide")
    assert run["state"] == "succeeded", run["warnings"]
    first = app.read_artifact(run["run_id"], "release-record.json")
    assert app.read_artifact(run["run_id"], "release-record.json") == first
    record = m.ReleaseRecord.model_validate_json(first)
    assert record.seal_ok() and record.gate.verdict == "PASS"
    assert record.feasibility.availability == "not_requested"
