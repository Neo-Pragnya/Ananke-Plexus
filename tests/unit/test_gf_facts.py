"""P2 Facts: literal, constant, config, table and registration facts per file (docs/reference/graph-first.md §1.1).

Every case is a synthetic snippet parsed with ``ast``; nothing here reads the checkout.
"""

from __future__ import annotations

import ast
import json
import sys
import textwrap
import time
from pathlib import Path
from typing import Any

import pytest

from ananke.plexus.graph import facts
from ananke.plexus.graph.facts import (
    FACTS_VERSION,
    ConfigRead,
    ConstantDef,
    ConstantUse,
    FileFacts,
    LiteralUse,
    Registration,
    TableUse,
    extract,
    is_test_path,
)

REPO = Path(__file__).resolve().parents[2]


def _checkout_common_entries() -> set[str]:
    """Everything under this checkout's own ``<common git dir>/ananke/`` (empty set if there is none)."""
    from ananke.plexus.board.store import common_dir

    common = common_dir(REPO)
    base = None if common is None else common / "ananke"
    if base is None or not base.is_dir():
        return set()
    return {  # names only, and not the board's -wal/-shm files: live hooks of other sessions open the board
        p.relative_to(base).as_posix()
        for p in base.rglob("*")
        if not p.name.startswith("board.sqlite-")
    }


@pytest.fixture(autouse=True)
def _nothing_written_into_the_checkout_s_common_dir() -> Any:
    """No test here may add anything under the real repository's shared folder."""
    before = _checkout_common_entries()
    yield
    added = _checkout_common_entries() - before
    assert not added, f"a test wrote into the checkout's common git dir: {sorted(added)[:5]}"


def of(source: str, rel: str = "pkg/mod.py") -> FileFacts:
    return extract(ast.parse(textwrap.dedent(source)), rel)


def lits(found: FileFacts) -> set[tuple[str, str, str]]:
    return {(u.text, u.role, u.symbol) for u in found.literals}


# ── literals: one test per role ─────────────────────────────────────────────────────────────────


def test_a_raised_reason_word_is_a_literal_with_role_raises() -> None:
    found = of(
        """
        def reserve(n):
            if n < 0:
                raise StockError("out_of_stock", detail="too few")
        """
    )
    assert ("out_of_stock", "raises", "reserve") in lits(found)
    assert ("too few", "raises", "reserve") in lits(found)
    (use,) = [u for u in found.literals if u.text == "out_of_stock"]
    assert use.line == 4


def test_compared_strings_have_role_compares_on_either_side_and_in_a_tuple() -> None:
    found = of(
        """
        def on_event(event):
            if event["type"] == "shelf.restocked":
                return 1
            if "shelf.full" != event["type"]:
                return 2
            if event["type"] in ("shelf.emptied", "shelf.blocked"):
                return 3
        """
    )
    got = lits(found)
    for text in ("shelf.restocked", "shelf.full", "shelf.emptied", "shelf.blocked"):
        assert (text, "compares", "on_event") in got
    # a subscript key is not a comparison
    assert not any(t == "type" and r == "compares" for t, r, _ in got)


def test_keyword_arguments_named_like_reasons_have_role_keyword_name() -> None:
    found = of(
        """
        def emit(log):
            log.write(reason="lock_lost", event_type="item.expired", note="free text here")
            log.write(mode="read_only")
        """
    )
    got = lits(found)
    assert ("lock_lost", "keyword:reason", "emit") in got
    assert ("item.expired", "keyword:event_type", "emit") in got
    # another keyword counts when its value has the shape of a reason word
    assert ("read_only", "keyword:mode", "emit") in got
    # free text under a keyword that is not a reason keyword is not a fact
    assert not any(t == "free text here" for t, _, _ in got)


def test_dict_values_under_reason_keys_have_role_dict_key() -> None:
    found = of(
        """
        def low(item_id):
            return {"type": "stock.low", "status": "open", "item_id": item_id, "label": "some words"}
        """
    )
    got = lits(found)
    assert ("stock.low", "dict:type", "low") in got
    assert ("open", "dict:status", "low") in got
    assert not any(t == "some words" for t, _, _ in got)


