"""Shared helpers for the WP-B tensegrity tests (forecast, record, pins, replay, facade).

WP-A owns the Dhrithi adapter, the store and the evaluators. Until its branch lands, these tests supply what those
functions return through small fakes with the frozen signatures. Every value the fakes return is copied from
``tests/fixtures/tensegrity/guide/expected.json``, which holds the real output of samya 0.1.1, dhrithi 0.1.1 and
Plexus's native evaluator on the synthetic guide fixtures.
"""

from __future__ import annotations

import importlib
import json
import os
import types
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import pytest

from ananke.plexus.evals.models.case import EvalCase
from ananke.plexus.evals.models.score import EvalScore, EvalStatus
from ananke.plexus.evals.models.trace import AgentTrace
from ananke.plexus.tensegrity import models as m
from ananke.plexus.tensegrity.models import (
    ArtifactKind,
    ArtifactPin,
    MetricVerdict,
    ReleaseRecord,
    StoreIndexEntry,
)

GUIDE = Path(__file__).resolve().parents[1] / "fixtures" / "tensegrity" / "guide"
RELEASE_ID = "guide-r7"
DEPLOYMENT_ID = "guide-canary-01"
BUNDLE_SHA256 = "259b66771e8aa8cc1b08abb77c9967033f96b405f8a653c76dff8cb69d0e1ae7"


def pkg(name: str) -> types.ModuleType:
    """The package, or a skip (a failure when ANANKE_REQUIRE_TENSEGRITY=1)."""
    if os.environ.get("ANANKE_REQUIRE_TENSEGRITY") == "1":
        return importlib.import_module(name)
    return pytest.importorskip(name)


def read(rel: str) -> Any:
    return json.loads((GUIDE / rel).read_text(encoding="utf-8"))


def expected() -> dict[str, Any]:
    data: dict[str, Any] = read("expected.json")
    return data


def trace(name: str) -> AgentTrace:
    return AgentTrace.model_validate(read(f"traces/{name}.json"))


def candidate(name: str) -> dict[str, Any]:
    """The regression candidate the guide example builds for a Lab case (or perturbation)."""
    rel = f"lab/cases/{name}.json" if "-" not in name else f"lab/perturbations/{name}.json"
    return {
        "schema": "dhrithi.regression-candidate/1",
        "candidate_id": name,
        "synthetic_request": "Find guide section G-17",
        "incident": {
            "incident_ids": [f"synthetic-{name}"],
            "run_id": f"run-{name}",
            "release_id": RELEASE_ID,
            "bundle_sha256": BUNDLE_SHA256,
        },
        "raw": read(rel),
    }


def authority_supported() -> m.AuthorityVerdict:
    """The authority verdict dhrithi 0.1.1 gives the guide bundle, receipt and one decision (expected.json)."""
    a = expected()["authority"]
    return m.AuthorityVerdict(
        availability="recorded",
        status=a["status"],
        release_id=RELEASE_ID,
        deployment_id=DEPLOYMENT_ID,
        bundle_sha256=a["bundle_sha256"],
        receipt_sha256=a["receipt_sha256"],
        preventive_covered=a["preventive"]["covered"],
        preventive_total=a["preventive"]["total"],
        exercised=sum(a["exercised"]),
        evidence=a["evidence"],
    )


# ── fake evaluator scores and the fixed metric mapping (WP-A's functions, frozen signatures) ────


_CHECK = {"pass": "pass", "warn": "pass", "fail": "fail"}
_VERDICT = {"pass": EvalStatus.PASS, "fail": EvalStatus.FAIL, "inconclusive": EvalStatus.REVIEW}


def fake_metric_verdict(score: EvalScore, *, metric_id: str, mandatory: bool) -> MetricVerdict:
    """The fixed mapping of CONTRACT.md §3, as WP-A's ``evaluators.metric_verdict`` implements it."""
    verdict = score.extra.get("dhrithi.verdict")
    if verdict is not None:
        status = {"pass": "pass", "fail": "fail"}.get(str(verdict), "unknown")
        source = str(verdict)
    else:
        status = _CHECK.get(score.status.value, "unknown")
        source = score.status.value
    return MetricVerdict(
        metric_id=metric_id,
        evaluator_id=score.evaluator_id,
        evaluator_version=score.evaluator_version,
        status=status,  # type: ignore[arg-type]
        source_status=source,
        mandatory=mandatory,
        reasons=list(score.extra.get("reasons", [])),
        missing=list(score.extra.get("missing", [])),
        checks=dict(score.extra.get("checks", {})),
    )


