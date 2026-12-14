"""The acceptance scenarios' guide inputs are byte-for-byte copies of the unit-test fixtures."""

from __future__ import annotations

from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
SOURCE = REPO / "tests" / "fixtures" / "tensegrity" / "guide"
COPY = REPO / "acceptance" / "fixtures" / "tensegrity" / "guide"
FOLDERS = ("dhrithi", "lab", "samya", "traces", "wire")


def _files(root: Path) -> dict[str, bytes]:
    return {
        path.relative_to(root).as_posix(): path.read_bytes()
        for folder in FOLDERS
        for path in sorted((root / folder).rglob("*"))
        if path.is_file()
    }


def test_acceptance_guide_inputs_equal_the_unit_fixtures() -> None:
    if not COPY.is_dir():
        pytest.skip("acceptance/ is not part of this checkout")
    source, copy = _files(SOURCE), _files(COPY)
    assert sorted(copy) == sorted(source), (
        "copy the guide folders again (acceptance/fixtures/tensegrity/guide/README.md)"
    )
    changed = [name for name in source if source[name] != copy[name]]
    assert not changed, f"stale acceptance copies: {changed}"
