"""``tests --mentions`` and what ``changed --tests-to-run`` adds (docs/reference/graph-first.md §2.1). Made-up code."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
from typer.testing import CliRunner

from ananke.plexus.changed import changed
from ananke.plexus.cli.app import app
from ananke.plexus.mentions import mentioning_tests, telling

FILES = {
    "kiln.py": "def base_heat():\n    return 1\n\n\ndef warm():\n    return base_heat()\n\n\n"
    "def ready():\n    return warm()\n\n\ndef cool():\n    return 0\n",
    "shelf.py": "def base_heat():\n    return 9\n",  # a namesake: a mention alone does not count
    "docs/guide.md": "# Guide\n",
    "tests/conftest.py": "import pytest\nfrom kiln import ready\n\n\n@pytest.fixture\ndef oven():\n"
    "    return ready()\n",
    "tests/test_oven.py": "def test_oven(oven):\n    assert oven\n",
    "tests/test_names.py": 'def test_by_name(monkeypatch):\n    monkeypatch.setattr("kiln.base_heat", None)\n',
    "tests/test_ids.py": "import pytest\n\n\n@pytest.mark.parametrize('n', [1], ids=['base_heat'])\n"
    "def test_id(n):\n    assert n\n",
    "tests/test_docs.py": 'from pathlib import Path\n\n\ndef test_page():\n    """Reads a page."""\n'
    '    assert Path("docs/guide.md").read_text()\n\n\ndef test_part():\n    assert Path("docs") / "guide.md"\n',
    "tests/test_words.py": 'def test_words():\n    assert "it is cool here"\n\n\nclass Shelf:\n    too_hot = 1\n\n\n'
    "def test_attr():\n    assert Shelf.too_hot\n",
    "tests/test_other.py": "def test_other():\n    assert True\n",
}


@pytest.fixture
def shop(tmp_path: Path) -> Path:
    for rel, text in FILES.items():
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_text(text)
    commit(tmp_path, "init", "-q")
    return tmp_path


def commit(root: Path, *first: str) -> None:
    git = ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid"]
    for args in ([*first] or ["status"], ["add", "."], ["commit", "-qm", "x"]):
        subprocess.run([*git, *args], cwd=root, check=True, capture_output=True)


@pytest.mark.parametrize(
    ("text", "rows"),
    [
        ("docs/guide.md", [("tests/test_docs.py", "test_page", "string"), ("tests/test_docs.py", "test_part", "string")]),
        ("base_heat", [("tests/test_ids.py", "test_id", "parametrised id"), ("tests/test_names.py", "test_by_name", "string")]),
        ("too_hot", [("tests/test_words.py", "test_attr", "attribute"), ("tests/test_words.py", "Shelf", "name")]),
        ("ready", [("tests/conftest.py", "", "import"), ("tests/conftest.py", "oven", "name")]),
        ("cool here", [("tests/test_words.py", "test_words", "string")]),
    ],
)  # fmt: skip
def test_tests_that_hold_a_text(shop: Path, text: str, rows: list[tuple[str, str, str]]) -> None:
    got = mentioning_tests(shop, text)
    assert sorted((r["path"], r["symbol"], r["how"]) for r in got["rows"]) == sorted(rows), got[
        "text"
    ]


def test_a_path_found_by_its_last_part_says_so_and_nothing_is_said(shop: Path) -> None:
    text = mentioning_tests(shop, "docs/guide.md")["text"]
    assert '  10 test_part  string "guide.md" only' in text and "  6 test_page  string\n" in text
    nothing = mentioning_tests(shop, "no such words")
    assert not nothing["found"] and "not seen: a text a test puts together" in nothing["text"]


def test_the_command_takes_one_of_the_two(shop: Path) -> None:
    run = CliRunner().invoke
    at = ["--project", str(shop)]
    assert run(app, ["context", "tests", "--mentions", "too_hot", *at]).exit_code == 0
    assert run(app, ["context", "tests", "warm", *at]).exit_code == 0
    assert run(app, ["context", "tests", *at]).exit_code == 2
    assert run(app, ["context", "tests", "warm", "--mentions", "x", *at]).exit_code == 2


def test_tests_to_run_adds_fixtures_strings_and_ids_with_the_reason(shop: Path) -> None:
    kiln = shop / "kiln.py"
    kiln.write_text(
        kiln.read_text().replace("return 1", "return 2").replace("return 0", "return 3")
    )
    commit(shop)
    got = changed(shop, "HEAD~1", "HEAD", tests_to_run=True)
    assert got["text"].splitlines() == [
        "tests/test_ids.py\t# names base_heat in a parametrised id, line 4",
        "tests/test_names.py\t# names base_heat in a string, line 2",
        "tests/test_oven.py\t# through the fixture oven",
        "tests/test_words.py",
    ]
    assert got["rows"] == [line.partition("\t")[0] for line in got["text"].splitlines()]


def test_a_plain_word_in_a_sentence_is_not_a_name() -> None:
    assert (
        telling("base_heat")
        and telling("KilnDoor")
        and not telling("cool")
        and not telling("Kilns")
    )
