"""``context doc``: a page's code names against the code (docs/reference/graph-first.md §2.1). Made-up code and pages."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from ananke.plexus.cli.app import app
from ananke.plexus.context import ContextError
from ananke.plexus.docpage import LOOK, doc

FILES = {
    "pyproject.toml": '[project]\nname = "pottery"\n[project.scripts]\npottery = "pottery.cli:main"\n',
    "pottery/__init__.py": "from pottery.kiln import fire\n",
    "pottery/kiln.py": '''"""Kilns."""
from dataclasses import dataclass

HEAT_LIMIT = 60 * 10
MODE = "slow"
SHELVES = ("top", "low")


@dataclass
class Glaze:
    colour: str
    coats: int = 2


class Oven:
    def __init__(self, shelves, *, lit=False):
        self.shelves = shelves

    def load(self, pot, shelf=None):
        if pot is None:
            raise ValueError("kiln_too_hot")
        return f"pot {pot} is on the shelf"


class Kiln(Oven):
    def cool(self, minutes=5):
        return minutes


def fire(pot, heat, *, soak=30):
    """Fires a pot; never answers glowing."""
    return pot, heat, soak
''',
    "pottery/shelf.py": "def stack(pots, height=3):\n    return pots\n\n\ndef spare(count):\n    rest = count\n    return rest\n",
    "pottery/cli.py": """import argparse


def _shared(parser):
    parser.add_argument("--store")


def _racks(rsub):
    rsub.add_parser("lift").add_argument("--slow")


def main():
    top = argparse.ArgumentParser(prog="pottery")
    sub = top.add_subparsers()
    heat = sub.add_parser("heat")
    heat.add_argument("--degrees", type=int)
    _racks(sub.add_parser("rack").add_subparsers())
    _shared(heat)
    for name in ("list", "sweep"):
        each = sub.add_parser(name)
        each.add_argument("--quiet", action="store_true")
