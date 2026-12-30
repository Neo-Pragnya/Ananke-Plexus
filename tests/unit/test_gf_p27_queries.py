"""P27: ``calls`` for the rows of a table kept in the code, or given on standard input; ``super(X, self)`` read from the
class it names; definitions inside functions at a revision; writer facts kept per file.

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


def a_repo(root: Path, files: dict[str, str]) -> Path:
    for rel, text in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text, encoding="utf-8")
    git(root, "init", "-q")
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "files")
    return root


def ask(root: Path, *args: str, code: int = 0, given: str | None = None) -> str:
    done = runner.invoke(app, ["context", *args, "--project", str(root)], input=given)
    assert done.exit_code == code, done.output
    return " ".join(done.output.split())


# ── calls: a closed table of rows ─────────────────────────────────────────────────────────────────

SHED = {
    "shed/__init__.py": "",
    "shed/tools.py": "import os\n\n\ndef hang(p):\n    os.replace(p, p)\n\n\ndef sweep(p):\n    return p\n",
    "shed/paint.py": "def hang(p):\n    return p\n",
    "shed/listed.py": (
        "WHY = 'text'\n"
        "HOOKS: dict[tuple[str, str, str], str] = {\n"
        "    ('tools', 'hang', 'os.replace'): 'kept',\n"
        "    ('tools', 'sweep', 'os.unlink'): 'stale',\n"
        "    ('tools', 'gone', 'os.unlink'): 'removed',\n"
        "    ('tools', WHY, 'os.unlink'): 'not written out',\n"
        "}\n"
        "PLAIN = frozenset({'hang', 'sweep'})\n"
        "COUNT = 3\n"
    ),
}


def test_calls_checks_the_rows_of_a_constant(tmp_path: Path) -> None:
    root = a_repo(tmp_path / "r", SHED)
    text = ask(root, "calls", "--from-constant", "HOOKS")
    assert "1 yes, 1 no, 1 not found" in text
    assert "yes tools.hang -> os.replace shed/tools.py:4 calls it at line 5" in text
    assert "no tools.sweep -> os.unlink" in text
    assert "tools.gone -> os.unlink" in text
    assert "1 row of HOOKS not written as strings: not checked" in text
    assert "shed/paint.py" not in text  # the row names its module


def test_calls_takes_names_alone_from_a_constant_and_refuses_what_is_no_table(
    tmp_path: Path,
) -> None:
    root = a_repo(tmp_path / "r", SHED)
    assert "1 yes, 2 no" in ask(root, "calls", "--from-constant", "PLAIN", "--to", "os.replace")
    assert "no row written as strings" in ask(root, "calls", "--from-constant", "COUNT", code=2)
    assert "no constant of that name" in ask(root, "calls", "--from-constant", "NOPE", code=2)


def test_calls_reads_rows_from_standard_input(tmp_path: Path) -> None:
    root = a_repo(tmp_path / "r", SHED)
    rows = "('tools', 'hang', 'os.replace'),\ntools sweep os.unlink\n"
    assert "1 yes, 1 no, 0 not found" in ask(root, "calls", "--from-file", "-", given=rows)


# ── super(X, self) ────────────────────────────────────────────────────────────────────────────────

BOATS = {
    "boats/__init__.py": "",
    "boats/kinds.py": (
        "class Hull:\n"
        "    def __init__(self, sail):\n"
        "        self.sail = sail\n\n"
        "    def trim(self):\n"
        "        return self.sail\n\n\n"
        "class Raft(Hull):\n"
        "    def trim(self):\n"
        "        return self.sail + 1\n\n\n"
        "class Sloop(Raft):\n"
        "    def trim(self):\n"
        "        return super(Raft, self).trim()\n\n\n"
        "class Ketch(Raft):\n"
        "    def trim(self):\n"
        "        return super(Ketch, self).trim()\n"
    ),
}


def test_callers_follow_the_class_super_names(tmp_path: Path) -> None:
    root = a_repo(tmp_path / "r", BOATS)
    hull = ask(root, "callers", "Hull.trim")
    assert "Sloop.trim (calls)" in hull and "Ketch.trim (calls)" not in hull
    raft = ask(root, "callers", "Raft.trim")
    assert "Ketch.trim (calls)" in raft and "Sloop.trim (calls)" not in raft


def test_inherits_starts_after_the_class_super_names(tmp_path: Path) -> None:
    root = a_repo(tmp_path / "r", BOATS)
    text = ask(root, "inherits", "Sloop.trim")
    assert (
        "super(Raft, self).trim() in Sloop.trim reaches: Hull.trim (boats/kinds.py:5) for Sloop"
        in text
    )
    text = ask(root, "inherits", "Ketch.trim")
    assert "super().trim() in Ketch.trim reaches: Raft.trim (boats/kinds.py:10) for Ketch" in text


def test_a_reader_skipped_by_super_x_is_not_a_reader(tmp_path: Path) -> None:
    files = dict(BOATS)
    files["boats/small.py"] = (
        "from boats.kinds import Raft\n\n\n"
        "class Dinghy(Raft):\n"
        "    def __init__(self, sail):\n"
        "        self.sail = sail\n\n"
        "    def trim(self):\n"
        "        return super(Raft, self).trim()\n"
    )
    text = ask(a_repo(tmp_path / "r", files), "flow", "Dinghy.__init__.sail", "--forward")
    assert "Hull.trim reads self.sail" in text
    assert "Raft.trim reads self.sail" not in text  # replaced, and passed over by super(Raft, self)


# ── symbol --rev: definitions inside functions ────────────────────────────────────────────────────


def test_symbol_at_a_revision_lists_definitions_inside_functions(tmp_path: Path) -> None:
    source = (
        "def pour(cup):\n    return cup\n\n\n"
        "def serve():\n"
        "    class Tray:\n"
        "        def pour(self):\n"
        "            return 1\n\n"
        "    def pour():\n"
        "        return 2\n\n"
        "    return Tray, pour\n"
    )
    root = a_repo(tmp_path / "r", {"bar/__init__.py": "", "bar/till.py": source})
    (root / "bar/till.py").write_text("def pour(cup):\n    return cup\n", encoding="utf-8")
    git(root, "commit", "-q", "-am", "less")
    text = ask(root, "symbol", "pour", "--rev", "HEAD~1")
    assert "bar/till.py:1-2 function pour (at HEAD~1" in text
    assert "bar/till.py:7-8 nested method Tray.pour (inside serve) (at HEAD~1" in text
    assert "bar/till.py:10-11 nested function pour (inside serve) (at HEAD~1" in text
    assert text.count("def pour") == 3
    assert "return 1" in ask(root, "symbol", "Tray.pour", "--rev", "HEAD~1")
    assert "nested" not in ask(root, "symbol", "pour", "--rev", "HEAD")


# ── functions whose SQL names its table at run time: a fact of their file ─────────────────────────

SHOP = {
    "shop/__init__.py": "",
    "shop/clear.py": (
        "def wipe(db, name):\n    db.execute(f'DELETE FROM {name}')\n\n\n"
        "def count(db):\n    return db.execute('SELECT 1')\n"
    ),
    "shop/night.py": "from shop.clear import wipe\n\n\ndef close(db):\n    wipe(db, 'jars')\n",
}


def test_the_facts_of_a_file_name_its_run_time_writers() -> None:
    import ast

    from ananke.plexus.graph.facts import FileFacts, extract

    facts = extract(ast.parse(SHOP["shop/clear.py"]), "shop/clear.py")
    assert facts.writers == (("wipe", 1),)
    assert FileFacts.from_json(facts.to_json()) == facts
    assert extract(ast.parse(SHOP["shop/night.py"]), "shop/night.py").writers == ()


def test_only_files_with_a_run_time_writer_are_read_again(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from ananke.plexus import lookup

    root = a_repo(tmp_path / "r", SHOP)
    assert "shop/clear.py:1 wipe" in ask(root, "table", "jars", "--writes")
    with (root / "shop" / "night.py").open("a") as out:
        out.write("\n\ndef dawn(db):\n    wipe(db, 'lids')\n")
    asked: list[tuple[str, ...]] = []
    whole = lookup._git
    monkeypatch.setattr(lookup, "_git", lambda r, *a: (asked.append(a), whole(r, *a))[1])
    assert "shop/clear.py:1 wipe" in ask(root, "table", "lids", "--writes")
    assert not [a for a in asked if a[0] == "grep" and any("delete[[:space:]]" in x for x in a)]


# ── table --column: names after the cut of the evidence ───────────────────────────────────────────


def test_a_column_named_after_the_cut_is_known(tmp_path: Path) -> None:
    many = ", ".join(f"shelf_{i}" for i in range(14))
    far = ", ".join(f"a_rather_long_name_of_a_shelf_{i}" for i in range(80))
    root = a_repo(
        tmp_path / "r",
        {
            "shop/__init__.py": "",
            "shop/stock.py": (
                f"def fill(db):\n    db.execute('INSERT INTO jars ({many}, colour) VALUES (1)')\n\n\n"
                f"def plain(db):\n    db.execute('INSERT INTO jars ({many}) VALUES (1)')\n\n\n"
                f"def vast(db):\n    db.execute('INSERT INTO jars ({far}, colour) VALUES (1)')\n"
            ),
        },
    )
    text = ask(root, "table", "jars", "--verb", "insert", "--column", "colour")
    assert " fill " in text and " plain " not in text
    assert text.count("cannot tell") == 1 and " vast " in text  # more names than are kept


def test_columns_put_together_at_run_time_are_not_ruled_out(tmp_path: Path) -> None:
    source = (
        "def pour(db, cols):\n    db.execute(f'INSERT INTO jars ({cols}) VALUES (1)')\n\n\n"
        "def lid(db, ids):\n    db.execute(f'UPDATE jars SET lid = 1 WHERE id IN ({ids})')\n"
    )
    root = a_repo(tmp_path / "r", {"shop/__init__.py": "", "shop/stock.py": source})
    text = ask(root, "table", "jars", "--column", "colour")
    assert " pour " in text and "cannot tell: its columns are put together at run time" in text
    assert " lid " not in text
