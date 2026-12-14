"""The frozen tensegrity contract (WP0): models, errors, the optional boundary and the vendored fixtures.

These run with neither ``samya`` nor ``dhrithi`` installed. The ``tensegrity``-marked tests at the end check the
contract against the real packages and are skipped without them (a failure when ``ANANKE_REQUIRE_TENSEGRITY=1``).
"""

from __future__ import annotations

import hashlib
import importlib
import json
import os
import subprocess
import sys
import types
from pathlib import Path
from typing import Any, get_args

import pytest
from pydantic import ValidationError

from ananke.plexus.evals.models.trace import AgentTrace
from ananke.plexus.tensegrity import _optional
from ananke.plexus.tensegrity import models as m
from ananke.plexus.tensegrity.errors import (
    ExtraNotInstalledError,
    InvalidInputError,
    PackageError,
    SealMismatchError,
    TensegrityError,
)

GUIDE = Path(__file__).resolve().parents[1] / "fixtures" / "tensegrity" / "guide"


def _pkg(name: str) -> types.ModuleType:
    """The package, or a skip (a failure when ANANKE_REQUIRE_TENSEGRITY=1)."""
    if os.environ.get("ANANKE_REQUIRE_TENSEGRITY") == "1":
        return importlib.import_module(name)
    return pytest.importorskip(name)


def _authority(**kw: Any) -> m.AuthorityVerdict:
    base: dict[str, Any] = {
        "availability": "recorded",
        "status": "supported",
        "release_id": "guide-r7",
        "deployment_id": "guide-canary-01",
    }
    return m.AuthorityVerdict(**(base | kw))


def _record() -> m.ReleaseRecord:
    authority = _authority(bundle_sha256="b" * 64, preventive_covered=1, preventive_total=1)
    feasibility = m.FeasibilityVerdict(availability="extra_missing", route_mask={"mirror": True})
    outcome = m.OutcomeVerdict(
        availability="recorded", status="pass", evidence_class="executed_fixture"
    )
    gate = m.GateOutcome(
        verdict="PASS", availability="recorded", status="pass", mandatory=["authority.coverage"]
    )
    pin = m.PackagePin(
        name="samya", requirement="samya>=0.1.1,<0.2", installed=False, disabled=False
    )
    return m.ReleaseRecord(
        release_id="guide-r7",
        deployment_id="guide-canary-01",
        run_id="run-1",
        requirement=m.RequirementRef(id="GUIDE-17"),
        packages=[pin],
        authority=authority,
        feasibility=feasibility,
        outcome=outcome,
        gate=gate,
    )


# ── models ──────────────────────────────────────────────────────────────────────────────────────


def test_models_module_imports_neither_package() -> None:
    code = (
        "import sys; import ananke.plexus.tensegrity.models, ananke.plexus.tensegrity.errors, "
        "ananke.plexus.tensegrity._optional; "
        "print(sorted(n for n in ('samya', 'dhrithi') if n in sys.modules))"
    )
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    assert out.stdout.strip() == "[]"


def test_unknown_numbers_stay_none_never_zero() -> None:
    feas = m.FeasibilityVerdict(availability="extra_missing")
    auth = m.AuthorityVerdict(availability="not_requested", release_id="r", deployment_id="d")
    for verdict in (feas, auth):
        for name, value in verdict.model_dump().items():
            assert value != 0 or isinstance(value, bool), f"{name} defaulted to 0"
    assert feas.recovered is None and feas.unmet is None and feas.demand is None
    assert auth.preventive_covered is None and auth.exercised is None
    again = m.FeasibilityVerdict.model_validate_json(feas.model_dump_json())
    assert again.recovered is None and again == feas


def test_every_contract_model_forbids_unknown_fields() -> None:
    models = [
        obj
        for obj in vars(m).values()
        if isinstance(obj, type) and issubclass(obj, m._Model) and obj is not m._Model
    ]
    assert len(models) > 25
    for model in models:
        assert model.model_config.get("extra") == "forbid", model.__name__
    with pytest.raises(ValidationError):
        m.FeasibilityVerdict.model_validate({"availability": "recorded", "recovred": 15})
    with pytest.raises(ValidationError):
        m.AuthorityVerdict.model_validate(
            {"availability": "recorded", "release_id": "r", "deployment_id": "d", "score": 0.99}
        )


def test_package_statuses_are_closed_sets() -> None:
    with pytest.raises(ValidationError):
        _authority(status="covered")
    with pytest.raises(ValidationError):
        m.FeasibilityVerdict(availability="recorded", status="ok")
    with pytest.raises(ValidationError):
        m.GateOutcome(verdict="WARN", availability="recorded")


def test_release_record_round_trips_and_seal_excludes_envelope() -> None:
    record = _record().sealed()
    assert record.seal_ok()
    text = record.model_dump_json()
    assert json.loads(text)["schema"] == m.RELEASE_RECORD_SCHEMA
    again = m.ReleaseRecord.model_validate_json(text)
    assert again == record and again.seal_ok()
    from datetime import UTC, datetime

    stamped = record.model_copy(update={"created_at": datetime(2026, 12, 13, tzinfo=UTC)})
    assert stamped.seal_ok(), "created_at is envelope, outside the seal"
    tampered = record.model_copy(update={"run_id": "run-2"})
    assert not tampered.seal_ok()
    assert again.feasibility.recovered is None


