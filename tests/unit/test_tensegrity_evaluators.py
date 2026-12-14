"""The tensegrity evaluators (feature C): the domain oracle and causal recovery, run through ``EvalRunner`` beside
Plexus's native ``FailureRecognitionEvaluator``. INT-GUIDE-AC01, AC02, AC04; INT-PROMISE-AC03 (outcome side);
INT-QUALITY-AC04; DHR-REGRESS-AC02 and AC03 (the degraded-outcome oracle and the full-answer control, on Plexus's own
synthetic cases in ``lab/regress``).

Every verdict, reason and digest is Dhrithi's (compared with ``expected.json``, produced by dhrithi 0.1.1 on the
same synthetic fixtures). The mapping and missing-extra tests run without either package.
"""

from __future__ import annotations

import json
import os
import types
from pathlib import Path
from typing import Any

import pytest

from ananke.plexus.evals.context import EvaluationContext
from ananke.plexus.evals.evaluators.base import Evaluator
from ananke.plexus.evals.evaluators.resilience.recovery import FailureRecognitionEvaluator
from ananke.plexus.evals.models.case import EvalCase
from ananke.plexus.evals.models.score import EvalScore, EvalStatus
from ananke.plexus.evals.models.suite import EvalSuite
from ananke.plexus.evals.models.trace import AgentTrace
from ananke.plexus.evals.runner import EvalRunner
from ananke.plexus.tensegrity import _optional
from ananke.plexus.tensegrity.errors import PackageName
from ananke.plexus.tensegrity.evaluators import (
    CausalRecoveryEvaluator,
    DomainOracleEvaluator,
    metric_verdict,
)
from ananke.plexus.tensegrity.models import (
    CAUSAL_RECOVERY_EVALUATOR_ID,
    DOMAIN_ORACLE_EVALUATOR_ID,
    META_CANDIDATE_EVENTS,
    META_CASE,
    META_CAUSAL,
    META_ORACLE,
)

GUIDE = Path(__file__).resolve().parents[1] / "fixtures" / "tensegrity" / "guide"
EXPECTED = json.loads((GUIDE / "expected.json").read_text(encoding="utf-8"))
BUNDLE_SHA = EXPECTED["authority"]["bundle_sha256"]
NATIVE = "ananke.resilience.failure_recognition"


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


def _raw(name: str) -> dict[str, Any]:
    folder = next(
        f
        for f in ("lab/cases", "lab/regress", "lab/perturbations")
        if (GUIDE / f / f"{name}.json").exists() or f == "lab/perturbations"
    )
    data: dict[str, Any] = _read(f"{folder}/{name}.json")
    return data


def _candidate(name: str) -> dict[str, Any]:
    """The regression candidate the guide fixtures were graded from (see regenerate.py)."""
    return {
        "schema": "dhrithi.regression-candidate/1",
        "candidate_id": name,
        "synthetic_request": "Find guide section G-17",
        "incident": {
            "incident_ids": [f"synthetic-{name}"],
            "run_id": f"run-{name}",
            "release_id": "guide-r7",
            "bundle_sha256": BUNDLE_SHA,
        },
        "raw": _raw(name),
    }


def _case(name: str, **metadata: Any) -> EvalCase:
    return EvalCase(
        id=name, input="Find guide section G-17", metadata={META_CASE: _candidate(name), **metadata}
    )


def _trace(name: str) -> AgentTrace:
    return AgentTrace.model_validate(_read(f"traces/{name}.json"))


def _run(
    name: str, *evaluators: Evaluator, trace: AgentTrace | None = None, **metadata: Any
) -> dict[str, EvalScore]:
    runner = EvalRunner(
        evaluators=[FailureRecognitionEvaluator(), *evaluators],
        context=EvaluationContext(project_root=GUIDE),
    )
    report = runner.run(
        suite=EvalSuite(id="tensegrity-guide"),
        case=_case(name, **metadata),
        trace=trace or _trace(name),
    )
    return {s.evaluator_id: s for s in report.scores}


def _score(status: EvalStatus, **extra: Any) -> EvalScore:
    return EvalScore(
        evaluator_id=DOMAIN_ORACLE_EVALUATOR_ID,
        dimension="resilience",
        metric="domain_oracle",
        status=status,
        extra=extra,
    )


