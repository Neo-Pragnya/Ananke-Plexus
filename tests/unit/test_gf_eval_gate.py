"""``ananke context eval --by-class --gate R --gate-class C=R`` (docs/reference/graph-first.md §2.4).

Recall per class of question, and exit 1 when overall recall or a named class is below its gate. Scratch projects in
``tmp_path`` only.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from ananke.plexus.cli.app import app
from ananke.plexus.retrieval import by_class, gate_failures

REPO = Path(__file__).resolve().parents[2]
FIXTURE = REPO / "tests" / "fixtures" / "graph_first"
runner = CliRunner()


def _checkout_cache_entries() -> set[str]:
    from ananke.plexus.board.store import common_dir

    common = common_dir(REPO)
    base = None if common is None else common / "ananke" / "cache"
    if base is None or not base.is_dir():
        return set()
    return {p.relative_to(base).as_posix() for p in base.rglob("*")}


@pytest.fixture(autouse=True)
def _nothing_written_into_the_checkout_s_common_dir() -> Any:
    before = _checkout_cache_entries()
    yield
    added = _checkout_cache_entries() - before
    assert not added, f"a test wrote into the checkout's common git dir: {sorted(added)[:5]}"


def test_by_class_groups_rows_in_case_order() -> None:
    cases = [
        {"question": "a", "expect": ["x"], "class": "sql"},
        {"question": "b", "expect": ["y"], "class": "sql"},
        {"question": "c", "expect": ["z"]},
        {"question": "d", "expect": [], "class": "doc"},
    ]
    rows = [{"recall": 1.0}, {"recall": 0.0}, {"recall": 0.5}, {"recall": None}]
    assert by_class(cases, rows) == {
        "doc": {"cases": 1, "scored": 0, "recall": None},
        "sql": {"cases": 2, "scored": 2, "recall": 0.5},
        "unclassified": {"cases": 1, "scored": 1, "recall": 0.5},
    }


def test_gate_failures_name_each_gate_missed() -> None:
    groups = {"sql": {"cases": 2, "scored": 2, "recall": 0.5}}
    assert gate_failures(0.8, groups, 0.8, {}) == []
    assert gate_failures(0.79, groups, 0.8, {}) == ["recall 0.79 is below the gate 0.8"]
    assert gate_failures(None, groups, 0.1, {}) == ["recall None is below the gate 0.1"]
    assert gate_failures(1.0, groups, None, {"sql": 0.5}) == []
    assert gate_failures(1.0, groups, None, {"sql": 0.6, "list": 0.1}) == [
        "class list: recall None is below the gate 0.1",
        "class sql: recall 0.5 is below the gate 0.6",
    ]


@pytest.fixture
def fixture_copy(tmp_path: Path) -> tuple[Path, Path]:
    project = tmp_path / "project"
    shutil.copytree(FIXTURE / "project", project)
    cases = tmp_path / "eval.json"
    shutil.copy(FIXTURE / "eval.json", cases)
    return project, cases


def test_gate_exits_1_under_the_threshold_and_0_at_or_above(
    fixture_copy: tuple[Path, Path],
) -> None:
    project, cases = fixture_copy
    base = ["context", "eval", str(cases), "--project", str(project)]
    passed = runner.invoke(app, [*base, "--by-class", "--gate", "0.8", "--gate-class", "doc=1"])
    assert passed.exit_code == 0, passed.stderr
    out = json.loads(passed.stdout)
    assert {"questions", "recall", "tokens", "baseline_tokens", "saving", "by_class"} <= set(out)
    assert out["by_class"]["doc"]["recall"] == 1.0
    failed = runner.invoke(app, [*base, "--gate", "1.01"])
    assert failed.exit_code == 1
    assert "below the gate 1.01 (GATE_FAILED)" in failed.stderr
    assert json.loads(failed.stdout)["recall"] == out["recall"]  # the result is still printed
    unknown = runner.invoke(app, [*base, "--gate-class", "nosuchclass=0.1"])
    assert unknown.exit_code == 1
    assert "class nosuchclass" in unknown.stderr


def test_the_fixture_passes_the_ci_gate(fixture_copy: tuple[Path, Path]) -> None:
    """The gate CI runs on the synthetic fixture (spec §2.4): overall and every class at its floor."""
    project, cases = fixture_copy
    gates = ["--gate", "0.85"]
    for name, floor in {
        "config": 1.0,
        "doc": 1.0,
        "dynamic": 1.0,
        "sql": 0.8,
        "string": 0.7,
        "task": 0.8,
        "tests": 1.0,
    }.items():
        gates += ["--gate-class", f"{name}={floor}"]
    res = runner.invoke(
        app, ["context", "eval", str(cases), "--project", str(project), "--by-class", *gates]
    )
    assert res.exit_code == 0, res.stderr