""",
    "tests/test_kiln.py": 'def test_kiln():\n    assert "cracked_pot"\n',
}


def commit(root: Path) -> None:
    git = ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid"]
    for args in (["add", "."], ["commit", "-qm", "x"]):
        subprocess.run([*git, *args], cwd=root, check=True, capture_output=True)


@pytest.fixture
def shop(tmp_path: Path) -> Path:
    for rel, text in FILES.items():
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_text(text)
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    commit(tmp_path)
    return tmp_path


def rows(root: Path, text: str, **more: Any) -> dict[str, tuple[str, str, str]]:
    (root / "page.md").write_text(text)
    return {
        r["text"]: (r["class"], r["at"], r["note"]) for r in doc(root, "page.md", **more)["names"]
    }


@pytest.mark.parametrize(
    ("span", "how", "at", "note"),
    [
        ("fire", "found", "pottery/kiln.py:30", ""),
        ("pottery.kiln.fire", "found", "pottery/kiln.py:30", ""),
        ("pottery.fire()", "found", "pottery/kiln.py:30", ""),  # imported into the package
        ("Kiln.load", "found", "pottery/kiln.py:19", "through Kiln"),  # from its base
        ("Oven.shelves", "found", "pottery/kiln.py:17", "field"),
        ("pottery/kiln.py", "found", "pottery/kiln.py", ""),
        ("soak", "found", "pottery/kiln.py:30", "a parameter of fire"),
        ("vent()", "missing", "", "no definition"),
        ("Kiln.vent", "missing", "", "class Kiln has no vent"),
        ("pottery.kiln.vent()", "missing", "", "pottery/kiln.py has no vent"),
        ("pottery/wheel.py", "missing", "", "no such Python file"),
        ("kiln_too_cold", "missing", "", "no definition and no text"),
        ("pottery.kiln.stack", "elsewhere", "pottery/shelf.py:1", "pottery/kiln.py has no stack"),
        ("Glaze.cool", "elsewhere", "pottery/kiln.py:26", "Kiln.cool is here"),
        ("fire(pot, heat, *, soak=30)", "found", "pottery/kiln.py:30", ""),
        ("fire(pot, heat)", "found", "pottery/kiln.py:30", "leaves out soak"),
        ("Oven.load(pot)", "found", "pottery/kiln.py:19", "leaves out shelf"),
        ("def load(self, pot)", "signature", "pottery/kiln.py:19", "leaves out shelf"),
        ("fire(pot, glaze)", "signature", "pottery/kiln.py:30", "no parameter glaze"),
        ("fire(pot)", "signature", "pottery/kiln.py:30", "omits heat"),
        ("fire(pot, heat, soak=45)", "signature", "pottery/kiln.py:30", "soak=30"),
        ("def fire(pot, heat, *, soak=30, fan=1)", "signature", "pottery/kiln.py:30", "fan"),
        ("Kiln(shelves, lit=True)", "found", "pottery/kiln.py:25", ""),
        ("Glaze(colour, coats=3)", "signature", "pottery/kiln.py:10", "coats=2"),
        ("fire(soak=)", "found", "pottery/kiln.py:30", ""),
        ("fire(fan=)", "signature", "pottery/kiln.py:30", "no parameter fan"),
        ("HEAT_LIMIT = 600", "found", "pottery/kiln.py:4", ""),
        ("HEAT_LIMIT = 300", "value", "pottery/kiln.py:4", "HEAT_LIMIT = 60 * 10"),
        ("MODE = quick", "value", "pottery/kiln.py:5", "MODE = 'slow'"),
        ('SHELVES = ("top", "low")', "found", "pottery/kiln.py:6", ""),
        ("--degrees", "found", "pottery/cli.py:16", ""),
        ("--fahrenheit", "option", "", "no parser of the project declares it"),
        ("pottery heat --store", "found", "pottery/cli.py:5", ""),  # through a helper
        (
            "pottery rack lift --slow",
            "found",
            "pottery/cli.py:9",
            "",
        ),  # the parser made in the call
        ("kiln_too_hot", "text", "pottery/kiln.py:21", ""),
        ("pot 7 is on the shelf", "text", "pottery/kiln.py:22", "run-time"),
        ("reconciled", "no_text", "", "no name and no text"),
        ("glowing", "no_text", "pottery/kiln.py:31", "only in a docstring"),
        ("cracked_pot", "no_text", "tests/test_kiln.py:2", "only in the tests"),
        ("rest", "cannot", "pottery/shelf.py:6", "a local name in spare"),
        ("git push --force", "other", "", "another program"),
        ("kiln.toml", "other", "", "a file"),
        ("ValueError", "other", "", "Python's own"),
        ("300", "other", "", "a number"),
    ],
)
def test_each_class(shop: Path, span: str, how: str, at: str, note: str) -> None:
    found = rows(shop, f"# Page\n\nIt says ``{span}`` here.\n")
    text, got = next(iter(found.items())) if len(found) == 1 else list(found.items())[-1]
    assert got[0] == how, found
    assert at == got[1] or (not at and how in ("missing", "other")), found
    assert note in got[2], found
    assert text


def test_blocks_are_read(shop: Path) -> None:
    found = rows(
        shop,
        "```sh\n$ pottery heat --degrees 900 --quiet && ls -la\npottery glaze\npottery sweep \\\n  --quiet\n```\n"
        "```python\nfrom pottery.kiln import Kiln, vent\nimport json\n\nkiln = Kiln(3)\nkiln.cool(5)\nkiln.cool(1, 2)\n"
        "for pot in json.loads('[]'):\n    print(pot.strip())\n```\n"
        "```\nstack(pots, height=9)\nHEAT_LIMIT = 5\n```\n```yaml\nfan: 1\n```\n",
    )
    assert found["pottery heat --degrees"][0] == "found"
    assert found["pottery heat --quiet"][:2] == ("elsewhere", "pottery/cli.py:21")
    assert found["pottery sweep --quiet"][0] == "found"
    assert found["pottery glaze"][0] == "missing"
    assert found["ls"][0] == "other"
    assert found["pottery.kiln.Kiln"][0] == "found"
    assert found["pottery.kiln.vent"][0] == "missing"
    assert found["kiln.cool(5)"][:2] == ("found", "pottery/kiln.py:26")
    assert found["kiln.cool(1, 2)"][0] == "signature"
    assert found["stack(pots, height=9)"][0] == "signature"
    assert found["HEAT_LIMIT = 5"][0] == "value"
    assert not any("strip" in text or "print" in text for text in found)
    assert "blocks not read (no code names expected): 1 yaml" in doc(shop, "page.md")["text"]


def test_an_option_a_parser_names_at_run_time_is_not_judged(shop: Path) -> None:
    (shop / "pottery/more.py").write_text(
        "from pottery.cli import main\nimport argparse\n\n\ndef build(names):\n    top = argparse.ArgumentParser()\n"
        "    for name in names:\n        top.add_argument(name)\n"
    )
    found = rows(shop, "`python -m pottery.more --speed 3`\n")
    assert found["python -m pottery.more --speed"][0] == "cannot"


def test_a_subcommand_of_a_parser_that_is_not_followed_is_not_judged(shop: Path) -> None:
    cli = shop / "pottery/cli.py"
    cli.write_text(
        cli.read_text()
        + "\n\ndef later(psub):\n    psub.add_parser('glue')\n\n\nlater(next(iter([])))\n"
    )
    found = rows(shop, "`pottery glue`\n")
    assert found["pottery glue"][0] == "cannot"


def test_typer_commands(shop: Path) -> None:
    (shop / "pottery/shop.py").write_text(
        "import typer\n\napp = typer.Typer()\nsell = typer.Typer()\napp.add_typer(sell, name='sell')\n"
        "_PRICE = typer.Option(1, '--price', '-p')\n\n\n@sell.command('pot')\n"
        "def sell_pot(name: str, price: int = _PRICE, gift_wrap: bool = typer.Option(False)) -> None:\n    pass\n\n\n"
        "def later() -> None:\n    pass\n\n\nsell.command('late')(later)\n"
    )
    found = rows(
        shop, "`python -m pottery.shop sell pot --price 3 --gift-wrap --colour`, `sell late`\n"
    )
    program = "python -m pottery.shop sell pot"
    assert [found[f"{program} --{o}"][0] for o in ("price", "gift-wrap", "colour")] == [
        "found",
        "found",
        "option",
    ]
    assert found["sell late"][0] == "found"


def test_the_ones_to_look_at_come_first_with_their_lines(shop: Path) -> None:
    (shop / "page.md").write_text(
        "`fire`\n\n`vent()`\n\nagain `vent()`\n\n`HEAT_LIMIT = 300`\n\n`reconciled`\n"
    )
    result = doc(shop, "page.md", classes=True)
    lines = result["text"].splitlines()
    assert lines[0].startswith(
        "page.md: not found 1, value differs 1, text in no source 1, found 1"
    )
    assert lines[1] == "not found:"
    assert lines[2].startswith("  3,5 `vent()`")
    assert lines.index("value differs:") < lines.index("found:")
    assert "nothing here says whether the prose is true" in result["text"]
    assert result["counts"]["missing"] == 1
    small = doc(shop, "page.md", budget=200, classes=True)["text"]
    assert len(small) <= len(result["text"])


def test_a_cut_answer_says_what_is_left(shop: Path) -> None:
    (shop / "page.md").write_text("\n\n".join(f"`gone_name_{n}()`" for n in range(60)))
    text = doc(shop, "page.md", budget=300)["text"]
    assert "not shown: not found" in text
    assert "ananke context doc page.md --budget 900" in text


def test_a_folder_of_pages(shop: Path) -> None:
    (shop / "docs").mkdir()
    (shop / "docs/good.md").write_text("`fire`\n")
    (shop / "docs/bad.md").write_text("`vent()`\n")
    result = doc(shop, "docs", every=True)
    assert result["pages"] == ["docs/bad.md", "docs/good.md"]
    assert "docs/bad.md: not found 1" in result["text"]
    assert "docs/good.md" not in result["text"]
    assert "1 pages not shown" in result["text"]
    with pytest.raises(ContextError, match="--all"):
        doc(shop, "docs")
    with pytest.raises(ContextError, match="outside"):
        doc(shop, "../page.md")


def test_since_keeps_only_what_changed(shop: Path) -> None:
    text = "`fire`, `stack`, `spare()`, `HEAT_LIMIT`, `MODE`, `Kiln.cool`\n"
    (shop / "page.md").write_text(text)
    commit(shop)
    kiln = shop / "pottery/kiln.py"
    kiln.write_text(kiln.read_text().replace("soak=30", "soak=40").replace("60 * 10", "700"))
    shelf = shop / "pottery/shelf.py"
    shelf.write_text(shelf.read_text().split("\n\n\ndef spare")[0] + "\n")
    found = rows(shop, text, since="HEAD")
    assert set(found) == {"fire", "spare()", "HEAT_LIMIT"}
    assert found["spare()"][0] == "missing"
    assert "removed, was pottery/shelf.py:5" in found["spare()"][2]


def test_at_a_revision_and_through_the_command(shop: Path) -> None:
    (shop / "page.md").write_text("`fire` and `vent()`\n")
    commit(shop)
    (shop / "pottery/kiln.py").write_text("def vent():\n    return 1\n")
    now = CliRunner().invoke(app, ["context", "doc", "page.md", "--project", str(shop), "--json"])
    classes = {r["text"]: r["class"] for r in json.loads(now.stdout)["names"]}
    assert classes == {"fire": "missing", "vent()": "found"}
    then = CliRunner().invoke(app, ["context", "doc", "page.md", "--project", str(shop), "--rev", "HEAD"])  # fmt: skip
    assert then.exit_code == 0
    assert "at HEAD" in then.stdout
    assert "not found 1, found 1" in then.stdout


def test_a_table_with_its_columns_and_a_key_with_its_word(shop: Path) -> None:
    (shop / "pottery/store.py").write_text(
        'SQL = "CREATE TABLE pots (pot_id TEXT, glaze_id TEXT)"\n\n\ndef why():\n    return {"reason": "too_wet"}\n'
    )
    found = rows(
        shop, "`pots (pot_id, lid_id)`, `reason: too_wet`, `reason: too_dry`, `{pot_id, rim_id}`\n"
    )
    assert {found[t][0] for t in ("pot_id", "reason", "too_wet")} == {"text"}
    assert found["pots"][0] == "found"  # also a parameter of stack
    assert found["lid_id"][0] == found["rim_id"][0] == "missing"
    assert found["too_dry"][0] == "no_text"


def test_nothing_is_written(shop: Path) -> None:
    rows(shop, "`fire`\n")
    listed = subprocess.run(
        ["git", "status", "--porcelain"], cwd=shop, check=True, capture_output=True, text=True
    )
    assert {row[3:].split("/")[0] for row in listed.stdout.splitlines()} <= {"page.md", ".ananke"}
    assert set(LOOK) >= {"missing", "option", "no_text"}