def test_decorator_string_arguments_have_role_decorator() -> None:
    found = of(
        """
        @command("purge-expired", help="drop old items")
        def purge(items):
            return items
        """
    )
    assert ("purge-expired", "decorator", "") in lits(found)


def test_match_case_strings_have_role_match() -> None:
    found = of(
        """
        def route(source):
            match source:
                case "scanner":
                    return 1
                case "manual" | "keyboard":
                    return 2
        """
    )
    got = lits(found)
    assert {("scanner", "match", "route"), ("manual", "match", "route")} <= got
    assert ("keyboard", "match", "route") in got


def test_a_reason_word_passed_to_a_call_has_role_argument() -> None:
    found = of(
        """
        class ShelfFull(StockError):
            def __init__(self, shelf):
                super().__init__("shelf_full", shelf)
                print("plain words are not facts")
        """
    )
    got = lits(found)
    assert ("shelf_full", "argument", "ShelfFull.__init__") in got
    assert not any(t == "plain words are not facts" for t, _, _ in got)


def test_f_strings_and_concatenations_are_not_literal_facts() -> None:
    found = of(
        """
        def fail(x):
            raise StockError(f"bad_unit_{x}")
            raise StockError("bad_" + "unit")
            raise StockError("bad_%s" % x)
            if x == f"item.{x}":
                pass
        """
    )
    texts = {u.text for u in found.literals}
    assert not any(t.startswith("bad_") or t.startswith("item.") for t in texts), texts


def test_long_strings_are_not_literal_facts() -> None:
    long = "x_" * 150
    found = of(f'def f():\n    raise E("{long}")\n')
    assert found.literals == ()


def test_symbols_name_the_enclosing_graph_symbol() -> None:
    found = of(
        """
        XS = {"type": "at.module"}

        def outer():
            def inner():
                raise E("in.nested")
            return inner

        class Cart:
            kind = {"type": "in.class.body"}

            def add(self):
                raise E("in.method")

            class Inner:
                def deep(self):
                    raise E("in.inner.class")
        """
    )
    by_text = {u.text: u.symbol for u in found.literals}
    assert by_text["in.nested"] == "outer"
    assert by_text["in.method"] == "Cart.add"
    assert by_text["in.class.body"] == "Cart"
    assert by_text["in.inner.class"] == "Cart"
    # inside a module-level constant, the constant is the symbol
    assert by_text["at.module"] == "XS"


def test_literals_are_ordered_by_line_and_deduplicated_per_symbol_and_role() -> None:
    found = of(
        """
        def f(x):
            if x == "b.word":
                pass
            if x == "a.word":
                pass
            if x == "b.word":
                pass
        """
    )
    assert [(u.text, u.line) for u in found.literals] == [("b.word", 3), ("a.word", 5)]


# ── constants ───────────────────────────────────────────────────────────────────────────────────


def test_module_level_upper_case_assignments_are_constants_with_members() -> None:
    found = of(
        """
        from types import MappingProxyType
        from typing import Final

        PERISHABLE = ["dairy", "produce"]
        DRY: tuple[str, ...] = ("grain", "tinned")
        UNITS = frozenset({"kg", "litre"})
        LIMITS = {"cold": 40, "ambient": 120}
        HANDLERS = {"a": handle_a, "b": mod.handle_b}
        NAMES: Final = [first, second]
        LIMIT = 5
        lower_case = ["x"]

        def f():
            LOCAL = ["no"]
        """
    )
    got = {c.name: c.members for c in found.constants}
    assert got["PERISHABLE"] == ("dairy", "produce")
    assert got["DRY"] == ("grain", "tinned")
    assert got["UNITS"] == ("kg", "litre")
    assert got["LIMITS"] == ("cold", "ambient")
    assert got["HANDLERS"] == ("a", "b")
    assert got["NAMES"] == ("first", "second")
    assert got["LIMIT"] == ()
    assert "lower_case" not in got and "LOCAL" not in got
    assert [c.line for c in found.constants] == sorted(c.line for c in found.constants)


def test_members_are_capped() -> None:
    items = ", ".join(f'"m{i}"' for i in range(facts.MAX_MEMBERS + 50))
    found = of(f"BIG = [{items}]\n")
    assert len(found.constants[0].members) == facts.MAX_MEMBERS


