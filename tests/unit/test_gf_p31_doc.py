"""What ``context doc`` lists unless it is asked for every class (docs/reference/graph-first.md §2.1).
Made-up pages over made-up code."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
from typer.testing import CliRunner

from ananke.plexus.cli.app import app
from ananke.plexus.docpage import doc
from ananke.plexus.strings import Phrases

LOOM = '''"""Looms."""
THREADS = 40


class Loom:
    def weave(self, cloth, width=2):
        return cloth


class Shuttle:
    def throw(self):
        spool = 1
        return spool
'''
CLI = """import argparse


def main():
    top = argparse.ArgumentParser(prog="weaver")
    sub = top.add_subparsers()
    sub.add_parser("warp").add_argument("--tight", action="store_true")
"""
PAGE = """`Loom.weave` `Loom.unpick` `ravel()` `loose_end` `bobbin.py` `Tapestry.hang`

`Loom.weave(cloth, colour)` `THREADS = 50` `weaver warp --loose` `weaver weft` `--fringe`

`Loom.throw` `spool` `reconciled` `glowing`
"""


@pytest.fixture
def mill(tmp_path: Path) -> Path:
    files = {
        "pyproject.toml": '[project]\nname = "weaver"\n[project.scripts]\nweaver = "weaver.cli:main"\n',
        "weaver/__init__.py": "",
        "weaver/loom.py": LOOM,
        "weaver/cli.py": CLI,
        "docs/page.md": PAGE,
        "docs/bare.md": "`loose_end` `reconciled`\n",
        "docs/true.md": "`Loom`\n",
    }
    for rel, text in files.items():
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_text(text, encoding="utf-8")
    git = ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid"]
    for args in (["init", "-q"], ["add", "."], ["commit", "-qm", "x"]):
        subprocess.run([*git, *args], cwd=tmp_path, check=True, capture_output=True)
    return tmp_path


def _rows(text: str) -> set[str]:
    return {
        line.split("`")[1] for line in text.splitlines() if line.startswith("  ") and "`" in line
    }


def test_the_default_lists_only_the_classes_worth_reading(mill: Path) -> None:
    result = doc(mill, "docs/page.md")
    listed = {
        "Loom.unpick", "ravel()", "Tapestry.hang", "Loom.weave(cloth, colour)", "THREADS = 50",
        "weaver warp --loose", "weaver weft", "--fringe",
    }  # fmt: skip
    assert _rows(result["text"]) == listed
    assert {r["text"] for r in result["names"] if r["listed"]} == listed
    lines = result["text"].splitlines()
    for said in (
        "not found, neither called nor dotted: 2 (--all-classes lists them)",
        "found elsewhere: 1 (--all-classes lists them)",
        "text in no source: 2 (--all-classes lists them)",
        "cannot tell: 1 (--all-classes lists them)",
    ):
        assert lines.count(said) == 1, result["text"]
    assert lines[0].startswith("docs/page.md: not found 4, signature differs 1, value differs 1, ")
    assert "found:" not in lines  # what agrees is a number in the first line


def test_all_classes_lists_the_rest(mill: Path) -> None:
    run = CliRunner().invoke(
        app, ["context", "doc", "docs/page.md", "--all-classes", "--project", str(mill)]
    )
    assert run.exit_code == 0, run.output
    assert {"loose_end", "bobbin.py", "Loom.throw", "spool", "reconciled", "ravel()"} <= _rows(
        run.output
    )
    assert "--all-classes lists them" not in run.output
    assert "found:" in run.output.splitlines()


def test_a_folder_counts_the_other_classes_once(mill: Path) -> None:
    text = doc(mill, "docs", every=True)["text"]
    assert text.count("text in no source: 3 (--all-classes lists them)") == 1
    assert "docs/bare.md" not in text and "docs/true.md" not in text
    assert "2 pages not shown: nothing to list" in text
    assert "docs/bare.md" in doc(mill, "docs", every=True, classes=True)["text"]


def test_since_lists_every_class(mill: Path) -> None:
    loom = mill / "weaver/loom.py"
    loom.write_text(loom.read_text().replace("return cloth", "return cloth, width"))
    text = doc(mill, "docs/page.md", since="HEAD")["text"]
    assert "Loom.weave" in text and "found:" in text.splitlines()
    assert "--all-classes" not in text


def test_many_phrases_are_found_as_one_by_one() -> None:
    phrases = [
        "warp and weft",
        "a b",
        "(x",
        "x)",
        ".y",
        "--slow",
        "no  gap",
        "p a",
        "é u",
        "a_b c",
        "tie: 3",
    ]
    texts = [
        "the warp and weft hold", "swarp and wefts", "warp  and weft", "aa b", "a bb", "f(x).y", "f(x, y)",
        "go --slowly", "no  gap", "no gap", "up a b c", "né u", "xa_b c", "tie: 34", "", "warp and wef",
    ]  # fmt: skip
    index = Phrases(phrases)
    for text in texts:
        assert index.held(text) == {p for p in phrases if p in text}, text
