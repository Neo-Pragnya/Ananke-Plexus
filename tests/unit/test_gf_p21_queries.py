"""P21: history named at a revision, the guard naming ``flow`` and ``calls``, the tool server's ``flow``, ``calls``
and ``history``, and ``calls`` checking a method's receiver where the function binds it.

Scratch repositories under ``tmp_path`` only; every name is invented.
"""

from __future__ import annotations

import io
import json
import subprocess
from pathlib import Path
from typing import Any

import pytest
from common_dir_guard import nothing_written_into
from typer.testing import CliRunner

from ananke.plexus.cli.app import app
from ananke.plexus.context import ContextError
from ananke.plexus.defhistory import symbol_history, table_history
from ananke.plexus.flow import calls
from ananke.plexus.guard import main as guard_hook
from ananke.plexus.guard.clients import parse
from ananke.plexus.mcp.auth import DEFAULT_PERMISSION_MAP
from ananke.plexus.mcp.tools import GRAPH_FIRST_READ_ONLY_TOOLS, call_tool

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
    return [line.strip() for line in text.splitlines()]


GARDEN = '''"""Tools of a garden."""


class Hose:
    def water(self, bed):
        return bed


class Can:
    def water(self, bed):
        return bed


class Pump(Hose):
    pass


class Rake:
    def gather(self, bed):
        return bed


class Sprinkler(dict):
    pass


def tend(bed):
    hose = Hose()
    hose.water(bed)


def fill(can: Can, bed):
    can.water(bed)


def anyone(thing, bed):
    thing.water(bed)


def chain(bed):
    Can().water(bed)


def pumped(bed):
    p = Pump()
    p.water(bed)


def sweep(bed):
    rake = Rake()
    rake.water(bed)


def spray(bed):
    s = Sprinkler()
    s.water(bed)


def mixed(bed, thing):
    hose = Hose()
    hose.water(bed)
    thing.water(bed)


class Shed:
    def water(self, bed):
        return bed

    def morning(self, bed):
        self.water(bed)
'''

BEDS = "def plant(row):\n    return row\n\n\ndef weed(row):\n    return row\n"
SCHEMA = 'DDL = """\nCREATE TABLE IF NOT EXISTS seeds (\n    id INTEGER PRIMARY KEY,\n    kind TEXT\n)\n"""\n'


@pytest.fixture
def garden(tmp_path: Path) -> Path:
    root = tmp_path / "garden-repo"
    root.mkdir()
    git(root, "init", "-q")
    write(root, {"garden/__init__.py": "", "garden/tools.py": GARDEN, "garden/beds.py": BEDS,
                 "garden/schema.py": SCHEMA}, "garden")  # fmt: skip
    write(root, {"garden/beds.py": BEDS.replace("return row\n\n\ndef weed", "return row * 2\n\n\ndef weed")},
          "plant twice")  # fmt: skip
    write(root, {"garden/beds.py": "def weed(row):\n    return row\n",
                 "garden/schema.py": "DDL = ''\n"}, "drop plant and seeds")  # fmt: skip
    return root


# ── 1. history named at --rev ───────────────────────────────────────────────────────────────────────


def test_symbol_history_at_a_revision_names_the_symbol_there(garden: Path) -> None:
    with pytest.raises(ContextError, match="no symbol named plant in the working tree"):
        symbol_history(garden, "plant")
    sha = git(garden, "rev-parse", "HEAD~1").strip()
    out = symbol_history(garden, "plant", rev="HEAD~1")
    r = rows(out["text"])
    assert (
        r[0] == "plant in garden/beds.py: 2 commits changed its text (newest first, from HEAD~1):"
    )
    assert r[1].endswith("changed (+1 -1 lines)  plant twice") and r[2].endswith(
        "first seen  garden"
    )
    assert f"history ends at HEAD~1 ({sha[:12]}), not the working tree" in r
    assert out["found"] and "tokens" in out["text"]  # the size estimate
    with pytest.raises(ContextError, match=r"no symbol named sow at HEAD~1 \("):
        symbol_history(garden, "sow", rev="HEAD~1")
    done = runner.invoke(app, ["context", "symbol", "plant", "--history", "--rev", "HEAD~1",
                               "--project", str(garden)])  # fmt: skip
    assert (
        done.exit_code == 0
        and "plant twice" in done.output
        and "history ends at HEAD~1" in done.output
    )


def test_table_history_at_a_revision_says_where_it_ends(garden: Path) -> None:
    assert "no file at HEAD holds a CREATE TABLE seeds" in table_history(garden, "seeds")["text"]
    r = rows(table_history(garden, "seeds", rev="HEAD~2")["text"])
    assert r[0].startswith("CREATE TABLE seeds in garden/schema.py: 1 commit changed its text")
    assert r[-2].startswith("history ends at HEAD~2 (") or any(
        x.startswith("history ends at HEAD~2 (") for x in r
    )


# ── 2. the guard names flow and calls ───────────────────────────────────────────────────────────────


BIG = "".join(f"def step{i}():\n    return {i}\n\n" for i in range(120))