def test_constant_uses_name_and_module_attribute_and_imports() -> None:
    found = of(
        """
        from larder.kinds import PERISHABLE_KINDS, shelf_for
        from .units import UNITS as U
        import larder.kinds as kinds

        def is_perishable(kind):
            return kind in PERISHABLE_KINDS

        def all_kinds():
            return list(kinds.DRY_KINDS) + list(PERISHABLE_KINDS)
        """
    )
    uses = {(u.name, u.symbol) for u in found.constant_uses}
    assert ("PERISHABLE_KINDS", "is_perishable") in uses
    assert ("kinds.DRY_KINDS", "all_kinds") in uses
    assert ("PERISHABLE_KINDS", "all_kinds") in uses
    imports = {u.name for u in found.imports}
    assert "larder.kinds.PERISHABLE_KINDS" in imports
    assert ".units.UNITS" in imports
    assert not any("shelf_for" in name for name in imports)


# ── config ──────────────────────────────────────────────────────────────────────────────────────


def test_config_reads_of_every_supported_form() -> None:
    found = of(
        """
        import os
        from os import environ, getenv

        KEY = "FROM_CONSTANT"

        def a():
            return os.environ["DB_URL"]

        def b():
            return os.getenv("WEBHOOK")

        def c():
            return os.environ.get("REORDER_AT", "5")

        def d(settings):
            return settings.get("batch_size")

        def e(app_config):
            return app_config.get("markdown_days")

        def f():
            return getenv("BARE") or environ.get("IMPORTED")

        def g():
            return "FLAG" in os.environ

        def h():
            return os.environ.get(KEY)

        def i(cache):
            return cache.get("not_config")
        """
    )
    got = {(r.key, r.symbol) for r in found.configs}
    assert got == {
        ("DB_URL", "a"),
        ("WEBHOOK", "b"),
        ("REORDER_AT", "c"),
        ("batch_size", "d"),
        ("markdown_days", "e"),
        ("BARE", "f"),
        ("IMPORTED", "f"),
        ("FLAG", "g"),
        ("FROM_CONSTANT", "h"),
    }


# ── tables ──────────────────────────────────────────────────────────────────────────────────────


def test_sql_in_strings_gives_table_reads_and_writes_with_evidence() -> None:
    found = of(
        """
        FIND = "SELECT id, name FROM pantry_items WHERE id = ?"

        class Store:
            def load(self, conn, i):
                return conn.execute(FIND, (i,)).fetchone()

            def move(self, conn):
                conn.execute("INSERT INTO stock_moves (a) VALUES (?)", (1,))
                conn.execute(
                    "UPDATE pantry_items SET quantity = quantity + ? WHERE id = ?", (1, 2)
                )

            def retire(self, conn, table):
                conn.execute("DELETE FROM purchase_orders WHERE state = 'open'")
                conn.execute(f"SELECT name FROM suppliers WHERE kind = {table}")
        """
    )
    got = {(t.name, t.mode, t.symbol) for t in found.tables}
    assert ("pantry_items", "reads", "FIND") in got  # the constant holds it
    assert ("pantry_items", "reads", "Store.load") in got  # and the code that runs it
    assert ("stock_moves", "writes", "Store.move") in got
    assert ("pantry_items", "writes", "Store.move") in got
    assert ("purchase_orders", "writes", "Store.retire") in got
    assert ("suppliers", "reads", "Store.retire") in got  # the f-string's fixed text still names it
    move = next(t for t in found.tables if t.name == "stock_moves")
    assert "INSERT INTO stock_moves" in move.evidence and move.line == 9


def test_prose_is_not_sql() -> None:
    found = of(
        """
        def f():
            raise E("select the item from the list")
            return "Update your settings from the menu"
        """
    )
    assert found.tables == ()


# ── registrations ───────────────────────────────────────────────────────────────────────────────


