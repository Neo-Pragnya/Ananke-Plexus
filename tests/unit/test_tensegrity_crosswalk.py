"""The crosswalk (INT-CROSSWALK-AC01..03): one owner per decision, maturity bounded by evidence that resolves.
Needs neither optional package."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest
import yaml
from typer.testing import CliRunner

from ananke.plexus.cli.app import app
from ananke.plexus.evals.context import EvaluationContext
from ananke.plexus.evals.evaluators.resilience.recovery import FailureRecognitionEvaluator
from ananke.plexus.evals.models.case import EvalCase
from ananke.plexus.evals.models.trace import AgentTrace
from ananke.plexus.tensegrity.crosswalk import (
    CROSSWALK_FILE,
    FIXTURE_DIGESTS,
    check,
    load_crosswalk,
    resolve_test_id,
)
from ananke.plexus.tensegrity.errors import InvalidInputError
from ananke.plexus.tensegrity.models import Crosswalk, CrosswalkReport, CrosswalkRow

REPO = Path(__file__).resolve().parents[2]
GUIDE = REPO / "tests" / "fixtures" / "tensegrity" / "guide"
LAB_CASES = ("late", "recovered", "stale", "unrecovered")
NATIVE_DECISION = "Recognise a failed step and a later recovery in a synthetic guide trace"
THIS = "tests/unit/test_tensegrity_crosswalk.py"

#: Rows whose tests WP-A and WP-B write on their own branches; resolvable once the branches meet.
PENDING_TEST_FILES = {
    "tests/unit/test_tensegrity_import.py",
    "tests/unit/test_tensegrity_store.py",
    "tests/unit/test_tensegrity_evaluators.py",
    "tests/unit/test_tensegrity_provenance.py",
    "tests/unit/test_tensegrity_optional.py",
    "tests/unit/test_tensegrity_forecast.py",
    "tests/unit/test_tensegrity_record.py",
    "tests/unit/test_tensegrity_replay.py",
    "tests/unit/test_tensegrity_facade.py",
}


def _row(**kw: object) -> CrosswalkRow:
    base: dict[str, object] = {
        "owner": "plexus.tensegrity",
        "decision": "d",
        "maturity": "specified",
        "spec_id": "INT-CROSSWALK",
    }
    base.update(kw)
    return CrosswalkRow.model_validate(base)


def _lab_cases_digest() -> str:
    lines = "".join(
        f"lab/cases/{name}.json  {hashlib.sha256((GUIDE / 'lab' / 'cases' / f'{name}.json').read_bytes()).hexdigest()}\n"
        for name in sorted(LAB_CASES)
    )
    return hashlib.sha256(lines.encode("ascii")).hexdigest()


# ── acceptance ──────────────────────────────────────────────────────────────────────────────────


def test_int_crosswalk_ac01_native_failure_recognition_is_bounded_to_evaluator_and_fixture() -> (
    None
):
    (row,) = [r for r in load_crosswalk().rows if r.decision == NATIVE_DECISION]
    # The claim names the evaluator, its version and the saved fixture version (the Lab case set) ...
    assert row.evaluator_id == FailureRecognitionEvaluator.id
    assert row.evaluator_version == FailureRecognitionEvaluator.version
    assert row.fixture_sha256 == _lab_cases_digest()
    assert row.spec_id == "INT-CROSSWALK-AC01"
    assert (
        row.test_id
        == f"{THIS}::test_int_crosswalk_ac01_native_failure_recognition_is_bounded_to_evaluator_and_fixture"
    )
    # ... and states what it does not exercise.
    assert any("policy compilation" in m for m in row.missing_evidence)
    # Exercise the evaluator on exactly that fixture: it matches the recorded native results.
    expected = json.loads((GUIDE / "expected.json").read_text(encoding="utf-8"))["cases"]
    for name in LAB_CASES:
        trace = AgentTrace.model_validate_json(
            (GUIDE / "traces" / f"{name}.json").read_text("utf-8")
        )
        (score,) = FailureRecognitionEvaluator().evaluate(
            case=EvalCase(id=name, input="Find guide section G-17"),
            trace=trace,
            context=EvaluationContext(project_root=GUIDE),
        )
        assert score.status.value == expected[name]["native_failure_recognition"]
    report = check(repo_root=REPO)
    (effective,) = [r for r in report.rows if r.decision == NATIVE_DECISION]
    assert effective.maturity == "verified"
    assert not [f for f in report.findings if f.decision == NATIVE_DECISION]
    # A different fixture version is not the claimed one: the claim drops to implemented.
    moved = Crosswalk(rows=[row.model_copy(update={"fixture_sha256": "0" * 64})])
    report = check(moved, repo_root=REPO)
    assert [f.code for f in report.findings] == ["missing_fixture"]
    assert report.rows[0].maturity == "implemented"


def test_int_crosswalk_ac02_verified_row_without_a_resolvable_test_stays_specified() -> None:
    schema_only = _row(
        owner="runtime-adapter",
        decision="Enforce compiled obligations at a runtime adapter",
        maturity="verified",
        spec_id="DHR-COMPILE",
        artifact="a written schema only",
        test_id=None,
        missing_evidence=["runtime conformance evidence from a live adapter"],
    )
    misnamed = _row(
        decision="Another claim",
        maturity="verified",
        test_id=f"{THIS}::test_that_does_not_exist",
    )
    report = check(Crosswalk(rows=[schema_only, misnamed]), repo_root=REPO)
    assert [(r.decision, r.maturity) for r in report.rows] == [
        ("Enforce compiled obligations at a runtime adapter", "specified"),
        ("Another claim", "specified"),
    ]
    assert [f.code for f in report.findings] == ["unresolved_test", "unresolved_test"]
    first = report.rows[0].missing_evidence
    assert "runtime conformance evidence from a live adapter" in first
    assert any("no test id" in m for m in first)
    assert any("does not resolve" in m for m in report.rows[1].missing_evidence)
    # The shipped crosswalk keeps the runtime adapter row specified with the missing conformance visible.
    (shipped,) = [r for r in load_crosswalk().rows if r.spec_id == "DHR-COMPILE"]
    assert shipped.maturity == "specified"
    assert any("runtime conformance" in m for m in shipped.missing_evidence)


def test_int_crosswalk_ac03_two_owners_of_one_decision_is_an_ownership_ambiguity(
    tmp_path: Path,
) -> None:
    test_id = (
        f"{THIS}::test_int_crosswalk_ac03_two_owners_of_one_decision_is_an_ownership_ambiguity"
    )
    rows = [
        _row(
            owner="plexus.tensegrity",
            decision="Release gate verdict",
            maturity="verified",
            test_id=test_id,
        ),
        _row(
            owner="release-owner",
            decision="Release gate verdict",
            maturity="verified",
            test_id=test_id,
        ),
        _row(owner="samya", decision="Feasible recovery", maturity="verified", test_id=test_id),
    ]
    report = check(Crosswalk(rows=rows), repo_root=REPO)
    assert not report.ok
    (finding,) = report.findings
    assert finding.code == "ownership_ambiguity"
    assert finding.decision == "Release gate verdict"
    assert finding.owners == ["plexus.tensegrity", "release-owner"]
    # Neither claim counts as verified while the ownership is ambiguous; the unrelated row is untouched.
    assert [r.maturity for r in report.rows] == ["specified", "specified", "verified"]
    # The command exits non-zero with --check.
    path = tmp_path / "crosswalk.yaml"
    path.write_text(
        yaml.safe_dump(Crosswalk(rows=rows).model_dump(mode="json", exclude_none=True)),
        encoding="utf-8",
    )
    runner = CliRunner()
    args = ["tensegrity", "crosswalk", "--path", str(path), "--repo-root", str(REPO)]
    result = runner.invoke(app, [*args, "--check", "--json"])
    assert result.exit_code == 1, result.output
    assert (
        CrosswalkReport.model_validate_json(result.stdout).findings[0].code == "ownership_ambiguity"
    )
    assert runner.invoke(app, args).exit_code == 0  # without --check it reports and exits 0


# ── the shipped crosswalk ───────────────────────────────────────────────────────────────────────


def test_shipped_crosswalk_loads_with_one_owner_per_decision() -> None:
    crosswalk = load_crosswalk()
    assert CROSSWALK_FILE.name == "crosswalk.yaml" and CROSSWALK_FILE.exists()
    owners: dict[str, set[str]] = {}
    for row in crosswalk.rows:
        owners.setdefault(row.decision, set()).add(row.owner)
    assert all(len(v) == 1 for v in owners.values())
    for row in crosswalk.rows:
        if row.maturity == "specified":
            assert row.missing_evidence, row.decision
        else:
            assert row.test_id and row.artifact, row.decision


def test_shipped_crosswalk_covers_every_acceptance_id_of_this_release() -> None:
    ids = {r.spec_id for r in load_crosswalk().rows if r.maturity != "specified"}
    claimed = {
        "INT-GRAPH-AC01", "INT-GRAPH-AC02", "INT-GRAPH-AC03",
        "INT-ADLC-AC01", "INT-ADLC-AC02", "INT-ADLC-AC03", "INT-ADLC-AC04",
        "INT-CROSSWALK-AC01", "INT-CROSSWALK-AC02", "INT-CROSSWALK-AC03",
        "INT-PROMISE-AC01", "INT-PROMISE-AC02", "INT-PROMISE-AC03",
        "INT-GUIDE-AC01", "INT-GUIDE-AC02", "INT-GUIDE-AC03", "INT-GUIDE-AC04",
        "INT-QUALITY-AC01", "INT-QUALITY-AC02", "INT-QUALITY-AC04",
        "DHR-PROVENANCE-AC01", "DHR-PROVENANCE-AC02", "DHR-PROVENANCE-AC03",
        "DHR-REGRESS-AC01", "DHR-REGRESS-AC02", "DHR-REGRESS-AC03",
        "DHR-BIND-AC03",
    }  # fmt: skip
    assert claimed <= ids


def test_shipped_crosswalk_records_every_deferred_item_as_specified() -> None:
    specified = [r for r in load_crosswalk().rows if r.maturity == "specified"]
    spec_ids = {r.spec_id for r in specified}
    for deferred in (
        "DHR-SLO",
        "DHR-BIND-AC01",
        "DHR-BIND-AC02",
        "DHR-REGRESS-AC04",
        "INT-SEAMS",
        "INT-RECOVER",
    ):
        assert deferred in spec_ids, deferred
    decisions = " ".join(r.decision.lower() for r in specified)
    for words in ("capacity model", "index", "live bitbucket"):
        assert words in decisions, words


def test_shipped_crosswalk_findings_are_only_tests_pending_on_other_branches() -> None:
    """On this branch the WP-A and WP-B rows name tests their branches add. Every other row resolves; once the
    branches meet this test also fails for a pending row whose test name does not resolve."""
    report = check(repo_root=REPO)
    for finding in report.findings:
        assert finding.code == "unresolved_test", finding
        rows = [
            r
            for r in load_crosswalk().rows
            if r.decision == finding.decision and r.spec_id == finding.spec_id
        ]
        assert rows, finding
        for row in rows:
            path = (row.test_id or "").split("::")[0]
            assert path in PENDING_TEST_FILES and not (REPO / path).exists(), finding


# ── test-id resolution and loading ──────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("test_id", "ok"),
    [
        (f"{THIS}::test_resolution_rules", True),
        (f"{THIS}::test_resolution_rules[x-True]", True),  # a parametrised id
        (f"{THIS}::test_resolution", True),  # an acceptance-ID prefix on a word boundary
        (f"{THIS}::test_resolution_ru", False),  # not on a word boundary
        (f"{THIS}::TestClassForm::test_inside", True),
        (f"{THIS}::TestClassForm::test_missing", False),
        (THIS, True),  # a whole file of tests
        ("tests/unit/does_not_exist.py::test_x", False),
        ("../outside.py::test_x", False),
        ("", False),
    ],
)
def test_resolution_rules(test_id: str, ok: bool) -> None:
    assert resolve_test_id(test_id, REPO) is ok


class TestClassForm:
    def test_inside(self) -> None:
        assert resolve_test_id(f"{THIS}::TestClassForm::test_inside", REPO)


def test_without_a_repository_every_claim_above_specified_is_unresolved() -> None:
    row = _row(maturity="verified", test_id=f"{THIS}::test_resolution_rules")
    report = check(Crosswalk(rows=[row]), repo_root=None)
    assert [f.code for f in report.findings] == ["unresolved_test"]
    assert report.rows[0].maturity == "specified"


def test_fixture_digests_file_is_the_vendored_one() -> None:
    assert (REPO / FIXTURE_DIGESTS).exists()


@pytest.mark.parametrize(
    "content",
    [
        "rows: [",
        "- not a mapping",
        "rows: [{owner: x}]",
        "rows: [{owner: x, decision: d, maturity: done, spec_id: S}]",
        "rows: [{owner: x, decision: d, maturity: verified, spec_id: S, evaluator_id: e}]",
    ],
)
def test_load_crosswalk_rejects_invalid_files(tmp_path: Path, content: str) -> None:
    path = tmp_path / "cw.yaml"
    path.write_text(content, encoding="utf-8")
    with pytest.raises(InvalidInputError):
        load_crosswalk(path)


def test_load_crosswalk_missing_file(tmp_path: Path) -> None:
    with pytest.raises(InvalidInputError, match="no such file"):
        load_crosswalk(tmp_path / "missing.yaml")


def test_cli_crosswalk_text_and_json() -> None:
    runner = CliRunner()
    result = runner.invoke(app, ["tensegrity", "crosswalk", "--repo-root", str(REPO), "--json"])
    assert result.exit_code == 0, result.output
    report = CrosswalkReport.model_validate_json(result.stdout)
    assert len(report.rows) == len(load_crosswalk().rows)
    result = runner.invoke(app, ["tensegrity", "crosswalk", "--repo-root", str(REPO)])
    assert result.exit_code == 0
    assert "crosswalk row(s)" in result.stdout
