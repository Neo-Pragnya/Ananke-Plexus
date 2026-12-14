"""The frozen contract of the SAMYA and Dhrithi integration: every record Plexus writes or returns.

Rules every model here follows:

- ``extra="forbid"``: an unknown field is an error, in both directions (reading a stored record and building one).
- **Unknown is never zero.** No numeric field defaults to ``0``. ``None`` means not known (not assessed, not
  requested, the package was missing or failed); ``availability`` and ``status`` say which.
- **Package values are verbatim.** Statuses, reason codes, digests and decimal strings are copied from what
  ``samya`` or ``dhrithi`` returned, never recomputed or renamed by Plexus. The ``Literal`` types below list the
  values the 0.1.x packages return (checked against 0.1.1).
- **Three verdicts, never one score.** Authority (Dhrithi coverage), feasibility (the SAMYA estimate) and delivered
  outcome (Plexus's own evaluation) are separate fields. The gate is a policy outcome over named mandatory checks
  (authority coverage and outcome metrics); feasibility is recorded and never gates.

This module imports neither ``samya`` nor ``dhrithi``; it may import Plexus's own models.
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime
from typing import Any, Final, Literal

from pydantic import BaseModel, ConfigDict, Field

from ananke.plexus.evals.models.trace import AgentTrace

# ── schema names ────────────────────────────────────────────────────────────────────────────────

RELEASE_RECORD_SCHEMA: Final = "ananke.tensegrity.release-record/1"
DECISION_IMPORT_SCHEMA: Final = "ananke.tensegrity.decision-import/1"
PAIRED_REPLAY_SCHEMA: Final = "ananke.tensegrity.paired-replay/1"
VERIFICATION_SCHEMA: Final = "ananke.tensegrity.verification/1"
DOCTOR_SCHEMA: Final = "ananke.tensegrity.doctor/1"
PINS_SCHEMA: Final = "ananke.tensegrity.pins/1"
CROSSWALK_SCHEMA: Final = "ananke.tensegrity.crosswalk/1"
CROSSWALK_REPORT_SCHEMA: Final = "ananke.tensegrity.crosswalk-report/1"
STORE_INDEX_SCHEMA: Final = "ananke.tensegrity.store-index/1"

DOMAIN_ORACLE_EVALUATOR_ID = "ananke.tensegrity.domain_oracle"
CAUSAL_RECOVERY_EVALUATOR_ID = "ananke.tensegrity.causal_recovery"
EVALUATOR_VERSION = "1"

AUTHORITY_CHECK_ID = "authority.coverage"
"""The mandatory gate check fed by :class:`AuthorityVerdict` (see :func:`authority_check_status`)."""

DEFAULT_TENANT = "ananke"
"""The Dhrithi evidence-store tenant Plexus imports decisions under unless told otherwise."""

# ``EvalCase.metadata`` keys the tensegrity evaluators read.
META_CASE = "tensegrity.case"
"""A ``dhrithi.regression-candidate/1`` or an already sanitized ``dhrithi.regression-case/1`` document."""
META_CANDIDATE_EVENTS = "tensegrity.candidate_events"
"""Optional: the behaviour under test as guide-domain events (``candidate["events"]`` for ``evaluate_case``)."""
META_ORACLE = "tensegrity.oracle"
"""Optional: the oracle mapping ``{"kind", "expected"?, "layer"?, "revision"?}``; default ``{"kind": "full_recovery"}``."""
META_CAUSAL = "tensegrity.causal"
"""Optional for the causal evaluator: ``{"failure": span_id, "recovery": span_id}``; default: first span with an
``error`` attribute and the first later span with a ``recovery`` attribute."""


def decision_span_id(producer: str, event_id: str) -> str:
    """The ``AgentSpan.span_id`` of an imported Dhrithi decision: ``dhrithi:{producer}:{event_id}``.

    The pair ``(producer, event_id)`` is Dhrithi's redelivery key, so the span keeps the event's identity.
    """
    return f"dhrithi:{producer}:{event_id}"


# ── canonical JSON (the record seal) ────────────────────────────────────────────────────────────


def canonical_json(obj: Any) -> str:
    """Plexus's own compact sorted-key JSON, byte for byte the app facade's ``_canonical`` (``app.py``).

    Used only for seals Plexus owns (``record_sha256``, ``trace_sha256``, ``report_sha256``). Package seals
    (``result_sha256``, ``bundle_sha256``, ...) are computed and checked by the packages, never here.
    """
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def canonical_sha256(obj: Any) -> str:
    """Lowercase hex SHA-256 of :func:`canonical_json` encoded as UTF-8."""
    return hashlib.sha256(canonical_json(obj).encode("utf-8")).hexdigest()


def trace_sha256(trace: AgentTrace) -> str:
    """The digest Plexus pins for an ``AgentTrace``: :func:`canonical_sha256` of ``trace.model_dump(mode="json")``."""
    return canonical_sha256(trace.model_dump(mode="json"))


# ── shared types ────────────────────────────────────────────────────────────────────────────────

Availability = Literal["recorded", "not_requested", "extra_missing", "unsupported", "failed"]
"""Why a verdict holds what it holds.

