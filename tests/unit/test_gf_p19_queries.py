"""P19 questions: a constant's entries, inheritance, parameters and the history of a literal.

Scratch repositories under ``tmp_path`` only; every name is invented.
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

from ananke.plexus import questions
from ananke.plexus.cli.app import app
from ananke.plexus.graph.facts import FACTS_VERSION, extract
from ananke.plexus.inheritance import inherits
from ananke.plexus.params import params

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


def make_repo(root: Path, files: dict[str, str]) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    git(root, "init", "-q")
    write(root, files)
    return root


def write(root: Path, files: dict[str, str], message: str = "files") -> None:
    for rel, text in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", message)


KINDS = """\
BASE = {"oven": "hot"}
SHELVES = {"dairy": "cold", "bread": "dry", "racks": {"top": 1, "low": 2}}
MERGED = BASE | SHELVES
SPREAD = {**BASE, "yard": "open"}
PAIRS = (("kiln", "fire"), ("tray", "flat"))
WORDS = frozenset({"alpha", "beta"})
TABLES = dict(orders="signed", notes="plain")
MANY = {f"k{i}": i for i in range(3)}
"""


def entries_of(source: str) -> dict[str, Any]:
    found = extract(ast.parse(source), "pkg/kinds.py")
    return {c.name: c for c in found.constants}


# ── entries ─────────────────────────────────────────────────────────────────────────────────────


def test_entries_of_dicts_pairs_sets_and_dict_calls() -> None:
    got = entries_of(KINDS)
    assert got["SHELVES"].entries == (
        ("dairy", "'cold'"),
        ("bread", "'dry'"),
        ("racks", "{'top': 1, 'low': 2}"),
        ("racks.top", "1"),
        ("racks.low", "2"),
    )
    assert got["PAIRS"].entries == (("kiln", "'fire'"), ("tray", "'flat'"))
    assert got["WORDS"].entries == (("alpha", ""), ("beta", ""))
    assert got["TABLES"].entries == (("orders", "'signed'"), ("notes", "'plain'"))


def test_a_dict_built_by_an_operator_or_unpacking_is_not_a_literal() -> None:
    got = entries_of(KINDS)
    assert got["MERGED"].entries == ()
    assert got["MERGED"].note == "not a literal: built by BASE | SHELVES"
    assert got["SPREAD"].entries == (("yard", "'open'"),)
    assert "**BASE" in got["SPREAD"].note and "not listed" in got["SPREAD"].note
    assert got["MANY"].note.startswith("not a literal: built by {")


def test_constant_keys_key_and_value(tmp_path: Path) -> None:
    repo = make_repo(tmp_path / "r", {"pkg/kinds.py": KINDS})
    keys = questions.constant(repo, "SHELVES", keys=True)
    assert keys["found"] and "  5 keys: dairy, bread, racks, racks.top, racks.low\n" in keys["text"]
    assert (
        "'dry'" not in keys["text"]
    )  # the keys alone since P30; the entries are in the default answer
    assert "  bread: 'dry'" in questions.constant(repo, "SHELVES")["text"]
    assert "used by" not in keys["text"]  # the entries alone: token-cheap
    key = questions.constant(repo, "SHELVES", key="racks")
    assert [r["key"] for r in key["rows"]] == ["racks", "racks.top", "racks.low"]
    value = questions.constant(repo, "SHELVES", value="dry")
    assert [r["key"] for r in value["rows"]] == ["bread"]
    missing = questions.constant(repo, "SHELVES", key="nope")
    assert not missing["found"] and "no entry with key nope among its 5 entries" in missing["text"]
    merged = questions.constant(repo, "MERGED", keys=True)
    assert not merged["found"] and "not a literal: built by BASE | SHELVES" in merged["text"]
    assert "record a miss" in merged["text"]


def test_keys_are_bounded_with_a_more_count(tmp_path: Path) -> None:
    body = ", ".join(f'"w{i}": {i}' for i in range(questions.MAX_KEYS + 7))
    repo = make_repo(tmp_path / "r", {"pkg/big.py": f"BIG = {{{body}}}\n"})
    text = questions.constant(repo, "BIG")["text"]
    assert "... and 7 more (--keys for the keys, --key K for one, --full)" in text
    assert text.count("\n  w") == questions.MAX_KEYS


def test_entries_follow_an_edit_and_a_revision(tmp_path: Path) -> None:
    repo = make_repo(tmp_path / "r", {"pkg/kinds.py": KINDS, "pkg/other.py": "OTHER = (1, 2)\n"})
    assert questions.constant(repo, "SHELVES", key="bread")["rows"][0]["value"] == "'dry'"
    saved = json.loads((repo / ".ananke" / "context" / "facts.json").read_text())
    (repo / "pkg/kinds.py").write_text(KINDS.replace('"dry"', '"damp"'))
    assert questions.constant(repo, "SHELVES", key="bread")["rows"][0]["value"] == "'damp'"
    again = json.loads((repo / ".ananke" / "context" / "facts.json").read_text())
    assert again["files"]["pkg/other.py"] == saved["files"]["pkg/other.py"]  # not re-read
    assert again["files"]["pkg/kinds.py"][0] != saved["files"]["pkg/kinds.py"][0]
    done = runner.invoke(
        app,
        [
            "context",
            "constant",
            "SHELVES",
            "--key",
            "bread",
            "--rev",
            "HEAD",
            "--project",
            str(repo),
        ],
    )
    assert done.exit_code == 0 and "bread: 'dry'" in done.output


def test_facts_of_an_older_version_are_read_again(tmp_path: Path) -> None:
    """The stored form changed (FACTS_VERSION 5): facts kept by an older Ananke are never served."""
    assert FACTS_VERSION == "5"
    repo = make_repo(tmp_path / "r", {"pkg/kinds.py": KINDS})
    questions.constant(repo, "SHELVES")
    path = repo / ".ananke" / "context" / "facts.json"
    saved = json.loads(path.read_text())
    _key, facts = saved["files"]["pkg/kinds.py"]
    for const in facts["constants"]:
        const.pop("entries"), const.pop("note")
    facts["version"] = "2"
    saved["facts_version"] = "2.sides"
    path.write_text(json.dumps(saved))
    assert questions.constant(repo, "SHELVES", key="dairy")["rows"][0]["value"] == "'cold'"
    assert json.loads(path.read_text())["facts_version"] == f"{FACTS_VERSION}.sides"


# ── inheritance ─────────────────────────────────────────────────────────────────────────────────

YARD = {
    "yard/__init__.py": "from .base import Store as Store\n",
    "yard/base.py": """\
