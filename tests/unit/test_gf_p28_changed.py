"""P28: ``context changed``: a change between two commits read through the graph.

One made-up shop: two commits whose change holds one case of each question a reader of a change asks. Scratch
repositories under ``tmp_path`` only; every name is invented.
"""

from __future__ import annotations

import ast
import json
import subprocess
from pathlib import Path
from typing import Any

import pytest
from common_dir_guard import nothing_written_into
from typer.testing import CliRunner

from ananke.plexus import deltas
from ananke.plexus.cli.app import app

REPO = Path(__file__).resolve().parents[2]
runner = CliRunner()


@pytest.fixture(autouse=True)
def _nothing_written_into_the_checkout_s_common_dir() -> Any:
    with nothing_written_into(REPO):
        yield


def git(root: Path, *args: str) -> str:
    done = subprocess.run(
        ["git", "-C", str(root), "-c", "user.email=t@example.com", "-c", "user.name=t", *args],
        capture_output=True,
        check=True,
        text=True,
    )
    return done.stdout.strip()


def put(root: Path, files: dict[str, str | None]) -> None:
    for rel, text in files.items():
        target = root / rel
        if text is None:
            target.unlink()
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")


BEFORE: dict[str, str | None] = {
    "shop/__init__.py": "",
    "shop/ledger.py": '''"""Orders."""
import os

LIMIT = 5
KINDS = ("tea", "salt")


class Refused(Exception):
    pass


class Ledger:
    state: str = "new"

    def __init__(self, db):
        self.link = link
        self.state = "open"

    def note(self, text):
        self.link.execute("INSERT INTO notes (text) VALUES (?)", (text,))

    def place(self, order, amount):
        if amount > LIMIT:
            raise Refused("too_many")
        self.note(order)
        self.link.execute("UPDATE orders SET amount = ? WHERE id = ?", (amount, order))
        return amount

    def is_open(self):
        return self.state == "open"


def total(rows):
    return sum(r["amount"] for r in rows)


def spill(path, text):
    with open(path, "w") as out:
        out.write(text)


def discard(path):
    os.unlink(path)


def shape(rows, width):
    head = [r[:width] for r in rows]
    tail = [r[width:] for r in rows]
    return {"head": head, "tail": tail}


def label(order):
    """Old words."""
    return f"order {order}"
''',
    "shop/desk.py": """from shop.ledger import Ledger, discard, total
from shop import ledger


def buy(db, order):
    book = Ledger(db)
    return book.place(order, 2)


def bulk(db, orders):
    book: Ledger = Ledger(db)
    for each in orders:
        book.place(each, amount=1, loud=True)
    return total([])


def clean(path):
    discard(path)
    return ledger.LIMIT


def report(db):
    return db.execute("SELECT amount FROM orders").fetchall()
""",
    "shop/view.ts": "export const a = 1\n",
    "tests/test_ledger.py": """from shop.desk import buy
from shop.ledger import Ledger, total

CHECKED = ["total", "spill", "discard"]


def test_place():
    assert Ledger(None).place("a", 1) == 1


def test_buy():
    assert buy(None, "a")


def test_total():
    assert total([]) == 0
""",
}

AFTER: dict[str, str | None] = {
    "shop/ledger.py": '''"""Orders."""
import os

from shop.shapes import shape

LIMIT = 7
KINDS = ("tea", "rice")


class Refused(Exception):
    pass


class Ledger:
    state: str = "fresh"

    def __init__(self, db):
        self.link = link
        self.state = "ready"

    def note(self, text):
        self.link.execute("INSERT INTO notes (text) VALUES (?)", (text,))

    def place(self, order, amount, *, clerk):
        if not clerk:
            raise Refused("no_clerk")
        if amount > LIMIT:
            raise Refused("too_many")
        self.note(order)
        if order == "x":
            raise Refused("held")
        try:
            self.link.execute("DELETE FROM holds WHERE id = ?", (order,))
        except ValueError:
            return None
        self.link.execute("UPDATE orders SET amount = ? WHERE id = ?", (amount, order))
        return amount

    def is_open(self):
        return self.state == "ready"


def total(rows):
    return sum(r["amount"] for r in rows)


def spill(path, text):
    with open(path, "w") as out:
        out.write(text)
    if not text:
        raise Refused("empty")


def refund(order):
    return -order


def label(order):
    """New words."""
    # and a comment
    return f"order {order}"
''',
    "shop/shapes.py": """def shape(rows, width):
    head = [r[:width] for r in rows]
    tail = [r[width:] for r in rows]
    return {"head": head, "tail": tail}
""",
    "shop/view.ts": "export const a = 2\n",
    "tests/test_ledger.py": """from shop.desk import buy
from shop.ledger import Ledger, total

CHECKED = ["total", "spill", "discard"]


def test_place():
    assert Ledger(None).place("a", 1, clerk="b") == 1


def test_buy():
    assert buy(None, "a")


def test_total():
    assert total([]) == 0


def test_no_clerk():
    Ledger(None).place("a", 1, clerk="")
""",
}


