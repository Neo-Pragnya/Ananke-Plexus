"""The three-verdict release record (``ananke.tensegrity.release-record/1``) and its gate.

The gate is ``dhrithi.aggregate_verdict`` over named mandatory checks: ``AUTHORITY_CHECK_ID`` (status from
``models.authority_check_status``) and every ``MetricVerdict`` with ``mandatory=True``. Feasibility is never a
check. Dhrithi ``pass`` → PASS, ``inconclusive`` → REVIEW, ``fail`` → BLOCK (``models.gate_verdict_for``).
Tensegrity verdicts never pass through ``evals.policy.decisions.apply_gate_policy``, which coerces ``None`` to
0.0 and lets SKIPPED satisfy a required rule.

Owner: **WP-B**. Every body raises ``NotImplementedError("WP-B")`` until WP-B lands; signatures are frozen.
"""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

from ananke.plexus.evals.models.score import EvalScore
from ananke.plexus.evals.models.trace import AgentTrace
from ananke.plexus.tensegrity.models import (
    AdvisoryScore,
    ArtifactPin,
    AuthorityVerdict,
    EvidenceClass,
    FeasibilityVerdict,
    GateOutcome,
    MetricVerdict,
    OutcomeVerdict,
    PackagePin,
    RecordOutcome,
    RecordRequest,
    ReleaseRecord,
    RequirementRef,
)


def build_outcome(
    metrics: Sequence[MetricVerdict],
    *,
    trace: AgentTrace | None,
    case_input_sha256: str | None,
    evidence_class: EvidenceClass,
) -> OutcomeVerdict:
    """The outcome verdict: ``dhrithi.aggregate_verdict`` over the mandatory metrics gives ``status`` and
    ``missing``; ``trace_sha256`` and ``trace_complete`` come from ``trace``. Without dhrithi:
    ``availability="extra_missing"``, ``status=None``."""
    raise NotImplementedError("WP-B: record.build_outcome")


def outcome_metrics(scores: Sequence[EvalScore]) -> list[MetricVerdict]:
    """Scores from ``EvalRunner`` (native ``FailureRecognitionEvaluator`` plus the tensegrity evaluators) as metric
    verdicts, through ``evaluators.metric_verdict``. Metric ids are ``outcome.<metric>``; the domain oracle and
    the native failure-recognition metric are mandatory, the causal check is mandatory when it ran."""
    raise NotImplementedError("WP-B: record.outcome_metrics")


def decide_gate(
    authority: AuthorityVerdict,
    outcome: OutcomeVerdict,
    *,
    advisory: Sequence[AdvisoryScore] = (),
) -> GateOutcome:
    """The gate over ``AUTHORITY_CHECK_ID`` and the mandatory outcome metrics. An outcome that is not recorded
    contributes one ``unknown`` check ``outcome``. Without dhrithi: ``verdict="REVIEW"``,
    ``availability="extra_missing"``, every check id in ``missing``."""
    raise NotImplementedError("WP-B: record.decide_gate")


def build_record(
    *,
    release_id: str,
    deployment_id: str,
    run_id: str,
    requirement: RequirementRef,
    authority: AuthorityVerdict,
    feasibility: FeasibilityVerdict,
    outcome: OutcomeVerdict,
    artifacts: Sequence[ArtifactPin] = (),
    packages: Sequence[PackagePin] | None = None,
    advisory: Sequence[AdvisoryScore] = (),
) -> ReleaseRecord:
    """Assemble and seal a record: the gate from :func:`decide_gate`, ``packages`` default ``_optional.probe_all()``,
    ``created_at`` now (UTC), ``record_sha256`` from ``ReleaseRecord.compute_seal``."""
    raise NotImplementedError("WP-B: record.build_record")


def record_release(request: RecordRequest, *, project: Path) -> RecordOutcome:
    """The whole ``ananke tensegrity record`` pipeline: read the inputs, authority (WP-A adapter), feasibility
    (``samya_adapter.forecast``, or ``extra_missing``/``not_requested``), outcome (``EvalRunner`` with the
    evaluators), gate, seal, and ``TensegrityStore.write_record``. Needs dhrithi (``ExtraNotInstalledError``)."""
    raise NotImplementedError("WP-B: record.record_release")


__all__ = ["build_outcome", "build_record", "decide_gate", "outcome_metrics", "record_release"]