import argparse


class Store:
    def stack(self):
        return "store"

    @property
    def size(self):
        return 1


class Shelf(Store):
    def stack(self):
        return super().stack()


class Reader(argparse.ArgumentParser):
    def error(self, message):
        return super().error(message)
""",
    "yard/mixins.py": """\
from yard import Store as Depot


class TidyMixin:
    def stack(self):
        return super().stack()


class Kiln(TidyMixin, Depot):
    @property
    def size(self):
        return 2


class Oven(TidyMixin, Depot):
    def stack(self):
        return super().stack()


class Outer:
    class Inner(Depot):
        pass


def bake():
    return Kiln().stack()
""",
}


@pytest.fixture
def yard(tmp_path: Path) -> Path:
    return make_repo(tmp_path / "yard", YARD)


def test_bases_order_and_subclasses_through_a_re_export_and_an_alias(yard: Path) -> None:
    text = inherits(yard, "Kiln")["text"]
    assert "bases: TidyMixin (yard/mixins.py:4); Store (yard/base.py:4)" in text
    assert "method order: Kiln, TidyMixin, Store" in text
    assert "Kiln.size overrides Store.size (yard/base.py:9)" in text  # a decorated method
    store = inherits(yard, "Store")["text"]
    assert "subclasses (3, all levels):" in store
    for row in ("yard/base.py:13 Shelf", "yard/mixins.py:9 Kiln", "yard/mixins.py:15 Oven"):
        assert row in store
    assert (
        "yard/mixins.py:21 Outer.Inner (base Depot)" in store
    )  # nested, found by its aliased base name


def test_a_library_base_is_named_external_and_not_followed(yard: Path) -> None:
    text = inherits(yard, "Reader")["text"]
    assert (
        "argparse.ArgumentParser (external: imported from argparse; its source is not in the repository)"
        in text
    )
    assert "(past argparse.ArgumentParser: not known, external)" in text
    error = inherits(yard, "Reader.error")["text"]
    assert (
        "may override argparse.ArgumentParser.error: an external base comes first (not known)"
        in error
    )
    lib = inherits(yard, "ArgumentParser")
    assert lib["found"] and "yard/base.py:18 Reader (base argparse.ArgumentParser)" in lib["text"]


def test_super_in_a_mixin_reaches_a_target_per_class(yard: Path) -> None:
    text = inherits(yard, "TidyMixin.stack")["text"]
    assert "overridden by (1):" in text and "yard/mixins.py:16 Oven.stack" in text
    assert "super().stack() in TidyMixin.stack reaches:" in text
    assert "Store.stack (yard/base.py:5)  for Kiln, Oven" in text
    oven = inherits(yard, "Oven.stack")["text"]
    assert "overrides: TidyMixin.stack (yard/mixins.py:5)" in oven


def test_every_class_defining_a_method(yard: Path) -> None:
    text = inherits(yard, ".stack")["text"]
    assert "4 classes define stack:" in text
    assert "yard/base.py:14 Shelf.stack  overrides Store.stack" in text
    assert "yard/base.py:5 Store.stack  defines it first" in text


def test_a_call_through_a_subclass_instance_reaches_the_inherited_method(yard: Path) -> None:
    from ananke.plexus.context import callers

    assert "yard/mixins.py:26 bake (calls)" in callers(yard, "TidyMixin.stack")["text"]


def test_an_unknown_class_says_so_and_suggests_a_miss(yard: Path) -> None:
    got = inherits(yard, "Nowhere")
    assert not got["found"] and "record a miss" in got["text"]
    done = runner.invoke(app, ["context", "inherits", "Nowhere", "--project", str(yard)])
    assert done.exit_code == 1
    bad = runner.invoke(app, ["context", "inherits", "a.b.c", "--project", str(yard)])
    assert bad.exit_code == 2


# ── parameters ──────────────────────────────────────────────────────────────────────────────────

TIDY = """\
from typing import Any


