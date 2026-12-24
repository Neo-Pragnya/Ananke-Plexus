"""P14 A: where an attribute gets its value (``context attribute NAME [--class C] [--path FILE]``, graph-first.md §2.1).

Synthetic project in a scratch repository and HOME: assignment sites with the value as written, the default when
there is exactly one, reads inside and outside the defining class, an ambiguous name listed with how to narrow, and
a "nothing found" that names what was looked at.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
from typer.testing import CliRunner

from ananke.plexus import shapes
from ananke.plexus.cli.app import app

_ENV = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid", "GIT_COMMITTER_NAME": "t",
        "GIT_COMMITTER_EMAIL": "t@example.invalid", "PATH": "/usr/bin:/bin:/usr/local/bin:/opt/homebrew/bin"}  # fmt: skip
BEDS = """from dataclasses import dataclass, field

LIMIT = 3


class Bed:
    kind = "raised"

    def __init__(self, label, plot_id=None):
        self.label = label
        self.plot_id = plot_id or "p-0"
        self.water = 0

    def soak(self, amount):
        self.water += amount
        return self.plot_id

    def rename(self, label):
        self.label = label.strip()


@dataclass
class Tray:
    cells: int = 12
    tags: list = field(default_factory=list)
    plot_id: str = ""


def describe(bed):
    return bed.plot_id + bed.kind


def relabel(bed):
    setattr(bed, "label", "new")
"""
FILES = {
    "src/gh/__init__.py": "",
    "src/gh/beds.py": BEDS,
    "web/app.ts": "export const plot_id = 1;\n",
}


def _git(root: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True,
                   env={**_ENV, "HOME": str(root)})  # fmt: skip


def make(root: Path, files: dict[str, str]) -> Path:
    for rel, text in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text, encoding="utf-8")
    _git(root, "init", "-q", "-b", "main")
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "init")
    return root


@pytest.fixture(autouse=True)
def scratch_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / "home").mkdir()
    monkeypatch.setenv("HOME", str(tmp_path / "home"))


@pytest.fixture(scope="module")
def repo(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return make(tmp_path_factory.mktemp("attr") / "repo", FILES)


def test_init_value_is_the_default_with_reads_grouped(repo: Path) -> None:
    result = shapes.attribute(repo, "plot_id", cls="Bed")
    text = str(result["text"])
    first = text.splitlines()[0]
    assert first.startswith("default: Bed.plot_id = plot_id or 'p-0'")
    assert "src/gh/beds.py:11 Bed.__init__" in first
    assert "src/gh/beds.py:11 Bed.__init__  in __init__  = plot_id or 'p-0'" in text
    assert "read inside Bed (1):" in text and "src/gh/beds.py:16 Bed.soak" in text
    assert "read outside Bed" in text and "src/gh/beds.py:30 describe  through bed" in text
    assert result["found"] is True


def test_several_classes_are_listed_with_how_to_narrow(repo: Path) -> None:
    result = shapes.attribute(repo, "plot_id")
    text = str(result["text"])
    assert text.startswith("plot_id is assigned in 2 classes:")
    assert "Bed (src/gh/beds.py)" in text and "Tray (src/gh/beds.py)" in text
    assert "narrow with --class Bed" in text
    assert "default:" not in text  # never answered silently for all


def test_class_dot_name_narrows_like_class_option(repo: Path) -> None:
    text = str(shapes.attribute(repo, "Tray.plot_id")["text"])
    assert text.splitlines()[0].startswith("default: Tray.plot_id = ''")
    assert "dataclass field" in text


def test_class_body_default_and_other_writes(repo: Path) -> None:
    kind = str(shapes.attribute(repo, "kind")["text"])
    assert kind.splitlines()[0].startswith("default: Bed.kind = 'raised'")
    assert "in class body" in kind
    label = str(shapes.attribute(repo, "self.label")["text"])
    assert label.splitlines()[0].startswith("default: Bed.label = label")
    assert "src/gh/beds.py:19 Bed.rename  in method  = label.strip()" in label
    assert "src/gh/beds.py:34 relabel  setattr through bed  = 'new'" in label


def test_augmented_write_is_shown_with_its_operator(repo: Path) -> None:
    text = str(shapes.attribute(repo, "water")["text"])
    assert "src/gh/beds.py:15 Bed.soak  in method  += amount" in text
    assert text.splitlines()[0].startswith("default: Bed.water = 0")


def test_dataclass_factory_is_written_as_is(repo: Path) -> None:
    text = str(shapes.attribute(repo, "tags", cls="Tray")["text"])
    assert "default: Tray.tags = field(default_factory=list)" in text


def test_module_level_name_with_path(repo: Path) -> None:
    text = str(shapes.attribute(repo, "LIMIT", path="src/gh/beds.py")["text"])
    assert "src/gh/beds.py:3 (module level)  module level  = 3" in text


def test_nothing_found_names_what_was_looked_at(repo: Path) -> None:
    result = shapes.attribute(repo, "no_such_slot")
    text = str(result["text"])
    assert result["found"] is False
    assert "no assignment of no_such_slot found" in text
    assert "looked at:" in text and "class bodies" in text and "self/cls" in text


def test_unknown_class_is_said(repo: Path) -> None:
    text = str(shapes.attribute(repo, "plot_id", cls="Shed")["text"])
    assert "no class Shed assigns plot_id" in text and "Bed" in text


def test_other_languages_are_said_not_read(repo: Path) -> None:
    text = str(shapes.attribute(repo, "plot_id", path="web/app.ts")["text"])
    assert "Python files only" in text
    other = str(shapes.attribute(repo, "plot_id", cls="Bed")["text"])
    assert "1 non-Python file mentions plot_id (not read)" in other


def test_cli_command(repo: Path) -> None:
    result = CliRunner().invoke(
        app, ["context", "attribute", "plot_id", "--class", "Bed", "--project", str(repo)]
    )
    assert result.exit_code == 0, result.output
    assert result.output.startswith("default: Bed.plot_id")
    missing = CliRunner().invoke(app, ["context", "attribute", "zzz", "--project", str(repo)])
    assert missing.exit_code == 1


def test_tool_surface(repo: Path) -> None:
    from ananke.plexus.mcp.jsonrpc import TOOL_SPECS
    from ananke.plexus.mcp.tools import GRAPH_FIRST_READ_ONLY_TOOLS, call_tool

    assert "ananke.context.attribute" in TOOL_SPECS
    assert "ananke.context.attribute" in GRAPH_FIRST_READ_ONLY_TOOLS
    out = call_tool(repo, "ananke.context.attribute", {"name": "plot_id", "class": "Bed"})
    assert out["ok"] is True
    assert str(out["details"]["text"]).startswith("default: Bed.plot_id")  # type: ignore[index]
