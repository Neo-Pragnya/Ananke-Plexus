"""P20 questions: value flow one hop at a time, the bulk call check, a library class that is constructed, and the
history of a definition or a table.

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
from ananke.plexus.context import ContextError, callers
from ananke.plexus.defhistory import symbol_history, table_history
from ananke.plexus.flow import calls, flow
from ananke.plexus.inheritance import inherits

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


CORE = """\
import functools


def prepare(amount, *, mode="slow", extra=None):
    return amount * 2


class Oven:
    def prepare(self, amount):
        return amount

    def heat(self, level):
        self.prepare(level)
        return Oven.prepare(self, 3)


def logged(fn):
    @functools.wraps(fn)
    def inner(*a, **k):
        return fn(*a, **k)

    return inner


@logged
def bake(tray, size=4):
    return prepare(tray)


def measure():
    return 7
"""

RUN = """\
from kitchen.core import prepare as ready, bake, measure, Oven
from kitchen import core


def main(value, opts):
    total = measure()
    first = ready(5)
    second = core.prepare(total, mode="fast")
    if value:
        ready(value)
    rows = [ready(x) for x in range(3)]
    f = lambda q: ready(q)
    ready(*opts)
    ready(**opts)
    oven = Oven()
    oven.prepare(9)
    if second > first:
        report(second)
    return bake(first)


def report(n):
    kept = n
    return kept


def outer(seed):
    def pick(k):
        return k + seed

    chosen = pick(seed)
    print(pick(2))
    return chosen


def top():
    return main(measure(), {})
"""

EXTRA = """\
from kitchen import prepare


def use(level):
    prepare(12)
    return prepare(level if level else 1)
"""

TOOLS = """\
# argparse.FileType is named in this comment only
import argparse
from argparse import ArgumentParser as AP


def build():
    parser = argparse.ArgumentParser(prog="x")
    parser.add_argument("--size")
    return parser


def quick(argv):
    return AP().parse_args(argv)


class Tool:
    def __init__(self):
        self.parser = AP(prog="t")

    def run(self, argv):
        self.parser.add_argument("--n")
        return self.parser.parse_args(argv)
"""

FILES = """\
import os
from os import replace as swap


def keep(path, tmp):
    swap(tmp, path)


def drop(path):
    if path.exists():
        path.unlink()


def both(path, tmp):
    os.replace(tmp, path)
    [p.unlink() for p in [path]]


def none(path):
    return path