def _guarded(root: Path) -> Path:
    root.mkdir(parents=True)
    git(root, "init", "-q")
    (root / "src").mkdir()
    (root / "src" / "big.py").write_text(BIG)
    (root / ".ananke" / "context").mkdir(parents=True)
    (root / ".ananke" / "context" / "names.txt").write_text("water\nstep1\n")
    return root


def _hook(
    root: Path, tool: str, given: dict[str, object], monkeypatch: Any, capsys: Any
) -> tuple[int, str]:
    """The hook as the client runs it: the payload on stdin, the exit status and the refusal text back."""
    payload = {"session_id": "s1", "cwd": str(root), "tool_name": tool, "tool_input": given}
    monkeypatch.setattr("sys.stdin", io.TextIOWrapper(io.BytesIO(json.dumps(payload).encode())))
    code = guard_hook(["claude-code"])
    return code, capsys.readouterr().err


def test_a_search_written_as_a_call_names_calls_and_flow(
    tmp_path: Path, monkeypatch: Any, capsys: Any
) -> None:
    root = _guarded(tmp_path / "r")
    got = {p: _hook(root, "Grep", {"pattern": p}, monkeypatch, capsys)
           for p in ("water", r"water\(", r"\.water(", r"def water\(")}  # fmt: skip
    assert {code for code, _ in got.values()} == {
        2
    }  # refused, whatever the form: the decision is unchanged
    line = "Which functions call it, yes or no each: `ananke context calls --from A,B --to water`"
    assert line not in got["water"][1] and line not in got[r"def water\("][1]
    for form in (r"water\(", r"\.water("):
        text = got[form][1]
        assert line in text and "`ananke context flow water --returns`" in text
        assert text.index(line) < text.index("If that does not answer")


def test_a_second_refused_read_of_the_same_file_names_flow_and_calls(
    tmp_path: Path, monkeypatch: Any, capsys: Any
) -> None:
    root = _guarded(tmp_path / "r")
    first = _hook(root, "Read", {"file_path": str(root / "src" / "big.py")}, monkeypatch, capsys)
    second = _hook(root, "Read", {"file_path": str(root / "src" / "big.py")}, monkeypatch, capsys)
    assert first[0] == second[0] == 2
    assert "flow" not in first[1]
    assert "`ananke context flow FUNCTION --returns`" in second[1]
    assert "`ananke context calls --from A,B --to X`" in second[1]


# ── 3. the tool server ──────────────────────────────────────────────────────────────────────────────


def test_flow_calls_and_history_are_tools_like_the_commands(garden: Path) -> None:
    for name in ("ananke.context.flow", "ananke.context.calls"):
        assert (
            name in GRAPH_FIRST_READ_ONLY_TOOLS and name in DEFAULT_PERMISSION_MAP.read_only_tools
        )
    out = call_tool(garden, "ananke.context.calls", {"from": ["tend", "anyone"], "to": "water"})
    assert out["ok"] and "2 yes" in str(out["details"]["text"])  # type: ignore[index]
    out = call_tool(garden, "ananke.context.flow", {"name": "Hose.water.bed"})
    assert out["ok"] and "where bed of Hose.water comes from" in str(out["details"]["text"])  # type: ignore[index]
    assert not call_tool(
        garden, "ananke.context.flow", {"name": "tend", "returns": True, "depth": 4}
    )["ok"]
    assert not call_tool(garden, "ananke.context.calls", {"from": ["tend"]})["ok"]  # no call named
    out = call_tool(
        garden, "ananke.context.symbol", {"name": "plant", "history": True, "rev": "HEAD~1"}
    )
    assert out["ok"] and "history ends at HEAD~1" in str(out["details"]["text"])  # type: ignore[index]
    assert not call_tool(garden, "ananke.context.symbol", {"name": "plant", "history": True})["ok"]
    out = call_tool(
        garden, "ananke.context.table", {"name": "seeds", "history": True, "rev": "HEAD~2"}
    )
    assert out["ok"] and "CREATE TABLE seeds" in str(out["details"]["text"])  # type: ignore[index]
    at = call_tool(
        garden, "ananke.context.calls", {"from": ["plant"], "to": "len", "rev": "HEAD~1"}
    )
    assert at["ok"] and "at HEAD~1" in str(at["details"]["text"])  # type: ignore[index]


def test_the_ledger_counts_the_new_tools_as_graph_calls(tmp_path: Path) -> None:
    for tool in ("mcp__ananke__ananke_context_flow", "mcp__ananke__ananke_context_calls"):
        got = parse("claude-code", {"session_id": "s", "cwd": str(tmp_path), "tool_name": tool,
                                    "tool_input": {"name": "x"}})  # fmt: skip
        assert got.action == "graph" and got.graph_command == tool.rsplit("_", 1)[1]


# ── 4. calls checks the receiver where it can ───────────────────────────────────────────────────────