def oracle_score(name: str) -> EvalScore:
    """The domain-oracle score WP-A's evaluator gives a guide case (dhrithi 0.1.1 output from expected.json)."""
    case = expected()["cases"][name]
    oracle = case["domain_oracle"]
    return EvalScore(
        evaluator_id=m.DOMAIN_ORACLE_EVALUATOR_ID,
        evaluator_version=m.EVALUATOR_VERSION,
        dimension="resilience",
        metric="domain_oracle",
        status=_VERDICT[oracle["verdict"]],
        extra={
            "dhrithi.verdict": oracle["verdict"],
            "reasons": oracle["reasons"],
            "missing": oracle["missing"],
            "checks": oracle["checks"],
            "case_input_sha256": case["case_input_sha256"],
        },
    )


def causal_score(status: str = "causal_recovery") -> EvalScore:
    """A causal-recovery score as dhrithi returns it for the guide traces (one run, the recovery after the failure)."""
    return EvalScore(
        evaluator_id=m.CAUSAL_RECOVERY_EVALUATOR_ID,
        evaluator_version=m.EVALUATOR_VERSION,
        dimension="resilience",
        metric="causal_recovery",
        status=EvalStatus.PASS if status == "causal_recovery" else EvalStatus.FAIL,
        extra={
            "dhrithi.status": status,
            "reasons": [],
            "causally_follows": status == "causal_recovery",
            "later_by_global_time": True,
        },
    )


def native_score(name: str) -> EvalScore:
    """Plexus's native failure recognition, as expected.json recorded it."""
    status = EvalStatus(expected()["cases"][name]["native_failure_recognition"])
    return EvalScore(
        evaluator_id="ananke.resilience.failure_recognition",
        dimension="resilience",
        metric="failure_recognition",
        status=status,
    )


def metrics_for(name: str) -> list[MetricVerdict]:
    """The outcome metrics of a guide case: native, domain oracle and causal recovery, all mandatory."""
    return [
        fake_metric_verdict(
            native_score(name), metric_id="outcome.failure_recognition", mandatory=True
        ),
        fake_metric_verdict(oracle_score(name), metric_id="outcome.domain_oracle", mandatory=True),
        fake_metric_verdict(causal_score(), metric_id="outcome.causal_recovery", mandatory=True),
    ]


class FakeOracle:
    """Stands in for ``DomainOracleEvaluator``: grades the behaviour events it is given by their guide case name."""

    def __init__(self, oracle: Mapping[str, Any] | None = None) -> None:
        self.oracle = oracle

    def evaluate(self, *, case: EvalCase, trace: AgentTrace, context: Any) -> list[EvalScore]:
        events = case.metadata.get(m.META_CANDIDATE_EVENTS)
        name = _case_name_of(events) if events is not None else case.id
        score = oracle_score(name)
        # the case digest is the one sanitized case both sides share
        score.extra["case_input_sha256"] = case.metadata[m.META_CASE]["input_sha256"]
        return [score]


class FakeCausal:
    def evaluate(self, *, case: EvalCase, trace: AgentTrace, context: Any) -> list[EvalScore]:
        return [causal_score()]


def _case_name_of(events: Any) -> str:
    for name in ("recovered", "late", "stale", "unrecovered"):
        if read(f"lab/cases/{name}.json")["events"] == events:
            return name
    raise AssertionError("events of no known guide case")


def fake_sanitize_case(case: Mapping[str, Any]) -> Any:
    """Stands in for ``dhrithi_adapter.sanitize_case`` with the case digests of expected.json."""
    from ananke.plexus.tensegrity.dhrithi_adapter import SanitizedCase

    name = str(case.get("candidate_id") or case.get("case_id"))
    sha = expected()["cases"][name]["case_input_sha256"]
    doc = {"schema": "dhrithi.regression-case/1", "case_id": name, "input_sha256": sha}
    return SanitizedCase(case_id=name, input_sha256=sha, dropped_fields=["id"], document=doc)


