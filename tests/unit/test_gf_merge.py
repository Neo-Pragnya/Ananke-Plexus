"""Questions asked in the middle of a merge, and about attributes and built strings (graph-first.md §2.1, §5).

A file holding merge conflict markers gives the outline and the symbols of each side; ``--rev`` reads a symbol or an
outline at another commit without touching the work tree; ``symbol``/``callers`` answer for attributes and for
calls through a module object; ``literal`` finds the fixed parts of f-strings, concatenations and format templates.
The project is ``tests/fixtures/graph_first_merge/project`` (neutral names); merges are made on copies of it.
"""

from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import pytest

from ananke.plexus import context, questions
from ananke.plexus.context import ContextError
from ananke.plexus.guard.shell import classify

_FIXTURE = Path(__file__).resolve().parent.parent / "fixtures" / "graph_first_merge" / "project"
STOCK = "shelf/stock.py"


def _git(root: Path, *args: str, check: bool = True) -> str:
    done = subprocess.run(
        ["git", "-C", str(root), *args],
        check=check,
        capture_output=True,
        text=True,
        env={"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid", "GIT_COMMITTER_NAME": "t",
             "GIT_COMMITTER_EMAIL": "t@example.invalid", "PATH": "/usr/bin:/bin:/usr/local/bin:/opt/homebrew/bin",
             "HOME": str(root)},
    )  # fmt: skip
    return done.stdout


def _project(root: Path) -> Path:
    shutil.copytree(_FIXTURE, root)
    _git(root, "init", "-q", "-b", "main")
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "init")
    return root


def _edit(root: Path, pairs: list[tuple[str, str]], message: str) -> None:
    path = root / STOCK
    text = path.read_text(encoding="utf-8")
    for old, new in pairs:
        assert old in text
        text = text.replace(old, new)
    path.write_text(text, encoding="utf-8")
    _git(root, "commit", "-q", "-am", message)


def _merged(root: Path, *, diff3: bool = False, broken: bool = False) -> Path:
    """main and side both change ``total`` and ``Larder.count``; main also adds ``only_main`` inside a region."""
    _project(root)
    if diff3:
        _git(root, "config", "merge.conflictStyle", "diff3")
    _git(root, "checkout", "-q", "-b", "side")
    side = (
        "        return len(self.name) * 2\n"
        if not broken
        else "        return len(self.name) * (\n"
    )
    _edit(
        root,
        [
            ("return sum(items)\n", "return sum(items) + 1\n"),
            ("        return len(self.name)\n", side),
        ],
        "side",
    )
    _git(root, "checkout", "-q", "main")
    _edit(
        root,
        [
            ("return sum(items)\n", "return sum(items) - 1\n"),
            ("        return len(self.name)\n", "        return len(self.name) * 3\n\n\ndef only_main():\n    return 1\n"),
        ],
        "main",
    )  # fmt: skip
    _git(root, "merge", "side", check=False)
    assert "<<<<<<<" in (root / STOCK).read_text(encoding="utf-8")
    return root


def _marker_lines(root: Path, mark: str) -> list[int]:
    lines = (root / STOCK).read_text(encoding="utf-8").splitlines()
    return [i for i, line in enumerate(lines, 1) if line.startswith(mark)]