def test_registrations_by_decorator_dict_table_and_subscript() -> None:
    found = of(
        """
        @command("audit")
        def audit_shelves(counts):
            return counts

        HANDLERS = {"restock": handle_restock, "spoilage": handle_spoilage, "recount": handle_recount}

        def register(fn):
            COMMANDS["rotate"] = fn
            return fn
        """
    )
    got = {(r.kind, r.registry, r.key, r.target) for r in found.registrations}
    assert ("decorator", "command", "audit", "audit_shelves") in got
    assert ("dict", "HANDLERS", "restock", "handle_restock") in got
    assert ("dict", "HANDLERS", "recount", "handle_recount") in got
    assert ("dict", "COMMANDS", "rotate", "fn") in got


# ── test paths ──────────────────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("rel", "expected"),
    [
        ("tests/test_store.py", True),
        ("tests/helpers.py", True),
        ("pkg/tests/unit/x.py", True),
        ("test_store.py", True),
        ("pkg/store_test.py", True),
        ("pkg/conftest.py", True),
        ("pkg/store.py", False),
        ("pkg/testing.py", False),
        ("pkg/contest.py", False),
        ("latest/x.py", False),
    ],
)
def test_is_test_path(rel: str, expected: bool) -> None:
    assert is_test_path(rel) is expected


# ── shape, version, round trip ──────────────────────────────────────────────────────────────────


def test_facts_round_trip_through_json_and_carry_the_version() -> None:
    found = of(
        """
        import os
        from k import KINDS
        KINDS2 = ["a.b", "c.d"]

        @reg("x")
        def f(conn):
            conn.execute("SELECT a FROM t")
            if os.getenv("K") == "on.off":
                raise E("no_way")
            return KINDS
        """
    )
    assert found.version == FACTS_VERSION != "0"
    data = json.loads(json.dumps(found.to_json()))
    assert FileFacts.from_json(data) == found
    assert all(isinstance(u, LiteralUse) for u in found.literals)
    assert all(isinstance(c, ConstantDef) for c in found.constants)
    assert all(isinstance(u, ConstantUse) for u in found.constant_uses + found.imports)
    assert all(isinstance(r, ConfigRead) for r in found.configs)
    assert all(isinstance(t, TableUse) for t in found.tables)
    assert all(isinstance(r, Registration) for r in found.registrations)


def test_facts_of_an_older_shape_still_load() -> None:
    """A fragment written before ``imports`` existed reads back with none."""
    old = {"path": "a.py", "literals": [], "constants": [{"name": "X", "line": 1, "members": []}]}
    assert FileFacts.from_json(old).imports == ()


# ── hostile and odd source: never raises, bounded in time ───────────────────────────────────────


def _located(tree: ast.Module) -> ast.Module:
    """``ast.fix_missing_locations`` without recursion (it can't take these depths)."""
    for node in _all_nodes(tree):
        if "lineno" in node._attributes:
            node.lineno = node.end_lineno = 1  # type: ignore[attr-defined]
            node.col_offset = node.end_col_offset = 0  # type: ignore[attr-defined]
    return tree


def _all_nodes(tree: ast.AST) -> list[ast.AST]:
    found, pending = [], [tree]
    while pending:
        node = pending.pop()
        found.append(node)
        pending.extend(ast.iter_child_nodes(node))
    return found


def _with_text(source: str, text: str) -> ast.Module:
    """A parsed module whose one ``"PLACEHOLDER"`` string holds ``text`` (which ``ast.parse`` can't take)."""
    tree = ast.parse(source)
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and node.value == "PLACEHOLDER":
            node.value = text
    return tree


def _deep_binop(depth: int) -> ast.Module:
    node: ast.expr = ast.Constant("a_b")
    for _ in range(depth):
        node = ast.BinOp(left=node, op=ast.Add(), right=ast.Constant("c_d"))
    return _located(ast.Module(body=[ast.Expr(value=node)], type_ignores=[]))


def _deep_lists(depth: int) -> ast.Module:
    node: ast.expr = ast.Constant("x")
    for _ in range(depth):
        node = ast.List(elts=[node], ctx=ast.Load())
    assign = ast.Assign(targets=[ast.Name("DEEP", ast.Store())], value=node)
    return _located(ast.Module(body=[assign], type_ignores=[]))


