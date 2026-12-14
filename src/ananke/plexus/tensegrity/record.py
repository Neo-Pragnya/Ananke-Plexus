"""The three-verdict release record (``ananke.tensegrity.release-record/1``) and its gate.

The gate is ``dhrithi.aggregate_verdict`` over named mandatory checks: ``AUTHORITY_CHECK_ID`` (status from
``models.authority_check_status``) and every ``MetricVerdict`` with ``mandatory=True``. Feasibility is never a
check. Dhrithi ``pass`` → PASS, ``inconclusive`` → REVIEW, ``fail`` → BLOCK (``models.gate_verdict_for``).
Tensegrity verdicts never pass through ``evals.policy.decisions.apply_gate_policy``, which coerces ``None`` to
0.0 and lets SKIPPED satisfy a required rule.

Which outcome metrics are mandatory (:func:`outcome_metrics`):

- the native ``FailureRecognitionEvaluator`` and the domain oracle, always;
- the causal-recovery check when it ran, that is when Dhrithi returned a causal status for it
  (``extra["dhrithi.status"]``);
- any score with ``EvalStatus.ERROR``: an evaluator that could not answer never passes silently.

Metric ids are ``outcome.<metric>``; a second score with the same metric gets ``outcome.<evaluator_id>.<metric>``.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

from pydantic import ValidationError

from ananke.plexus.evals.context import EvaluationContext
from ananke.plexus.evals.evaluators.base import error_score
from ananke.plexus.evals.evaluators.resilience.recovery import FailureRecognitionEvaluator
from ananke.plexus.evals.models.case import EvalCase
from ananke.plexus.evals.models.score import EvalScore, EvalStatus
from ananke.plexus.evals.models.trace import AgentTrace
from ananke.plexus.tensegrity import _optional, dhrithi_adapter, samya_adapter
from ananke.plexus.tensegrity import evaluators as _evaluators
from ananke.plexus.tensegrity.errors import (
    ExtraNotInstalledError,
    InvalidInputError,
    PackageError,
)
from ananke.plexus.tensegrity.models import (
    AUTHORITY_CHECK_ID,
    CAUSAL_RECOVERY_EVALUATOR_ID,
    DOMAIN_ORACLE_EVALUATOR_ID,
    META_CANDIDATE_EVENTS,
    META_CASE,
    META_ORACLE,
    AdvisoryScore,
    ArtifactKind,
    ArtifactPin,
    AuthorityVerdict,
    CheckStatus,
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
    authority_check_status,
    canonical_json,
    gate_verdict_for,
    trace_sha256,
)
from ananke.plexus.tensegrity.store import DHRITHI_MANIFEST_FILE, TensegrityStore

NATIVE_EVALUATOR_ID = FailureRecognitionEvaluator.id
OUTCOME_CHECK_ID = "outcome"
"""The single ``unknown`` check that stands for an outcome that was not recorded."""
CONTRACT_SCHEMA = "dhrithi.contract/1"

_ALWAYS_MANDATORY = frozenset({NATIVE_EVALUATOR_ID, DOMAIN_ORACLE_EVALUATOR_ID})
_METRIC_OF = {
    NATIVE_EVALUATOR_ID: "failure_recognition",
    DOMAIN_ORACLE_EVALUATOR_ID: "domain_oracle",
    CAUSAL_RECOVERY_EVALUATOR_ID: "causal_recovery",
}


def _value(status: Any) -> str:
    """A package enum member or string, as its plain value."""
    return str(getattr(status, "value", status))


# ── outcome ─────────────────────────────────────────────────────────────────────────────────────


def _mandatory(score: EvalScore) -> bool:
    if score.status == EvalStatus.ERROR:
        return True
    if score.evaluator_id in _ALWAYS_MANDATORY:
        return True
    if score.evaluator_id == CAUSAL_RECOVERY_EVALUATOR_ID:
        return "dhrithi.status" in score.extra
    return False


def outcome_metrics(scores: Sequence[EvalScore]) -> list[MetricVerdict]:
    """Scores from ``EvalRunner`` (native ``FailureRecognitionEvaluator`` plus the tensegrity evaluators) as metric
    verdicts, through ``evaluators.metric_verdict``. Metric ids are ``outcome.<metric>``; the domain oracle and
    the native failure-recognition metric are mandatory, the causal check is mandatory when it ran (Dhrithi
    returned a causal status), and an ``ERROR`` score is always mandatory."""
    taken: set[str] = set()
    out: list[MetricVerdict] = []
    for score in scores:
        metric_id = f"outcome.{score.metric}"
        if metric_id in taken:
            metric_id = f"outcome.{score.evaluator_id}.{score.metric}"
        taken.add(metric_id)
        out.append(
            _evaluators.metric_verdict(score, metric_id=metric_id, mandatory=_mandatory(score))
        )
    return out


def build_outcome(
    metrics: Sequence[MetricVerdict],
    *,
    trace: AgentTrace | None,
    case_input_sha256: str | None,
    evidence_class: EvidenceClass,
) -> OutcomeVerdict:
    """The outcome verdict: ``dhrithi.aggregate_verdict`` over the mandatory metrics gives ``status`` and
    ``missing``; ``trace_sha256`` and ``trace_complete`` come from ``trace``. Without dhrithi:
    ``availability="extra_missing"``, ``status=None``. With no mandatory metric: ``not_requested``."""
    base: dict[str, Any] = {
        "evidence_class": evidence_class,
        "metrics": list(metrics),
        "case_input_sha256": case_input_sha256,
        "trace_sha256": None if trace is None else trace_sha256(trace),
        "trace_complete": None if trace is None else getattr(trace, "complete", None),
    }
    mandatory = [mv for mv in metrics if mv.mandatory]
    if not mandatory:
        return OutcomeVerdict(availability="not_requested", **base)
    try:
        dhrithi = _optional.require("dhrithi")
    except ExtraNotInstalledError as exc:
        return OutcomeVerdict(
            availability="extra_missing", error_code=exc.code, error_message=exc.message, **base
        )
    try:
        verdict = dhrithi.aggregate_verdict(
            [{"check_id": mv.metric_id, "status": mv.status} for mv in mandatory]
        )
    except dhrithi.DhrithiError as exc:
        error = PackageError.wrap("dhrithi", exc)
        return OutcomeVerdict(
            availability="unsupported" if error.unsupported else "failed",
            error_code=error.code,
            error_message=error.message,
            **base,
        )
    return OutcomeVerdict(
        availability="recorded",
        status=_value(verdict.status),  # type: ignore[arg-type]
        missing=list(verdict.missing),
        **base,
    )


# ── gate ────────────────────────────────────────────────────────────────────────────────────────


def _checks(authority: AuthorityVerdict, outcome: OutcomeVerdict) -> list[tuple[str, CheckStatus]]:
    checks: list[tuple[str, CheckStatus]] = [
        (AUTHORITY_CHECK_ID, authority_check_status(authority))
    ]
    if outcome.availability == "recorded":
        checks.extend((mv.metric_id, mv.status) for mv in outcome.metrics if mv.mandatory)
    else:
        checks.append((OUTCOME_CHECK_ID, "unknown"))
    return checks


def decide_gate(
    authority: AuthorityVerdict,
    outcome: OutcomeVerdict,
    *,
    advisory: Sequence[AdvisoryScore] = (),
) -> GateOutcome:
    """The gate over ``AUTHORITY_CHECK_ID`` and the mandatory outcome metrics. An outcome that is not recorded
    contributes one ``unknown`` check ``outcome``. Without dhrithi: ``verdict="REVIEW"``,
    ``availability="extra_missing"``, every check id in ``missing``. Advisory scores are carried, never read."""
    checks = _checks(authority, outcome)
    ids = [check_id for check_id, _ in checks]
    try:
        dhrithi = _optional.require("dhrithi")
    except ExtraNotInstalledError:
        return GateOutcome(
            verdict="REVIEW",
            availability="extra_missing",
            mandatory=ids,
            missing=list(ids),
            advisory=list(advisory),
        )
    try:
        verdict = dhrithi.aggregate_verdict(
            [{"check_id": check_id, "status": status} for check_id, status in checks],
            [{"name": a.name, "value": a.value} for a in advisory],
        )
    except dhrithi.DhrithiError as exc:
        raise PackageError.wrap("dhrithi", exc) from exc
    status = _value(verdict.status)
    return GateOutcome(
        verdict=gate_verdict_for(status),  # type: ignore[arg-type]
        availability="recorded",
        status=status,  # type: ignore[arg-type]
        mandatory=ids,
        passed=list(verdict.passed),
        failed=list(verdict.failed),
        missing=list(verdict.missing),
        total=verdict.total,
        advisory=[AdvisoryScore(name=a.name, value=a.value) for a in verdict.advisory],
    )


# ── the record ──────────────────────────────────────────────────────────────────────────────────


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
    record = ReleaseRecord(
        release_id=release_id,
        deployment_id=deployment_id,
        run_id=run_id,
        requirement=requirement,
        packages=list(_optional.probe_all() if packages is None else packages),
        authority=authority,
        feasibility=feasibility,
        outcome=outcome,
        gate=decide_gate(authority, outcome, advisory=advisory),
        artifacts=list(artifacts),
        created_at=datetime.now(UTC),
    )
    return record.sealed()


# ── evaluation (shared with replay) ─────────────────────────────────────────────────────────────


def evaluate_trace(
    trace: AgentTrace,
    *,
    case: dhrithi_adapter.SanitizedCase | None,
    events: Sequence[Mapping[str, Any]] | None = None,
    oracle: Mapping[str, Any] | None = None,
    project_root: Path,
) -> list[EvalScore]:
    """Run the native failure recognition, the causal-recovery check and (with a case) the domain oracle on one
    trace, as ``EvalRunner`` does (an evaluator that raises gives an ``ERROR`` score), without its gate policy."""
    evaluators: list[Any] = [FailureRecognitionEvaluator(), _evaluators.CausalRecoveryEvaluator()]
    metadata: dict[str, Any] = {}
    if case is not None:
        evaluators.append(_evaluators.DomainOracleEvaluator(oracle))
        metadata[META_CASE] = case.document
        if events is not None:
            metadata[META_CANDIDATE_EVENTS] = [dict(e) for e in events]
        if oracle is not None:
            metadata[META_ORACLE] = dict(oracle)
    eval_case = EvalCase(
        id=case.case_id if case is not None else trace.run_id,
        input=case.document.get("synthetic_request") if case is not None else None,
        metadata=metadata,
    )
    context = EvaluationContext(project_root=project_root)
    scores: list[EvalScore] = []
    for evaluator in evaluators:
        try:
            scores.extend(evaluator.evaluate(case=eval_case, trace=trace, context=context))
        except Exception as exc:  # as EvalRunner does: a failing evaluator is an ERROR score
            evaluator_id = str(getattr(evaluator, "id", "unknown"))
            scores.append(
                error_score(
                    evaluator_id,
                    str(getattr(evaluator, "dimension", "unknown")),
                    _METRIC_OF.get(evaluator_id, "evaluate"),
                    f"{type(exc).__name__}: {exc}",
                )
            )
    return scores


# ── record_release: the whole pipeline ──────────────────────────────────────────────────────────


def _read(path: str, what: str) -> tuple[bytes, Any]:
    try:
        data = Path(path).read_bytes()
    except OSError as exc:
        raise InvalidInputError(
            f"cannot read the {what} file {path}: {exc.strerror or exc}", path
        ) from exc
    try:
        return data, json.loads(data)
    except ValueError as exc:
        raise InvalidInputError(f"the {what} file {path} is not JSON: {exc}", path) from exc


def _object(path: str, what: str) -> tuple[bytes, dict[str, Any]]:
    data, doc = _read(path, what)
    if not isinstance(doc, dict):
        raise InvalidInputError(f"the {what} file {path} must hold a JSON object", path)
    return data, doc


def _events(path: str, what: str) -> list[tuple[bytes, dict[str, Any]]]:
    """A file of one event object (kept byte for byte) or a JSON array of event objects."""
    data, doc = _read(path, what)
    if isinstance(doc, dict):
        return [(data, doc)]
    if isinstance(doc, list) and all(isinstance(e, dict) for e in doc):
        return [(_pretty(e), e) for e in doc]
    raise InvalidInputError(
        f"the {what} file {path} must hold an event object or an array of them", path
    )


def _pretty(doc: Any) -> bytes:
    return (json.dumps(doc, indent=2, sort_keys=True, ensure_ascii=False) + "\n").encode("utf-8")


def _run_id() -> str:
    """As evidence bundles name their runs: UTC time plus eight hex digits."""
    return datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ") + "-" + uuid4().hex[:8]


def _relative(path: Path, root: Path) -> str:
    try:
        return path.resolve().relative_to(root.resolve()).as_posix()
    except ValueError:
        return path.as_posix()


class _Pins:
    """Collects the record's artifact pins and the bytes of each pinned file."""

    def __init__(self, dhrithi: Any) -> None:
        self._dhrithi = dhrithi
        self.artifacts: list[ArtifactPin] = []
        self.files: dict[str, bytes] = {}

    def add(self, name: str, kind: ArtifactKind, data: bytes, sha256: str | None = None) -> None:
        path = f"{name}.json"
        if (
            sha256 is None
        ):  # a Dhrithi manifest kind, or a plain file: the digest Dhrithi lists it under
            listed = (
                kind
                if kind in ("contract_bundle", "capability_receipt", "decision_event")
                else "file"
            )
            try:
                sha256 = self._dhrithi.artifact_digest(listed, data)
            except self._dhrithi.DhrithiError as exc:
                raise PackageError.wrap("dhrithi", exc) from exc
        self.artifacts.append(ArtifactPin(name=name, kind=kind, sha256=str(sha256), path=path))
        self.files[path] = data