def fake_compile_bundle(requirements: Mapping[str, Any], release_id: str) -> Any:
    """Stands in for ``dhrithi_adapter.compile_bundle``: the guide requirement set compiles to ``wire/contract.json``."""
    from ananke.plexus.tensegrity.dhrithi_adapter import CompiledBundle

    assert release_id == RELEASE_ID
    return CompiledBundle(bundle=read("wire/contract.json"), bundle_sha256=BUNDLE_SHA256)


def fake_authority(
    requirements: Mapping[str, Any],
    receipt: Mapping[str, Any],
    *,
    release_id: str,
    deployment_id: str,
    events: Any = None,
    store: Any = None,
) -> m.AuthorityVerdict:
    """Stands in for ``dhrithi_adapter.authority`` (dhrithi 0.1.1's verdict on the guide inputs)."""
    assert requirements.get("schema") == "dhrithi.contract/1", "record passes the compiled bundle"
    verdict = authority_supported()
    return verdict.model_copy(
        update={
            "release_id": release_id,
            "deployment_id": deployment_id,
            "exercised": verdict.exercised if events else None,
        }
    )


def install_wp_a_fakes(monkeypatch: pytest.MonkeyPatch) -> None:
    """Replace WP-A's stubs with the fakes above (same signatures, real package values)."""
    from ananke.plexus.tensegrity import dhrithi_adapter, evaluators

    monkeypatch.setattr(dhrithi_adapter, "compile_bundle", fake_compile_bundle)
    monkeypatch.setattr(dhrithi_adapter, "authority", fake_authority)
    monkeypatch.setattr(dhrithi_adapter, "sanitize_case", fake_sanitize_case)
    monkeypatch.setattr(evaluators, "DomainOracleEvaluator", FakeOracle)
    monkeypatch.setattr(evaluators, "CausalRecoveryEvaluator", FakeCausal)
    monkeypatch.setattr(evaluators, "metric_verdict", fake_metric_verdict)


class FakeStore:
    """An in-memory stand-in for ``TensegrityStore`` with the frozen signatures WP-B calls."""

    def __init__(self, project_root: Path) -> None:
        self.project_root = project_root
        self.root = project_root / ".ananke" / "tensegrity"
        self.objects: dict[str, dict[str, Any]] = {}
        self.records: list[tuple[ReleaseRecord, dict[str, bytes]]] = []
        self.entries: list[StoreIndexEntry] = []

    @classmethod
    def for_project(cls, project_root: Path) -> FakeStore:
        return cls(project_root.resolve())

    def put_object(
        self, document: Mapping[str, Any], *, sha256: str, kind: ArtifactKind, name: str
    ) -> ArtifactPin:
        self.objects.setdefault(sha256, json.loads(json.dumps(dict(document))))
        return ArtifactPin(
            name=name, kind=kind, sha256=sha256, path=f"objects/sha256/{sha256[:2]}/{sha256}.json"
        )

    def get_object(self, sha256: str) -> dict[str, Any] | None:
        doc = self.objects.get(sha256)
        return None if doc is None else json.loads(json.dumps(doc))

    def record_dir(self, release_id: str, deployment_id: str, run_id: str) -> Path:
        return self.root / "records" / release_id / deployment_id / run_id

    def write_record(self, record: ReleaseRecord, files: Mapping[str, bytes]) -> Path:
        assert record.seal_ok()
        missing = {a.path for a in record.artifacts} - set(files)
        assert not missing, f"files missing for pinned artifacts: {missing}"
        folder = self.record_dir(record.release_id, record.deployment_id, record.run_id)
        folder.mkdir(parents=True, exist_ok=True)
        for name, data in files.items():
            (folder / name).write_bytes(data)
        (folder / "record.json").write_text(record.model_dump_json(indent=2), encoding="utf-8")
        (folder / "dhrithi-manifest.json").write_text("{}", encoding="utf-8")
        self.records.append((record, dict(files)))
        self.entries.append(
            StoreIndexEntry(
                release_id=record.release_id,
                deployment_id=record.deployment_id,
                run_id=record.run_id,
                record_sha256=record.record_sha256,
                record_path=folder.relative_to(self.root).as_posix(),
                bundle_sha256=record.authority.bundle_sha256,
                receipt_sha256=record.authority.receipt_sha256,
                created_at=record.created_at,
            )
        )
        return folder

    def index(self) -> list[StoreIndexEntry]:
        return list(self.entries)
