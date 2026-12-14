"""Paired replay: one case input, a baseline build and a fixed build, both results kept side by side.

``evals.regression.compare_to_baseline`` keys by dimension and loses case identity; this keeps one
``case_input_sha256`` (from ``dhrithi_adapter.sanitize_case``) and both outcomes. When a SAMYA model and two
scenarios are given, both forecasts are made and compared with ``samya_adapter.compare_forecasts`` (for a
contract-only change: same ``model_sha256``, eligibility changes, ``recovered`` changes).

Both sides are graded by the same evaluators as ``record`` (``record.evaluate_trace``) and their outcomes built
with ``record.build_outcome``, with evidence class ``executed_fixture``: a replay runs recorded behaviour against a
regression fixture.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, Literal

from ananke.plexus.evals.models.trace import AgentTrace
from ananke.plexus.tensegrity import _optional, dhrithi_adapter, samya_adapter
from ananke.plexus.tensegrity.errors import ExtraNotInstalledError
from ananke.plexus.tensegrity.models import (
    FeasibilityVerdict,
    ForecastComparison,
    PairedReplay,
    ReplaySide,
    trace_sha256,
)
from ananke.plexus.tensegrity.record import build_outcome, evaluate_trace, outcome_metrics
from ananke.plexus.tensegrity.store import TensegrityStore


def _forecast(
    model: Mapping[str, Any], scenario: Mapping[str, Any], store: TensegrityStore | None
) -> tuple[FeasibilityVerdict, dict[str, Any] | None]:
    try:
        return samya_adapter.allocate(model, scenario, store=store)
    except ExtraNotInstalledError as exc:
        verdict = samya_adapter.not_recorded(
            scenario, "extra_missing", error_code=exc.code, error_message=exc.message
        )
        return verdict, None


def paired_replay(
    case: Mapping[str, Any],
    baseline_trace: AgentTrace,
    fixed_trace: AgentTrace,
    *,
    baseline_events: Sequence[Mapping[str, Any]] | None = None,
    fixed_events: Sequence[Mapping[str, Any]] | None = None,
    oracle: Mapping[str, Any] | None = None,
    model: Mapping[str, Any] | None = None,
    baseline_scenario: Mapping[str, Any] | None = None,
    fixed_scenario: Mapping[str, Any] | None = None,
    store: TensegrityStore | None = None,
) -> PairedReplay:
    """Grade both traces on the same sanitized ``case`` (a regression candidate or case).

    Each side runs the native ``FailureRecognitionEvaluator`` and the tensegrity evaluators; ``*_events`` are the
    behaviour under test for the domain oracle (default: the case's own events). Forecasts are made only when
    ``model`` and both scenarios are given (else ``forecast`` is None on both sides and no comparison).
    Needs dhrithi (``ExtraNotInstalledError``); without samya, given forecasts are ``extra_missing``. A samya
    refusal raises ``PackageError``; a stored result whose seal fails raises ``SealMismatchError``.
    """
    _optional.require("dhrithi")
    sanitized = dhrithi_adapter.sanitize_case(case)
    root = store.project_root if store is not None else Path.cwd()

    forecasts: dict[str, tuple[FeasibilityVerdict, dict[str, Any] | None]] = {}
    if model is not None and baseline_scenario is not None and fixed_scenario is not None:
        forecasts["baseline"] = _forecast(model, baseline_scenario, store)
        forecasts["fixed"] = _forecast(model, fixed_scenario, store)

    def side(
        label: Literal["baseline", "fixed"],
        trace: AgentTrace,
        events: Sequence[Mapping[str, Any]] | None,
    ) -> ReplaySide:
        scores = evaluate_trace(
            trace, case=sanitized, events=events, oracle=oracle, project_root=root
        )
        outcome = build_outcome(
            outcome_metrics(scores),
            trace=trace,
            case_input_sha256=sanitized.input_sha256,
            evidence_class="executed_fixture",
        )
        forecast = forecasts.get(label)
        return ReplaySide(
            label=label,
            trace_sha256=trace_sha256(trace),
            outcome=outcome,
            forecast=None if forecast is None else forecast[0],
        )

    comparison: ForecastComparison | None = None
    if forecasts:
        base_doc, fixed_doc = forecasts["baseline"][1], forecasts["fixed"][1]
        if base_doc is not None and fixed_doc is not None:
            comparison = samya_adapter.compare_forecasts(base_doc, fixed_doc)

    return PairedReplay(
        case_id=sanitized.case_id,
        case_input_sha256=sanitized.input_sha256,
        baseline=side("baseline", baseline_trace, baseline_events),
        fixed=side("fixed", fixed_trace, fixed_events),
        forecast_comparison=comparison,
    )


__all__ = ["paired_replay"]
