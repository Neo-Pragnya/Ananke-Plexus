"""Every ``ananke lifecycle issue-transition`` / ``pr-create`` example in the guides runs as written."""

from __future__ import annotations

import shlex
from pathlib import Path

import pytest
from typer.testing import CliRunner

from ananke.plexus.cli.app import app

REPO = Path(__file__).resolve().parents[2]
GUIDES = [REPO / "docs" / "guides" / "getting-started.md"]


def _examples() -> list[str]:
    lines: list[str] = []
    for guide in GUIDES:
        for line in guide.read_text(encoding="utf-8").splitlines():
            text = line.strip()
            if text.startswith(("ananke lifecycle issue-transition", "ananke lifecycle pr-create")):
                lines.append(text.split("  #", 1)[0].strip())
    return lines


def test_the_guides_have_lifecycle_examples() -> None:
    assert _examples()


@pytest.mark.parametrize("example", _examples())
def test_lifecycle_example_runs_as_written(example: str, tmp_path: Path) -> None:
    argv = shlex.split(example)[1:]
    result = CliRunner().invoke(app, [*argv, "--project", str(tmp_path)])
    assert result.exit_code == 0, result.output
