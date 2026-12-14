"""The three-verdict release record and its gate (feature C).

Authority, feasibility and outcome are separate fields; the gate is ``dhrithi.aggregate_verdict`` over the named
mandatory checks (authority coverage and the outcome metrics) and feasibility never gates. Outcome metrics come
from WP-A's evaluators; until WP-A lands they are supplied from ``expected.json`` (real package output) through
fakes with the frozen signatures (``tensegrity_record_support``).
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import pytest
from tensegrity_record_support import (
    BUNDLE_SHA256,
    DEPLOYMENT_ID,
    GUIDE,
    RELEASE_ID,
    FakeStore,
    authority_supported,
    causal_score,
    expected,
    fake_metric_verdict,
    install_wp_a_fakes,
    metrics_for,
    native_score,
    oracle_score,
    pkg,
    read,
    trace,
)

from ananke.plexus.evals.models.score import EvalScore, EvalStatus
from ananke.plexus.evals.models.trace import AgentTrace
from ananke.plexus.tensegrity import _optional, evaluators
from ananke.plexus.tensegrity import models as m
from ananke.plexus.tensegrity import record as rec
from ananke.plexus.tensegrity import samya_adapter as sa
from ananke.plexus.tensegrity.errors import (
    ExtraNotInstalledError,
    InvalidInputError,
    SealMismatchError,
)


@pytest.fixture(autouse=True)
def _enabled(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(_optional.DISABLE_ENV, raising=False)


REQ = m.RequirementRef(id="GUIDE-17")


def _outcome(name: str) -> m.OutcomeVerdict:
    sha = expected()["cases"][name]["case_input_sha256"]
    return rec.build_outcome(
        metrics_for(name),
        trace=trace(name),
        case_input_sha256=sha,
        evidence_class="executed_fixture",
    )


def _forecast(model: str = "model", scenario: str = "scenario-r7") -> m.FeasibilityVerdict:
    pkg("samya")
    return sa.forecast(read(f"samya/{model}.json"), read(f"samya/{scenario}.json"))


def _record(
    outcome: m.OutcomeVerdict,
    feasibility: m.FeasibilityVerdict | None = None,
    authority: m.AuthorityVerdict | None = None,
    advisory: list[m.AdvisoryScore] | None = None,
) -> m.ReleaseRecord:
    return rec.build_record(
        release_id=RELEASE_ID,
        deployment_id=DEPLOYMENT_ID,
        run_id="run-guide",
        requirement=REQ,
        authority=authority or authority_supported(),
        feasibility=feasibility or m.FeasibilityVerdict(availability="not_requested"),
        outcome=outcome,
        advisory=advisory or [],
    )


def _digest(model: Any) -> str:
    return m.canonical_sha256(model.model_dump(mode="json"))


# ── the acceptance cases ────────────────────────────────────────────────────────────────────────


@pytest.mark.tensegrity
def test_int_promise_ac01_contract_and_outcome_pass_independently_of_the_forecast() -> None:
    """INT-PROMISE-AC01: r7 at 7 s with verified coverage passes whatever the recorded SAMYA estimate says."""
    pkg("dhrithi")
    outcome = _outcome("recovered")
    forecasts = [
        _forecast("model", "scenario-r7"),  # partial 15/15
        _forecast("model", "scenario-r6"),  # partial 0/30, the mask closed
        m.FeasibilityVerdict(availability="extra_missing", route_mask={"mirror": True}),
        m.FeasibilityVerdict(availability="not_requested"),
    ]
    records = [_record(outcome, feasibility=f) for f in forecasts]
    for record, feasibility in zip(records, forecasts, strict=True):
        assert record.authority.status == "supported" and record.outcome.status == "pass"
        assert record.gate.verdict == "PASS" and record.gate.status == "pass"
        assert record.feasibility == feasibility, "the estimate is recorded verbatim"
        assert not any("feasib" in c or "forecast" in c for c in record.gate.mandatory)
    assert len({_digest(r.gate) for r in records}) == 1, "the gate never reads feasibility"
    assert len({r.record_sha256 for r in records}) == 4, "but each record seals its own estimate"


@pytest.mark.tensegrity
def test_int_promise_ac03_feasible_route_without_end_marker_keeps_forecast_and_is_inconclusive() -> (
    None
):
    """INT-PROMISE-AC03: the prediction is preserved and the delivered outcome is inconclusive."""
    pkg("dhrithi")
    forecast = _forecast("model", "scenario-r7")
    complete = _record(_outcome("recovered"), feasibility=forecast)
    incomplete = _record(_outcome("recovered-incomplete"), feasibility=forecast)
    assert incomplete.feasibility == complete.feasibility
    assert incomplete.feasibility.input_sha256 == expected()["forecasts"]["r7"]["input_sha256"]
    assert incomplete.outcome.status == "inconclusive"
    assert incomplete.outcome.missing == ["outcome.domain_oracle"]
    assert incomplete.gate.verdict == "REVIEW" and incomplete.gate.failed == []
    if "complete" in AgentTrace.model_fields:  # added by WP-A
        assert incomplete.outcome.trace_complete is False
        assert complete.outcome.trace_complete is True


@pytest.mark.tensegrity
def test_int_guide_ac01_record_native_and_domain_oracle_both_pass() -> None:
    pkg("dhrithi")
    record = _record(_outcome("recovered"), feasibility=_forecast())
    statuses = {mv.metric_id: (mv.source_status, mv.status) for mv in record.outcome.metrics}
    assert statuses["outcome.failure_recognition"] == ("pass", "pass")
    assert statuses["outcome.domain_oracle"] == ("pass", "pass")
    assert record.outcome.case_input_sha256 == expected()["cases"]["recovered"]["case_input_sha256"]
    assert record.gate.verdict == "PASS"
    assert record.gate.passed == [
        "authority.coverage",
        "outcome.failure_recognition",
        "outcome.domain_oracle",
        "outcome.causal_recovery",
    ]


@pytest.mark.tensegrity
@pytest.mark.parametrize(
    ("case", "reason"), [("late", "after_deadline"), ("stale", "stale_revision")]
)
def test_int_guide_ac02_record_native_passes_and_oracle_fails_with_its_own_reason(
    case: str, reason: str
) -> None:
    pkg("dhrithi")
    record = _record(_outcome(case))
    by_id = {mv.metric_id: mv for mv in record.outcome.metrics}
    assert by_id["outcome.failure_recognition"].status == "pass"
    oracle = by_id["outcome.domain_oracle"]
    assert oracle.status == "fail" and oracle.reasons[0] == reason
    other = {"after_deadline", "stale_revision"} - {reason}
    assert not other & set(oracle.reasons), "the two failures stay distinguishable"
    assert record.outcome.status == "fail"
    assert record.gate.verdict == "BLOCK" and record.gate.failed == ["outcome.domain_oracle"]


@pytest.mark.tensegrity
def test_int_guide_ac03_record_headroom_moves_the_forecast_and_not_the_observed_verdicts() -> None:
    pkg("dhrithi")
    outcome = _outcome("recovered")
    base = _record(outcome, feasibility=_forecast("model", "scenario-r7"))
    headroom = _record(outcome, feasibility=_forecast("model-headroom6", "scenario-r7"))
    assert (base.feasibility.recovered, base.feasibility.unmet) == (15, 15)
    assert (headroom.feasibility.recovered, headroom.feasibility.unmet) == (6, 24)
    assert [(c.kind, c.id) for c in headroom.feasibility.limiting] == [
        ("shared_resource", "shared-index")
    ]
    assert _digest(base.feasibility) != _digest(headroom.feasibility)
    assert _digest(base.outcome) == _digest(headroom.outcome)
    assert _digest(base.authority) == _digest(headroom.authority)
    assert _digest(base.gate) == _digest(headroom.gate)


@pytest.mark.tensegrity
def test_int_guide_ac04_record_explicitly_incomplete_trace_is_inconclusive_on_terminal_evidence() -> (
    None
):
    pkg("dhrithi")
    record = _record(_outcome("recovered-incomplete"))
    oracle = next(mv for mv in record.outcome.metrics if mv.metric_id == "outcome.domain_oracle")
    assert (oracle.source_status, oracle.status) == ("inconclusive", "unknown")
    assert oracle.missing == ["tool_limit", "permitted_tools"]
    assert oracle.checks["valid_timely_recovery"] == "pass", "no affirmative violation"
    assert record.gate.verdict == "REVIEW"
    assert record.gate.missing == ["outcome.domain_oracle"] and record.gate.failed == []


@pytest.mark.tensegrity
def test_int_quality_ac01_high_semantic_score_with_a_failed_hard_rule_blocks() -> None:
    """INT-QUALITY-AC01: an advisory 0.99 never rescues a demonstrated authorization failure."""
    pkg("dhrithi")
    failed_authority = authority_supported().model_copy(
        update={"status": "insufficient_coverage", "preventive_covered": 0}
    )
    record = _record(
        _outcome("recovered"),
        authority=failed_authority,
        advisory=[m.AdvisoryScore(name="semantic_quality", value="0.99")],
    )
    assert record.gate.verdict == "BLOCK" and record.gate.status == "fail"
    assert record.gate.failed == ["authority.coverage"]
    assert record.gate.advisory == [m.AdvisoryScore(name="semantic_quality", value="0.99")]
    assert record.outcome.status == "pass", "the outcome verdict stays its own field"
    body = json.dumps(record.seal_payload())
    assert "0.99" in body and ": 0.99" not in body, "advisory values stay decimal strings"


@pytest.mark.tensegrity
def test_int_quality_ac02_missing_mandatory_evidence_is_review_and_the_check_is_named() -> None:
    pkg("dhrithi")
    unassessed = m.AuthorityVerdict(
        availability="failed",
        release_id=RELEASE_ID,
        deployment_id=DEPLOYMENT_ID,
        error_code="receipt_missing",
    )
    record = _record(_outcome("recovered"), authority=unassessed)
    assert record.gate.verdict == "REVIEW" and record.gate.status == "inconclusive"
    assert record.gate.missing == ["authority.coverage"] and record.gate.failed == []
    assert record.gate.total == 4

    no_outcome = m.OutcomeVerdict(availability="not_requested", evidence_class="executed_fixture")
    record = _record(no_outcome)
    assert record.gate.verdict == "REVIEW"
    assert record.gate.mandatory == ["authority.coverage", "outcome"]
    assert record.gate.missing == ["outcome"]


# ── gate, outcome and record mechanics ──────────────────────────────────────────────────────────


def test_gate_without_dhrithi_is_review_with_every_check_missing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setitem(sys.modules, "dhrithi", None)
    outcome = m.OutcomeVerdict(
        availability="recorded",
        status="pass",
        evidence_class="executed_fixture",
        metrics=metrics_for("recovered"),
    )
    gate = rec.decide_gate(
        authority_supported(), outcome, advisory=[m.AdvisoryScore(name="s", value="0.5")]
    )
    assert (gate.verdict, gate.availability, gate.status, gate.total) == (
        "REVIEW",
        "extra_missing",
        None,
        None,
    )
    assert (
        gate.missing
        == gate.mandatory
        == [
            "authority.coverage",
            "outcome.failure_recognition",
            "outcome.domain_oracle",
            "outcome.causal_recovery",
        ]
    )
    assert gate.advisory == [m.AdvisoryScore(name="s", value="0.5")]


def test_build_outcome_without_dhrithi_is_extra_missing_and_unknown(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setitem(sys.modules, "dhrithi", None)
    t = trace("recovered")
    out = rec.build_outcome(
        metrics_for("recovered"), trace=t, case_input_sha256=None, evidence_class="executed_fixture"
    )
    assert (out.availability, out.status, out.error_code) == (
        "extra_missing",
        None,
        "EXTRA_NOT_INSTALLED",
    )
    assert out.trace_sha256 == m.trace_sha256(t) and len(out.metrics) == 3


def test_build_outcome_with_no_mandatory_metric_is_not_requested() -> None:
    out = rec.build_outcome([], trace=None, case_input_sha256=None, evidence_class="observed")
    assert (out.availability, out.status, out.trace_sha256) == ("not_requested", None, None)


def test_outcome_metrics_names_and_mandatory_rules(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(evaluators, "metric_verdict", fake_metric_verdict)
    no_pair = EvalScore(
        evaluator_id=m.CAUSAL_RECOVERY_EVALUATOR_ID,
        dimension="resilience",
        metric="causal_recovery",
        status=EvalStatus.REVIEW,
        reason="no failure and recovery span to relate",
    )
    broken = EvalScore(
        evaluator_id=m.DOMAIN_ORACLE_EVALUATOR_ID,
        dimension="resilience",
        metric="evaluate",
        status=EvalStatus.ERROR,
        extra={"error_code": "EXTRA_NOT_INSTALLED", "extra": "dhrithi"},
    )
    other = EvalScore(evaluator_id="x", dimension="d", metric="m", status=EvalStatus.PASS)
    scores = [native_score("late"), oracle_score("late"), causal_score(), no_pair, broken, other]
    metrics = rec.outcome_metrics(scores)
    assert [(mv.metric_id, mv.mandatory, mv.status) for mv in metrics] == [
        ("outcome.failure_recognition", True, "pass"),
        ("outcome.domain_oracle", True, "fail"),
        ("outcome.causal_recovery", True, "pass"),
        (f"outcome.{m.CAUSAL_RECOVERY_EVALUATOR_ID}.causal_recovery", False, "unknown"),
        ("outcome.evaluate", True, "unknown"),
        ("outcome.m", False, "pass"),
    ]


@pytest.mark.tensegrity
def test_build_record_seals_the_body_and_pins_both_packages() -> None:
    pkg("dhrithi")
    record = _record(_outcome("recovered"))
    assert record.schema_ == "ananke.tensegrity.release-record/1"
    assert record.seal_ok() and record.created_at is not None
    assert record.record_sha256 == m.canonical_sha256(record.seal_payload())
    assert [p.name for p in record.packages] == ["samya", "dhrithi"]
    again = m.ReleaseRecord.model_validate_json(record.model_dump_json())
    assert again.seal_ok()


# ── record_release: the whole pipeline (WP-A pieces faked with real package values) ─────────────


def _request(tmp: Path, **kw: Any) -> m.RecordRequest:
    base: dict[str, Any] = {
        "release_id": RELEASE_ID,
        "deployment_id": DEPLOYMENT_ID,
        "requirement_id": "GUIDE-17",
        "run_id": "run-guide-recovered",
        "requirements": str(GUIDE / "dhrithi" / "requirements.json"),
        "receipt": str(GUIDE / "wire" / "receipt.json"),
        "decisions": [str(GUIDE / "wire" / "decision.json")],
        "model": str(GUIDE / "samya" / "model.json"),
        "scenario": str(GUIDE / "samya" / "scenario-r7.json"),
        "trace": str(GUIDE / "traces" / "recovered.json"),
    }
    case = kw.pop("case_name", "recovered")
    if case is not None:
        path = tmp / f"{case}-candidate.json"
        from tensegrity_record_support import candidate

        path.write_text(json.dumps(candidate(case)), encoding="utf-8")
        base["case"] = str(path)
    return m.RecordRequest(**(base | kw))


@pytest.fixture
def fake_store(monkeypatch: pytest.MonkeyPatch) -> list[FakeStore]:
    made: list[FakeStore] = []

    class _Store(FakeStore):
        @classmethod
        def for_project(cls, project_root: Path) -> FakeStore:
            store = FakeStore(project_root.resolve())
            made.append(store)
            return store

    monkeypatch.setattr(rec, "TensegrityStore", _Store)
    return made


@pytest.mark.tensegrity
def test_record_release_writes_three_verdicts_and_pins_every_input(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_store: list[FakeStore]
) -> None:
    pkg("samya")
    pkg("dhrithi")
    install_wp_a_fakes(monkeypatch)
    out = rec.record_release(_request(tmp_path), project=tmp_path)
    record = out.record
    assert record.seal_ok() and record.gate.verdict == "PASS"
    assert record.authority.bundle_sha256 == BUNDLE_SHA256 and record.authority.exercised == 1
    assert (record.feasibility.availability, record.feasibility.recovered) == ("recorded", 15)
    assert record.feasibility.seal_verified is True
    assert record.outcome.status == "pass"
    assert record.outcome.trace_sha256 == m.trace_sha256(trace("recovered"))
    want = expected()
    kinds = {a.name: (a.kind, a.sha256, a.path) for a in record.artifacts}
    assert kinds["bundle"] == ("contract_bundle", BUNDLE_SHA256, "bundle.json")
    assert kinds["receipt"] == (
        "capability_receipt",
        want["authority"]["receipt_sha256"],
        "receipt.json",
    )
    assert kinds["decision-01"] == (
        "decision_event",
        want["authority"]["decision_sha256"],
        "decision-01.json",
    )
    r7 = want["forecasts"]["r7"]
    assert kinds["model"] == ("samya_model", r7["model_sha256"], "model.json")
    assert kinds["scenario"] == ("samya_scenario", r7["scenario_sha256"], "scenario.json")
    assert kinds["forecast"][:2] == ("samya_result", record.feasibility.result_sha256)
    assert kinds["trace"] == ("agent_trace", record.outcome.trace_sha256, "trace.json")
    assert kinds["case"] == (
        "regression_case",
        want["cases"]["recovered"]["case_input_sha256"],
        "case.json",
    )
    (store,) = fake_store
    (written, files) = store.records[0]
    assert written == record and set(files) == {a.path for a in record.artifacts}
    assert json.loads(files["forecast.json"]) == store.get_object(
        record.feasibility.result_sha256 or ""
    )
    assert (
        out.record_dir
        == f".ananke/tensegrity/records/{RELEASE_ID}/{DEPLOYMENT_ID}/run-guide-recovered"
    )
    assert out.manifest_path == out.record_dir + "/dhrithi-manifest.json"


@pytest.mark.tensegrity
def test_record_release_with_samya_disabled_records_extra_missing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_store: list[FakeStore]
) -> None:
    """The guide example's ``--without-samya``: recording still works; the forecast is ``extra_missing``."""
    pkg("dhrithi")
    install_wp_a_fakes(monkeypatch)
    monkeypatch.setenv(_optional.DISABLE_ENV, "samya")
    record = rec.record_release(_request(tmp_path), project=tmp_path).record
    f = record.feasibility
    assert (f.availability, f.status, f.recovered, f.unmet, f.error_code) == (
        "extra_missing",
        None,
        None,
        None,
        "EXTRA_NOT_INSTALLED",
    )
    assert f.route_mask == {"mirror": True}
    assert record.gate.verdict == "PASS", "feasibility never gates"
    kinds = {a.name: a.kind for a in record.artifacts}
    assert kinds["model"] == kinds["scenario"] == "file" and "forecast" not in kinds