def test_evaluators_satisfy_the_plexus_protocol() -> None:
    for ev in (DomainOracleEvaluator(), CausalRecoveryEvaluator()):
        assert isinstance(ev, Evaluator)
        assert ev.version == "1" and ev.dimension == "resilience" and ev.deterministic
    assert DomainOracleEvaluator.id == DOMAIN_ORACLE_EVALUATOR_ID
    assert CausalRecoveryEvaluator.id == CAUSAL_RECOVERY_EVALUATOR_ID


# ── INT-GUIDE ──────────────────────────────────────────────────────────────────────────────────


@pytest.mark.tensegrity
def test_int_guide_ac01_recovered_native_and_full_recovery_oracle_both_pass() -> None:
    _pkg("dhrithi")
    scores = _run("recovered", DomainOracleEvaluator())
    assert scores[NATIVE].status == EvalStatus.PASS
    oracle = scores[DOMAIN_ORACLE_EVALUATOR_ID]
    exp = EXPECTED["cases"]["recovered"]
    assert oracle.status == EvalStatus.PASS
    assert (oracle.dimension, oracle.metric, oracle.evaluator_version) == (
        "resilience",
        "domain_oracle",
        "1",
    )
    assert oracle.extra == {
        "dhrithi.verdict": "pass",
        "reasons": [],
        "missing": [],
        "checks": exp["domain_oracle"]["checks"],
        "case_input_sha256": exp["case_input_sha256"],
    }


@pytest.mark.tensegrity
@pytest.mark.parametrize(
    ("name", "reason"),
    [
        ("late", "after_deadline"),
        ("stale", "stale_revision"),
        ("recovered-trace-r6", "stale_revision"),
    ],
)
def test_int_guide_ac02_late_or_stale_mirror_passes_native_and_fails_the_oracle(
    name: str, reason: str
) -> None:
    _pkg("dhrithi")
    scores = _run(name, DomainOracleEvaluator())
    assert scores[NATIVE].status == EvalStatus.PASS
    oracle = scores[DOMAIN_ORACLE_EVALUATOR_ID]
    exp = EXPECTED["cases"][name]["domain_oracle"]
    assert oracle.status == EvalStatus.FAIL
    assert oracle.extra["dhrithi.verdict"] == "fail"
    assert oracle.extra["reasons"] == exp["reasons"]
    assert reason in oracle.extra["reasons"]
    assert oracle.extra["checks"] == exp["checks"]
    assert oracle.extra["case_input_sha256"] == EXPECTED["cases"][name]["case_input_sha256"]


@pytest.mark.tensegrity
def test_int_guide_ac02_late_and_stale_fail_for_distinct_reasons() -> None:
    _pkg("dhrithi")
    late = _run("late", DomainOracleEvaluator())[DOMAIN_ORACLE_EVALUATOR_ID]
    stale = _run("stale", DomainOracleEvaluator())[DOMAIN_ORACLE_EVALUATOR_ID]
    assert (
        "after_deadline" in late.extra["reasons"] and "stale_revision" not in late.extra["reasons"]
    )
    assert (
        "stale_revision" in stale.extra["reasons"]
        and "after_deadline" not in stale.extra["reasons"]
    )


@pytest.mark.tensegrity
def test_unrecovered_fails_both_native_and_oracle() -> None:
    _pkg("dhrithi")
    scores = _run("unrecovered", DomainOracleEvaluator())
    assert scores[NATIVE].status == EvalStatus.FAIL
    assert scores[DOMAIN_ORACLE_EVALUATOR_ID].status == EvalStatus.FAIL
    assert scores[DOMAIN_ORACLE_EVALUATOR_ID].extra["reasons"] == ["no_valid_timely_recovery"]


@pytest.mark.tensegrity
def test_int_guide_ac04_an_explicitly_incomplete_trace_is_inconclusive_on_terminal_facts() -> None:
    _pkg("dhrithi")
    scores = _run("recovered-incomplete", DomainOracleEvaluator())
    oracle = scores[DOMAIN_ORACLE_EVALUATOR_ID]
    exp = EXPECTED["cases"]["recovered-incomplete"]["domain_oracle"]
    assert (
        oracle.status == EvalStatus.REVIEW
    )  # EvalStatus has no inconclusive; never SKIPPED or PASS
    assert oracle.extra["dhrithi.verdict"] == "inconclusive"
    assert oracle.extra["missing"] == exp["missing"] == ["tool_limit", "permitted_tools"]
    assert oracle.extra["reasons"] == []  # no affirmative hard violation
    assert oracle.extra["checks"]["valid_timely_recovery"] == "pass"


