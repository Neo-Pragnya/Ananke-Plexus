"""The SAMYA and Dhrithi docs figures and walkthroughs match fresh runs of Plexus.

Everything in docs/assets/figures/, docs/assets/flows/tensegrity-*.svg and the generated files of
examples/tensegrity/data/ is written by scripts/docs_figures/build.py from real calls to Plexus (which calls samya and
dhrithi). These tests regenerate all of it and fail on any difference, so a figure or walkthrough can never show a
number, status or output line that Plexus no longer produces.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
KIT = REPO / "scripts" / "docs_figures"

# Walkthrough commands run under /bin/sh; the Linux and macOS legs re-run and compare them.
posix_only = pytest.mark.skipif(os.name == "nt", reason="walkthrough commands run under /bin/sh")


def _packages() -> None:
    """Skip without both packages (or with either switched off); under ANANKE_REQUIRE_TENSEGRITY=1, fail."""
    from ananke.plexus.tensegrity import _optional

    for name in ("samya", "dhrithi"):
        if os.environ.get("ANANKE_REQUIRE_TENSEGRITY") == "1":
            _optional.require(name)
        elif not _optional.available(name):
            pytest.skip(f"{name} is not installed or is switched off by {_optional.DISABLE_ENV}")


def _run(script: str, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(KIT / script), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
        cwd=REPO,
        timeout=900,
    )


@pytest.mark.tensegrity
@posix_only
def test_figures_walkthroughs_and_example_data_match_fresh_runs() -> None:
    _packages()
    proc = _run("build.py", "check")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "8 figures, 3 walkthroughs" in proc.stdout


@pytest.mark.tensegrity
def test_figures_regenerate_byte_for_byte_on_every_platform() -> None:
    _packages()
    proc = _run("build.py", "check", "--no-rerun")
    assert proc.returncode == 0, proc.stdout + proc.stderr


def test_figure_checker_refuses_unsafe_svg(tmp_path: Path) -> None:
    head = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 960 400"><title>t</title><desc>d</desc>'
    style = "<style>@media (prefers-reduced-motion: reduce){*{animation:none}}</style>"
    good = tmp_path / "good.svg"
    good.write_text(head + style + '<text font-size="14">x</text></svg>', encoding="utf-8")
    assert _run("checker.py", str(good)).returncode == 0
    bad_parts = [
        "<script>alert(1)</script>",
        '<rect onclick="x()"/>',
        '<image href="https://example.org/a.png"/>',
        '<rect style="fill:url(https://example.org/p)"/>',
        '<text font-size="11">small</text>',
    ]
    for i, part in enumerate(bad_parts):
        bad = tmp_path / f"bad{i}.svg"
        bad.write_text(head + style + part + "</svg>", encoding="utf-8")
        assert _run("checker.py", str(bad)).returncode == 1, part
    no_motion_rule = tmp_path / "no-motion.svg"
    no_motion_rule.write_text(head + "</svg>", encoding="utf-8")
    assert _run("checker.py", str(no_motion_rule)).returncode == 1


def test_figure_palette_is_the_site_theme() -> None:
    sys.path.insert(0, str(KIT))
    try:
        import palette
    finally:
        sys.path.remove(str(KIT))
    assert palette.check_palette() == []


def test_committed_figures_pass_the_checker() -> None:
    files = sorted((REPO / "docs" / "assets" / "figures").glob("*.svg"))
    flows = sorted((REPO / "docs" / "assets" / "flows").glob("tensegrity-*.svg"))
    assert len(files) == 8 and len(flows) == 3
    proc = _run("checker.py", *map(str, files + flows))
    assert proc.returncode == 0, proc.stdout
