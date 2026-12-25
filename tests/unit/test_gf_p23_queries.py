"""P23: tables named through a parameter under ``flow --forward --tables``, and ``context evalset``.

Scratch repositories and sets under ``tmp_path`` only; every name is invented.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
from pathlib import Path
from typing import Any

import pytest
from common_dir_guard import nothing_written_into
from typer.testing import CliRunner

from ananke.plexus.cli.app import app
from ananke.plexus.evalset import MAX_QUESTIONS, SetError, load, score
from ananke.plexus.flow import flow
from ananke.plexus.guard.clients import parse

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


NAMES = 'SHELVES = ["loaves", "rolls"]\nBINS = {f"bin{i}": i for i in range(3)}\n'

STORE = """from pantry.names import SHELVES

KINDS = {"bread": "loaves", "bun": "rolls"}
JARS: dict[str, int] = {"jam": 1, "honey": 2, "salt": 3, "oil": 4, "rice": 5, "oats": 6, "figs": 7, "nuts": 8,
                        "tea": 9}


def clear(db, kind):
    db.execute(f"DELETE FROM {kind} WHERE stale = 1")


def clear_kind(db, sort):
    table = KINDS[sort]
    db.execute("DELETE FROM " + table + " WHERE stale = 1")


def tidy(db, which):
    db.execute(f"UPDATE {which}_log SET seen = 1")


def morning(db, extra):
    for shelf in SHELVES:
        clear(db, shelf)
    clear(db, kind="rolls")
    clear(db, extra)
    clear_kind(db, "bun")
    tidy(db, "cakes")


def evening(db, sort):
    clear_kind(db, sort)


def stock(db):
    for jar, size in sorted(JARS.items()):
        tidy(db, jar)


def lonely(db, name):
    db.execute(f"INSERT INTO {name} (a) VALUES (1)")


def odd(db, row):
    db.execute(f"DELETE FROM {row.table} WHERE a = 1")