@pytest.fixture(scope="module")
def clean(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return _project(tmp_path_factory.mktemp("merge") / "repo")


# A. files holding merge conflict markers


def test_outline_of_a_conflicted_file_gives_each_side_with_disk_lines(tmp_path: Path) -> None:
    root = _merged(tmp_path / "r")
    starts, ends = _marker_lines(root, "<<<<<<<"), _marker_lines(root, ">>>>>>>")
    text = context.outline(root, STOCK)["text"]
    assert "holds 2 merge conflict regions" in text
    assert f"conflict 1: lines {starts[0]}-{ends[0]} (ours " in text
    assert re.search(r"conflict 1: .* inside total\n", text)
    assert re.search(
        r"\d+-\d+ function total  \[differs: ours \d+-\d+, theirs \d+-\d+; encloses conflict 1\]",
        text,
    )
    assert re.search(r"method Larder.count  \[differs: .*encloses conflict 2\]", text)
    assert re.search(r"function only_main  \[ours only; encloses conflict 2\]", text)
    level = re.search(r"(\d+)-(\d+) method Larder.level\n", text)
    assert level is not None  # untouched symbols: one row, lines as on disk
    lines = (root / STOCK).read_text(encoding="utf-8").splitlines()
    assert lines[int(level.group(1)) - 1].strip() == "def level(self, item):"
    assert re.search(r"\n\d+-\d+ constant LIMIT\n", text)


def test_diff3_style_shows_the_base_lines(tmp_path: Path) -> None:
    root = _merged(tmp_path / "r", diff3=True)
    bases = _marker_lines(root, "|||||||")
    assert bases
    text = context.outline(root, STOCK)["text"]
    assert re.search(
        rf"conflict 1: lines \d+-\d+ \(ours \d+-\d+, base {bases[0] + 1}-\d+, theirs \d+-\d+\)",
        text,
    )


def test_symbol_in_a_conflicted_file_prints_each_side(tmp_path: Path) -> None:
    root = _merged(tmp_path / "r")
    text = context.symbol(root, "total")["text"]
    assert "holds merge conflict markers" in text
    assert re.search(
        r"--- ours \(HEAD\): shelf/stock.py:\d+-\d+ \(lines on disk\) function total\n.*- 1",
        text,
        re.S,
    )
    assert re.search(
        r"--- theirs \(side\): shelf/stock.py:\d+-\d+ \(lines on disk\) function total\n.*\+ 1",
        text,
        re.S,
    )
    same = context.symbol(root, "opener")["text"]
    assert "shelf/stock.py" in same and same.count("def opener") == 1
    only = context.symbol(root, "only_main", path=STOCK)["text"]
    assert "only on this side" in only and "no only_main on this side" in only


def test_a_side_that_does_not_parse_is_said_plainly(tmp_path: Path) -> None:
    root = _merged(tmp_path / "r", broken=True)
    text = context.outline(root, STOCK)["text"]
    assert "the theirs (side) side does not parse, so its symbols are not listed" in text
    assert re.search(r"conflict 2: lines \d+-\d+", text)
    assert "function total" in text  # the side that parses is still listed
    path = root / STOCK
    path.write_text("<<<<<<< HEAD\ndef a(:\n=======\ndef b(:\n>>>>>>> side\n", encoding="utf-8")
    answer = context.outline(root, STOCK)
    assert "conflict 1: lines 1-5 (ours 2-2, theirs 4-4)" in answer["text"]
    assert "neither side parses: read the conflict regions above by line range" in answer["text"]
    assert answer["sides_parsed"] == {"ours": False, "theirs": False}


def test_a_resolved_file_is_never_served_the_conflicted_result(tmp_path: Path) -> None:
    root = _merged(tmp_path / "r")
    context.outline(root, STOCK)
    context.symbol(root, "total")
    path = root / STOCK
    path.write_text(
        path.read_text(encoding="utf-8").replace("<<<<<<< HEAD\n", "", 1), encoding="utf-8"
    )
    text = path.read_text(encoding="utf-8")
    start = text.index("=======\n")
    end = text.index(">>>>>>> side\n") + len(">>>>>>> side\n")
    path.write_text(text[:start] + text[end:], encoding="utf-8")  # region 1 resolved to ours
    still = context.outline(root, STOCK)["text"]
    assert "holds 1 merge conflict region;" in still
    path.write_text(_git(root, "show", "HEAD:" + STOCK), encoding="utf-8")  # fully resolved to ours
    outline = context.outline(root, STOCK)["text"]
    assert "conflict" not in outline and "function only_main" in outline
    body = context.symbol(root, "total")["text"]
    assert "sum(items) - 1" in body and "merge conflict" not in body


def test_callers_with_path_reads_each_side_of_a_conflicted_user(tmp_path: Path) -> None:
    root = _merged(tmp_path / "r")
    path = root / STOCK
    path.write_text(
        path.read_text(encoding="utf-8").replace("return 1\n", "return total([1])\n"),
        encoding="utf-8",
    )
    text = context.callers(root, "total", path=STOCK)["text"]
    assert "which holds merge conflict markers" in text
    assert re.search(r"called at \(1\):\nshelf/stock.py:\d+ only_main  by name", text)


# B. --rev


def test_symbol_at_merge_head_and_at_head_during_a_merge(tmp_path: Path) -> None:
    root = _merged(tmp_path / "r")
    theirs = context.symbol(root, "total", rev="MERGE_HEAD")
    assert "sum(items) + 1" in theirs["text"] and "(at MERGE_HEAD, " in theirs["text"]
    assert theirs["commit"] == _git(root, "rev-parse", "MERGE_HEAD").strip()
    ours = context.symbol(root, "Larder.count", rev="HEAD", path=STOCK)["text"]
    assert "* 3" in ours
    before = context.symbol(root, "stock.total", rev="HEAD~1")["text"]
    assert "return sum(items)\n" in before


def test_outline_at_a_commit(tmp_path: Path) -> None:
    root = _merged(tmp_path / "r")
    answer = context.outline(root, STOCK, rev="side")
    assert answer["text"].startswith(f"{STOCK} at side (")
    assert "function only_main" not in answer["text"] and "method Larder.count" in answer["text"]
    assert "constant LIMIT" in answer["text"]


def test_a_name_or_path_missing_at_the_commit_says_not_found(tmp_path: Path) -> None:
    root = _merged(tmp_path / "r")
    with pytest.raises(ContextError) as name:
        context.symbol(root, "only_main", rev="side")
    assert name.value.code == "NOT_FOUND" and "no symbol named only_main at side (" in str(
        name.value
    )
    with pytest.raises(ContextError) as path:
        context.outline(root, "shelf/gone.py", rev="HEAD")
    assert path.value.code == "NOT_FOUND" and "isn't a file at HEAD" in str(path.value)
    with pytest.raises(ContextError) as rev:
        context.symbol(root, "total", rev="no-such-branch")
    assert rev.value.code == "NOT_FOUND"


@pytest.mark.parametrize(
    "rev", ["-p", "--output=x", "HEAD..main", "HEAD:shelf/stock.py", "a b", "", "~1"]
)
def test_a_rev_must_be_a_plain_commit_ish(clean: Path, rev: str) -> None:
    for run in (
        lambda: context.symbol(clean, "total", rev=rev),
        lambda: context.outline(clean, STOCK, rev=rev),
    ):
        with pytest.raises(ContextError) as caught:
            run()
        assert caught.value.code == "INVALID_REQUEST"


def test_rev_writes_nothing_into_the_work_tree(tmp_path: Path) -> None:
    root = _project(tmp_path / "r")
    before = _git(root, "status", "--porcelain", "--ignored")
    context.outline(root, STOCK, rev="HEAD")
    context.symbol(root, "total", rev="HEAD")
    assert _git(root, "status", "--porcelain", "--ignored") == before


def test_the_guard_marks_no_outline_for_another_commit() -> None:
    plain = classify("ananke context outline src/big.py")
    assert plain.action == "graph" and plain.path == "src/big.py"
    for command in (
        "ananke context outline src/big.py --rev main",
        "ananke context outline --rev main src/big.py",
        "ananke context outline src/big.py --rev=MERGE_HEAD",
    ):
        found = classify(command)
        assert found.action == "graph" and found.path != "src/big.py", command


# C. attributes and module attributes


def test_an_instance_attribute_is_written_read_and_cleared(clean: Path) -> None:
    for answer in (context.symbol(clean, "self._memo"), context.callers(clean, "_memo")):
        text = answer["text"]
        assert "_memo is not a function, class or module-level name the graph knows" in text
        written = text.split("written at", 1)[1].split("cleared at", 1)[0]
        assert (
            "Larder.__init__  self (Larder)" in written and "Larder.level  self (Larder)" in written
        )
        cleared = text.split("cleared at", 1)[1].split("read at", 1)[0]
        assert "Larder.forget" in cleared and "Larder.reset" in cleared
        assert "Larder.level  self (Larder)" in text.split("read at", 1)[1]
        possible = text.split("possible (", 1)[1]
        assert "shelf/use.py:12 peek  read through store" in possible
        assert "shelf/audit.py:2 memo_of  read through thing" in possible


def test_callers_lists_calls_through_the_module_object_and_imports(clean: Path) -> None:
    answer = context.callers(clean, "is_rooted")
    text = answer["text"]
    more = text.split("more uses by import or through the module object", 1)[1]
    assert "shelf/use.py:2 (module level) (imported, from shelf.stock)" in more
    assert "shelf/use.py:16 patch (written, module shelf.stock)" in more  # monkeypatched
    for line in (6, 7, 8):  # the second call from one caller, and the call by the imported alias
        assert f"shelf/use.py:{line} check" in text
    assert answer["source_uses"] >= 2


def test_callers_with_the_path_of_a_user_gives_its_uses(clean: Path) -> None:
    text = context.callers(clean, "is_rooted", path="shelf/use.py")["text"]
    assert text.startswith(
        "is_rooted is defined in shelf/stock.py, not in shelf/use.py; its uses in shelf/use.py:"
    )
    assert "shelf/use.py:2 (module level)  from shelf.stock" in text
    assert re.search(r"shelf/use.py:7 check {2}module shelf.stock", text)


def test_a_class_attribute_form_keeps_that_class_certain(clean: Path) -> None:
    text = context.symbol(clean, "Larder.name")["text"]
    assert "written at (1):\nshelf/stock.py:13 Larder.__init__  self (Larder)" in text
    assert "Larder.count  self (Larder)" in text


# D. fixed parts of built strings


@pytest.mark.parametrize(
    ("query", "symbol", "role"),
    [
        ("nolock=1", "opener", "f-string part"),
        ("cache=shared", "joined", "concatenation part"),
        ("vfs=unix-none", "formatted", "format template"),
    ],
)
def test_literal_finds_the_fixed_part_of_a_built_string(
    clean: Path, query: str, symbol: str, role: str
) -> None:
    answer = questions.literal(clean, query)
    assert answer["found"]
    row = answer["rows"][0]
    assert (row["symbol"], row["role"], row["path"]) == (symbol, role, STOCK)
    assert f"{STOCK}:{row['line']}" not in answer["mentions"]
    assert re.search(rf"{STOCK}:\d+ {symbol}  {role} \"", answer["text"])
