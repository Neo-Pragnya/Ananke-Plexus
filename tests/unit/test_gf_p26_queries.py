"""P26: every SQL statement of a symbol counts for ``table --verb``; partly fixed table names; definitions written inside
functions; and answers that are current for a package git does not list or that is asked about from its own folder.

Scratch repositories under ``tmp_path`` only; every name is invented.
"""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

import pytest
from common_dir_guard import nothing_written_into
from typer.testing import CliRunner

from ananke.plexus.cli.app import app

REPO = Path(__file__).resolve().parents[2]
runner = CliRunner()


@pytest.fixture(autouse=True)
def _nothing_written_into_the_checkout_s_common_dir() -> Any:
    with nothing_written_into(REPO):
        yield


def git(root: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-C", str(root), "-c", "user.email=t@example.com", "-c", "user.name=t", *args],
        capture_output=True,
        check=True,
    )


def write(root: Path, files: dict[str, str]) -> None:
    for rel, text in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text, encoding="utf-8")


def a_repo(root: Path, files: dict[str, str]) -> Path:
    write(root, files)
    git(root, "init", "-q")
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "files")
    return root


def ask(root: Path, *args: str, code: int = 0) -> str:
    done = runner.invoke(app, ["context", *args, "--project", str(root)])
    assert done.exit_code == code, done.output
    return " ".join(done.output.split())


# ── 1. table --verb / --column: every statement, not a symbol's first ───────────────────────────────────────

CELLAR = {
    "cellar/__init__.py": "",
    "cellar/racks.py": '''SCRIPT = """
CREATE TABLE corks (id TEXT);
CREATE TABLE racks (id TEXT, row INTEGER);
INSERT INTO racks VALUES ('a', 1);
"""


class Racks:
    def place(self, db, bottle):
        if db.execute("SELECT 1 FROM racks WHERE id=?", (bottle,)).fetchone():
            return "present"
        db.execute("UPDATE racks SET row=0 WHERE id=?", (bottle,))
        db.execute("INSERT INTO racks(id, row) VALUES (?, 1)", (bottle,))
        return "placed"

    def count(self, db):
        return db.execute("SELECT count(*) FROM racks").fetchone()

    def copy(self, db):
        db.execute("WITH old AS (SELECT id FROM corks) INSERT INTO racks SELECT id, 0 FROM old")


def make(db):
    db.executescript(SCRIPT)
''',
}


@pytest.fixture
def cellar(tmp_path: Path) -> Path:
    return a_repo(tmp_path / "cellar", CELLAR)


def test_a_verb_is_looked_for_in_every_statement_of_a_symbol(cellar: Path) -> None:
    text = ask(cellar, "table", "racks", "--verb", "insert")
    assert "cellar/racks.py:13 Racks.place writes, reads INSERT INTO racks(id, row)" in text
    assert "INSERT: 1 rows left out" in text and "kept for each statement" in text
    assert "Racks.count" not in text


def test_a_column_is_looked_for_in_every_statement_of_a_symbol(cellar: Path) -> None:
    text = ask(cellar, "table", "racks", "--verb", "update", "--column", "row")
    assert "cellar/racks.py:12 Racks.place writes, reads UPDATE racks SET row=0" in text


def test_a_statement_behind_with_or_inside_a_script_is_told_by_its_own_verb(cellar: Path) -> None:
    text = ask(cellar, "table", "racks", "--verb", "insert")
    assert "Racks.copy writes WITH old AS" in text and "cannot tell" not in text
    assert "make writes INSERT INTO racks VALUES ('a', 1); (through SCRIPT)" in text


def test_create_names_the_code_that_defines_the_table(cellar: Path) -> None:
    text = ask(cellar, "table", "racks", "--verb", "create")
    assert "table racks: 1 creating or writing, 0 reading" in text
    assert "CREATE TABLE racks (id TEXT, row INTEGER)" in text