@pytest.mark.tensegrity
def test_record_release_records_a_model_samya_refuses_as_failed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_store: list[FakeStore]
) -> None:
    pkg("samya")
    pkg("dhrithi")
    install_wp_a_fakes(monkeypatch)
    bad = tmp_path / "model.json"
    bad.write_text(json.dumps(read("samya/model.json") | {"unit": "writes/min"}), encoding="utf-8")
    record = rec.record_release(_request(tmp_path, model=str(bad)), project=tmp_path).record
    assert (record.feasibility.availability, record.feasibility.error_code) == (
        "failed",
        "validation.units",
    )
    assert record.feasibility.recovered is None


@pytest.mark.tensegrity
def test_record_release_input_errors_are_typed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_store: list[FakeStore]
) -> None:
    pkg("dhrithi")
    install_wp_a_fakes(monkeypatch)
    with pytest.raises(InvalidInputError) as absent:
        rec.record_release(_request(tmp_path, trace=str(tmp_path / "nope.json")), project=tmp_path)
    assert absent.value.path.endswith("nope.json")
    junk = tmp_path / "junk.json"
    junk.write_text("{not json", encoding="utf-8")
    with pytest.raises(InvalidInputError):
        rec.record_release(_request(tmp_path, receipt=str(junk)), project=tmp_path)
    with pytest.raises(InvalidInputError):
        rec.record_release(_request(tmp_path, scenario=None), project=tmp_path)
    bad_trace = tmp_path / "trace.json"
    bad_trace.write_text(json.dumps({"spans": "no"}), encoding="utf-8")
    with pytest.raises(InvalidInputError):
        rec.record_release(_request(tmp_path, trace=str(bad_trace)), project=tmp_path)
    assert not fake_store or not any(s.records for s in fake_store), "nothing was written"


def test_record_release_needs_dhrithi(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(sys.modules, "dhrithi", None)
    with pytest.raises(ExtraNotInstalledError) as info:
        rec.record_release(_request(tmp_path, case_name=None), project=tmp_path)
    assert info.value.extra == "dhrithi"


@pytest.mark.tensegrity
def test_record_release_refuses_a_tampered_stored_forecast(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_store: list[FakeStore]
) -> None:
    samya = pkg("samya")
    pkg("dhrithi")
    install_wp_a_fakes(monkeypatch)
    result = samya.allocate_capacity(
        samya.CapacityModel.from_dict(read("samya/model.json")),
        samya.OutageScenario.from_dict(read("samya/scenario-r7.json")),
    ).to_dict()

    class _Tampered(FakeStore):
        @classmethod
        def for_project(cls, project_root: Path) -> FakeStore:
            store = FakeStore(project_root)
            store.objects[result["result_sha256"]] = result | {"unmet": 0}
            return store

    monkeypatch.setattr(rec, "TensegrityStore", _Tampered)
    with pytest.raises(SealMismatchError):
        rec.record_release(_request(tmp_path), project=tmp_path)