def test_canonical_json_matches_the_app_facade() -> None:
    from ananke.plexus import app as facade

    doc = {"b": [1, {"z": None, "a": "é"}], "a": True}
    assert m.canonical_json(doc) == facade._canonical(doc)
    assert m.canonical_sha256(doc) == hashlib.sha256(facade._canonical(doc).encode()).hexdigest()


def test_decision_import_keeps_the_trace_and_counts() -> None:
    trace = AgentTrace(trace_id="t", run_id="r", runtime="dhrithi")
    imported = m.DecisionImport(
        run_id="r",
        tenant=m.DEFAULT_TENANT,
        deployment_id=None,
        store_path=".ananke/tensegrity/dhrithi/evidence.sqlite",
        bundle_sha256=None,
        policy_hash=None,
        decisions=[
            m.ImportedDecision(
                producer="fixture-runtime",
                event_id="evt-004",
                status="duplicate",
                sequence=1,
                payload_sha256="p" * 64,
                delivered_sha256="p" * 64,
                deployment_scope="guide-canary-01",
                span_id=m.decision_span_id("fixture-runtime", "evt-004"),
            )
        ],
        losses=[m.TranslationLoss(code="mixed_bundles")],
        trace=trace,
    )
    again = m.DecisionImport.model_validate_json(imported.model_dump_json())
    assert again.count("duplicate") == 1 and again.count("accepted") == 0
    assert again.decisions[0].span_id == "dhrithi:fixture-runtime:evt-004"


def test_fixed_mappings() -> None:
    assert [m.gate_verdict_for(s) for s in ("pass", "inconclusive", "fail", None)] == [
        "PASS",
        "REVIEW",
        "BLOCK",
        "REVIEW",
    ]
    assert m.authority_check_status(_authority()) == "pass"
    assert m.authority_check_status(_authority(status="identity_mismatch")) == "fail"
    assert m.authority_check_status(_authority(status="unsupported_major")) == "unknown"
    assert (
        m.authority_check_status(_authority(availability="extra_missing", status=None)) == "unknown"
    )
    assert m.worst_status("verified", None, "missing_evidence") == "missing_evidence"
    assert m.worst_status("integrity_conflict", "missing_evidence") == "integrity_conflict"
    assert m.worst_status() == "verified"


# ── errors and the optional boundary ────────────────────────────────────────────────────────────


def test_errors_carry_code_message_path_and_exit_code() -> None:
    err = ExtraNotInstalledError("dhrithi")
    assert isinstance(err, TensegrityError)
    assert (err.code, err.extra, err.exit_code) == ("EXTRA_NOT_INSTALLED", "dhrithi", 2)
    assert err.hint == 'pip install "ananke-plexus[dhrithi]"'
    assert err.as_dict()["reason"] == "not_installed"
    assert SealMismatchError("x", expected="a", actual=None).exit_code == 1
    assert InvalidInputError("bad", "f.json").as_dict() == {
        "code": "INVALID_INPUT",
        "message": "bad",
        "path": "f.json",
    }


def test_package_error_keeps_the_package_code_without_importing_it() -> None:
    class SamyaLike(Exception):
        code, message, path, details = (
            "validation.field",
            "bad unit",
            "/model",
            {"exception": "KeyError"},
        )

    class Issue:
        code, path, message = "duplicate_key", "$.rules", "duplicate"

    class UnsupportedVersionError(Exception):
        code, message, issues = "unsupported_major", "major 2", (Issue(),)

    s = PackageError.wrap("samya", SamyaLike())
    assert (s.code, s.path, s.package, s.details) == (
        "validation.field",
        "/model",
        "samya",
        {"exception": "KeyError"},
    )
    d = PackageError.wrap("dhrithi", UnsupportedVersionError())
    assert d.code == "unsupported_major" and d.path == "$.rules" and d.unsupported
    assert d.issues == ({"code": "duplicate_key", "path": "$.rules", "message": "duplicate"},)