- ``recorded``: the package (or Plexus's evaluation) ran and the verdict holds its output.
- ``not_requested``: the caller gave no input for it (for example no SAMYA model and scenario).
- ``extra_missing``: the package is not installed or is disabled by ``ANANKE_TENSEGRITY_DISABLE``.
- ``unsupported``: the package refused the input as unsupported (``PackageError.unsupported``) or returned a value
  this contract does not know.
- ``failed``: the package raised; ``error_code`` holds its code verbatim.
"""

EvidenceClass = Literal["capability_claim", "simulated", "executed_fixture", "observed", "proposed"]
"""Evidence labels. ``capability_claim``: what a runtime's receipt claims. ``simulated``: computed by a model.
``executed_fixture``: produced by running real code on a synthetic fixture. ``observed``: from a real runtime.
``proposed``: specified, not built."""

CoverageStatus = Literal[
    "supported", "insufficient_coverage", "identity_mismatch", "unsupported_major"
]
"""``dhrithi.CoverageStatus`` values, verbatim."""

RuleAssessment = Literal["supported", "observe_only", "unsupported", "not_claimed", "not_evaluated"]
"""``dhrithi.RuleAssessment`` values, verbatim."""

AllocationStatus = Literal["complete", "partial", "unknown", "resource_limited"]
"""``samya.AllocationStatus`` values, verbatim. ``partial`` includes a closed route mask (``recovered`` 0,
``decided_by`` ``ineligible``); ``unknown`` means a missing measurement could change the total."""

ImportStatus = Literal["accepted", "duplicate", "conflict"]
"""``dhrithi.ImportStatus`` values, verbatim."""

CheckStatus = Literal["pass", "fail", "unknown"]
"""``dhrithi.CheckStatus`` values: the status of one mandatory check given to ``aggregate_verdict``."""

VerdictStatus = Literal["pass", "fail", "inconclusive"]
"""``dhrithi.VerdictStatus`` values, verbatim."""

VerificationStatus = Literal[
    "verified", "missing_evidence", "invalid_evidence", "integrity_conflict"
]
"""``dhrithi.VerificationStatus`` values, best to worst. Plexus uses the same four for its own checks."""

GateVerdict3 = Literal["PASS", "REVIEW", "BLOCK"]
"""The release gate's verdict: Dhrithi ``pass`` → PASS, ``inconclusive`` → REVIEW, ``fail`` → BLOCK."""

ArtifactKind = Literal[
    "contract_bundle",
    "capability_receipt",
    "decision_event",
    "file",
    "samya_model",
    "samya_scenario",
    "samya_result",
    "agent_trace",
    "regression_case",
    "release_record",
    "dhrithi_manifest",
]
"""The first four are Dhrithi manifest kinds (``dhrithi.provenance.ARTIFACT_KINDS``) and are listed in the
record's ``dhrithi-manifest.json`` under that kind. The others are Plexus kinds; in the Dhrithi manifest they are
listed as kind ``file``."""


class _Model(BaseModel):
    model_config = ConfigDict(
        extra="forbid", serialize_by_alias=True, validate_by_name=True, validate_by_alias=True
    )


# ── package identity ────────────────────────────────────────────────────────────────────────────


class PackagePin(_Model):
    """One optional package as this environment has it. Built by ``_optional.probe``; never imports to fill
    ``installed``/``version``/``files_sha256`` (``importable`` is filled only when an import check was asked for).
    """

    name: Literal["samya", "dhrithi"] = Field(description="Distribution and import name.")
    requirement: str = Field(description='The extra\'s requirement, e.g. "samya>=0.1.1,<0.2".')
    installed: bool = Field(
        description="A distribution of this name is installed (importlib.metadata)."
    )
    disabled: bool = Field(
        description="Named in ANANKE_TENSEGRITY_DISABLE; treated as not installed."
    )
    version: str | None = Field(
        default=None, description="Installed distribution version; None if not installed."
    )
    in_range: bool | None = Field(
        default=None,
        description="Version satisfies `requirement`; None when not installed or the version is not plain X.Y.Z.",
    )
    files_sha256: str | None = Field(
        default=None,
        description=(
            "SHA-256 over the installed distribution's RECORD entries for files inside the import package, "
            "one 'path,hash' line each, sorted: identifies the exact installed code, independent of the "
            "installer. None if not installed or RECORD lacks a hash."
        ),
    )
    importable: bool | None = Field(
        default=None, description="Import succeeded; None when not checked."
    )
    import_error: str | None = Field(
        default=None, description="The import exception text when importable is False."
    )

    @property
    def usable(self) -> bool:
        """Installed, not disabled, and (if checked) importable."""
        return self.installed and not self.disabled and self.importable is not False


class DoctorReport(_Model):
    """``ananke tensegrity doctor --json``."""

    schema_: Literal["ananke.tensegrity.doctor/1"] = Field(default=DOCTOR_SCHEMA, alias="schema")
    disable_env: str | None = Field(
        description="The raw value of ANANKE_TENSEGRITY_DISABLE, None if unset."
    )
    packages: list[PackagePin]


class ArtifactPin(_Model):
    """One file a record pins. ``sha256`` is the identity digest of that kind: the package's own digest for a
    package record (``bundle_sha256``, ``result_sha256``, Dhrithi ``artifact_digest`` for receipts and decisions),
    :func:`trace_sha256` for a trace, the raw-byte SHA-256 for ``file``. ``path`` is relative to the record
    directory (or the store's object path when the artifact lives only in the object store)."""

    name: str
    kind: ArtifactKind
    sha256: str
    path: str


# ── the three verdicts ──────────────────────────────────────────────────────────────────────────


class CoverageReason(_Model):
    """A ``dhrithi.Reason`` verbatim: report-level reason such as an identity mismatch."""

    code: str
    field: str
    expected: str | None
    found: str | None


class CoverageMismatch(_Model):
    """A ``dhrithi.Mismatch`` verbatim: a claimed value differing from the rule's requirement."""

    field: str
    required: str
    claimed: str


class RuleCoverageEntry(_Model):
    """A ``dhrithi.RuleCoverage`` verbatim. ``exercised`` is None when no decision events were given."""

    rule_id: str
    source_id: str
    assessment: RuleAssessment
    exercised: int | None
    mismatches: list[CoverageMismatch] = Field(default_factory=list)


class AuthorityVerdict(_Model):
    """Authority: does the runtime claim to enforce the compiled contract at this deployment? From
    ``dhrithi.compile_contract`` and ``dhrithi.assess_coverage``. Owner: ``dhrithi_adapter.authority`` (WP-A)."""

    availability: Availability
    evidence_class: Literal["capability_claim"] = "capability_claim"
    status: CoverageStatus | None = Field(
        default=None, description="CoverageReport.status verbatim."
    )
    release_id: str = Field(description="The release the bundle was compiled for (input).")
    deployment_id: str = Field(description="The deployment the receipt must come from (input).")
    bundle_sha256: str | None = Field(default=None, description="ContractBundle.bundle_sha256.")
    receipt_sha256: str | None = Field(default=None, description="dhrithi.content_digest(receipt).")
    preventive_covered: int | None = Field(
        default=None, description="CoverageReport.preventive.covered."
    )
    preventive_total: int | None = Field(
        default=None, description="CoverageReport.preventive.total."
    )
    observational_covered: int | None = Field(
        default=None, description="CoverageReport.observational.covered."
    )
    observational_total: int | None = Field(
        default=None, description="CoverageReport.observational.total."
    )
    exercised: int | None = Field(
        default=None,
        description="Sum of the rules' `exercised` counts; None when no events were given or any rule's is None.",
    )
    unmatched_events: int | None = Field(
        default=None, description="CoverageReport.unmatched_events verbatim."
    )
    evidence: dict[str, str] = Field(
        default_factory=dict,
        description="CoverageReport.evidence verbatim: supported / exercised / complete → how each was assessed.",
    )
    rules: list[RuleCoverageEntry] = Field(default_factory=list)
    reasons: list[CoverageReason] = Field(default_factory=list)
    error_code: str | None = Field(
        default=None, description="The package error code when availability is failed/unsupported."
    )
    error_message: str | None = None


class LimitingEntry(_Model):
    """A ``samya.LimitingConstraint`` verbatim: ``eligibility``, ``route_capacity`` or ``shared_resource``."""

    kind: str
    id: str
    available: int


class MissingInputEntry(_Model):
    """A ``samya.MissingInput`` verbatim: an input whose absence made the result unknown."""

    input: str
    reason: str
    observed_at: str | None
    age_s: int | None


class FeasibilityVerdict(_Model):
    """Feasibility: how much displaced demand the fallback could carry, from ``samya.allocate_capacity``. Recorded,
    never gates. Owner: ``samya_adapter.forecast`` (WP-B)."""

    availability: Availability
    evidence_class: Literal["simulated"] = "simulated"
    status: AllocationStatus | None = Field(
        default=None, description="AllocationResult.status verbatim."
    )
    decided_by: str | None = Field(
        default=None,
        description="AllocationResult.decided_by verbatim (e.g. capacity_bound, ineligible).",
    )
    demand: int | None = Field(default=None, description="AllocationResult.demand.")
    recovered: int | None = Field(
        default=None, description="AllocationResult.recovered; None when unknown."
    )
    unmet: int | None = Field(
        default=None, description="AllocationResult.unmet; None when unknown."
    )
    unit: str | None = Field(
        default=None, description="AllocationResult.unit (else the scenario's unit)."
    )
    limiting: list[LimitingEntry] = Field(default_factory=list)
    missing_inputs: list[MissingInputEntry] = Field(default_factory=list)
    route_mask: dict[str, bool] | None = Field(
        default=None,
        description="The scenario's `eligibility` mask (input), known even when samya is missing.",
    )
    eligibility_ref: str | None = Field(
        default=None, description="The scenario's eligibility_ref, if given."
    )
    model_id: str | None = None
    scenario_id: str | None = None
    model_sha256: str | None = Field(default=None, description="AllocationResult.model_sha256.")
    scenario_sha256: str | None = Field(
        default=None, description="AllocationResult.scenario_sha256."
    )
    input_sha256: str | None = Field(default=None, description="AllocationResult.input_sha256.")
    result_sha256: str | None = Field(
        default=None,
        description="AllocationResult.result_sha256: the result's seal; the store key.",
    )
    result_schema: str | None = Field(
        default=None, description="AllocationResult.schema, e.g. samya.allocation-result/1."
    )
    solver_name: str | None = Field(default=None, description="AllocationResult.solver.name.")
    solver_version: str | None = Field(
        default=None,
        description="AllocationResult.solver.version (it is inside the seal: result_sha256 differs by version).",
    )
    seal_verified: bool | None = Field(
        default=None,
        description="samya.compare accepted the stored result's seal; None when not checked.",
    )
    error_code: str | None = None
    error_message: str | None = None


class MetricVerdict(_Model):
    """One outcome metric. ``status`` is the mandatory-check status given to ``dhrithi.aggregate_verdict``;
    ``source_status`` the evaluator's own status verbatim.

    Mapping (fixed): an ``EvalStatus`` of ``pass``/``warn`` → ``pass``; ``fail`` → ``fail``;
    ``review``/``error``/``skipped`` → ``unknown`` (a skipped check never satisfies a mandatory one). A Dhrithi
    ``VerdictStatus`` ``pass``/``fail`` → same; ``inconclusive`` → ``unknown``.
    """

    metric_id: str = Field(description="The gate check id, e.g. 'outcome.domain_oracle'.")
    evaluator_id: str
    evaluator_version: str
    status: CheckStatus
    source_status: str = Field(description="EvalStatus value or Dhrithi verdict, verbatim.")
    mandatory: bool = Field(description="Feeds the gate as a mandatory check.")
    reasons: list[str] = Field(
        default_factory=list, description="Reason codes verbatim (e.g. after_deadline)."
    )
    missing: list[str] = Field(
        default_factory=list, description="Checks without evidence (Dhrithi `missing`)."
    )
    checks: dict[str, str] = Field(
        default_factory=dict, description="Dhrithi per-check statuses verbatim."
    )


class OutcomeVerdict(_Model):
    """Delivered outcome: Plexus's own evaluation of the trace (native evaluators plus the tensegrity evaluators).
    ``status`` comes from ``dhrithi.aggregate_verdict`` over the metrics marked mandatory. Owner: built by
    ``record.build_outcome`` (WP-B) from evaluator scores (WP-A)."""

    availability: Availability
    status: VerdictStatus | None = Field(
        default=None, description="Aggregate over mandatory metrics; None when not recorded."
    )
    evidence_class: EvidenceClass = Field(
        description="executed_fixture for the guide fixtures; observed for real traces."
    )
    metrics: list[MetricVerdict] = Field(default_factory=list)
    missing: list[str] = Field(
        default_factory=list,
        description="Mandatory metric ids without evidence (aggregate `missing`).",
    )
    case_input_sha256: str | None = Field(
        default=None, description="RegressionCase.input_sha256 of the sanitized case."
    )
    trace_sha256: str | None = Field(
        default=None, description="trace_sha256() of the evaluated trace."
    )
    trace_complete: bool | None = Field(
        default=None, description="AgentTrace.complete of the evaluated trace; None = not stated."
    )
    error_code: str | None = None
    error_message: str | None = None


class AdvisoryScore(_Model):
    """A ``dhrithi.Advisory`` verbatim: carried through the gate, never read. ``value`` is an exact decimal string."""

    name: str
    value: str


class GateOutcome(_Model):
    """The release gate: a policy outcome over named mandatory checks, from ``dhrithi.aggregate_verdict``.
    Feasibility is never one of the checks. Owner: ``record.decide_gate`` (WP-B)."""

    verdict: GateVerdict3
    availability: Availability = Field(
        description="extra_missing when dhrithi was unavailable (verdict is then REVIEW)."
    )
    status: VerdictStatus | None = Field(default=None, description="Verdict.status verbatim.")
    mandatory: list[str] = Field(default_factory=list, description="The check ids given, in order.")
    passed: list[str] = Field(default_factory=list)
    failed: list[str] = Field(default_factory=list)
    missing: list[str] = Field(default_factory=list)
    total: int | None = Field(default=None, description="Verdict.total.")
    advisory: list[AdvisoryScore] = Field(default_factory=list)


def gate_verdict_for(status: VerdictStatus | None) -> GateVerdict3:
    """The fixed mapping from a Dhrithi verdict to the gate: pass → PASS, fail → BLOCK, else REVIEW."""
    if status == "pass":
        return "PASS"
    if status == "fail":
        return "BLOCK"
    return "REVIEW"


def authority_check_status(authority: AuthorityVerdict) -> CheckStatus:
    """The fixed mapping from authority to its mandatory check: ``supported`` → pass; ``insufficient_coverage`` or
    ``identity_mismatch`` → fail; anything else (unsupported major, not recorded) → unknown."""
    if authority.availability != "recorded" or authority.status is None:
        return "unknown"
    if authority.status == "supported":
        return "pass"
    if authority.status in ("insufficient_coverage", "identity_mismatch"):
        return "fail"
    return "unknown"


# ── the release record ──────────────────────────────────────────────────────────────────────────


class RequirementRef(_Model):
    """The requirement the release answers: Plexus requirement id and spec hash (None if not known)."""

    id: str
    spec_hash: str | None = None


class ReleaseRecord(_Model):
    """``ananke.tensegrity.release-record/1``: three independent verdicts and the gate for one release at one
    deployment, tied to artifact identity. ``record_sha256`` seals everything except the envelope
    (``created_at``) and itself: see :meth:`seal_payload`."""

    schema_: Literal["ananke.tensegrity.release-record/1"] = Field(
        default=RELEASE_RECORD_SCHEMA, alias="schema"
    )
    release_id: str
    deployment_id: str
    run_id: str
    requirement: RequirementRef
    packages: list[PackagePin]
    authority: AuthorityVerdict
    feasibility: FeasibilityVerdict
    outcome: OutcomeVerdict
    gate: GateOutcome
    artifacts: list[ArtifactPin] = Field(default_factory=list)
    record_sha256: str = Field(default="", description="compute_seal(); empty only before sealing.")
    created_at: datetime | None = Field(
        default=None, description="Envelope: when it was written; outside the seal."
    )

    def seal_payload(self) -> dict[str, Any]:
        """The sealed body: the JSON form without ``record_sha256`` and ``created_at``."""
        return self.model_dump(mode="json", exclude={"record_sha256", "created_at"})

    def compute_seal(self) -> str:
        """:func:`canonical_sha256` of :meth:`seal_payload`."""
        return canonical_sha256(self.seal_payload())

    def sealed(self) -> ReleaseRecord:
        """A copy with ``record_sha256`` set to :meth:`compute_seal`."""
        return self.model_copy(update={"record_sha256": self.compute_seal()})

    def seal_ok(self) -> bool:
        """The stored seal matches the content."""
        return bool(self.record_sha256) and self.record_sha256 == self.compute_seal()


class RecordRequest(_Model):
    """Everything ``ananke tensegrity record`` (and the app-facade run kind ``tensegrity.record``) takes. Paths are
    files (relative to the working directory or absolute); each is read once and pinned by digest.

    Authority needs ``requirements`` (a Dhrithi requirement set, or a compiled ``dhrithi.contract/1`` bundle) and
    ``receipt``. Feasibility needs both ``model`` and ``scenario`` (else ``not_requested``). Outcome needs
    ``trace``; ``case`` adds the domain oracle and ``case_input_sha256``.
    """

    release_id: str
    deployment_id: str
    requirement_id: str
    spec_hash: str | None = None
    run_id: str | None = Field(
        default=None, description="Default: generated as for evidence bundles."
    )
    requirements: str
    receipt: str
    decisions: list[str] = Field(
        default_factory=list, description="Decision event files (counted as exercised)."
    )
    model: str | None = None
    scenario: str | None = None
    trace: str | None = None
    case: str | None = None
    candidate_events: str | None = Field(
        default=None, description="Optional behaviour-under-test events file."
    )
    oracle: dict[str, Any] | None = Field(
        default=None, description='Default {"kind": "full_recovery"}.'
    )
    advisory: list[AdvisoryScore] = Field(default_factory=list)
    evidence_class: EvidenceClass = "executed_fixture"


class RecordOutcome(_Model):
    """What ``record_release`` returns: the sealed record and where it was written (relative to the project)."""

    record: ReleaseRecord
    record_dir: str
    manifest_path: str


# ── decision import ─────────────────────────────────────────────────────────────────────────────


class ConflictEntry(_Model):
    """A ``dhrithi.ConflictRecord`` verbatim (``conflicting_payload`` is not copied)."""

    conflict_id: int
    original_sequence: int
    original_sha256: str
    conflicting_sha256: str


class ImportedDecision(_Model):
    """One delivered event and what Dhrithi did with it (``ImportOutcome`` verbatim) plus the span it became."""

    producer: str
    event_id: str
    status: ImportStatus
    sequence: int = Field(
        description="ImportReceipt.sequence (the original's, for a duplicate or conflict)."
    )
    payload_sha256: str = Field(description="ImportReceipt.payload_sha256 (the stored event's).")
    delivered_sha256: str = Field(description="ImportOutcome.delivered_sha256 (this delivery's).")
    deployment_scope: str = Field(description="ImportReceipt.deployment_scope.")
    span_id: str | None = Field(
        description=(
            "decision_span_id() of the span holding this logical event. An accepted delivery adds the span; a "
            "duplicate points at the span already there and adds none; a conflict adds none and is None."
        )
    )
    conflict: ConflictEntry | None = None


class RejectedDecision(_Model):
    """A delivery ``record_event`` refused (it raised). ``code`` is the Dhrithi code verbatim."""

    index: int = Field(description="Position in the input sequence.")
    code: str
    message: str
    producer: str | None = None
    event_id: str | None = None


LossCode = Literal[
    "mixed_bundles",
    "conflict_not_imported",
    "rejected_event",
    "unmapped_field",
    "timestamp_precision",
]
"""Translation losses: ``mixed_bundles`` (events name more than one bundle, so ``policy_hash`` stays empty);
``conflict_not_imported`` (a conflicting payload is kept by Dhrithi, not as a span); ``rejected_event``;
``unmapped_field`` (a decision field with no span place); ``timestamp_precision``."""


class TranslationLoss(_Model):
    """Information the Dhrithi → ``AgentTrace`` translation could not carry, named rather than dropped."""

    code: LossCode
    field: str | None = Field(default=None, description="The decision field concerned, if one.")
    producer: str | None = None
    event_id: str | None = None
    detail: str = ""


class DecisionImport(_Model):
    """``ananke.tensegrity.decision-import/1``. Owner: ``trace_import.import_decisions`` (WP-A)."""

    schema_: Literal["ananke.tensegrity.decision-import/1"] = Field(
        default=DECISION_IMPORT_SCHEMA, alias="schema"
    )
    run_id: str
    tenant: str
    deployment_id: str | None = Field(
        description="Pinned store deployment; None for an unpinned store."
    )
    store_path: str = Field(description="The Dhrithi SQLite store, relative to the project root.")
    bundle_sha256: str | None = Field(
        description="The bundle the events were joined to, if one was given."
    )
    policy_hash: str | None = Field(
        description="The trace's policy_hash: set only when every event names one bundle."
    )
    decisions: list[ImportedDecision] = Field(default_factory=list)
    rejected: list[RejectedDecision] = Field(default_factory=list)
    losses: list[TranslationLoss] = Field(default_factory=list)
    trace: AgentTrace
    trace_path: str | None = Field(
        default=None, description="Where the trace was written, relative to the project."
    )

    def count(self, status: ImportStatus) -> int:
        """How many deliveries ended with ``status``."""
        return sum(1 for d in self.decisions if d.status == status)


# ── forecast comparison and paired replay ───────────────────────────────────────────────────────


class ForecastComparison(_Model):
    """A ``samya.Comparison`` verbatim (``kind`` ``allocation-result``)."""

    kind: str
    baseline_sha256: str
    candidate_sha256: str
    same_model: bool
    same_scenario: bool
    same_solver: bool
    changed: list[str]
    deltas: dict[str, int | None] = Field(
        description="Candidate minus baseline; None when either side is unknown."
    )
    result_sha256: str


class ReplaySide(_Model):
    """One side of a paired replay."""

    label: Literal["baseline", "fixed"]
    trace_sha256: str
    outcome: OutcomeVerdict
    forecast: FeasibilityVerdict | None = None


class PairedReplay(_Model):
    """``ananke.tensegrity.paired-replay/1``: one case input replayed against two builds. Owner:
    ``replay.paired_replay`` (WP-B)."""

    schema_: Literal["ananke.tensegrity.paired-replay/1"] = Field(
        default=PAIRED_REPLAY_SCHEMA, alias="schema"
    )
    case_id: str
    case_input_sha256: str | None = Field(
        description="The one sanitized case input both sides were graded on."
    )
    baseline: ReplaySide
    fixed: ReplaySide
    forecast_comparison: ForecastComparison | None = None


# ── store and verification ──────────────────────────────────────────────────────────────────────


class StoreIndexEntry(_Model):
    """One row of the store's ``(release_id, deployment_id)`` index."""

    release_id: str
    deployment_id: str
    run_id: str
    record_sha256: str
    record_path: str = Field(description="The record directory, relative to the store root.")
    bundle_sha256: str | None
    receipt_sha256: str | None
    created_at: datetime | None = None


class VerificationFinding(_Model):
    """A ``dhrithi.provenance.Finding`` verbatim, or a Plexus finding in the same shape (``source`` says which)."""

    source: Literal["dhrithi", "samya", "plexus"]
    status: VerificationStatus
    code: str
    artifact: str
    message: str
    expected: dict[str, Any] = Field(default_factory=dict)
    actual: dict[str, Any] | None = None
    run_id: str | None = Field(
        default=None,
        description="The run of the record the finding belongs to (None when no record was resolved).",
    )
    check: Literal["record", "decision_join", "assess_coverage", "resolve"] | None = Field(
        default=None,
        description=(
            "Which check produced it: record (the record directory check, what verify <dir> shows); "
            "decision_join (verify --decision only: Dhrithi's verifier over the record's bundle, receipts and the "
            "event); assess_coverage (verify --decision only: release and subject agreement from "
            "dhrithi.assess_coverage, because Dhrithi's verifier joins a receipt to a bundle by digest alone, its "
            "open question 20); resolve (finding the record from the event or the index)."
        ),
    )


class RecordCheck(_Model):
    """One record ``verify --decision`` checked: a record of the event's bundle digest and deployment, with its own
    statuses (each as on :class:`Verification`)."""

    run_id: str
    release_id: str
    record_path: str = Field(description="The record directory, relative to the store root.")
    record_sha256: str | None = None
    status: VerificationStatus
    record_seal: VerificationStatus | None = None
    dhrithi_status: VerificationStatus | None = None
    samya_status: VerificationStatus | None = None
    manifest_id: str | None = None


class SealCheck(_Model):
    """A package seal check: ``samya.compare`` on a stored result. Owner: ``samya_adapter.check_seal`` (WP-B)."""

    status: VerificationStatus
    result_sha256: str | None
    error_code: str | None = None
    error_message: str | None = None


class Verification(_Model):
    """``ananke.tensegrity.verification/1``. ``status`` is the worst of ``dhrithi_status``, ``samya_status`` and
    ``record_seal`` in the order of :data:`VerificationStatus`; each part stays visible. Owner:
    ``store.verify_record`` / ``store.verify_decision`` (WP-A)."""

    schema_: Literal["ananke.tensegrity.verification/1"] = Field(
        default=VERIFICATION_SCHEMA, alias="schema"
    )
    status: VerificationStatus
    target: str = Field(
        description="What was verified: a record directory, or the decision file given."
    )
    release_id: str | None = None
    deployment_id: str | None = None
    record_sha256: str | None = None
    record_seal: VerificationStatus | None = Field(
        default=None, description="ReleaseRecord.seal_ok(): verified or integrity_conflict."
    )
    dhrithi_status: VerificationStatus | None = Field(
        default=None, description="dhrithi.verify(...).status verbatim."
    )
    samya_status: VerificationStatus | None = Field(
        default=None,
        description=(
            "SealCheck.status; missing_evidence when a forecast is pinned but samya could not check its seal; "
            "None when no forecast is pinned."
        ),
    )
    manifest_id: str | None = None
    findings: list[VerificationFinding] = Field(default_factory=list)
    records: list[RecordCheck] = Field(
        default_factory=list,
        description=(
            "verify --decision: every record of the event's bundle digest and deployment that was checked, newest "
            "first, each with its own status. The top-level statuses are the worst across them; release_id, "
            "record_sha256 and manifest_id are those of the first record with the worst status. Empty for a "
            "record directory and when no record matched."
        ),
    )


def worst_status(*statuses: VerificationStatus | None) -> VerificationStatus:
    """The worst of the given statuses (``None`` ignored); ``verified`` when none are given."""
    order: tuple[VerificationStatus, ...] = (
        "verified",
        "missing_evidence",
        "invalid_evidence",
        "integrity_conflict",
    )
    present = [s for s in statuses if s is not None]
    return max(present, key=order.index) if present else "verified"


# ── run evidence pins ───────────────────────────────────────────────────────────────────────────


class TensegrityPins(_Model):
    """``tensegrity-pins.json`` in an evidence bundle: package identity plus the latest record per release and
    deployment. Owner: ``evidence.write_run_evidence`` (WP-B)."""

    schema_: Literal["ananke.tensegrity.pins/1"] = Field(default=PINS_SCHEMA, alias="schema")
    packages: list[PackagePin]
    records: list[StoreIndexEntry] = Field(default_factory=list)


# ── crosswalk ───────────────────────────────────────────────────────────────────────────────────

Maturity = Literal["specified", "implemented", "exercised", "verified"]


class CrosswalkSource(_Model):
    path: str
    commit: str | None = None


class CrosswalkRow(_Model):
    """One row of ``tensegrity/crosswalk.yaml``: who owns a decision and how far its evidence goes."""

    owner: str
    decision: str
    maturity: Maturity
    spec_id: str = Field(
        description="Specification acceptance or packet ID, e.g. INT-GUIDE-AC01 (IDs only)."
    )
    artifact: str | None = None
    test_id: str | None = Field(default=None, description="pytest node id that exercises it.")
    fixture_sha256: str | None = None
    evaluator_id: str | None = None
    evaluator_version: str | None = None
    missing_evidence: list[str] = Field(default_factory=list)
    source: CrosswalkSource | None = None


class Crosswalk(_Model):
    schema_: Literal["ananke.tensegrity.crosswalk/1"] = Field(
        default=CROSSWALK_SCHEMA, alias="schema"
    )
    rows: list[CrosswalkRow]


class CrosswalkFinding(_Model):
    """``ownership_ambiguity``: two owners claim one decision. ``unresolved_test``: a row above ``specified`` whose
    ``test_id`` does not resolve; its effective maturity is ``specified``. ``missing_fixture``: a row citing a
    fixture digest that does not match."""

    code: Literal["ownership_ambiguity", "unresolved_test", "missing_fixture"]
    decision: str
    spec_id: str | None = None
    owners: list[str] = Field(default_factory=list)
    detail: str = ""


class CrosswalkReport(_Model):
    """``ananke tensegrity crosswalk --json``. Owner: ``crosswalk.check`` (WP-C)."""

    schema_: Literal["ananke.tensegrity.crosswalk-report/1"] = Field(
        default=CROSSWALK_REPORT_SCHEMA, alias="schema"
    )
    rows: list[CrosswalkRow] = Field(
        description="Rows with their effective maturity after the checks."
    )
    findings: list[CrosswalkFinding] = Field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.findings


__all__ = [
    "AUTHORITY_CHECK_ID",
    "CAUSAL_RECOVERY_EVALUATOR_ID",
    "CROSSWALK_REPORT_SCHEMA",
    "CROSSWALK_SCHEMA",
    "DECISION_IMPORT_SCHEMA",
    "DEFAULT_TENANT",
    "DOCTOR_SCHEMA",
    "DOMAIN_ORACLE_EVALUATOR_ID",
    "EVALUATOR_VERSION",
    "META_CANDIDATE_EVENTS",
    "META_CASE",
    "META_CAUSAL",
    "META_ORACLE",
    "PAIRED_REPLAY_SCHEMA",
    "PINS_SCHEMA",
    "RELEASE_RECORD_SCHEMA",
    "STORE_INDEX_SCHEMA",
    "VERIFICATION_SCHEMA",
    "AdvisoryScore",
    "AllocationStatus",
    "ArtifactKind",
    "ArtifactPin",
    "AuthorityVerdict",
    "Availability",
    "CheckStatus",
    "ConflictEntry",
    "CoverageMismatch",
    "CoverageReason",
    "CoverageStatus",
    "Crosswalk",
    "CrosswalkFinding",
    "CrosswalkReport",
    "CrosswalkRow",
    "CrosswalkSource",
    "DecisionImport",
    "DoctorReport",
    "EvidenceClass",
    "FeasibilityVerdict",
    "ForecastComparison",
    "GateOutcome",
    "GateVerdict3",
    "ImportStatus",
    "ImportedDecision",
    "LimitingEntry",
    "LossCode",
    "Maturity",
    "MetricVerdict",
    "MissingInputEntry",
    "OutcomeVerdict",
    "PackagePin",
    "PairedReplay",
    "RecordCheck",
    "RecordOutcome",
    "RecordRequest",
    "RejectedDecision",
    "ReleaseRecord",
    "ReplaySide",
    "RequirementRef",
    "RuleAssessment",
    "RuleCoverageEntry",
    "SealCheck",
    "StoreIndexEntry",
    "TensegrityPins",
    "TranslationLoss",
    "VerdictStatus",
    "Verification",
    "VerificationFinding",
    "VerificationStatus",
    "authority_check_status",
    "canonical_json",
    "canonical_sha256",
    "decision_span_id",
    "gate_verdict_for",
    "trace_sha256",
    "worst_status",
]