@pytest.fixture
def shop(tmp_path: Path) -> tuple[Path, str]:
    root = tmp_path / "shop-repo"
    put(root, BEFORE)
    git(root, "init", "-q")
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "before")
    base = git(root, "rev-parse", "HEAD")
    put(root, AFTER)
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "after")
    return root, base


def ask(root: Path, *args: str, code: int = 0) -> str:
    done = runner.invoke(app, ["context", "changed", *args, "--project", str(root)])
    assert done.exit_code == code, done.output
    return done.output


def rows(root: Path, base: str, *more: str) -> dict[str, dict[str, Any]]:
    data = json.loads(ask(root, "--base", base, "--head", "HEAD", "--json", *more))
    return {r["symbol"] or f"module {r['path']}": r for r in data["rows"]}


def test_every_definition_has_its_status(shop: tuple[Path, str]) -> None:
    found = rows(*shop)
    status = {name: row["status"] for name, row in found.items()}
    assert status == {
        "Ledger": "changed",
        "Ledger.__init__": "changed",
        "Ledger.is_open": "changed",
        "Ledger.place": "changed",
        "spill": "changed",
        "refund": "added",
        "discard": "removed",
        "shape": "moved",
        "module shop/ledger.py": "changed",
    }
    assert found["shape"]["from"] == {"path": "shop/ledger.py", "symbol": "shape"}
    text = ask(shop[0], "--base", shop[1], "--head", "HEAD")
    assert "1 more in comments, layout or docstrings only" in text  # label
    assert "shop/view.ts +1 -1 (not Python)" in text  # said, not left out
    assert "tests: 1 added, 1 changed" in text


def test_callers_that_do_not_fit_the_new_signature(shop: tuple[Path, str]) -> None:
    place = rows(*shop)["Ledger.place"]
    assert place["callers"] == ["shop/desk.py:7 buy", "shop/desk.py:13 bulk"]
    assert place["callers_in_tests"] == 2
    assert place["does_not_fit"] == [
        "shop/desk.py:7 buy omits clerk",
        "shop/desk.py:13 bulk passes loud, not taken; omits clerk",
    ]
    text = ask(shop[0], "--base", shop[1], "--head", "HEAD")
    assert "[added clerk (required)]" in text


def test_new_refusals_name_the_writes_before_them(shop: tuple[Path, str]) -> None:
    exits = {e["text"]: e for e in rows(*shop)["Ledger.place"]["exits"]}
    assert exits["raise Refused('no_clerk')"]["writes_before"] == []
    (after,) = exits["raise Refused('held')"]["writes_before"]
    assert "self.note() -> INSERT notes" in after
    # an exception may leave the ``try`` after its write
    assert [w.split(" ", 1)[1] for w in exits["return None"]["writes_before"]] == [
        "self.note() -> INSERT notes",
        "DELETE holds",
    ]
    assert "raise Refused('too_many')" not in exits  # not new, and no write came before it
    spill = rows(*shop)["spill"]["exits"][0]
    assert [w.split(" ", 1)[1] for w in spill["writes_before"]] == ["open", "out.write"]


def test_what_it_does_now_and_no_longer(shop: tuple[Path, str]) -> None:
    place = rows(*shop)["Ledger.place"]
    now = "; ".join(place["does"]["now"])
    assert "table DELETE holds" in now
    assert "catches ValueError" in now
    assert place["tables"]["before"] == ["UPDATE orders"]