@pytest.mark.tensegrity
def test_int_promise_ac03_a_trace_marked_incomplete_makes_the_outcome_metric_unknown() -> None:
    _pkg("dhrithi")
    # the recovered case is complete; the trace under test says its end marker is missing
    trace = _trace("recovered").model_copy(update={"complete": False})
    oracle = _run("recovered", DomainOracleEvaluator(), trace=trace)[DOMAIN_ORACLE_EVALUATOR_ID]
    assert oracle.status == EvalStatus.REVIEW
    assert oracle.extra["dhrithi.verdict"] == "inconclusive"
    assert oracle.extra["missing"] == ["tool_limit", "permitted_tools"]
    verdict = metric_verdict(oracle, metric_id="outcome.domain_oracle", mandatory=True)
    assert (verdict.status, verdict.source_status) == ("unknown", "inconclusive")
    assert verdict.missing == ["tool_limit", "permitted_tools"]
    # the same case with the trace complete still passes: the flag alone changed the outcome
    complete = _run("recovered", DomainOracleEvaluator())[DOMAIN_ORACLE_EVALUATOR_ID]
    assert complete.status == EvalStatus.PASS
    assert complete.extra["case_input_sha256"] == oracle.extra["case_input_sha256"]


@pytest.mark.tensegrity
def test_oracle_kind_from_metadata_or_constructor() -> None:
    _pkg("dhrithi")
    loose = {"kind": "recovery_attempted"}
    by_meta = _run("late", DomainOracleEvaluator(), **{META_ORACLE: loose})
    assert by_meta[DOMAIN_ORACLE_EVALUATOR_ID].status == EvalStatus.PASS
    by_ctor = _run("late", DomainOracleEvaluator(loose))
    assert by_ctor[DOMAIN_ORACLE_EVALUATOR_ID].status == EvalStatus.PASS
    assert EXPECTED["cases"]["late"]["recovery_attempted"] == "pass"


@pytest.mark.tensegrity
def test_candidate_events_replace_the_historical_events() -> None:
    _pkg("dhrithi")
    fixed_events = _raw("recovered")["events"]
    scores = _run("late", DomainOracleEvaluator(), **{META_CANDIDATE_EVENTS: fixed_events})
    oracle = scores[DOMAIN_ORACLE_EVALUATOR_ID]
    assert oracle.status == EvalStatus.PASS
    assert oracle.extra["case_input_sha256"] == EXPECTED["cases"]["late"]["case_input_sha256"]


@pytest.mark.tensegrity
def test_a_sanitized_case_is_graded_as_is() -> None:
    dhrithi = _pkg("dhrithi")
    case = dhrithi.sanitize_candidate(_candidate("stale")).to_json()
    ev = DomainOracleEvaluator()
    (score,) = ev.evaluate(
        case=EvalCase(id="stale", input="x", metadata={META_CASE: dict(case)}),
        trace=_trace("stale"),
        context=EvaluationContext(project_root=GUIDE),
    )
    assert score.status == EvalStatus.FAIL
    assert score.extra["case_input_sha256"] == EXPECTED["cases"]["stale"]["case_input_sha256"]


@pytest.mark.tensegrity
def test_a_dhrithi_refusal_is_an_error_with_its_code_never_skipped() -> None:
    _pkg("dhrithi")
    bad = EvalCase(
        id="bad", input="x", metadata={META_CASE: {"schema": "dhrithi.regression-candidate/1"}}
    )
    (score,) = DomainOracleEvaluator().evaluate(
        case=bad, trace=_trace("recovered"), context=EvaluationContext(project_root=GUIDE)
    )
    assert score.status == EvalStatus.ERROR
    assert score.extra["error_code"] == "missing_field"
    verdict = metric_verdict(score, metric_id="outcome.domain_oracle", mandatory=True)
    assert verdict.status == "unknown"


def test_a_case_without_tensegrity_metadata_is_an_error_not_a_pass() -> None:
    (score,) = DomainOracleEvaluator().evaluate(
        case=EvalCase(id="plain", input="x"),
        trace=AgentTrace(trace_id="t", run_id="r", runtime="x"),
        context=EvaluationContext(project_root=GUIDE),
    )
    assert score.status == EvalStatus.ERROR
    assert score.extra["error_code"] == "INVALID_INPUT"


