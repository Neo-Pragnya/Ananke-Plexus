"""Scan test: every item kind compared in the code must be listed in larder.kinds."""

import ast
from pathlib import Path

from larder.kinds import DRY_KINDS, PERISHABLE_KINDS

PACKAGE = Path(__file__).resolve().parent.parent / "larder"


def test_every_compared_kind_is_listed():
    listed = set(PERISHABLE_KINDS) | set(DRY_KINDS)
    for path in PACKAGE.glob("*.py"):
        for node in ast.walk(ast.parse(path.read_text())):
            if isinstance(node, ast.Compare) and getattr(node.left, "id", "") == "kind":
                for right in node.comparators:
                    if isinstance(right, ast.Constant):
                        assert right.value in listed, (path.name, right.value)