"""


@pytest.fixture
def kitchen(tmp_path: Path) -> Path:
    root = tmp_path / "kitchen-repo"
    root.mkdir()
    git(root, "init", "-q")
    write(root, {"kitchen/__init__.py": "from kitchen.core import prepare as prepare\n",
                 "kitchen/core.py": CORE, "kitchen/run.py": RUN, "kitchen/extra.py": EXTRA,
                 "kitchen/tools.py": TOOLS, "kitchen/files.py": FILES})  # fmt: skip
    return root


def rows(text: str) -> list[str]:
    return [line.strip() for line in text.splitlines()]


# ── flow F.P ────────────────────────────────────────────────────────────────────────────────────


def test_flow_of_a_parameter_classifies_each_argument(kitchen: Path) -> None:
    got = flow(kitchen, "prepare.amount")
    text = got["text"]
    assert "kitchen/core.py:4 prepare: 10 resolved call sites" in text
    r = rows(text)
    assert "kitchen/run.py:7 main  by position 1: literal 5" in r  # through an import alias
    assert (
        "kitchen/run.py:8 main  by position 1: name total, bound at kitchen/run.py:6: total = measure()"
        in r
    )
    assert (
        "kitchen/run.py:10 main  by position 1: parameter value of main  -> ananke context flow main.value"
        in r
    )  # a call on some paths only is still a site
    assert (
        "kitchen/run.py:11 main  by position 1: comprehension variable: for x in range(3) (line 11)"
        in r
    )
    assert (
        "kitchen/run.py:12 main  by position 1: parameter q of a lambda (line 12): cannot tell" in r
    )
    assert "kitchen/run.py:13 main  cannot tell: *opts (positions not known)" in r
    assert "kitchen/run.py:14 main  cannot tell: **opts" in r
    assert (
        "kitchen/core.py:27 bake  by position 1: parameter tray of bake  -> ananke context flow bake.tray"
        in r
    )
    # through the package's re-export, both calls of one caller; a conditional expression lists its branches
    assert "kitchen/extra.py:5 use  by position 1: literal 12" in r
    assert "kitchen/extra.py:6 use  by position 1: conditional, one of: level | 1" in r
    assert text.rstrip().endswith(
        "tokens; reading the files would be ~" + text.rsplit("~", 1)[1].rstrip()
    )
    assert got["found"] is True


def test_a_method_and_a_function_of_the_same_name_keep_their_own_sites(kitchen: Path) -> None:
    text = flow(kitchen, "Oven.prepare.amount")["text"]
    r = rows(text)
    assert "kitchen/core.py:9 Oven.prepare: 3 resolved call sites" in r
    assert "kitchen/core.py:13 Oven.heat  by position 1: parameter level of Oven.heat  -> ananke context flow " \
           "Oven.heat.level" in r  # fmt: skip
    assert "kitchen/core.py:14 Oven.heat  by position 2: literal 3" in r  # Oven.prepare(self, 3)
    assert "kitchen/run.py:16 main  by position 1: literal 9" in r  # oven = Oven(); oven.prepare(9)
    assert "run.py:7" not in text  # the function's calls are not the method's


def test_keyword_only_and_default_arguments(kitchen: Path) -> None:
    r = rows(flow(kitchen, "prepare.mode", path="kitchen/core.py")["text"])
    assert "kitchen/core.py:4 prepare: 10 resolved call sites, default 'slow'" in r
    assert "kitchen/run.py:8 main  by keyword: literal 'fast'" in r
    assert "kitchen/run.py:7 main  not passed: the default 'slow'" in r
    assert "kitchen/run.py:14 main  cannot tell: **opts" in r
    assert (
        "kitchen/core.py:9 Oven.prepare: mode is not one of its parameters" in r
    )  # same file, both named


def test_depth_follows_parameters_as_a_bounded_tree(kitchen: Path) -> None:
    text = flow(kitchen, "prepare.amount", depth=2, path="kitchen/core.py")["text"]
    lines = text.splitlines()
    i = lines.index("  kitchen/run.py:10 main  by position 1: parameter value of main")
    assert lines[i + 1] == "    kitchen/run.py:5 main: 1 resolved call site"
    assert lines[i + 2].startswith(
        "      kitchen/run.py:37 top  by position 1: result of measure(...)"
    )
    with pytest.raises(ContextError):
        flow(kitchen, "prepare.amount", depth=4)
    with pytest.raises(ContextError):
        flow(kitchen, "prepare")  # no parameter and no --returns


def test_a_name_the_graph_does_not_know_says_so(kitchen: Path) -> None:
    text = flow(kitchen, "nowhere.amount")["text"]
    assert "no function or method named nowhere in the graph (record a miss" in text
    assert "amount is not one of its parameters" in flow(kitchen, "measure.amount")["text"]


# ── flow F --returns ────────────────────────────────────────────────────────────────────────────


def test_where_a_result_goes(kitchen: Path) -> None:
    r = rows(flow(kitchen, "prepare", returns=True, path="kitchen/core.py")["text"])
    assert "kitchen/core.py:27 bake  returned by bake  -> ananke context flow bake --returns" in r
    assert ("kitchen/run.py:7 main  bound to first; then first: compared: second > first (line 17); first: passed "
            "as argument 1 of bake (line 19)") in r  # fmt: skip
    assert "kitchen/run.py:10 main  discarded (the result is not used)" in r
    assert "kitchen/run.py:11 main  collected by a comprehension: [ready(x) for x in range(3)]" in r
    assert "kitchen/run.py:12 main  returned by a lambda" in r
    assert "kitchen/extra.py:6 use  returned by use  -> ananke context flow use --returns" in r


def test_a_nested_function_s_result_and_depth_on_returns(kitchen: Path) -> None:
    r = rows(flow(kitchen, "outer.pick", returns=True)["text"])
    assert "kitchen/run.py:28 outer.<locals>.pick: 2 resolved call sites" in r
    assert "kitchen/run.py:31 outer  bound to chosen; then chosen: returned by outer (line 33)" in r
    assert "kitchen/run.py:32 outer  passed as argument 1 of print" in r
    text = flow(kitchen, "bake", returns=True, depth=2)["text"]
    assert (
        "  kitchen/run.py:19 main  returned by main\n    kitchen/run.py:5 main: 0 resolved call sites"
        not in text
    )
    assert "    kitchen/run.py:5 main: 1 resolved call site" in text
    assert "      kitchen/run.py:37 top  returned by top" in text


def test_flow_reads_an_edit_and_a_revision(kitchen: Path) -> None:
    (kitchen / "kitchen/extra.py").write_text(EXTRA.replace("prepare(12)", "prepare(13)"))
    assert (
        "kitchen/extra.py:5 use  by position 1: literal 13"
        in flow(kitchen, "prepare.amount")["text"]
    )
    git(kitchen, "commit", "-qam", "thirteen")
    done = runner.invoke(
        app, ["context", "flow", "prepare.amount", "--rev", "HEAD~1", "--project", str(kitchen)]
    )
    assert done.exit_code == 0, done.output
    assert "kitchen/extra.py:5 use  by position 1: literal 12" in done.output
    done = runner.invoke(
        app, ["context", "flow", "prepare", "--returns", "--json", "--project", str(kitchen)]
    )
    assert done.exit_code == 0 and '"sites"' in done.output


# ── calls --from --to ───────────────────────────────────────────────────────────────────────────


def test_calls_answers_yes_or_no_per_function(kitchen: Path) -> None:
    text = calls(
        kitchen, "prepare", names=["main", "report", "bake", "outer", "nowhere", "Oven.heat"]
    )["text"]
    r = rows(text)
    assert r[0].startswith("6 functions asked, calls of prepare") and r[0].endswith(
        "3 yes, 2 no, 1 not found")  # fmt: skip
    assert "no   report  kitchen/run.py:22" in r
    assert (
        "yes  main  kitchen/run.py:5  calls it at line 7, 8, 10 (+5 more)" in r
    )  # alias, conditional, lambda
    assert "yes  bake  kitchen/core.py:26  calls it at line 27" in r  # a decorated function
    assert "not found in the graph (1):\nnowhere\n" in text


def test_calls_from_a_class_and_from_a_file_with_a_call_per_line(kitchen: Path) -> None:
    r = rows(calls(kitchen, "prepare", from_class="Oven")["text"])
    assert (
        "no   Oven.prepare  kitchen/core.py:9" in r
        and "yes  Oven.heat  kitchen/core.py:12  calls it at line 13, 14" in r
    )
    (kitchen / "asked.txt").write_text(
        "# function, call\nkeep os.replace\n('files', 'drop', '.unlink')\nboth .unlink\nboth os.replace\nnone .unlink\n"
    )
    r = rows(calls(kitchen, names=None, from_file="asked.txt")["text"])
    assert r[0].startswith("5 functions asked, each its own call") and r[0].endswith(
        "4 yes, 1 no, 0 not found"
    )
    assert (
        "yes  keep -> os.replace  kitchen/files.py:5  calls it at line 6" in r
    )  # from os import replace as swap
    assert (
        "yes  files.drop -> .unlink  kitchen/files.py:9  calls it at line 11" in r
    )  # module function call
    assert (
        "yes  both -> .unlink  kitchen/files.py:14  calls it at line 16" in r
    )  # inside a comprehension
    assert "no   none -> .unlink  kitchen/files.py:19" in r
    with pytest.raises(ContextError):
        calls(kitchen, None, names=["main"])  # no call named
    done = runner.invoke(app, ["context", "calls", "--from", "main,report", "--to", "measure", "--project",
                               str(kitchen)])  # fmt: skip
    assert done.exit_code == 0 and "1 yes, 1 no, 0 not found" in done.output


# ── a library class that is constructed ─────────────────────────────────────────────────────────


def test_a_constructed_library_class_lists_its_sites_and_the_methods_called(kitchen: Path) -> None:
    text = callers(kitchen, "argparse.ArgumentParser")["text"]
    r = rows(text)
    assert "kitchen/tools.py:13 quick  AP" in r
    assert "methods called on the instances (receiver bound by the construction):" in r
    assert "kitchen/tools.py:8 build  .add_argument() on parser (made at line 7)" in r
    assert "kitchen/tools.py:13 quick  .parse_args() on AP() directly" in r
    assert "kitchen/tools.py:22 Tool.run  .parse_args() on self.parser (made at line 18)" in r
    got = inherits(kitchen, "ArgumentParser")
    assert got["found"] is True and "constructed here (not subclassed)" in got["text"]
    assert (
        "kitchen/tools.py:21 Tool.run  .add_argument() on self.parser (made at line 18)"
        in got["text"]
    )
    nothing = callers(kitchen, "argparse.FileType")["text"]  # a mention in a comment is not a use
    assert nothing.startswith("0 uses of argparse.FileType in the repository (")
    with pytest.raises(ContextError):  # named nowhere: as before
        callers(kitchen, "argparse.Namespace")


# ── history of a definition and of a table ──────────────────────────────────────────────────────


def test_symbol_history_lists_the_commits_where_its_text_changed(kitchen: Path) -> None:
    write(kitchen, {"kitchen/core.py": CORE.replace("return 7", "return 8")}, "measure eight")
    write(
        kitchen,
        {"kitchen/core.py": CORE.replace("return 7", "return 8") + "\n\nLATER = 1\n"},
        "later",
    )
    text = symbol_history(kitchen, "measure")["text"]
    r = rows(text)
    assert (
        r[0] == "measure in kitchen/core.py: 2 commits changed its text (newest first, from HEAD):"
    )
    assert r[1].endswith("changed (+1 -1 lines)  measure eight") and r[2].endswith(
        "first seen  files"
    )
    old = symbol_history(kitchen, "Oven.heat", rev="HEAD~2")["text"]
    assert (
        "Oven.heat in kitchen/core.py: 1 commit changed its text (newest first, from HEAD~2):"
        in old
    )
    with pytest.raises(ContextError):
        symbol_history(kitchen, "measure", rev="nope")


SCHEMA = 'DDL = """\nCREATE TABLE IF NOT EXISTS shelves (\n    id INTEGER PRIMARY KEY,\n    label TEXT\n)\n"""\n'


def test_table_history_follows_the_column_definitions_through_a_merge(kitchen: Path) -> None:
    write(kitchen, {"kitchen/schema.py": SCHEMA}, "shelves")
    git(kitchen, "checkout", "-q", "-b", "side")
    write(
        kitchen,
        {"kitchen/schema.py": SCHEMA.replace("label TEXT", "label TEXT NOT NULL")},
        "not null",
    )
    git(kitchen, "checkout", "-q", "-")
    write(kitchen, {"kitchen/other.py": "X = 1\n"}, "other")
    git(kitchen, "merge", "-q", "--no-ff", "-m", "merge side", "side")
    write(
        kitchen,
        {"kitchen/schema.py": SCHEMA.replace("label TEXT", "label TEXT NOT NULL") + "# note\n"},
        "note",
    )
    r = rows(table_history(kitchen, "shelves")["text"])
    # each commit against its first parent; a merge that only brings a side's change is that change's commit
    assert (
        r[0]
        == "CREATE TABLE shelves in kitchen/schema.py: 2 commits changed its text (newest first, from HEAD):"
    )
    assert r[1].endswith("changed (+1 -1 lines)  not null") and r[2].endswith("first seen  shelves")
    done = runner.invoke(
        app, ["context", "table", "shelves", "--history", "--project", str(kitchen)]
    )
    assert done.exit_code == 0 and "not null" in done.output
    assert "no file at HEAD holds a CREATE TABLE racks" in table_history(kitchen, "racks")["text"]