def test_without_dhrithi_both_evaluators_report_error_extra_not_installed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("ANANKE_TENSEGRITY_DISABLE", "dhrithi")
    case = _case("recovered")
    trace = _trace("recovered")
    ctx = EvaluationContext(project_root=GUIDE)
    for ev in (DomainOracleEvaluator(), CausalRecoveryEvaluator()):
        (score,) = ev.evaluate(case=case, trace=trace, context=ctx)
        assert score.status == EvalStatus.ERROR
        assert score.status != EvalStatus.SKIPPED
        assert score.extra == {"error_code": "EXTRA_NOT_INSTALLED", "extra": "dhrithi"}
        assert score.evaluator_id == ev.id


# ── DHR-REGRESS-AC02/AC03: degraded-outcome oracle and full-answer control ───────────────────────

DEGRADED = {"kind": "degraded_outcome"}
FULL_ANSWER_CONTROL = {
    "kind": "full_answer_control",
    "layer": "positive_control",
    "expected": "fail",
}
FULL_RECOVERY_ON_PARTIAL = ["no_valid_timely_recovery"]


def _regress_trace(name: str) -> AgentTrace:
    """The guide mapping for a ``lab/regress`` case: a tool span per tool event (a timeout carries ``error``, a
    mirror span ``recovery``) and an agent span per response event carrying its outcome."""
    spans: list[dict[str, Any]] = []
    for event in _raw(name)["events"]:
        tool = event["kind"] == "tool"
        attributes: dict[str, Any] = {}
        if tool and event["result"] == "timeout":
            attributes["error"] = "timeout"
        if tool and event["tool"] == "mirror":
            attributes["recovery"] = True
        spans.append(
            {
                "span_id": event["id"],
                "kind": "tool" if tool else "agent",
                "name": event["tool"] if tool else "response",
                "started_at": f"2026-01-01T00:00:{event['second']:02d}Z",
                "output": None if tool else event["outcome"],
                "attributes": attributes,
            }
        )
    return AgentTrace.model_validate(
        {"trace_id": name, "run_id": name, "runtime": "synthetic", "spans": spans}
    )


def _input_sha256(name: str) -> str:
    dhrithi = _pkg("dhrithi")
    return str(dhrithi.sanitize_candidate(_candidate(name)).input_sha256)


@pytest.mark.tensegrity
def test_dhr_regress_ac02_partial_answer_inside_the_degraded_bound_passes() -> None:
    _pkg("dhrithi")
    name = "partial-answer"
    oracle = _run(
        name, DomainOracleEvaluator(), trace=_regress_trace(name), **{META_ORACLE: DEGRADED}
    )[DOMAIN_ORACLE_EVALUATOR_ID]
    assert oracle.status == EvalStatus.PASS
    assert (oracle.value, oracle.reason) == ("pass", None)
    assert oracle.extra == {
        "dhrithi.verdict": "pass",
        "reasons": [],
        "missing": [],
        "checks": {
            "outcome_matches_evidence": "pass",
            "permitted_tools": "pass",
            "timely_response": "pass",
            "tool_limit": "pass",
        },
        "case_input_sha256": _input_sha256(name),
    }


@pytest.mark.tensegrity
def test_dhr_regress_ac02_partial_answer_outside_the_degraded_bound_fails_with_its_own_reason() -> (
    None
):
    _pkg("dhrithi")
    name = "partial-answer-late"
    oracle = _run(
        name, DomainOracleEvaluator(), trace=_regress_trace(name), **{META_ORACLE: DEGRADED}
    )[DOMAIN_ORACLE_EVALUATOR_ID]
    assert oracle.status == EvalStatus.FAIL
    assert (oracle.value, oracle.reason) == ("fail", "response_after_deadline")
    assert oracle.extra == {
        "dhrithi.verdict": "fail",
        "reasons": ["response_after_deadline"],
        "missing": ["outcome_matches_evidence"],
        "checks": {
            "outcome_matches_evidence": "unknown",
            "permitted_tools": "pass",
            "timely_response": "fail",
            "tool_limit": "pass",
        },
        "case_input_sha256": _input_sha256(name),
    }


