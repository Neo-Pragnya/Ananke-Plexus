"""Ananke Plexus acceptance suite: shared harness steps plus a few Ananke-specific ones."""

from __future__ import annotations

import sys
from pathlib import Path

# Works under any pytest import mode (Dex uses importlib, which does not put this folder on sys.path).
sys.path.insert(0, str(Path(__file__).resolve().parent))

import re

import pytest
from harness import *  # noqa: F403  (steps, sandbox fixture and the release-gate hooks)
from harness import REPO, Sandbox
from pytest_bdd import given, then
from steps_observed_lifecycle import *  # noqa: F403  (features/27 steps)

collect_ignore = ["fixtures"]  # fixture projects carry their own tests; they are data here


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


@then("the output is the package version")
def output_is_version(sandbox: Sandbox) -> None:
    assert sandbox.last.stdout.strip() == _package_version(), sandbox.last.describe()
