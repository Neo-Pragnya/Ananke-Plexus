"""Misses and the usage ledger (docs/reference/graph-first.md §2.2), and what the ledger may hold (principle 6)."""

from __future__ import annotations

import json
import sqlite3
import subprocess
from collections.abc import Iterator
from datetime import date, timedelta
from pathlib import Path

import pytest

from ananke.plexus import usage
from ananke.plexus.board.store import LEDGER_COLUMNS, Board, board_path
from ananke.plexus.context import ContextError
from ananke.plexus.guard.core import GuardEvent, decide
from ananke.plexus.guard.shell import MAX_QUESTION_CHARS

_HERE = Path(__file__).resolve().parent
_CHECKOUT_BOARD = (
    Path(
        subprocess.run(
            ["git", "-C", str(_HERE), "rev-parse", "--path-format=absolute", "--git-common-dir"],
            capture_output=True,
            text=True,
            check=False,
        ).stdout.strip()
        or _HERE
    )
    / "ananke"
)


def _listing() -> list[str]:
    if not _CHECKOUT_BOARD.is_dir():
        return []
    # entry names only, as the first-use tests do: live hooks of other sessions write the checkout's board while
    # the suite runs, so its size and time move (and its -wal/-shm files come and go); the shared parse cache is
    # extended by any graph read
    return sorted(
        p.relative_to(_CHECKOUT_BOARD).as_posix()
        for p in _CHECKOUT_BOARD.rglob("*")
        if "cache" not in p.relative_to(_CHECKOUT_BOARD).parts[:1]
        and not p.name.startswith("board.sqlite-")
    )


@pytest.fixture(autouse=True, scope="module")
def checkout_board_untouched() -> Iterator[None]:
    """Fails the module if anything here opened or wrote the checkout's own board."""
    before = _listing()
    yield
    assert _listing() == before, f"{_CHECKOUT_BOARD} changed during {__name__}"


BIG = "".join(f"def f{i}():\n    return 'SECRET_CONTENT_{i}'\n\n" for i in range(120))


def make_repo(root: Path) -> Path:
    root.mkdir(parents=True)
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    (root / "big.py").write_text(BIG, encoding="utf-8")
    (root / ".ananke" / "context").mkdir(parents=True)
    (root / ".ananke" / "context" / "names.txt").write_text("Board\nclaim\n", encoding="utf-8")
    return root


def ev(root: Path, action: str, session: str = "s1", agent: str = "", **kw: object) -> GuardEvent:
    return GuardEvent(client="claude-code", tool=str(kw.pop("tool", "Read")), action=action, cwd=str(root),
                      session=session, agent=agent, **kw)  # type: ignore[arg-type]  # fmt: skip


def test_question_limit_matches_the_guard() -> None:
    assert usage.MAX_QUESTION_CHARS == MAX_QUESTION_CHARS == 400


@pytest.mark.parametrize("question", ["", "   ", "x" * 401])
def test_record_miss_refuses_an_empty_or_long_question(tmp_path: Path, question: str) -> None:
    root = make_repo(tmp_path / "r")
    with pytest.raises(ContextError) as caught:
        usage.record_miss(root, question)
    assert caught.value.code == "INVALID_REQUEST"


def test_record_miss_text_and_row(tmp_path: Path) -> None:
    root = make_repo(tmp_path / "r")
    got = usage.record_miss(root, "who sets the reason word", ran="ananke context literal x", target="Board",
                            expect=["reserve_item"])  # fmt: skip
    assert got["text"] == "miss recorded; Board is unlocked for this session"
    assert got["target"] == "Board" and isinstance(got["id"], int)
    plain = usage.record_miss(root, "what calls this through the registry")
    assert plain["text"] == "miss recorded; your last refused action is unlocked for this session"
    rows = usage.misses(root)
    assert [r["question"] for r in rows] == [
        "who sets the reason word",
        "what calls this through the registry",
    ]
    assert rows[0]["expect"] == ["reserve_item"] and rows[0]["ran"] == "ananke context literal x"
    assert rows[0]["worktree"] == "main"


def test_record_miss_from_a_sub_folder_uses_the_repository_board(tmp_path: Path) -> None:
    root = make_repo(tmp_path / "r")
    (root / "pkg").mkdir()
    usage.record_miss(root / "pkg", "q")
    assert len(usage.misses(root)) == 1


def test_record_miss_outside_git_records_nothing_and_says_so(tmp_path: Path) -> None:
    got = usage.record_miss(tmp_path, "q", target="x")
    assert got["id"] is None and "not recorded" in got["text"]
    assert usage.misses(tmp_path) == []


def test_misses_since(tmp_path: Path) -> None:
    root = make_repo(tmp_path / "r")
    usage.record_miss(root, "q")
    assert len(usage.misses(root, since=date.today())) == 1
    assert usage.misses(root, since=date.today() + timedelta(days=1)) == []