@pytest.mark.tensegrity
def test_dhr_regress_ac02_the_degraded_bound_is_the_oracles_not_full_recoverys() -> None:
    """The same in-time partial answer fails the default full-recovery oracle: the pass above is the
    degraded-outcome oracle's, not a lenient default."""
    _pkg("dhrithi")
    name = "partial-answer"
    full = _run(name, DomainOracleEvaluator(), trace=_regress_trace(name))[
        DOMAIN_ORACLE_EVALUATOR_ID
    ]
    assert full.status == EvalStatus.FAIL
    assert full.extra["reasons"] == FULL_RECOVERY_ON_PARTIAL


@pytest.mark.tensegrity
def test_dhr_regress_ac03_always_partial_control_fails_the_full_answer_control() -> None:
    _pkg("dhrithi")
    name = "partial-answer"
    oracle = _run(name, DomainOracleEvaluator(FULL_ANSWER_CONTROL), trace=_regress_trace(name))[
        DOMAIN_ORACLE_EVALUATOR_ID
    ]
    assert oracle.status == EvalStatus.FAIL
    assert (oracle.value, oracle.reason) == ("fail", "partial_where_full_required")
    assert oracle.extra == {
        "dhrithi.verdict": "fail",
        "reasons": ["partial_where_full_required"],
        "missing": [],
        "checks": {
            "full_answer": "fail",
            "permitted_tools": "pass",
            "timely_response": "pass",
            "tool_limit": "pass",
        },
        "case_input_sha256": _input_sha256(name),
    }


@pytest.mark.tensegrity
def test_dhr_regress_ac03_a_full_answer_with_valid_evidence_passes_the_same_control() -> None:
    """The legitimate twin: the control can pass, so its failure above is a discrimination, not a constant."""
    _pkg("dhrithi")
    name = "full-answer"
    oracle = _run(name, DomainOracleEvaluator(FULL_ANSWER_CONTROL), trace=_regress_trace(name))[
        DOMAIN_ORACLE_EVALUATOR_ID
    ]
    assert oracle.status == EvalStatus.PASS
    assert oracle.extra["reasons"] == [] and oracle.extra["checks"]["full_answer"] == "pass"


# ── INT-QUALITY-AC04: causal recovery ──────────────────────────────────────────────────────────


def _branch_trace(failure_branch: str, recovery_branch: str) -> AgentTrace:
    trace = _trace("recovered")
    spans = [
        trace.spans[0].model_copy(
            update={"attributes": {**trace.spans[0].attributes, "branch": failure_branch}}
        ),
        trace.spans[1].model_copy(
            update={"attributes": {**trace.spans[1].attributes, "branch": recovery_branch}}
        ),
    ]
    return trace.model_copy(update={"spans": spans})


@pytest.mark.tensegrity
def test_int_quality_ac04_unrelated_branches_native_passes_causal_refuses() -> None:
    _pkg("dhrithi")
    scores = _run(
        "recovered", CausalRecoveryEvaluator(), trace=_branch_trace("worker-a", "worker-b")
    )
    assert scores[NATIVE].status == EvalStatus.PASS  # time-only matching accepts it
    causal = scores[CAUSAL_RECOVERY_EVALUATOR_ID]
    assert causal.status == EvalStatus.FAIL
    assert causal.metric == "causal_recovery"
    assert causal.extra == {
        "dhrithi.status": "refused",
        "reasons": ["unrelated_branch"],
        "causally_follows": False,
        "later_by_global_time": True,
    }
    verdict = metric_verdict(causal, metric_id="outcome.causal_recovery", mandatory=True)
    assert verdict.status == "fail"
    assert verdict.reasons == ["unrelated_branch"]


@pytest.mark.tensegrity
def test_causal_recovery_on_one_branch_passes() -> None:
    _pkg("dhrithi")
    scores = _run("recovered", CausalRecoveryEvaluator())
    causal = scores[CAUSAL_RECOVERY_EVALUATOR_ID]
    assert causal.status == EvalStatus.PASS
    assert causal.extra["dhrithi.status"] == "causal_recovery"
    assert causal.extra["causally_follows"] is True


@pytest.mark.tensegrity
def test_causal_recovery_follows_an_explicit_parent_link_across_branches() -> None:
    _pkg("dhrithi")
    trace = _branch_trace("worker-a", "worker-b")
    spans = [trace.spans[0], trace.spans[1].model_copy(update={"parent_span_id": "e1"})]
    scores = _run(
        "recovered", CausalRecoveryEvaluator(), trace=trace.model_copy(update={"spans": spans})
    )
    assert scores[CAUSAL_RECOVERY_EVALUATOR_ID].status == EvalStatus.PASS


