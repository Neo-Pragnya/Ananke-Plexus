"""The console script's entry: ``ananke work`` takes the light road, everything else the full application."""

from __future__ import annotations

import subprocess
import sys

import pytest

from ananke.plexus.cli import entry


def _run(*args: str) -> subprocess.CompletedProcess[str]:
    code = "import sys; from ananke.plexus.cli.entry import main; sys.argv = ['ananke', *sys.argv[1:]]; main()"
    return subprocess.run(
        [sys.executable, "-c", code, *args],
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )


def test_work_help_lists_the_work_commands() -> None:
    done = _run("work", "--help")
    assert done.returncode == 0, done.stderr
    for name in ("plan", "claim", "release", "list", "check", "handover"):
        assert name in done.stdout


def test_work_road_does_not_load_the_full_application() -> None:
    code = (
        "import sys; from ananke.plexus.cli.entry import main; sys.argv = ['ananke', 'work', '--help']\n"
        "try:\n    main()\nexcept SystemExit:\n    pass\n"
        "print('FULL' if 'ananke.plexus.cli.app' in sys.modules else 'LIGHT', file=sys.stderr)"
    )
    done = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, timeout=120, check=False
    )
    assert done.stderr.strip().endswith("LIGHT"), done.stderr


def test_everything_else_goes_to_the_full_application() -> None:
    done = _run("--help")
    assert done.returncode == 0, done.stderr
    assert "context" in done.stdout and "work" in done.stdout


def test_main_is_callable() -> None:
    assert callable(entry.main)
    with pytest.raises(SystemExit):
        sys_argv = sys.argv
        try:
            sys.argv = ["ananke", "work", "--help"]
            entry.main()
        finally:
            sys.argv = sys_argv
