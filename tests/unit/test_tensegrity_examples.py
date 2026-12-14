"""The checked examples in examples/tensegrity/ print exactly their committed expected output.

Each example is a small script a reader runs after `pip install "ananke-plexus[tensegrity]"`; its real output is in
examples/tensegrity/expected/. The docs quote both through `<!-- example: -->` / `<!-- expected: -->` markers, which
`build.py examples` also checks. observed_join.py and reconcile_lost_ack.py need neither package and run everywhere.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
BUILD = REPO / "scripts" / "docs_figures" / "build.py"
CORE_ONLY = ("observed_join", "reconcile_lost_ack")


def _run(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(BUILD), "examples", *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
        cwd=REPO,
        timeout=900,
    )


def test_examples_that_need_neither_package_print_their_expected_output() -> None:
    proc = _run(*CORE_ONLY)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "examples: 2 examples match" in proc.stdout


def test_every_example_has_its_expected_output_committed() -> None:
    examples = sorted(p.stem for p in (REPO / "examples" / "tensegrity").glob("*.py"))
    expected = sorted(p.stem for p in (REPO / "examples" / "tensegrity" / "expected").glob("*.txt"))
    assert examples == expected
    assert len(examples) == 8
    assert set(CORE_ONLY) <= set(examples)


def test_core_only_examples_import_neither_package() -> None:
    for name in CORE_ONLY:
        source = (REPO / "examples" / "tensegrity" / f"{name}.py").read_text(encoding="utf-8")
        imports = [ln for ln in source.splitlines() if ln.startswith(("import ", "from "))]
        assert imports, name
        for ln in imports:
            assert not any(
                word in ln for word in ("samya", "dhrithi", "ananke.plexus.tensegrity")
            ), ln


@pytest.mark.tensegrity
@pytest.mark.skipif(
    os.name == "nt", reason="console blocks run under /bin/sh; record paths print with '/'"
)
def test_every_example_and_checked_doc_block_matches_a_fresh_run() -> None:
    from ananke.plexus.tensegrity import _optional

    for name in ("samya", "dhrithi"):
        if os.environ.get("ANANKE_REQUIRE_TENSEGRITY") == "1":
            _optional.require(name)
        elif not _optional.available(name):
            pytest.skip(f"{name} is not installed or is switched off by {_optional.DISABLE_ENV}")
    proc = _run()
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "examples: 8 examples and every checked doc block match" in proc.stdout
