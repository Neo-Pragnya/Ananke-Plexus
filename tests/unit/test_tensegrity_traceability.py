"""The generated traceability page (``docs/reference/tensegrity-traceability.md``) must match the crosswalk."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from ananke.plexus.tensegrity.crosswalk import load_crosswalk, render_traceability
from ananke.plexus.tensegrity.models import Crosswalk

REPO = Path(__file__).resolve().parents[2]
PAGE = REPO / "docs" / "reference" / "tensegrity-traceability.md"
SCRIPT = REPO / "scripts" / "tensegrity_traceability.py"


def test_traceability_page_is_current() -> None:
    assert PAGE.read_text(encoding="utf-8") == render_traceability(load_crosswalk()), (
        "docs/reference/tensegrity-traceability.md is stale: run "
        "`uv run python scripts/tensegrity_traceability.py`"
    )


def test_script_check_passes_on_the_committed_page() -> None:
    result = subprocess.run(  # our own interpreter and script
        [sys.executable, str(SCRIPT), "--check"], capture_output=True, text=True, check=False
    )
    assert result.returncode == 0, result.stderr


def test_script_check_fails_on_a_stale_page(tmp_path: Path) -> None:
    stale = tmp_path / "page.md"
    stale.write_text("old\n", encoding="utf-8")
    result = subprocess.run(
        [sys.executable, str(SCRIPT), "--check", "--output", str(stale)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 1
    assert "stale" in result.stderr
    result = subprocess.run(
        [sys.executable, str(SCRIPT), "--output", str(stale)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0
    assert stale.read_text(encoding="utf-8") == render_traceability(load_crosswalk())


def test_page_lists_every_row_with_its_maturity_and_test() -> None:
    crosswalk = load_crosswalk()
    page = render_traceability(crosswalk)
    for row in crosswalk.rows:
        assert row.spec_id in page and row.decision in page
        if row.test_id:
            assert row.test_id in page
    verified = sum(1 for r in crosswalk.rows if r.maturity == "verified")
    assert f"| verified | {verified} |" in page


def test_render_is_deterministic_and_escapes_pipes() -> None:
    rows = load_crosswalk().rows
    page = render_traceability(Crosswalk(rows=list(reversed(rows))))
    assert page == render_traceability(Crosswalk(rows=rows))
    odd = rows[0].model_copy(update={"decision": "a | b"})
    assert "a \\| b" in render_traceability(Crosswalk(rows=[odd]))