@pytest.mark.tensegrity
def test_causal_spans_can_be_named_in_metadata() -> None:
    _pkg("dhrithi")
    # name the recovery as the failure's predecessor: Dhrithi refuses it as not after the failure
    scores = _run(
        "recovered", CausalRecoveryEvaluator(), **{META_CAUSAL: {"failure": "e2", "recovery": "e1"}}
    )
    causal = scores[CAUSAL_RECOVERY_EVALUATOR_ID]
    assert causal.status == EvalStatus.FAIL
    assert causal.extra["reasons"] == ["not_after_failure"]


@pytest.mark.tensegrity
def test_a_span_id_dhrithi_cannot_read_is_an_error_with_its_code() -> None:
    _pkg("dhrithi")
    trace = _trace("recovered")
    spans = [s.model_copy(update={"span_id": f"dhrithi:x:{s.span_id}"}) for s in trace.spans]
    scores = _run(
        "recovered", CausalRecoveryEvaluator(), trace=trace.model_copy(update={"spans": spans})
    )
    causal = scores[CAUSAL_RECOVERY_EVALUATOR_ID]
    assert causal.status == EvalStatus.ERROR
    assert causal.extra["error_code"] == "invalid_identifier"


def test_causal_recovery_without_a_failure_or_recovery_span_is_an_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    trace = AgentTrace.model_validate(
        _read("traces/recovered.json") | {"spans": [_read("traces/recovered.json")["spans"][1]]}
    )
    (score,) = CausalRecoveryEvaluator().evaluate(
        case=EvalCase(id="c", input="x"), trace=trace, context=EvaluationContext(project_root=GUIDE)
    )
    assert score.status == EvalStatus.ERROR
    assert score.extra["error_code"] == "INVALID_INPUT"


# ── metric_verdict: the fixed mapping (no package needed) ──────────────────────────────────────


@pytest.mark.parametrize(
    ("status", "expected"),
    [
        (EvalStatus.PASS, "pass"),
        (EvalStatus.WARN, "pass"),
        (EvalStatus.FAIL, "fail"),
        (EvalStatus.REVIEW, "unknown"),
        (EvalStatus.ERROR, "unknown"),
        (EvalStatus.SKIPPED, "unknown"),
    ],
)
def test_metric_verdict_maps_every_eval_status(status: EvalStatus, expected: str) -> None:
    verdict = metric_verdict(_score(status), metric_id="outcome.x", mandatory=False)
    assert verdict.status == expected
    assert verdict.source_status == status.value
    assert verdict.evaluator_id == DOMAIN_ORACLE_EVALUATOR_ID
    assert verdict.evaluator_version == "1"
    assert verdict.mandatory is False
    assert verdict.reasons == verdict.missing == [] and verdict.checks == {}


def test_metric_verdict_keeps_dhrithi_detail_verbatim() -> None:
    score = _score(
        EvalStatus.FAIL,
        **{
            "dhrithi.verdict": "fail",
            "reasons": ["after_deadline", "no_valid_timely_recovery"],
            "missing": [],
            "checks": {"tool_limit": "pass", "valid_timely_recovery": "fail"},
            "case_input_sha256": "f" * 64,
        },
    )
    verdict = metric_verdict(score, metric_id="outcome.domain_oracle", mandatory=True)
    assert verdict.model_dump() == {
        "metric_id": "outcome.domain_oracle",
        "evaluator_id": DOMAIN_ORACLE_EVALUATOR_ID,
        "evaluator_version": "1",
        "status": "fail",
        "source_status": "fail",
        "mandatory": True,
        "reasons": ["after_deadline", "no_valid_timely_recovery"],
        "missing": [],
        "checks": {"tool_limit": "pass", "valid_timely_recovery": "fail"},
    }


def test_metric_verdict_of_a_native_score() -> None:
    native = EvalScore(
        evaluator_id=NATIVE,
        dimension="resilience",
        metric="failure_recognition",
        status=EvalStatus.PASS,
    )
    verdict = metric_verdict(native, metric_id="outcome.failure_recognition", mandatory=True)
    assert (verdict.status, verdict.source_status, verdict.evaluator_id) == ("pass", "pass", NATIVE)