@pytest.mark.parametrize("name", ["samya", "dhrithi"])
def test_require_names_the_extra_when_the_package_is_missing(
    name: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv(_optional.DISABLE_ENV, raising=False)
    monkeypatch.setitem(sys.modules, name, None)  # importing it now raises ModuleNotFoundError
    with pytest.raises(ExtraNotInstalledError) as info:
        _optional.require(name)  # type: ignore[arg-type]
    assert info.value.reason == "not_installed" and info.value.extra == name


@pytest.mark.parametrize("value", ["samya,dhrithi", "all", " Dhrithi , samya "])
def test_disable_env_turns_both_off(value: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(_optional.DISABLE_ENV, value)
    assert _optional.disabled_packages() == {"samya", "dhrithi"}
    for name in _optional.PACKAGES:
        with pytest.raises(ExtraNotInstalledError) as info:
            _optional.require(name)
        assert info.value.reason == "disabled"
        assert _optional.probe(name).disabled


def test_probe_reads_metadata_only(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(_optional.DISABLE_ENV, raising=False)
    pins = _optional.probe_all()
    assert [p.name for p in pins] == ["samya", "dhrithi"]
    for pin in pins:
        assert pin.importable is None, "probe without check_import never imports"
        assert pin.requirement == _optional.REQUIREMENTS[pin.name]
        if not pin.installed:
            assert pin.version is None and pin.files_sha256 is None and pin.in_range is None


def test_command_requirements_cover_every_command() -> None:
    from ananke.plexus.cli.tensegrity_cli import tensegrity_app

    names = {c.name for c in tensegrity_app.registered_commands}
    assert names == set(_optional.COMMAND_REQUIREMENTS)


# ── vendored fixtures ───────────────────────────────────────────────────────────────────────────


def test_guide_fixture_digests_match() -> None:
    digests = json.loads((GUIDE / "DIGESTS.json").read_text(encoding="utf-8"))
    on_disk = {
        p.relative_to(GUIDE).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in sorted(GUIDE.rglob("*.json"))
        if p.name != "DIGESTS.json"
    }
    assert digests["files"] == on_disk
    lab = "".join(f"{k}  {v}\n" for k, v in on_disk.items() if k.startswith("lab/cases/"))
    assert digests["sets"]["lab-cases"] == hashlib.sha256(lab.encode("ascii")).hexdigest()
    assert len([k for k in on_disk if k.startswith("lab/cases/")]) == 4


def test_guide_traces_are_canonical_agent_traces() -> None:
    for path in sorted((GUIDE / "traces").glob("*.json")):
        trace = AgentTrace.model_validate_json(path.read_text(encoding="utf-8"))
        assert trace.runtime == "synthetic" and trace.spans


# ── against the real packages (tensegrity extra) ────────────────────────────────────────────────


@pytest.mark.tensegrity
def test_contract_literals_match_the_package_enums() -> None:
    samya = _pkg("samya")
    dhrithi = _pkg("dhrithi")
    from dhrithi.provenance import ARTIFACT_KINDS, VerificationStatus

    pairs = [
        (m.AllocationStatus, samya.AllocationStatus),
        (m.CoverageStatus, dhrithi.CoverageStatus),
        (m.RuleAssessment, dhrithi.RuleAssessment),
        (m.ImportStatus, dhrithi.ImportStatus),
        (m.CheckStatus, dhrithi.CheckStatus),
        (m.VerdictStatus, dhrithi.VerdictStatus),
        (m.VerificationStatus, VerificationStatus),
    ]
    for literal, enum in pairs:
        assert set(get_args(literal)) == {e.value for e in enum}, enum.__name__
    assert set(ARTIFACT_KINDS) <= set(get_args(m.ArtifactKind))


@pytest.mark.tensegrity
def test_verdict_models_hold_real_package_output() -> None:
    samya = _pkg("samya")
    dhrithi = _pkg("dhrithi")
    read = lambda rel: json.loads((GUIDE / rel).read_text(encoding="utf-8"))  # noqa: E731
    r = samya.allocate_capacity(
        samya.CapacityModel.from_dict(read("samya/model.json")),
        samya.OutageScenario.from_dict(read("samya/scenario-r6.json")),
    )
    feas = m.FeasibilityVerdict(
        availability="recorded",
        status=str(r.status),  # type: ignore[arg-type]
        decided_by=r.decided_by,
        demand=r.demand,
        recovered=r.recovered,
        unmet=r.unmet,
        unit=r.unit,
        limiting=[m.LimitingEntry(kind=c.kind, id=c.id, available=c.available) for c in r.limiting],
        route_mask=read("samya/scenario-r6.json")["eligibility"],
        model_sha256=r.model_sha256,
        result_sha256=r.result_sha256,
        solver_name=r.solver.name,
        solver_version=r.solver.version,
    )
    assert (feas.status, feas.recovered, feas.unmet, feas.decided_by) == (
        "partial",
        0,
        30,
        "ineligible",
    )
    bundle = dhrithi.compile_contract(read("dhrithi/requirements.json"), "guide-r7")
    report = dhrithi.assess_coverage(
        bundle, read("wire/receipt.json"), "guide-canary-01", events=[read("wire/decision.json")]
    )
    auth = _authority(
        status=str(report.status),
        bundle_sha256=bundle.bundle_sha256,
        preventive_covered=report.preventive.covered,
        preventive_total=report.preventive.total,
        evidence=dict(report.evidence),
        rules=[
            m.RuleCoverageEntry(
                rule_id=x.rule_id,
                source_id=x.source_id,
                assessment=str(x.assessment),
                exercised=x.exercised,
            )
            for x in report.rules
        ],
    )
    expected = read("expected.json")
    assert auth.bundle_sha256 == expected["authority"]["bundle_sha256"]
    assert auth.status == expected["authority"]["status"] == "supported"
