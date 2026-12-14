"""Ananke Plexus acceptance suite: shared harness steps plus a few Ananke-specific ones."""

from __future__ import annotations

import sys
from pathlib import Path

# Works under any pytest import mode (Dex uses importlib, which does not put this folder on sys.path).
sys.path.insert(0, str(Path(__file__).resolve().parent))

import json
import re

import pytest
from harness import *  # noqa: F403  (steps, sandbox fixture and the release-gate hooks)
from harness import REPO, Sandbox
from pytest_bdd import given, parsers, then
from steps_observed_lifecycle import *  # noqa: F403  (features/27 steps)

collect_ignore = ["fixtures"]  # fixture projects carry their own tests; they are data here

# The digest dhrithi gives the guide's compiled contract bundle (tests/fixtures/tensegrity/guide/expected.json).
GUIDE_BUNDLE_SHA256 = "259b66771e8aa8cc1b08abb77c9967033f96b405f8a653c76dff8cb69d0e1ae7"


def _package_version() -> str:
    text = (REPO / "src" / "ananke" / "plexus" / "version.py").read_text(encoding="utf-8")
    match = re.search(r'__version__\s*=\s*"([^"]+)"', text)
    assert match, "version.py has no __version__"
    return match.group(1)


@given("the build under test has neither samya nor dhrithi")
def build_without_tensegrity(sandbox: Sandbox) -> None:
    """Skips when the build under test has either package: the ANANKE_TENSEGRITY_DISABLE scenarios cover that."""
    probe = (
        "import importlib.util, sys; "
        "sys.exit(any(importlib.util.find_spec(n) for n in ('samya', 'dhrithi')))"
    )
    run = sandbox.run(f'python -c "{probe}"')
    assert run.code in (0, 1), f"could not probe the build under test\n{run.describe()}"
    if run.code == 1:
        pytest.skip("the build under test has the tensegrity extras")


@given("the build under test has samya and dhrithi")
def build_with_tensegrity(sandbox: Sandbox) -> None:
    """Fails (not skips) when either package is missing: these scenarios are the `tensegrity` capability itself."""
    probe = (
        "import importlib.util, sys; "
        "sys.exit(0 if all(importlib.util.find_spec(n) for n in ('samya', 'dhrithi')) else 1)"
    )
    run = sandbox.run(f'python -c "{probe}"')
    assert run.code == 0, (
        "the build under test lacks samya or dhrithi; install the wheel with the tensegrity extra\n"
        f"{run.describe()}"
    )


@given(parsers.parse('the guide candidates are written to "{dest}"'))
def guide_candidates(sandbox: Sandbox, dest: str) -> None:
    """The regression candidate the guide builds for each Lab case (dhrithi.regression-candidate/1), from the copied
    fixture's lab files. Synthetic, like the cases."""
    guide = sandbox.project / "guide"
    out = sandbox.project / dest
    out.mkdir(parents=True, exist_ok=True)
    sources = sorted((guide / "lab" / "cases").glob("*.json")) + sorted(
        (guide / "lab" / "perturbations").glob("*.json")
    )
    assert sources, f"no lab cases under {guide}"
    for path in sources:
        name = path.stem
        candidate = {
            "schema": "dhrithi.regression-candidate/1",
            "candidate_id": name,
            "synthetic_request": "Find guide section G-17",
            "incident": {
                "incident_ids": [f"synthetic-{name}"],
                "run_id": f"run-{name}",
                "release_id": "guide-r7",
                "bundle_sha256": GUIDE_BUNDLE_SHA256,
            },
            "raw": json.loads(path.read_text(encoding="utf-8")),
        }
        (out / f"{name}.json").write_text(json.dumps(candidate, indent=2) + "\n", encoding="utf-8")


@then("the output is the package version")
def output_is_version(sandbox: Sandbox) -> None:
    assert sandbox.last.stdout.strip() == _package_version(), sandbox.last.describe()