def tidy_up(store, *, drain: bool = False, **extra: Any):
    def inner(drain=None):
        return drain
    return inner(drain=drain)


class Board:
    @staticmethod
    def sweep(drain: "bool | None" = None):
        return drain


def run(options):
    tidy_up(None, drain=True)
    Board.sweep(drain=options.drain)
    tidy_up(None, **options.extra)
"""


def test_params_lists_definitions_and_keyword_calls(tmp_path: Path) -> None:
    repo = make_repo(tmp_path / "r", {"pkg/tidy.py": TIDY})
    got = params(repo, "drain")
    text = got["text"]
    assert "3 definitions take a parameter drain:" in text
    assert "pkg/tidy.py:4 tidy_up(drain: bool = False)" in text
    assert "pkg/tidy.py:5 tidy_up (nested inner)(drain = None)" in text
    assert "pkg/tidy.py:12 Board.sweep(drain: 'bool | None' = None)" in text
    assert "pkg/tidy.py:17 run  tidy_up(drain=True)" in text
    assert "1 other call in these files passes **kwargs" in text
    narrow = params(repo, "drain", annotation="bool", default="False")
    assert narrow["definitions"] == 1 and narrow["calls"] == 3
    assert not params(repo, "absent_flag")["found"]


# ── history of a literal ────────────────────────────────────────────────────────────────────────


def test_literal_history_lists_the_commits_where_its_count_changed(tmp_path: Path) -> None:
    repo = make_repo(tmp_path / "r", {"pkg/a.py": "X = 1\n"})
    write(repo, {"pkg/a.py": 'X = "kiln ready"\n'}, "add word")
    write(repo, {"pkg/b.py": 'Y = "kiln ready"\n'}, "copy word")
    write(repo, {"pkg/a.py": "X = 2\n", "pkg/b.py": "Y = 3\n"}, "drop word")
    got = questions.literal_history(repo, "kiln ready")
    assert [(r["before"], r["after"]) for r in got["rows"]] == [(2, 0), (1, 2), (0, 1)]
    lines = got["text"].splitlines()
    assert "last removed" in lines[2] and "drop word" in lines[2]
    assert "first seen" in lines[4] and "add word" in lines[4]
    old = questions.literal_history(repo, "kiln ready", rev="HEAD~1")
    assert "is on 2 lines of tracked files at HEAD~1" in old["text"] and len(old["rows"]) == 2
    done = runner.invoke(
        app, ["context", "literal", "kiln ready", "--history", "--project", str(repo)]
    )
    assert done.exit_code == 0 and "drop word" in done.output
    bad = runner.invoke(
        app, ["context", "literal", "kiln", "--history", "--rev", "nope", "--project", str(repo)]
    )
    assert bad.exit_code == 2


# ── guard messages and the tool server ──────────────────────────────────────────────────────────


def guard_repo(root: Path) -> Path:
    make_repo(
        root,
        {
            "src/a.py": "BOARD_KINDS = {'a': 1}\n\n\nclass Board:\n    def sweep(self):\n        pass\n"
        },
    )
    names = root / ".ananke" / "context" / "names.txt"
    names.parent.mkdir(parents=True, exist_ok=True)
    names.write_text("BOARD_KINDS\nBoard\nsweep\n", encoding="utf-8")
    return root


def search(root: Path, pattern: str, **raw: object) -> Any:
    from ananke.plexus.guard.core import GuardEvent, decide

    event = GuardEvent(client="claude-code", tool="Grep", action="search", cwd=str(root), session="s1",
                       agent="", pattern=pattern, raw={"tool_input": raw})  # fmt: skip
    return decide(event)


def test_guard_names_the_new_commands_and_keeps_its_decisions(tmp_path: Path) -> None:
    root = guard_repo(tmp_path / "g")
    plain = search(root, "BOARD_KINDS")
    with_context = search(root, "BOARD_KINDS", **{"-A": 20})
    assert not plain.allow and not with_context.allow  # a refusal stays a refusal
    assert "--keys" not in plain.message
    assert "`ananke context constant BOARD_KINDS --keys` (one: --key K; by value: --value V)" in (
        with_context.message
    )
    klass = search(root, r"class\s+Board")
    assert not klass.allow and "`ananke context inherits Board`" in klass.message
    method = search(root, r"def sweep")
    assert not method.allow and "`ananke context inherits .sweep`" in method.message
    assert "inherits" not in search(root, "Board").message  # the bare form keeps its exact text


def test_the_tool_server_answers_the_new_questions(yard: Path) -> None:
    from ananke.plexus.mcp.tools import call_tool

    write(yard, {"yard/kinds.py": KINDS, "yard/tidy.py": TIDY})
    asks = {
        "inherits": {"name": "TidyMixin.stack"},
        "params": {"name": "drain"},
        "fileops": {"path": "yard"},
        "constant": {"name": "SHELVES", "key": "bread"},
        "literal": {"text": "store", "history": True},
    }
    for tool, args in asks.items():
        out = call_tool(yard, f"ananke.context.{tool}", dict(args))
        assert out.get("ok"), (tool, out)
    text = call_tool(yard, "ananke.context.constant", {"name": "SHELVES", "key": "bread"})
    assert "bread: 'dry'" in str(text["details"]["text"])  # type: ignore[index]
    at_rev = call_tool(yard, "ananke.context.inherits", {"name": "Kiln", "rev": "HEAD"})
    assert at_rev.get("ok") and "method order: Kiln, TidyMixin, Store" in str(at_rev["details"])