def test_readers_of_what_it_changed(shop: tuple[Path, str]) -> None:
    found = rows(*shop)
    assert found["Ledger.__init__"]["readers"] == ["self.state: shop/ledger.py:40 Ledger.is_open"]
    values = found["module shop/ledger.py"]["values"]
    assert values["LIMIT"]["used_by"] == ["shop/ledger.py:27 Ledger.place", "shop/desk.py:19 clean"]
    text = ask(shop[0], "--base", shop[1], "--head", "HEAD")
    assert "KINDS: +rice, -salt" in text


def test_a_removed_function_still_used_is_said(shop: tuple[Path, str]) -> None:
    gone = rows(*shop)["discard"]
    assert gone["still_used"] == [
        "shop/desk.py:1 (module level) (import)",
        "shop/desk.py:18 clean",
    ]


def test_tests_reaching_it_with_new_and_changed_ones_marked(shop: tuple[Path, str]) -> None:
    found = rows(*shop)
    reach = " ".join(found["Ledger.place"]["tests"])
    assert "test_place (changed)" in reach
    assert "test_no_clerk (new)" in reach
    assert "test_buy" in reach
    assert found["spill"]["tests"] == []
    text = ask(shop[0], "--base", shop[1], "--head", "HEAD")
    assert "no test reaches (3): Ledger.is_open" in text or "spill shop/ledger.py" in text


def test_lists_that_name_it_or_its_neighbours(shop: tuple[Path, str]) -> None:
    found = rows(*shop)
    assert found["discard"]["named_in"] == ["tests/test_ledger.py:4 CHECKED"]
    assert found["refund"]["not_named_in"] == ["tests/test_ledger.py:4 CHECKED (2 of its neighbours)"]  # fmt: skip


def test_no_change_is_said(shop: tuple[Path, str]) -> None:
    out = ask(shop[0], "--base", "HEAD", "--head", "HEAD", code=1)
    assert out.startswith("no file differs between")


def test_only_one_definition_or_file(shop: tuple[Path, str]) -> None:
    root, base = shop
    assert list(rows(root, base, "--only", "Ledger.place")) == ["Ledger.place"]
    assert list(rows(root, base, "--only", "shop/shapes.py")) == ["shape"]
    out = ask(root, "--base", base, "--head", "HEAD", "--only", "total", code=1)
    assert "total: not added, removed or changed between" in out


def test_the_tests_to_run_are_files_only(shop: tuple[Path, str]) -> None:
    root, base = shop
    assert ask(root, "--base", base, "--head", "HEAD", "--tests-to-run") == "tests/test_ledger.py\n"


def test_the_working_tree_is_the_default_head(shop: tuple[Path, str]) -> None:
    root, _ = shop
    put(root, {"shop/desk.py": str(BEFORE["shop/desk.py"]).replace("return total([])", "return 0"),
               "shop/extra.py": "def later():\n    return 1\n"})  # fmt: skip
    text = ask(root, "--base", "HEAD")
    assert "the working tree: 2 files (2 Python source" in text
    assert "function bulk  changed" in text
    assert "no longer: calls ledger.total" in text
    assert "function later  added" in text  # not yet known to git


def test_a_definition_that_moved_and_changed_is_compared_and_its_old_place_checked(
    tmp_path: Path,
) -> None:
    root = tmp_path / "r"
    body = "def bake(loaf):\n    knead(loaf)\n    return loaf\n"
    put(root, {"oven/old.py": body, "oven/new.py": "", "oven/use.py": "from oven.old import bake\n\n\ndef day():\n    bake(1)\n"})  # fmt: skip
    git(root, "init", "-q")
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "before")
    put(root, {"oven/old.py": "", "oven/new.py": body.replace("knead", "proof")})
    text = ask(root, "--base", "HEAD")
    assert "oven/new.py:1-3 function bake  changed, moved from oven/old.py:1" in text
    assert (
        "STILL USED from the old place (2): oven/use.py:1 (module level) (import), :5 day" in text
    )
    assert "now: calls proof" in text


def test_nothing_is_checked_out_or_written(shop: tuple[Path, str]) -> None:
    root, base = shop
    was = git(root, "status", "--porcelain", "--ignored"), git(root, "rev-parse", "HEAD")
    ask(root, "--base", base, "--head", "HEAD")
    assert (git(root, "status", "--porcelain", "--ignored"), git(root, "rev-parse", "HEAD")) == was


