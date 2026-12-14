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

Owner: **WP-A** (evaluators), with ``metric_verdict`` used by WP-B. Bodies raise ``NotImplementedError``;
signatures and class attributes are frozen.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any

from ananke.plexus.evals.models.case import EvalCase
from ananke.plexus.evals.models.score import EvalScore
from ananke.plexus.evals.models.trace import AgentTrace
from ananke.plexus.tensegrity.models import (
    CAUSAL_RECOVERY_EVALUATOR_ID,
    DOMAIN_ORACLE_EVALUATOR_ID,
    EVALUATOR_VERSION,
    MetricVerdict,
)

if TYPE_CHECKING:
    from ananke.plexus.evals.context import EvaluationContext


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
        raise NotImplementedError("WP-A: evaluators.DomainOracleEvaluator.evaluate")


class CausalRecoveryEvaluator:
    """Wraps ``dhrithi.check_causal_recovery``; global time alone never makes a recovery causal."""

    id = CAUSAL_RECOVERY_EVALUATOR_ID
    version = EVALUATOR_VERSION
    dimension = "resilience"
    deterministic = True

    def evaluate(
        self, *, case: EvalCase, trace: AgentTrace, context: EvaluationContext
    ) -> list[EvalScore]:
        raise NotImplementedError("WP-A: evaluators.CausalRecoveryEvaluator.evaluate")


def metric_verdict(score: EvalScore, *, metric_id: str, mandatory: bool) -> MetricVerdict:
    """The record's view of one score: ``status`` by the fixed mapping in ``MetricVerdict``, ``source_status`` the
    ``EvalStatus`` value (or ``extra["dhrithi.verdict"]`` when present), reasons/missing/checks from ``extra``."""
    raise NotImplementedError("WP-A: evaluators.metric_verdict")


__all__ = ["CausalRecoveryEvaluator", "DomainOracleEvaluator", "metric_verdict"]