def test_without_a_filter_a_definition_is_not_a_use(cellar: Path) -> None:
    text = ask(cellar, "table", "racks")
    assert "table racks: 3 writing, 1 reading" in text and "creat" not in text


# ── 2. table names with a fixed part ────────────────────────────────────────────────────────────────────────

SHOP = {
    "shop/__init__.py": "",
    "shop/stock.py": """def clear(db, suffix):
    db.execute(f"DELETE FROM stock{suffix}")


def sweep(db, part):
    db.execute("DELETE FROM crates" + part)


def drop(db, day):
    db.execute(f"UPDATE sales_{day.name} SET open = 0")
""",
    "shop/night.py": """from shop.stock import clear, sweep


def night(db, given):
    clear(db, "_old")
    clear(db, "_new")
    sweep(db, "_a")
    sweep(db, given)
""",
}


@pytest.fixture
def shop(tmp_path: Path) -> Path:
    return a_repo(tmp_path / "shop", SHOP)


def test_a_writer_whose_table_name_starts_with_a_fixed_part_is_found(shop: Path) -> None:
    row = "shop/stock.py:1 clear writes table named by parameter suffix; name partly fixed: stock{suffix}"
    for name in ("stock_old", "stock_new"):
        text = ask(shop, "table", name)
        assert row in text and "cannot tell" not in text
    # both values were read from the calls, so another name of that form is not one of them
    assert "no SQL table named stock_lost" in ask(shop, "table", "stock_lost", code=1)


def test_a_value_that_cannot_be_read_leaves_the_name_open(shop: Path) -> None:
    sure = ask(shop, "table", "crates_a")
    assert "name partly fixed: crates{part}" in sure and "cannot tell" not in sure
    text = ask(shop, "table", "crates_b")
    assert "sweep writes table named by parameter part; name partly fixed: crates{part}" in text
    assert "(cannot tell: the rest of the name is set at run time)" in text
    text = ask(shop, "table", "sales_monday")
    assert (
        "drop writes table named by day.name, not a parameter; name partly fixed: sales_{day.name}"
        in text
    )
    assert "no SQL table named crat" in ask(shop, "table", "crat", code=1)


# ── 3. definitions inside functions ─────────────────────────────────────────────────────────────────────────

KILN = {
    "kiln/__init__.py": "",
    "kiln/fire.py": "class Kiln:\n    def light(self):\n        return 1\n",
    "tests/test_fire.py": (
        "def test_a():\n    class Damp:\n        def light(self):\n            return 0\n\n"
        "    assert Damp().light() == 0\n\n\n"
        "def test_b():\n    def light():\n        return 2\n\n    assert light() == 2\n"
    ),
}


def test_symbol_lists_the_definitions_inside_functions_too(tmp_path: Path) -> None:
    repo = a_repo(tmp_path / "kiln", KILN)
    text = ask(repo, "symbol", "light")
    assert "kiln/fire.py:2-3 method Kiln.light" in text
    assert "tests/test_fire.py:3-4 nested method Damp.light (inside test_a)" in text
    assert "tests/test_fire.py:10-11 nested function light (inside test_b)" in text


def test_a_method_of_a_class_inside_a_function_answers_by_its_class(tmp_path: Path) -> None:
    repo = a_repo(tmp_path / "kiln", KILN)
    text = ask(repo, "symbol", "Damp.light")
    assert "nested method Damp.light (inside test_a)" in text and "Kiln.light" not in text
    text = ask(repo, "callers", "Damp.light")
    assert "calls elsewhere through an object of its class are not resolved" in text


# ── 4. a package in a nested project ────────────────────────────────────────────────────────────────────────

SYSTEM = {
    "system/pyproject.toml": '[project]\nname = "bakery"\nversion = "0.1"\n',
    "system/src/bakery/__init__.py": "",
    "system/src/bakery/oven.py": "def heat(n):\n    return n\n",
    "system/src/bakery/run.py": "from bakery.oven import heat\n\n\ndef bake():\n    return heat(3)\n",
    "system/tests/test_oven.py": "from bakery.oven import heat\n\n\ndef test_heat():\n    assert heat(1) == 1\n",
}
OUTER = {"README.md": "a bakery\n", "docs/plan.md": "plan\n", "tools/run.sh": "echo\n"}
LATE = "\n\ndef cool():\n    return heat(0)\n"