def test_a_small_budget_keeps_a_line_or_a_count_for_each(shop: tuple[Path, str]) -> None:
    root, base = shop
    small = ask(root, "--base", base, "--head", "HEAD", "--budget", "500")
    assert len(small) // 4 <= 560
    assert "Ledger.place" in small
    assert "in short (" in small or "more definition" in small
    assert "tokens; the text diff of" in small.splitlines()[-1]
    ask(root, "--base", base, "--budget", "5", code=2)
    ask(root, "--base", "--output=x", code=2)


def test_a_base_that_is_not_an_ancestor_is_said(shop: tuple[Path, str]) -> None:
    root, base = shop
    git(root, "checkout", "-q", "-b", "side", base)
    put(root, {"shop/other.py": "def lone():\n    return 1\n"})
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "side")
    main = git(root, "for-each-ref", "--format=%(objectname)", "--no-merged", "HEAD", "refs/heads")
    text = ask(root, "--base", main, "--head", "side")
    assert "is not an ancestor of the head" in text
    assert f"--base {base[:12]}" in text


def test_a_file_that_does_not_parse_is_said(shop: tuple[Path, str]) -> None:
    root, _ = shop
    put(root, {"shop/desk.py": "def broken(:\n"})
    text = ask(root, "--base", "HEAD")
    assert "shop/desk.py (does not parse at the working tree)" in text


# ── the walk over statements ──


def leaves(source: str, writes: dict[str, str]) -> dict[str, list[str]]:
    fn = ast.parse(source).body[0]
    assert isinstance(fn, ast.FunctionDef)

    def events(node: ast.AST) -> set[deltas.Event]:
        return {(n.lineno, writes[n.func.id]) for n in deltas.outside_lambdas(node)
                if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id in writes}  # fmt: skip

    return {f"{e.scope}{e.text}": sorted(t for _, t in e.before) for e in deltas.exits(fn, events)}


def test_a_write_counts_on_the_paths_that_reach_the_exit() -> None:
    source = """def f(a):
    if a == 1:
        w()
        return 1
    if a == 2:
        w()
    elif a == 3:
        raise E("three")
    raise E("end")
"""
    assert leaves(source, {"w": "W"}) == {
        "return 1": ["W"],
        "raise E('three')": [],
        "raise E('end')": ["W"],
    }


def test_loops_try_and_nested_functions() -> None:
    source = """def f(a):
    for x in a:
        if x:
            raise E("again")
        w()
    else:
        v()
    try:
        u()
        g()
    except K:
        raise E("caught")
    finally:
        z()
    later = lambda: w2()
    def inner():
        raise E("inside")
    while a:
        break
    return 0
"""
    found = leaves(source, {"w": "W", "v": "V", "u": "U", "z": "Z", "w2": "W2"})
    assert found == {
        "raise E('again')": ["W"],  # written on an earlier turn
        "raise E('caught')": ["U", "V", "W"],
        "return 0": ["U", "V", "W", "Z"],
        "innerraise E('inside')": [],
    }


def test_a_long_chain_of_additions_is_compared_without_recursion() -> None:
    text = "def f():\n    return " + " + ".join(["'a'"] * 700) + "\n"
    one = deltas.units(ast.parse(text), "a.py")["f"]
    two = deltas.units(ast.parse(text.replace("f()", "g()")), "a.py")["g"]
    assert deltas.body_key(one) == deltas.body_key(two)


@pytest.mark.parametrize(
    ("call", "why"),
    [
        ("f(1, 2)", ""),
        ("f(1)", "omits b"),
        ("f(1, 2, 3)", "passes 3 by position, 2 taken"),
        ("f(1, b=2, c=3)", ""),
        ("f(1, 2, d=3)", "passes d, not taken"),
        ("f(*x)", ""),
        ("f(1, **x)", ""),
    ],
)
def test_misfit(call: str, why: str) -> None:
    fn = ast.parse("def f(a, b, *, c=1): pass").body[0]
    node = ast.parse(call, mode="eval").body
    assert isinstance(fn, ast.FunctionDef) and isinstance(node, ast.Call)
    assert deltas.misfit(node, fn, False) == why