def record_release(request: RecordRequest, *, project: Path) -> RecordOutcome:
    """The whole ``ananke tensegrity record`` pipeline: read the inputs, authority (WP-A adapter), feasibility
    (``samya_adapter.forecast``, or ``extra_missing``/``not_requested``), outcome (the evaluators), gate, seal, and
    ``TensegrityStore.write_record``. Needs dhrithi (``ExtraNotInstalledError``).

    Every input is read and checked before anything is written: an unreadable file, a file that is not JSON or a
    trace that is not an ``AgentTrace`` is ``InvalidInputError``; ``model`` without ``scenario`` (or the reverse)
    too. A model or scenario samya refuses is recorded as ``feasibility.availability="failed"`` with samya's code;
    samya missing or disabled as ``"extra_missing"``. A stored forecast whose seal fails raises
    ``SealMismatchError``.
    """
    dhrithi = _optional.require("dhrithi")

    # 1. read everything first
    req_bytes, requirements = _object(request.requirements, "requirements")
    receipt_bytes, receipt = _object(request.receipt, "receipt")
    decisions = [ev for path in request.decisions for ev in _events(path, "decision")]
    if (request.model is None) != (request.scenario is None):
        raise InvalidInputError("a forecast needs both a SAMYA model and a scenario")
    model = None if request.model is None else _object(request.model, "SAMYA model")
    scenario = None if request.scenario is None else _object(request.scenario, "SAMYA scenario")
    trace: AgentTrace | None = None
    if request.trace is not None:
        _, trace_doc = _object(request.trace, "trace")
        try:
            trace = AgentTrace.model_validate(trace_doc)
        except ValidationError as exc:
            raise InvalidInputError(
                f"the trace file {request.trace} is not an AgentTrace: {exc}", request.trace
            ) from exc
    case_doc = None if request.case is None else _object(request.case, "case")[1]
    events_in = None
    events_bytes = b""
    if request.candidate_events is not None:
        events_bytes, events_doc = _read(request.candidate_events, "candidate events")
        if not isinstance(events_doc, list):
            raise InvalidInputError(
                f"the candidate events file {request.candidate_events} must hold a JSON array",
                request.candidate_events,
            )
        events_in = events_doc

    store = TensegrityStore.for_project(project)
    run_id = request.run_id or _run_id()
    pins = _Pins(dhrithi)

    # 2. authority (Dhrithi coverage)
    if requirements.get("schema") == CONTRACT_SCHEMA:
        bundle: dict[str, Any] | None = requirements
        bundle_bytes = req_bytes
    else:
        bundle, bundle_bytes = None, b""
    try:
        if bundle is None:
            compiled = dhrithi_adapter.compile_bundle(requirements, request.release_id)
            bundle, bundle_bytes = compiled.bundle, _pretty(compiled.bundle)
        authority = dhrithi_adapter.authority(
            bundle,
            receipt,
            release_id=request.release_id,
            deployment_id=request.deployment_id,
            events=[doc for _, doc in decisions] or None,
            store=store,
        )
    except PackageError as error:
        authority = AuthorityVerdict(
            availability="unsupported" if error.unsupported else "failed",
            release_id=request.release_id,
            deployment_id=request.deployment_id,
            error_code=error.code,
            error_message=error.message,
        )
    if bundle is not None:
        pins.add("bundle", "contract_bundle", bundle_bytes)
    pins.add("receipt", "capability_receipt", receipt_bytes)
    for index, (data, _) in enumerate(decisions, start=1):
        pins.add(f"decision-{index:02d}", "decision_event", data)

    # 3. feasibility (SAMYA, optional; recorded, never a gate check)
    result: dict[str, Any] | None = None
    if model is None or scenario is None:
        feasibility = samya_adapter.not_recorded(None, "not_requested")
    else:
        try:
            feasibility, result = samya_adapter.allocate(model[1], scenario[1], store=store)
        except ExtraNotInstalledError as exc:
            feasibility = samya_adapter.not_recorded(
                scenario[1], "extra_missing", error_code=exc.code, error_message=exc.message
            )
        except PackageError as error:
            feasibility = samya_adapter.not_recorded(
                scenario[1], "failed", error_code=error.code, error_message=error.message
            )
        if feasibility.availability == "recorded":
            pins.add("model", "samya_model", model[0], feasibility.model_sha256)
            pins.add("scenario", "samya_scenario", scenario[0], feasibility.scenario_sha256)
        else:
            pins.add("model", "file", model[0])
            pins.add("scenario", "file", scenario[0])
        if result is not None and feasibility.result_sha256 is not None:
            data = (json.dumps(result, sort_keys=True, ensure_ascii=False) + "\n").encode("utf-8")
            pins.add("forecast", "samya_result", data, feasibility.result_sha256)

    # 4. delivered outcome (Plexus's own evaluation)
    sanitized = None if case_doc is None else dhrithi_adapter.sanitize_case(case_doc)
    case_sha = None if sanitized is None else sanitized.input_sha256
    if trace is None:
        outcome = OutcomeVerdict(
            availability="not_requested",
            evidence_class=request.evidence_class,
            case_input_sha256=case_sha,
        )
    else:
        scores = evaluate_trace(
            trace, case=sanitized, events=events_in, oracle=request.oracle, project_root=project
        )
        outcome = build_outcome(
            outcome_metrics(scores),
            trace=trace,
            case_input_sha256=case_sha,
            evidence_class=request.evidence_class,
        )
        trace_bytes = canonical_json(trace.model_dump(mode="json")).encode("utf-8")
        pins.add("trace", "agent_trace", trace_bytes, outcome.trace_sha256)
    if sanitized is not None:
        pins.add("case", "regression_case", _pretty(sanitized.document), sanitized.input_sha256)
    if events_in is not None:
        pins.add("candidate-events", "file", events_bytes)

    # 5. gate, seal, store
    record = build_record(
        release_id=request.release_id,
        deployment_id=request.deployment_id,
        run_id=run_id,
        requirement=RequirementRef(id=request.requirement_id, spec_hash=request.spec_hash),
        authority=authority,
        feasibility=feasibility,
        outcome=outcome,
        artifacts=pins.artifacts,
        advisory=request.advisory,
    )
    record_dir = store.write_record(record, pins.files)
    return RecordOutcome(
        record=record,
        record_dir=_relative(record_dir, project),
        manifest_path=_relative(record_dir / DHRITHI_MANIFEST_FILE, project),
    )


__all__ = [
    "NATIVE_EVALUATOR_ID",
    "OUTCOME_CHECK_ID",
    "build_outcome",
    "build_record",
    "decide_gate",
    "evaluate_trace",
    "outcome_metrics",
    "record_release",
]