def late(repo: Path, asked_in: Path) -> None:
    """A function added after the graph was kept is in the next answers."""
    ask(asked_in, "symbol", "heat")
    oven = repo / "system/src/bakery/oven.py"
    oven.write_text(oven.read_text() + LATE)
    assert "function cool" in ask(asked_in, "symbol", "cool")
    assert "oven.py:6 cool (calls)" in ask(asked_in, "callers", "heat")


@pytest.mark.parametrize("folder", ["", "system"])
def test_an_edit_is_seen_from_the_root_and_from_the_nested_project(
    tmp_path: Path, folder: str
) -> None:
    repo = a_repo(tmp_path / "r", OUTER)
    write(repo, SYSTEM)  # not committed yet
    late(repo, repo / folder)


def test_a_package_git_ignores_is_never_answered_from_before_it(tmp_path: Path) -> None:
    repo = a_repo(tmp_path / "r", {**OUTER, ".gitignore": "system/\n"})
    text = ask(repo, "symbol", "heat", code=2)
    assert "there is no Python source under r/" in text
    write(repo, SYSTEM)
    assert "3 resolved" not in ask(repo, "callers", "heat")
    assert "run.py:5 bake (calls)" in ask(repo, "callers", "heat")
    late(repo, repo)
    late_name = ask(repo, "symbol", "nothing_here", code=2)
    assert "not searched as text" in late_name and "system/ (4 source files)" in late_name


def test_a_repository_inside_the_repository_is_never_answered_from_before(tmp_path: Path) -> None:
    repo = a_repo(tmp_path / "r", OUTER)
    write(repo, SYSTEM)
    git(repo / "system", "init", "-q")
    git(repo / "system", "add", "-A")
    git(repo / "system", "commit", "-q", "-m", "inner")
    late(repo, repo)


def test_an_edit_of_a_file_with_a_name_outside_ascii_is_seen(tmp_path: Path) -> None:
    repo = a_repo(tmp_path / "r", {"README.md": "x\n"})
    path = repo / "br\u00f6d.py"
    path.write_text("def heat():\n    return 1\n")
    ask(repo, "symbol", "heat")
    path.write_text("def heat():\n    return 1\n\n\ndef cool():\n    return 1\n")
    assert "function cool" in ask(repo, "symbol", "cool")


def test_no_python_at_all_is_said_with_what_was_looked_at(tmp_path: Path) -> None:
    repo = a_repo(tmp_path / "r", OUTER)
    write(tmp_path / "away", SYSTEM)
    (repo / "system").symlink_to(tmp_path / "away" / "system")
    for args, code in ((("symbol", "heat"), 2), (("callers", "heat"), 2), (("constant", "HEAT"), 1),
                       (("table", "loaves"), 1)):  # fmt: skip
        text = ask(repo, *args, code=code)
        assert "there is no Python source under r/, so this says nothing about the name" in text
        assert "looked at 3 files in README.md, docs, tools" in text and "system (a link)" in text


def test_the_importers_of_a_module_outside_its_source_folder(tmp_path: Path) -> None:
    repo = a_repo(tmp_path / "r", SYSTEM)
    text = ask(repo, "callers", "system/src/bakery/oven.py")
    assert "imported as bakery.oven" in text and "imported in 2 Python files" in text
    assert "system/tests/test_oven.py:5 test_heat heat" in text
    # a second package of the same name at another root: only files under each root are taken for sure
    write(
        repo,
        {"other/bakery/__init__.py": "", "other/bakery/oven.py": "def heat(n):\n    return 0\n"},
    )
    assert "system/tests/test_oven.py" not in ask(repo, "callers", "system/src/bakery/oven.py")
