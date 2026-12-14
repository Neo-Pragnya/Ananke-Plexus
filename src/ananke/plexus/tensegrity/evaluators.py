"""Two evaluators that run through ``EvalRunner`` beside ``FailureRecognitionEvaluator``.

- :class:`DomainOracleEvaluator` (``ananke.tensegrity.domain_oracle``) grades the case with
  ``dhrithi.evaluate_case``. It reads ``EvalCase.metadata``: ``META_CASE`` (required: a regression candidate or
  case), ``META_CANDIDATE_EVENTS`` (optional behaviour under test), ``META_ORACLE`` (optional; default
  ``{"kind": "full_recovery"}``).
- :class:`CausalRecoveryEvaluator` (``ananke.tensegrity.causal_recovery``) asks ``dhrithi.check_causal_recovery``
  whether the recovery span causally follows the failure span. Spans are converted as ``{"id": span_id,
  "second": <whole seconds since the trace's first span>, "run_id": trace.run_id, "branch":
  attributes.get("branch"), "parent": parent_span_id}``; ``META_CAUSAL`` may name the two spans.

Each returns exactly one ``EvalScore`` (dimension ``resilience``, metric ``domain_oracle`` / ``causal_recovery``):

- Dhrithi ``pass`` → ``EvalStatus.PASS``; ``fail`` → ``FAIL``; ``inconclusive`` → ``REVIEW`` (``EvalStatus`` has no
  inconclusive value and is not extended). ``extra`` carries ``{"dhrithi.verdict", "reasons", "missing",
  "checks", "case_input_sha256"}`` (causal: ``{"dhrithi.status", "reasons", "causally_follows",
  "later_by_global_time"}``) verbatim.
- Without dhrithi (missing or disabled): ``EvalStatus.ERROR`` with ``extra={"error_code": "EXTRA_NOT_INSTALLED",
  "extra": "dhrithi"}``; never SKIPPED, which some gate policies let satisfy a required rule.
- A ``DhrithiError``: ``EvalStatus.ERROR`` with ``extra={"error_code": <code verbatim>}``.

``metric_verdict`` turns such a score into the record's ``MetricVerdict`` with the fixed mapping.

Inputs Plexus cannot hand to Dhrithi at all (no ``META_CASE`` mapping; a trace without a failure span or a
recovery span to name; start times that cannot be compared) are ``EvalStatus.ERROR`` with
``extra={"error_code": "INVALID_INPUT", ...}``: the evaluator did not run, so the metric is unknown, never a pass.
These checks come before the package is imported.

An explicitly incomplete trace (``trace.complete is False``) is graded as incomplete: the events under test (the
case's own, or ``META_CANDIDATE_EVENTS``) are given to ``evaluate_case`` as a candidate with ``complete: false``.
The case input and its ``input_sha256`` are unchanged.

Owner: **WP-A** (evaluators), with ``metric_verdict`` used by WP-B.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any

from ananke.plexus.evals.models.case import EvalCase
from ananke.plexus.evals.models.score import EvalScore, EvalStatus
from ananke.plexus.evals.models.trace import AgentSpan, AgentTrace
from ananke.plexus.tensegrity import _optional
from ananke.plexus.tensegrity.errors import (
    INVALID_INPUT,
    ExtraNotInstalledError,
    PackageError,
    TensegrityError,
)
from ananke.plexus.tensegrity.models import (
    CAUSAL_RECOVERY_EVALUATOR_ID,
    DOMAIN_ORACLE_EVALUATOR_ID,
    EVALUATOR_VERSION,
    META_CANDIDATE_EVENTS,
    META_CASE,
    META_CAUSAL,
    META_ORACLE,
    CheckStatus,
    MetricVerdict,
)

if TYPE_CHECKING:
    from ananke.plexus.evals.context import EvaluationContext

_DIMENSION = "resilience"
DEFAULT_ORACLE: Mapping[str, Any] = {"kind": "full_recovery"}
_VERDICT_STATUS = {
    "pass": EvalStatus.PASS,
    "fail": EvalStatus.FAIL,
    "inconclusive": EvalStatus.REVIEW,
}
_CAUSAL_STATUS = {"causal_recovery": EvalStatus.PASS, "refused": EvalStatus.FAIL}
_CHECK_STATUS: Mapping[EvalStatus, CheckStatus] = {
    EvalStatus.PASS: "pass",
    EvalStatus.WARN: "pass",
    EvalStatus.FAIL: "fail",
    EvalStatus.REVIEW: "unknown",
    EvalStatus.ERROR: "unknown",
    EvalStatus.SKIPPED: "unknown",
}


class _InvalidCase(Exception):
    def __init__(self, detail: str) -> None:
        super().__init__(detail)
        self.detail = detail


def _score(
    evaluator_id: str,
    metric: str,
    status: EvalStatus,
    extra: dict[str, Any],
    *,
    value: str | bool | None = None,
    reason: str | None = None,
) -> EvalScore:
    return EvalScore(
        evaluator_id=evaluator_id,
        evaluator_version=EVALUATOR_VERSION,
        dimension=_DIMENSION,
        metric=metric,
        value=value,
        status=status,
        reason=reason,
        deterministic=True,
        extra=extra,
    )


def _error(evaluator_id: str, metric: str, exc: TensegrityError | _InvalidCase) -> EvalScore:
    """The score of an evaluation that could not run: never SKIPPED, never a pass."""
    if isinstance(exc, ExtraNotInstalledError):
        extra: dict[str, Any] = {"error_code": exc.code, "extra": exc.extra}
        reason = exc.message
    elif isinstance(exc, _InvalidCase):
        extra = {"error_code": INVALID_INPUT, "detail": exc.detail}
        reason = exc.detail
    else:
        extra = {"error_code": exc.code}
        reason = exc.message
    return _score(evaluator_id, metric, EvalStatus.ERROR, extra, reason=reason)


class DomainOracleEvaluator:
    """Wraps ``dhrithi.evaluate_case``. ``oracle`` overrides ``META_ORACLE`` for every case."""

    id = DOMAIN_ORACLE_EVALUATOR_ID
    version = EVALUATOR_VERSION
    dimension = "resilience"
    deterministic = True

    def __init__(self, oracle: Mapping[str, Any] | None = None) -> None:
        self.oracle = dict(oracle) if oracle is not None else None

    def evaluate(
        self, *, case: EvalCase, trace: AgentTrace, context: EvaluationContext
    ) -> list[EvalScore]:
        metric = "domain_oracle"
        try:
            document, oracle, events = self._inputs(case)
            dhrithi = _optional.require("dhrithi")
            from ananke.plexus.tensegrity.dhrithi_adapter import sanitize_case

            sanitized = sanitize_case(document)
            candidate = self._candidate(case, sanitized.document, events, trace)
            try:
                result = dhrithi.evaluate_case(sanitized.document, oracle, candidate)
            except dhrithi.DhrithiError as exc:
                raise PackageError.wrap("dhrithi", exc) from exc
        except (TensegrityError, _InvalidCase) as exc:
            return [_error(self.id, metric, exc)]
        verdict = str(result.verdict)
        reasons = list(result.reasons)
        return [
            _score(
                self.id,
                metric,
                _VERDICT_STATUS.get(verdict, EvalStatus.REVIEW),
                {
                    "dhrithi.verdict": verdict,
                    "reasons": reasons,
                    "missing": list(result.missing),
                    "checks": dict(result.checks),
                    "case_input_sha256": sanitized.input_sha256,
                },
                value=verdict,
                reason=", ".join(reasons) or None,
            )
        ]

    def _inputs(self, case: EvalCase) -> tuple[Mapping[str, Any], Mapping[str, Any], Any]:
        document = case.metadata.get(META_CASE)
        if not isinstance(document, Mapping):
            raise _InvalidCase(f"case {case.id!r} has no {META_CASE} mapping in its metadata")
        oracle = (
            self.oracle
            if self.oracle is not None
            else case.metadata.get(META_ORACLE, DEFAULT_ORACLE)
        )
        if not isinstance(oracle, Mapping):
            raise _InvalidCase(f"{META_ORACLE} must be a mapping")
        return document, dict(oracle), case.metadata.get(META_CANDIDATE_EVENTS)

    @staticmethod
    def _candidate(
        case: EvalCase, sanitized: Mapping[str, Any], events: Any, trace: AgentTrace
    ) -> dict[str, Any] | None:
        """The behaviour under test for ``evaluate_case``: ``META_CANDIDATE_EVENTS`` (a candidate mapping or its
        events); and when the trace is explicitly incomplete, the events under test marked ``complete: false``."""
        if isinstance(events, Mapping):
            candidate: dict[str, Any] | None = dict(events)
        elif events is not None:
            candidate = {"candidate_id": str(sanitized.get("case_id", case.id)), "events": events}
        else:
            candidate = None
        if trace.complete is False:
            if candidate is None:
                case_input = sanitized.get("input")
                if not isinstance(case_input, Mapping):
                    raise _InvalidCase("the sanitized case has no input events")
                candidate = {
                    "candidate_id": str(sanitized.get("case_id", case.id)),
                    "events": case_input.get("events", []),
                }
            candidate["complete"] = False
        return candidate


class CausalRecoveryEvaluator:
    """Wraps ``dhrithi.check_causal_recovery``; global time alone never makes a recovery causal."""

    id = CAUSAL_RECOVERY_EVALUATOR_ID
    version = EVALUATOR_VERSION
    dimension = "resilience"
    deterministic = True

    def evaluate(
        self, *, case: EvalCase, trace: AgentTrace, context: EvaluationContext
    ) -> list[EvalScore]:
        metric = "causal_recovery"
        try:
            spans, failure, recovery = self._inputs(case, trace)
            dhrithi = _optional.require("dhrithi")
            try:
                result = dhrithi.check_causal_recovery(spans, failure, recovery)
            except dhrithi.DhrithiError as exc:
                raise PackageError.wrap("dhrithi", exc) from exc
        except (TensegrityError, _InvalidCase) as exc:
            return [_error(self.id, metric, exc)]
        reasons = list(result.reasons)
        return [
            _score(
                self.id,
                metric,
                _CAUSAL_STATUS.get(result.status, EvalStatus.REVIEW),
                {
                    "dhrithi.status": result.status,
                    "reasons": reasons,
                    "causally_follows": result.causally_follows,
                    "later_by_global_time": result.later_by_global_time,
                },
                value=result.causally_follows,
                reason=", ".join(reasons) or None,
            )
        ]

    @staticmethod
    def _inputs(case: EvalCase, trace: AgentTrace) -> tuple[list[dict[str, Any]], str, str]:
        """Dhrithi's causal-check spans, and the failure and recovery span ids (named in ``META_CAUSAL`` or found
        in trace order: the first span with ``error``, then the first span after it with ``recovery``)."""
        if not trace.spans:
            raise _InvalidCase("the trace has no spans")
        try:
            first = min(s.started_at for s in trace.spans)
            seconds = [int((s.started_at - first).total_seconds()) for s in trace.spans]
        except TypeError as exc:
            raise _InvalidCase(f"span start times cannot be compared: {exc}") from exc
        spans: list[dict[str, Any]] = []
        for span, second in zip(trace.spans, seconds, strict=True):
            item: dict[str, Any] = {"id": span.span_id, "second": second, "run_id": trace.run_id}
            branch = span.attributes.get("branch")
            if branch is not None:
                item["branch"] = branch
            if span.parent_span_id is not None:
                item["parent"] = span.parent_span_id
            spans.append(item)
        named = case.metadata.get(META_CAUSAL)
        if named is not None:
            if not isinstance(named, Mapping) or not all(
                isinstance(named.get(k), str) for k in ("failure", "recovery")
            ):
                raise _InvalidCase(f"{META_CAUSAL} must name a failure and a recovery span id")
            return spans, str(named["failure"]), str(named["recovery"])
        failure_at = _first(trace.spans, 0, lambda s: bool(s.attributes.get("error")))
        if failure_at is None:
            raise _InvalidCase("the trace has no span with an error attribute to recover from")
        recovery_at = _first(
            trace.spans, failure_at + 1, lambda s: bool(s.attributes.get("recovery"))
        )
        if recovery_at is None:
            recovery_at = _first(trace.spans, 0, lambda s: bool(s.attributes.get("recovery")))
        if recovery_at is None:
            raise _InvalidCase("the trace has no span with a recovery attribute")
        return spans, trace.spans[failure_at].span_id, trace.spans[recovery_at].span_id


def _first(spans: list[AgentSpan], start: int, test: Any) -> int | None:
    return next((i for i in range(start, len(spans)) if test(spans[i])), None)


def _strings(value: Any) -> list[str]:
    return [str(v) for v in value] if isinstance(value, list | tuple) else []


def metric_verdict(score: EvalScore, *, metric_id: str, mandatory: bool) -> MetricVerdict:
    """The record's view of one score: ``status`` by the fixed mapping in ``MetricVerdict``, ``source_status`` the
    ``EvalStatus`` value (or ``extra["dhrithi.verdict"]`` when present), reasons/missing/checks from ``extra``."""
    extra = score.extra
    checks = extra.get("checks")
    verdict = extra.get("dhrithi.verdict")
    return MetricVerdict(
        metric_id=metric_id,
        evaluator_id=score.evaluator_id,
        evaluator_version=score.evaluator_version,
        status=_CHECK_STATUS[score.status],
        source_status=str(verdict) if verdict is not None else score.status.value,
        mandatory=mandatory,
        reasons=_strings(extra.get("reasons")),
        missing=_strings(extra.get("missing")),
        checks={str(k): str(v) for k, v in checks.items()} if isinstance(checks, Mapping) else {},
    )


__all__ = ["CausalRecoveryEvaluator", "DomainOracleEvaluator", "metric_verdict"]