def test_export_misses_as_eval_cases(tmp_path: Path) -> None:
    root = make_repo(tmp_path / "r")
    usage.record_miss(root, "labelled one", expect=["a", "b"])
    usage.record_miss(root, "not labelled")
    out = tmp_path / "cases.json"
    assert usage.export_misses(root, out) == 2
    assert json.loads(out.read_text(encoding="utf-8")) == [
        {"question": "labelled one", "expect": ["a", "b"], "class": "miss"},
        {"question": "not labelled", "expect": [], "class": "miss"},
    ]
    assert usage.export_misses(root, out, labelled_only=True) == 1
    assert json.loads(out.read_text(encoding="utf-8")) == [
        {"question": "labelled one", "expect": ["a", "b"], "class": "miss"}
    ]


def _session(root: Path, session: str, agent: str = "") -> None:
    decide(ev(root, "read", session, agent, path="big.py"))  # refused
    decide(ev(root, "graph", session, agent, tool="Bash", graph_command="outline", path="big.py"))
    decide(ev(root, "read", session, agent, path="big.py"))  # after outline
    decide(ev(root, "ranged_read", session, agent, path="big.py"))
    decide(ev(root, "search", session, agent, tool="Grep", pattern="Board"))  # refused
    decide(ev(root, "miss", session, agent, tool="Bash", target="Board"))
    decide(ev(root, "search", session, agent, tool="Grep", pattern="Board"))  # after miss
    decide(ev(root, "search", session, agent, tool="Grep", pattern="reason SECRET_PATTERN"))  # text
    decide(ev(root, "graph", session, agent, tool="Bash", graph_command="callers"))


def test_report_counts_and_graph_share(tmp_path: Path) -> None:
    root = make_repo(tmp_path / "r")
    _session(root, "s1")
    _session(root, "s2", "sub")
    got = usage.report(root)
    assert [g["group"] for g in got["groups"]] == ["s1", "s2"]
    one = got["groups"][0]
    assert one["graph_calls"] == {"total": 2, "outline": 1, "callers": 1}
    assert one["whole_reads"] == {"total": 2, "refused": 1, "allowed": 0, "after_outline": 1, "after_miss": 0,
                                  "advised": 0}  # fmt: skip
    assert one["ranged_reads"] == 1
    assert one["code_searches"] == {"total": 2, "refused": 1, "after_miss": 1, "advised": 0}
    assert one["text_searches"] == 1
    assert one["misses"] == 1 and one["hook_failures"] == 0
    assert one["graph_share"] == pytest.approx(2 / (2 + 2 + 2))
    assert "graph share 0.33" in got["text"]
    by_agent = usage.report(root, by="agent")
    assert [g["group"] for g in by_agent["groups"]] == ["", "sub"]
    assert [g["group"] for g in usage.report(root, by="worktree")["groups"]] == ["main"]
    assert [g["group"] for g in usage.report(root, by="day")["groups"]] == [
        date.today().isoformat()
    ]
    assert usage.report(root, since=date.today() + timedelta(days=1))["groups"] == []


def test_report_without_a_board(tmp_path: Path) -> None:
    root = make_repo(tmp_path / "r")
    got = usage.report(root)
    assert got["groups"] == [] and "no usage recorded" in got["text"]
    assert board_path(root) is not None and not board_path(root).exists()  # type: ignore[union-attr]


def test_ledger_holds_counts_names_and_relative_paths_only(tmp_path: Path) -> None:
    root = make_repo(tmp_path / "r")
    _session(root, "s1", "a1")
    decide(
        ev(
            root,
            "miss",
            "s1",
            "a1",
            tool="Bash",
            target="claim",
            command='ananke context miss "MY QUESTION"',
        )
    )
    path = board_path(root)
    assert path is not None
    db = sqlite3.connect(path)
    try:
        columns = [row[1] for row in db.execute("PRAGMA table_info(ledger)")]
        assert tuple(columns) == LEDGER_COLUMNS
        rows = db.execute("SELECT * FROM ledger").fetchall()
        everything = json.dumps(rows) + json.dumps(db.execute("SELECT * FROM unlocks").fetchall())
        everything += json.dumps(db.execute("SELECT * FROM outlined").fetchall())
        assert (
            db.execute("SELECT COUNT(*) FROM misses").fetchone()[0] == 0
        )  # the guard never writes a question
    finally:
        db.close()
    for secret in ("SECRET_CONTENT", "SECRET_PATTERN", "MY QUESTION", str(tmp_path)):
        assert secret not in everything
    paths = {r[6] for r in rows} - {""}
    assert paths == {"big.py"}
    events = {r[4] for r in rows}
    assert events <= {"read_refused", "read_after_outline", "ranged_read", "search_refused", "search_unlocked",
                      "text_search", "graph_call", "graph_line", "miss", "miss_line"}  # fmt: skip


def test_board_rows_survive_a_second_open(tmp_path: Path) -> None:
    root = make_repo(tmp_path / "r")
    usage.record_miss(root, "q")
    board = Board.open(root, create=False)
    assert board is not None
    with board:
        assert len(board.misses()) == 1
