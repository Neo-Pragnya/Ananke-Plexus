"""P22: ``flow F.P --forward`` (with ``--tables`` and ``--check``), receivers held in attributes, and two project
classes of one name in ``calls``.

Scratch repositories under ``tmp_path`` only; every name is invented.
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path
from typing import Any

import pytest
from common_dir_guard import nothing_written_into
from typer.testing import CliRunner

from ananke.plexus.cli.app import app
from ananke.plexus.context import ContextError
from ananke.plexus.flow import calls, flow
from ananke.plexus.guard.clients import parse
from ananke.plexus.mcp.tools import call_tool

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
        text=True,
        check=True,
    )
    return done.stdout


def write(root: Path, files: dict[str, str], message: str = "files") -> None:
    for rel, text in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", message)


def rows(text: str) -> list[str]:
    return [line.rstrip() for line in text.splitlines()]


CHECKS = "def fresh(item):\n    return bool(item)\n"

MODELS = """class Store:
    def save(self, item):
        return item


class Basket:
    def carry(self, item):
        return item
"""

OTHER = "class Store:\n    def close(self):\n        return None\n"

ORDERS = """from bakery import checks
from bakery.models import Store


def take(order, db):
    checks.fresh(order)
    name = order.strip()
    bake(name, db=db)
    note(order)
    HELPERS[0](order)
    print(order)


def bake(loaf, db):
    db.execute("INSERT INTO loaves (name) VALUES (?)", (loaf,))
    count(loaf, db)


def count(item, db):
    checks.fresh(item)
    db.execute("UPDATE tallies SET n = n + 1 WHERE name = ?", (item,))


def note(text, *rest):
    Store().save(text)


def pack(*items):
    return items


def label(**marks):
    return marks


def spread(order):
    pack(order)
    label(tag=order)
    note(*order)
    bake(**order)


HELPERS = [note]


def weigh(order, scale):
    mix(order, order.size)
    scale.save(order)
    scale.save(order)
    ", ".join(order)


def mix(dough, size):
    return dough, size
"""

SHOP = """from bakery.models import Basket, Store


class Shop:
    keeper: Basket

    def __init__(self, store: Store, basket):
        self.store = store
        self.basket = Basket()
        self.loose = basket

    def keep(self, loaf):
        self.store.save(loaf)

    def hold(self, loaf):
        self.basket.save(loaf)

    def drop(self, loaf):
        self.loose.save(loaf)

    def mind(self, loaf):
        self.keeper.save(loaf)


class Stall(Shop):
    def keep_too(self, loaf):
        self.store.save(loaf)


def stock(shop: Shop, loaf):
    shop.store.save(loaf)
"""

CORNER = """from bakery.other import Store


def shut(store: Store):
    store.save()


def tidy(store: Store):
    store.close()