def test_calls_of_a_bare_method_name_checks_resolved_receivers(garden: Path) -> None:
    text = calls(garden, "water", names=["tend", "fill", "anyone", "chain", "sweep", "spray", "mixed",
                                         "Shed.morning"])["text"]  # fmt: skip
    r = rows(text)
    assert r[0].endswith("7 yes, 1 no, 0 not found")
    assert "yes  tend  garden/tools.py:27  calls it at line 29" in r  # constructed in the function
    assert "yes  fill  garden/tools.py:32  calls it at line 33" in r  # a typed parameter
    assert "yes  chain  garden/tools.py:40  calls it at line 41" in r  # straight on a construction
    assert "yes  Shed.morning  garden/tools.py:69  calls it at line 70" in r  # self
    assert (
        "yes  anyone  garden/tools.py:36  calls it at line 37  by name (receiver not resolved)" in r
    )
    assert (
        "yes  spray  garden/tools.py:54  calls it at line 56  by name (receiver not resolved)" in r
    )  # dict base
    assert (
        "yes  mixed  garden/tools.py:59  calls it at line 61, 62  (line 62 by name: receiver not resolved)"
        in r
    )
    assert (
        "no   sweep  garden/tools.py:49  (.water() at line 51 is on Rake, which has no water)" in r
    )


def test_calls_of_class_method_follows_instances_of_that_class(garden: Path) -> None:
    r = rows(
        calls(garden, "Hose.water", names=["tend", "fill", "anyone", "chain", "pumped"])["text"]
    )
    assert r[0].endswith("2 yes, 3 no, 0 not found")
    assert "yes  tend  garden/tools.py:27  calls it at line 29" in r
    assert (
        "yes  pumped  garden/tools.py:44  calls it at line 46" in r
    )  # a subclass that inherits it
    assert "no   fill  garden/tools.py:32" in r and "no   anyone  garden/tools.py:36" in r


def test_any_object_form_is_not_checked(garden: Path) -> None:
    r = rows(calls(garden, ".water", names=["anyone", "sweep"])["text"])
    assert r[0].endswith("2 yes, 0 no, 0 not found")
    assert "yes  anyone  garden/tools.py:36  calls it at line 37" in r


# ── 5a. the outline's base side at a merge conflict ─────────────────────────────────────────────────


SHELF = "def stack(book):\n    return book\n\n\ndef count(books):\n    return len(books)\n"


def test_a_diff3_conflict_outline_says_what_each_side_changed_from_the_base(tmp_path: Path) -> None:
    from ananke.plexus.context import outline

    root = tmp_path / "library-repo"
    root.mkdir()
    git(root, "init", "-q", "-b", "main")
    write(root, {"library/shelf.py": SHELF}, "shelf")
    git(root, "checkout", "-q", "-b", "side")
    write(
        root,
        {"library/shelf.py": SHELF.replace("return book", "return [book]")},
        "side stacks a list",
    )
    git(root, "checkout", "-q", "main")
    write(
        root,
        {"library/shelf.py": SHELF.replace("return book", "return (book,)")},
        "main stacks a tuple",
    )
    done = subprocess.run(["git", "-C", str(root), "-c", "merge.conflictstyle=diff3", "-c", "user.email=t@e.x",
                           "-c", "user.name=t", "merge", "-q", "side"], capture_output=True, text=True)  # fmt: skip
    assert done.returncode != 0  # the conflict is the point
    text = outline(root, "library/shelf.py")["text"]
    assert "(ours and theirs changed it)" in text and ", base " in text
    assert "count" in text and "count  [" not in text  # untouched on both sides: no mark


# ── 5b. .sql files in a docs-like folder ────────────────────────────────────────────────────────────


def test_table_reads_sql_files_in_a_documents_folder(tmp_path: Path) -> None:
    from ananke.plexus.questions import table

    root = tmp_path / "bakery-repo"
    root.mkdir()
    git(root, "init", "-q")
    write(root, {"bakery/oven.py": 'def bake(db):\n    db.execute("SELECT id FROM loaves")\n',
                 "docs/recipes/README.md": "# recipes\n", "docs/recipes/order.json": "{}\n",
                 "docs/recipes/schema.sql": "CREATE TABLE loaves (\n  id INTEGER\n);\n\n"
                                              "INSERT INTO loaves (id) VALUES (1);\n"})  # fmt: skip
    out = table(root, "loaves")
    r = rows(out["text"])
    assert r[0] == "table loaves: 1 writing, 1 reading"
    assert any(x.startswith("docs/recipes/schema.sql:") and "(SQL file)  writes" in x for x in r)
    assert any(x.startswith("bakery/oven.py:2 bake  reads") for x in r)
    assert "tokens" in out["text"]
    only_sql = table(root, "crusts")["text"]  # a table no file names stays "no SQL table"
    assert only_sql.startswith("no SQL table named crusts")
    git(root, "rm", "-q", "docs/recipes/schema.sql")
    git(root, "commit", "-q", "-m", "drop schema")
    assert "(SQL file)" not in table(root, "loaves")["text"]
    done = runner.invoke(
        app, ["context", "table", "loaves", "--rev", "HEAD~1", "--project", str(root)]
    )
    assert done.exit_code == 0 and "docs/recipes/schema.sql:" in done.output