def _deep_functions(depth: int) -> ast.Module:
    body: list[ast.stmt] = [
        ast.Raise(exc=ast.Call(ast.Name("E", ast.Load()), [ast.Constant("deep_reason")], []))
    ]
    for i in range(depth):
        body = [
            ast.FunctionDef(
                name=f"f{i}",
                args=ast.arguments(
                    posonlyargs=[], args=[], kwonlyargs=[], kw_defaults=[], defaults=[]
                ),
                body=body,
                decorator_list=[],
                **({"type_params": []} if sys.version_info >= (3, 12) else {}),
            )
        ]
    return _located(ast.Module(body=body, type_ignores=[]))


def _parse(text: str) -> ast.Module:
    return ast.parse(text)


HOSTILE: dict[str, Any] = {
    "deep concatenation": lambda: _deep_binop(50_000),
    "deep list constant": lambda: _deep_lists(50_000),
    "deep functions": lambda: _deep_functions(2_000),
    "huge literal": lambda: _parse(f"def f():\n    raise E({'a_b' * 3_000_000!r})\n"),
    "huge sql": lambda: _parse(
        "def f(c):\n    c.execute(" + repr("SELECT a FROM t1 JOIN t2 ON a = b; " * 20_000) + ")\n"
    ),
    "many literals": lambda: _parse(
        "def f(x):\n" + "".join(f"    if x == 'w_{i}': pass\n" for i in range(20_000))
    ),
    "lone surrogates": lambda: _parse(
        'def f(x):\n    raise E("bad\\udcff_word")\n    if x == "a_\\udc80": pass\n'
    ),
    "not utf-8, decoded with surrogateescape": lambda: _with_text(
        'def f(x):\n    raise E("PLACEHOLDER")\n', b"caf\xe9_x".decode("utf-8", "surrogateescape")
    ),
    "null bytes": lambda: _parse('def f():\n    raise E("a\\x00_b")\n'),
    "empty module": lambda: _parse(""),
    "only a docstring": lambda: _parse('"""doc"""\n'),
    "odd nodes": lambda: _parse(
        "x: int\n(A, B) = 1, 2\nA.B = 3\nA[0] = 4\ndel A\nlambda: 'a_b'\n"
        "async def g():\n    async with a as b:\n        await c(reason='r_s')\n"
        "class K:\n    x: 'a_b' = 1\n"
    ),
}


@pytest.mark.parametrize("case", sorted(HOSTILE))
def test_a_fact_reader_never_raises_on_hostile_or_odd_source(case: str) -> None:
    tree = HOSTILE[case]()
    started = time.perf_counter()
    found = extract(tree, "pkg/odd.py")
    elapsed = time.perf_counter() - started
    assert isinstance(found, FileFacts) and found.path == "pkg/odd.py"
    assert elapsed < 10.0, f"{case}: {elapsed:.1f} s"
    # whatever was found can be stored: JSON, UTF-8
    json.dumps(found.to_json(), ensure_ascii=False).encode("utf-8")
    assert all(len(u.text) <= facts.MAX_LITERAL_CHARS for u in found.literals)


def test_a_fact_reader_returns_what_it_can_when_an_inner_step_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A failure inside the SQL reader drops the table facts, not the file's other facts."""
    from ananke.plexus.intel import data_model

    def boom(*_: object, **__: object) -> object:
        raise RuntimeError("hostile")

    monkeypatch.setattr(data_model, "_read_sql", boom)
    found = of('def f(c):\n    c.execute("SELECT a FROM t")\n    raise E("still_here")\n')
    assert found.tables == ()
    assert ("still_here", "raises", "f") in lits(found)


def test_a_constant_says_what_it_holds() -> None:
    found = of(
        """
        NAME = "larder"
        LIMIT = 5
        KINDS = ["a", "b", "c"]
        UNITS = frozenset({"kg"})
        HOME = os.path.join(BASE, "x")
        ALIAS = OTHER
        X = None
        """
    )
    got = {c.name: c.value for c in found.constants}
    assert got["NAME"] == "str 'larder'"
    assert got["LIMIT"] == "int 5"
    assert got["KINDS"] == "list of 3"
    assert got["UNITS"] == "frozenset of 1"
    assert got["HOME"] == "os.path.join(...)"
    assert got["ALIAS"] == "= OTHER"
    assert got["X"] == "None"  # one letter is a constant too (names.txt lists it)