"""


@pytest.fixture
def pantry(tmp_path: Path) -> Path:
    root = tmp_path / "pantry-repo"
    root.mkdir()
    git(root, "init", "-q")
    write(root, {"pantry/__init__.py": "", "pantry/names.py": NAMES, "pantry/store.py": STORE})
    return root


# ── 1. tables named through a parameter ───────────────────────────────────────────────────────────────


def test_forward_tables_lists_the_values_callers_pass_for_a_table_parameter(pantry: Path) -> None:
    out = flow(pantry, "morning.db", forward=True, tables=True)
    # P24: the repeat calls of clear (lines 24, 25) are resolved like the first
    assert rows(out["text"])[1:7] == [
        "pantry/store.py:21 morning(db)  start  writes no table",
        "  pantry/store.py:8 clear(db)  as is at line 23  writes (table named by parameter kind: loaves, rolls"
        " — from 2 call sites; 1 call site cannot tell: pantry/store.py:25)",
        "  pantry/store.py:8 clear(db)  as is at line 24  (listed above)",
        "  pantry/store.py:8 clear(db)  as is at line 25  (listed above)",
        "  pantry/store.py:12 clear_kind(db)  as is at line 26  writes (table named by parameter sort: rolls"
        " — from 1 call site; 1 call site cannot tell: pantry/store.py:31)",
        "  pantry/store.py:17 tidy(db)  as is at line 27  writes (table named by parameter which: cakes_log,"
        " jam_log, honey_log, salt_log, oil_log, rice_log, oats_log, figs_log (+2 more: context constant JARS)"
        " — from 2 call sites)",
    ]
    assert re.search(r"\(~\d+ tokens; reading the files would be ~\d+\)$", out["text"].rstrip())


def test_table_lists_a_writer_that_is_handed_the_table_name(pantry: Path) -> None:
    from ananke.plexus.questions import table

    assert rows(table(pantry, "rolls")["text"])[:3] == [
        "table rolls: 2 writing, 0 reading",
        "pantry/store.py:8 clear  writes  table named by parameter kind",
        "pantry/store.py:12 clear_kind  writes  table named by parameter sort",
    ]
    assert (
        "pantry/store.py:17 tidy  writes  table named by parameter which"
        in table(pantry, "figs_log")["text"]
    )
    assert table(pantry, "bread")["text"].startswith("no SQL table named bread")
    then = runner.invoke(
        app, ["context", "table", "cakes_log", "--rev", "HEAD", "--project", str(pantry)]
    )
    assert then.exit_code == 0 and "tidy  writes  table named by parameter which" in then.output


def test_forward_tables_says_cannot_tell_and_never_guesses(pantry: Path) -> None:
    text = flow(pantry, "lonely.db", forward=True, tables=True)["text"]
    assert "writes (table named by parameter name: no resolved call site)" in text
    text = flow(pantry, "odd.db", forward=True, tables=True)["text"]
    assert "writes (table named by row.table: cannot tell, not a parameter)" in text
    assert "writes (table" not in flow(pantry, "morning.db", forward=True)["text"]


def test_forward_tables_reads_an_edit_and_a_revision(pantry: Path) -> None:
    (pantry / "pantry/store.py").write_text(STORE.replace('tidy(db, "cakes")', 'tidy(db, "pies")'))
    now = runner.invoke(app, ["context", "flow", "morning.db", "--forward", "--tables", "--project",
                              str(pantry)])  # fmt: skip
    assert "pies_log" in now.output and "cakes_log" not in now.output
    then = runner.invoke(app, ["context", "flow", "morning.db", "--forward", "--tables", "--rev", "HEAD",
                               "--project", str(pantry)])  # fmt: skip
    assert then.exit_code == 0 and "cakes_log" in then.output and "pies_log" not in then.output


# ── 2. evalset ───────────────────────────────────────────────────────────────────────────────────────────

SECRET = "zz_hidden_word"


def question(qid: str, command: list[str], **expect: Any) -> str:
    return json.dumps({"id": qid, "class": command[1], "command": command, "expect": expect})


def a_set(tmp_path: Path, lines: list[str], threshold: float = 0.5) -> Path:
    path = tmp_path / "sets" / "pantry.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    header = json.dumps({"set": {"threshold": threshold, "seconds": 60}})
    path.write_text("\n".join([header, *lines]) + "\n")
    return path


QUESTIONS = [
    question("q1", ["context", "callers", "clear"], rows_all=["pantry/store.py:", "morning"]),
    question(
        "q2", ["context", "flow", "morning.db", "--forward", "--tables"], rows_all=["loaves, rolls"]
    ),
    question("q3", ["context", "symbol", "tidy"], rows_all=["def tidy", SECRET]),
    question("q4", ["context", "symbol", SECRET], rows_any=[SECRET]),
]


def snapshot(root: Path) -> dict[str, tuple[int, int]]:
    out = {}
    for base, _, files in os.walk(root):
        for f in files:
            st = (Path(base) / f).stat()
            out[str(Path(base) / f)] = (st.st_size, st.st_mtime_ns)
    return out


def test_evalset_check_accepts_a_set_and_names_problems_by_line_only(tmp_path: Path) -> None:
    good = a_set(tmp_path, QUESTIONS)
    done = runner.invoke(app, ["context", "evalset", "check", "--set", str(good)])
    assert done.exit_code == 0 and done.output == "set ok: 4 questions, threshold 0.50, 60s each\n"
    bad = a_set(tmp_path, [
        question("q1", ["context", "enable", SECRET], found=True),
        question("q1", ["context", "symbol", SECRET, "--project", "."], found=True),
        question("bad id!", ["context", "symbol", SECRET]),
        "not json " + SECRET,
    ])  # fmt: skip
    done = runner.invoke(app, ["context", "evalset", "check", "--set", str(bad)])
    assert done.exit_code == 2 and SECRET not in done.output
    for part in ("line 2: command is a reading graph command", "line 3: an id used twice",
                 "line 3: the run sets --project and --rev", "line 4: id is 1 to 40",
                 "line 4: expect needs rows_all, rows_any or found", "line 5: not JSON"):  # fmt: skip
        assert part in done.output
    (tmp_path / "sets" / "none.jsonl").write_text(question("q1", ["context", "map"], found=True))
    with pytest.raises(SetError, match="threshold"):
        load(tmp_path / "sets" / "none.jsonl")
    many = [question(f"q{i}", ["context", "map"], found=True) for i in range(MAX_QUESTIONS + 1)]
    with pytest.raises(SetError, match=f"at most {MAX_QUESTIONS}"):
        load(a_set(tmp_path, many))


def test_evalset_refuses_a_set_inside_this_tool_s_own_repository(tmp_path: Path) -> None:
    tool = tmp_path / "tool"
    (tool / "sets").mkdir(parents=True)
    git(tool, "init", "-q")
    (tool / "pyproject.toml").write_text('[project]\nname = "ananke-plexus"\n')
    (tool / "sets" / "a.jsonl").write_text(
        json.dumps({"set": {"threshold": 1}}) + "\n" + QUESTIONS[0]
    )
    with pytest.raises(SetError, match="own repository"):
        load(tool / "sets" / "a.jsonl")
    (tool / "pyproject.toml").write_text('[project]\nname = "a-bakery"\n')
    assert len(load(tool / "sets" / "a.jsonl").questions) == 1


def test_evalset_scores_rows_all_any_absent_and_found() -> None:
    from ananke.plexus.evalset import Question

    q = Question(
        "a", "", ["context", "map"], rows_all=["x", "y"], rows_any=["p", "q"], absent=["bad"]
    )
    assert score(q, 0, "x y q") == "answered"
    assert score(q, 0, "x y q bad") == "partly"
    assert score(q, 0, "x") == "partly"
    assert score(q, 0, "nothing") == "not"
    assert score(q, None, "x y q") == "not" and score(q, 2, "x y q") == "not"
    found = Question("b", "", ["context", "map"], found=False)
    assert score(found, 1, "") == "answered" and score(found, 0, "") == "not"


def test_evalset_run_scores_in_a_clone_and_writes_nothing_into_the_repository(
    pantry: Path, tmp_path: Path
) -> None:
    before = snapshot(pantry)
    work = tmp_path / "work"
    args = ["context", "evalset", "run", "--set", str(a_set(tmp_path, QUESTIONS)), "--repo", str(pantry),
            "--build", "b1", "--work", str(work)]  # fmt: skip
    done = runner.invoke(app, args)
    assert done.exit_code == 0, done.output
    sha = git(pantry, "rev-parse", "HEAD").strip()[:12]
    lines = rows(done.output)
    assert lines[0] == (f"evalset: 4 questions at {sha} (build b1): 2 answered, 1 partly, 1 not; answered share "
                        "0.50, threshold 0.50: PASS")  # fmt: skip
    assert [re.sub(r"  [\d.]+s.*", "", x) for x in lines[1:5]] == [
        "q1  answered", "q2  answered", "q3  partly", "q4  not"
    ]  # fmt: skip
    assert lines[5] == "by class: callers 1/1, flow 1/1, symbol 0/2" and lines[6].startswith(
        "time: "
    )
    assert SECRET not in done.output and "tidy" not in done.output and "loaves" not in done.output
    assert snapshot(pantry) == before
    raised = a_set(tmp_path, QUESTIONS, threshold=0.75)
    done = runner.invoke(app, [*args[:3], "--set", str(raised), *args[5:], "--json"])
    result = json.loads(done.output)
    assert done.exit_code == 1 and not result["passed"] and result["answered"] == 2
    assert snapshot(pantry) == before


def test_evalset_run_at_a_revision_and_refuses_a_work_folder_inside_the_repository(
    pantry: Path, tmp_path: Path
) -> None:
    first = git(pantry, "rev-parse", "HEAD").strip()
    write(
        pantry, {"pantry/store.py": STORE.replace('tidy(db, "cakes")', 'tidy(db, "pies")')}, "pies"
    )
    path = a_set(tmp_path, [question("c", ["context", "flow", "morning.db", "--forward", "--tables"],
                                     rows_all=["cakes_log"])], threshold=1)  # fmt: skip
    base = ["context", "evalset", "run", "--set", str(path), "--repo", str(pantry)]
    now = runner.invoke(app, [*base, "--work", str(tmp_path / "w")])
    assert now.exit_code == 1 and "c  not" in now.output
    then = runner.invoke(app, [*base, "--work", str(tmp_path / "w"), "--rev", first[:10]])
    assert then.exit_code == 0 and "c  answered" in then.output and first[:12] in then.output
    inside = runner.invoke(app, [*base, "--work", str(pantry / "w")])
    assert inside.exit_code == 2 and "inside the repository" in inside.output
    assert not (pantry / "w").exists()


def test_the_guard_leaves_evalset_alone_and_counts_flow_tables_as_a_graph_call(
    tmp_path: Path,
) -> None:
    def action(command: str) -> Any:
        return parse("claude-code", {"session_id": "s", "cwd": str(tmp_path), "tool_name": "Bash",
                                     "tool_input": {"command": command}})  # fmt: skip

    assert action("ananke context evalset run --set a.jsonl --repo .").action == "other"
    assert action("ananke context evalset check --set a.jsonl").action == "other"
    got = action("ananke context flow morning.db --forward --tables")
    assert got.action == "graph" and got.graph_command == "flow"