"""

PLAIN = 'def guess(store: "Store"):\n    store.save()\n'


@pytest.fixture
def bakery(tmp_path: Path) -> Path:
    root = tmp_path / "bakery-repo"
    root.mkdir()
    git(root, "init", "-q")
    write(root, {"bakery/__init__.py": "", "bakery/checks.py": CHECKS, "bakery/models.py": MODELS,
                 "bakery/other.py": OTHER, "bakery/orders.py": ORDERS, "bakery/shop.py": SHOP,
                 "bakery/corner.py": CORNER, "bakery/plain.py": PLAIN}, "bakery")  # fmt: skip
    return root


# ── 1. flow --forward ───────────────────────────────────────────────────────────────────────────────


def test_forward_follows_the_value_with_tables_and_a_check(bakery: Path) -> None:
    out = flow(bakery, "take.order", forward=True, depth=3, tables=True, check="fresh")
    assert rows(out["text"])[:13] == [
        "where order of take goes: the functions it is passed to, at each resolved call (forward, --depth 3; "
        "derived = changed on the way):",
        "bakery/orders.py:5 take(order)  start  writes no table  calls fresh: yes (line 6)",
        "  bakery/checks.py:1 fresh(item)  as is at line 6  writes no table  calls fresh: no",
        "    outside the project, not followed: bool (line 2)",
        "  bakery/orders.py:14 bake(loaf)  derived: name (name = order.strip(), line 7) at line 8  writes loaves  "
        "calls fresh: no",
        "    bakery/orders.py:19 count(item)  as is at line 16  writes tallies  calls fresh: yes (line 20)",
        "      bakery/checks.py:1 fresh(item)  as is at line 20  (listed above)",
        "      outside the project, not followed: db.execute (line 21)",
        "    outside the project, not followed: db.execute (line 15)",
        "  bakery/orders.py:24 note(text)  as is at line 9  writes no table  calls fresh: no",
        "    bakery/models.py:2 Store.save(item)  as is at line 25  writes no table  calls fresh: no",
        "  line 10: cannot tell: HELPERS[0](...): a call through an expression",
        "  outside the project, not followed: print (line 11)",
    ]
    assert re.search(r"\(~\d+ tokens; reading the files would be ~\d+\)$", out["text"].rstrip())
    assert out["found"] and out["functions"] == 6


def test_forward_one_hop_and_what_cannot_be_followed(bakery: Path) -> None:
    r = rows(flow(bakery, "spread.order", forward=True)["text"])
    assert r[1:6] == [
        "bakery/orders.py:36 spread(order)  start",
        "  bakery/orders.py:28 pack  cannot tell: collected by *items (line 37)",
        "  bakery/orders.py:32 label  cannot tell: collected by **marks (line 38)",
        "  line 39: cannot tell: note gets it inside *order",
        "  line 40: cannot tell: spread as **order into bake",
    ]
    assert "is not one of its parameters" in flow(bakery, "take.cake", forward=True)["text"]
    assert "  db is not passed to any call in count" in rows(
        flow(bakery, "count.db", forward=True)["text"]
    )
    assert "no function or method named nobody" in flow(bakery, "nobody.x", forward=True)["text"]


def test_forward_gives_one_row_per_function_and_groups_what_it_cannot_follow(bakery: Path) -> None:
    r = rows(flow(bakery, "weigh.order", forward=True)["text"])
    assert r[1:5] == [
        "bakery/orders.py:46 weigh(order)  start",
        "  bakery/orders.py:53 mix(dough, size)  dough as is; size derived: order.size at line 47",
        "  outside the project, not followed: ', '.join (line 50)",
        "  cannot tell, not resolved: scale.save (lines 48, 49)",
    ]


def test_forward_resolves_a_receiver_held_in_an_attribute(bakery: Path) -> None:
    r = rows(flow(bakery, "Shop.keep.loaf", forward=True, check="Store.save")["text"])
    assert r[1] == "bakery/shop.py:12 Shop.keep(loaf)  start  calls Store.save: yes (line 13)"
    assert r[2].startswith("  bakery/models.py:2 Store.save(item)  as is at line 13")
    r = rows(flow(bakery, "stock.loaf", forward=True)["text"])
    assert r[2].startswith("  bakery/models.py:2 Store.save(item)  as is at line 31")


@pytest.mark.parametrize(
    "kwargs",
    [
        {"tables": True},
        {"check": "fresh"},
        {"forward": True, "returns": True},
        {"forward": True, "check": "a b"},
    ],
)
def test_forward_options_that_do_not_go_together_are_refused(
    bakery: Path, kwargs: dict[str, Any]
) -> None:
    with pytest.raises(ContextError):
        flow(bakery, "take.order", **kwargs)


def test_forward_lists_at_most_60_rows_with_a_more_count(tmp_path: Path) -> None:
    root = tmp_path / "many"
    root.mkdir()
    git(root, "init", "-q")
    helpers = "".join(f"def h{i}(x):\n    return x\n\n\n" for i in range(70))
    calls_all = "".join(f"    h{i}(cake)\n" for i in range(70))
    write(root, {"oven.py": helpers + f"def bake(cake):\n{calls_all}"})
    r = rows(flow(root, "bake.cake", forward=True)["text"])
    assert "... and 11 more" in r and len([x for x in r if x.startswith("  oven.py:")]) == 59


def test_forward_reads_an_edit_and_a_revision_and_is_a_tool(bakery: Path) -> None:
    (bakery / "bakery/orders.py").write_text(
        ORDERS.replace("    note(order)\n", "    note(order)\n    count(order, 1)\n")
    )
    now = runner.invoke(
        app, ["context", "flow", "take.order", "--forward", "--project", str(bakery)]
    )
    assert "count(item)  as is at line 10" in now.output
    then = runner.invoke(app, ["context", "flow", "take.order", "--forward", "--rev", "HEAD", "--project",
                               str(bakery)])  # fmt: skip
    assert then.exit_code == 0 and "count(item)" not in then.output and "at HEAD" in then.output
    out = call_tool(bakery, "ananke.context.flow", {"name": "bake.loaf", "forward": True, "tables": True,
                                                    "check": "fresh"})  # fmt: skip
    text = str(out["details"]["text"])  # type: ignore[index]
    assert (
        out["ok"]
        and "count(item)  as is at line 17  writes tallies  calls fresh: yes (line 21)" in text
    )
    assert not call_tool(bakery, "ananke.context.flow", {"name": "bake.loaf", "tables": True})["ok"]


def test_the_guard_counts_flow_forward_as_a_graph_call(tmp_path: Path) -> None:
    for command in ("ananke context flow take.order --forward --tables --check fresh",
                    "ananke context flow take.order --forward --depth 3"):  # fmt: skip
        got = parse("claude-code", {"session_id": "s", "cwd": str(tmp_path), "tool_name": "Bash",
                                    "tool_input": {"command": command}})  # fmt: skip
        assert got.action == "graph" and got.graph_command == "flow"


# ── 2 and 3. calls: receivers held in attributes, two classes of one name ───────────────────────────────


def test_calls_resolves_receivers_the_class_binds(bakery: Path) -> None:
    text = calls(bakery, "save", names=["Shop.keep", "Shop.hold", "Shop.drop", "Shop.mind", "Stall.keep_too",
                                        "stock"])["text"]  # fmt: skip
    r = rows(text)
    assert r[0].endswith("4 yes, 2 no, 0 not found")
    assert (
        "yes  Shop.keep  bakery/shop.py:12  calls it at line 13" in r
    )  # a typed parameter assigned
    assert "yes  Stall.keep_too  bakery/shop.py:26  calls it at line 27" in r  # bound in the base
    assert (
        "yes  stock  bakery/shop.py:30  calls it at line 31" in r
    )  # an attribute of a typed parameter
    assert (
        "yes  Shop.drop  bakery/shop.py:18  calls it at line 19  by name (receiver not resolved)"
        in r
    )
    assert (
        "no   Shop.hold  bakery/shop.py:15  (.save() at line 16 is on Basket, which has no save)"
        in r
    )
    assert (
        "no   Shop.mind  bakery/shop.py:21  (.save() at line 22 is on Basket, which has no save)"
        in r
    )


def test_calls_tells_two_classes_of_one_name_apart(bakery: Path) -> None:
    r = rows(calls(bakery, "save", names=["shut", "guess"])["text"])
    assert (
        "no   shut  bakery/corner.py:4  (.save() at line 5 is on Store, which has no save)" in r
    )  # imported
    assert (
        "yes  guess  bakery/plain.py:1  calls it at line 2  by name (two classes named Store)" in r
    )
    r = rows(calls(bakery, "Store.save", names=["Shop.keep", "shut", "guess", "tidy"])["text"])
    assert r[0].endswith("2 yes, 2 no, 0 not found")
    assert (
        "yes  guess  bakery/plain.py:1  calls it at line 2  by name (two classes named Store)" in r
    )
    assert "no   shut  bakery/corner.py:4" in r and "no   tidy  bakery/corner.py:8" in r
    assert "yes  tidy  bakery/corner.py:8  calls it at line 9" in rows(
        calls(bakery, "close", names=["tidy"])["text"]
    )
