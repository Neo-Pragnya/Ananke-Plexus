"""The guard's decision order (docs/reference/graph-first.md §3.1): exact refusal texts, unlocks, outlines, claims."""

from __future__ import annotations

import os
import subprocess
from collections.abc import Iterator
from pathlib import Path

import pytest

from ananke.plexus.board.store import Board
from ananke.plexus.guard import core
from ananke.plexus.guard.core import Decision, GuardEvent, decide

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


BIG = "".join(f"def f{i}():\n    return {i}\n\n" for i in range(120))  # 360 lines, 120 functions
SMALL = "def tiny():\n    return 1\n"


def _git(cwd: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-C", str(cwd), *args],
        check=True,
        capture_output=True,
        env={**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid",
             "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.invalid"},
    )  # fmt: skip


def make_repo(
    root: Path, *, names: tuple[str, ...] = ("Board", "claim", "MAX_ITEMS", "f1")
) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    _git(root, "init", "-q", "-b", "main")
    (root / "src").mkdir(exist_ok=True)
    (root / "src" / "big.py").write_text(BIG, encoding="utf-8")
    (root / "src" / "small.py").write_text(SMALL, encoding="utf-8")
    (root / "README.md").write_text("# x\n" * 400, encoding="utf-8")
    if names:
        (root / ".ananke" / "context").mkdir(parents=True, exist_ok=True)
        (root / ".ananke" / "context" / "names.txt").write_text(
            "\n".join(names) + "\n", encoding="utf-8"
        )
    return root


def ev(root: Path, action: str, **kw: object) -> GuardEvent:
    base: dict[str, object] = {"client": "claude-code", "tool": "Read", "action": action, "cwd": str(root),
                               "session": "s1", "agent": ""}  # fmt: skip
    base.update(kw)
    return GuardEvent(**base)  # type: ignore[arg-type]


def counters(root: Path, **where: str) -> dict[str, int]:
    board = Board.open(root, create=False)
    assert board is not None
    with board:
        out: dict[str, int] = {}
        for row in board.counters(**where):
            out[row["event"]] = out.get(row["event"], 0) + row["count"]
        return out


READ_REFUSAL = (
    "ananke: src/big.py has 360 lines. Run `ananke context outline src/big.py --project {root}` first (about {t} tokens instead of "
    "{m}), then read the lines you need with a range: a ranged read is allowed after the outline (lines inside one "
    "function: after `ananke context symbol NAME --project {root}`).\n"
    'If the outline does not help: ananke context miss "<what you need>" --target src/big.py --project {root}   — then read it.'
)
SEARCH_REFUSAL = (
    "ananke: Board is a symbol here. Run `ananke context callers Board` (who uses it) or `ananke context symbol "
    "Board` (its source).\n"
    'If that does not answer: ananke context miss "<your question>" --target Board   — then search.'
)


def test_whole_read_of_a_big_source_file_is_refused_with_the_exact_text(tmp_path: Path) -> None:
    root = make_repo(tmp_path / "r")
    got = decide(ev(root, "read", path="src/big.py"))
    m = (len(BIG) + 3) // 4
    t = core.outline_tokens("src/big.py", BIG)
    assert got == Decision(
        False, READ_REFUSAL.format(t=t, m=m, root=root), "read_refused", "Read", "deny"
    )
    assert 0 < t < m


def test_read_with_an_absolute_path_is_the_same(tmp_path: Path) -> None:
    root = make_repo(tmp_path / "r")
    got = decide(ev(root, "read", path=str(root / "src" / "big.py")))
    assert not got.allow and got.message.startswith("ananke: src/big.py has 360 lines.")


@pytest.mark.parametrize(
    "path", ["src/small.py", "README.md", "src/missing.py", "../outside.py", "/etc/hosts"]
)
def test_small_non_source_missing_or_outside_reads_are_allowed(tmp_path: Path, path: str) -> None:
    root = make_repo(tmp_path / "r")
    assert decide(ev(root, "read", path=path)).allow


def test_ranged_reads_are_always_allowed_and_counted(tmp_path: Path) -> None:
    root = make_repo(tmp_path / "r")
    for _ in range(3):
        assert decide(ev(root, "ranged_read", path="src/big.py")) == Decision(
            True, "", "ranged_read", "Read"
        )
    assert counters(root)["ranged_read"] == 3


def test_outline_marks_the_file_for_this_session_only(tmp_path: Path) -> None:
    root = make_repo(tmp_path / "r")
    graph = decide(ev(root, "graph", tool="Bash", graph_command="outline", path="src/big.py"))
    assert graph == Decision(True, "", "graph_call", "outline")
    assert decide(ev(root, "read", path="src/big.py")) == Decision(
        True, "", "read_after_outline", "Read"
    )
    assert not decide(ev(root, "read", path="src/big.py", session="s2")).allow


def test_outline_of_one_agent_counts_for_that_agent_only(tmp_path: Path) -> None:
    root = make_repo(tmp_path / "r")
    decide(ev(root, "graph", tool="Bash", graph_command="outline", path="src/big.py", agent="a1"))
    assert decide(ev(root, "read", path="src/big.py", agent="a1")).allow
    assert not decide(ev(root, "read", path="src/big.py", agent="a2")).allow
    assert not decide(
        ev(root, "read", path="src/big.py")
    ).allow  # the main agent (no id) did not outline it


def test_outline_through_the_tool_server_marks_too(tmp_path: Path) -> None:
    root = make_repo(tmp_path / "r")
    decide(ev(root, "graph", tool="mcp__ananke__ananke.context.outline", graph_command="outline",
              path="src/big.py"))  # fmt: skip
    assert decide(ev(root, "read", path="src/big.py")).allow


def test_outline_marks_even_before_names_exist(tmp_path: Path) -> None:
    root = make_repo(tmp_path / "r", names=())
    decide(ev(root, "graph", tool="Bash", graph_command="outline", path="src/big.py"))
    (root / ".ananke" / "context").mkdir(parents=True)
    (root / ".ananke" / "context" / "names.txt").write_text("Board\n", encoding="utf-8")
    assert decide(ev(root, "read", path="src/big.py")).allow


def test_symbol_search_is_refused_with_the_exact_text(tmp_path: Path) -> None:
    root = make_repo(tmp_path / "r")
    got = decide(ev(root, "search", tool="Grep", pattern="Board"))
    assert got == Decision(False, SEARCH_REFUSAL, "search_refused", "Grep", "deny")


@pytest.mark.parametrize(
    "pattern", ["def claim", "class Board", "claim(", r"claim\(", r"\bBoard\b", "async def claim"]
)
def test_symbol_search_forms(tmp_path: Path, pattern: str) -> None:
    root = make_repo(tmp_path / "r")
    assert not decide(ev(root, "search", tool="Grep", pattern=pattern)).allow


def test_a_code_name_searched_only_in_documents_is_text(tmp_path: Path) -> None:
    """A folder of notes or a Markdown file holds no code: the name there is text (graph-first.md §3.1)."""
    root = make_repo(tmp_path / "r")
    (root / "docs" / "plan").mkdir(parents=True)
    (root / "docs" / "plan" / "notes.md").write_text("Board moved\n", encoding="utf-8")
    for path in ("docs/plan", "docs", "README.md", str(root / "docs" / "plan")):
        got = decide(ev(root, "search", tool="Grep", pattern="Board", path=path))
        assert got == Decision(True, "", "text_search", "Grep"), path
    shell = decide(
        ev(root, "search", tool="Bash", pattern="Board", path="docs", more_paths=("README.md",))
    )
    assert shell.allow


def test_a_code_name_searched_where_source_may_be_is_still_refused(tmp_path: Path) -> None:
    root = make_repo(tmp_path / "r")
    (root / "docs").mkdir()
    (root / "docs" / "example.py").write_text("Board = 1\n", encoding="utf-8")
    for path, more in (
        ("docs", ()),
        ("src", ()),
        ("src/big.py", ()),
        ("README.md", ("src",)),
        ("gone", ()),
    ):
        got = decide(ev(root, "search", tool="Bash", pattern="Board", path=path, more_paths=more))
        assert not got.allow, (path, more)


def test_a_glob_is_judged_by_the_paths_it_matches(tmp_path: Path) -> None:
    """``grep NAME docs/plan/*.md``: the shell expands the glob, so the guard judges what it matches."""
    root = make_repo(tmp_path / "r")
    (root / "docs" / "plan").mkdir(parents=True)
    (root / "docs" / "plan" / "notes.md").write_text("Board moved\n", encoding="utf-8")
    (root / "docs" / "plan" / "draft.py").write_text("Board = 1\n", encoding="utf-8")
    allowed = decide(ev(root, "search", tool="Bash", pattern="Board", path="docs/plan/*.md"))
    assert allowed == Decision(True, "", "text_search", "Bash")
    for path in ("docs/plan/*", "docs/plan/*.py", "src/*.py", "docs/none*.md", "docs/[p]lan/*"):
        got = decide(ev(root, "search", tool="Bash", pattern="Board", path=path))
        assert not got.allow, path


def test_a_shell_search_passes_every_folder_to_the_guard() -> None:
    from ananke.plexus.guard.shell import classify

    found = classify("grep -rn Board docs/plan README.md src")
    assert (found.path, found.more_paths) == ("docs/plan", ("README.md", "src"))


def test_constant_search_names_the_constant_command(tmp_path: Path) -> None:
    root = make_repo(tmp_path / "r")
    got = decide(ev(root, "search", tool="Grep", pattern="MAX_ITEMS"))
    assert not got.allow
    assert got.message == (
        "ananke: MAX_ITEMS is a constant here. Run `ananke context constant MAX_ITEMS` (where it is defined, its "
        "members and who uses it).\n"
        'If that does not answer: ananke context miss "<your question>" --target MAX_ITEMS   — then search.'
    )


@pytest.mark.parametrize(
    "pattern",
    [
        "timeout",
        "Board claim",
        "'reason'",
        '"Board"',
        "Board.*claim",  # (an alternation of names, Board|claim, is a bare-name search: test_gf_guard_search_names)
        "Boar",
        "board",
        "TODO",
        "",
        None,
    ],
)
def test_plain_text_searches_are_never_refused(tmp_path: Path, pattern: str | None) -> None:
    root = make_repo(tmp_path / "r")
    got = decide(ev(root, "search", tool="Grep", pattern=pattern))
    assert got.allow and got.count == "text_search"


def test_miss_with_target_unlocks_exactly_that_target_for_that_session(tmp_path: Path) -> None:
    root = make_repo(tmp_path / "r")
    assert decide(ev(root, "miss", tool="Bash", target="Board")) == Decision(
        True, "", "miss", "target"
    )
    assert decide(ev(root, "search", tool="Grep", pattern="Board")).count == "search_unlocked"
    assert not decide(
        ev(root, "search", tool="Grep", pattern="claim")
    ).allow  # another name stays guarded
    assert not decide(ev(root, "search", tool="Grep", pattern="Board", session="s2")).allow
    assert not decide(ev(root, "search", tool="Grep", pattern="Board", agent="sub")).allow


def test_miss_with_a_path_target_unlocks_the_read(tmp_path: Path) -> None:
    root = make_repo(tmp_path / "r")
    decide(ev(root, "miss", tool="Bash", target=str(root / "src" / "big.py")))
    assert decide(ev(root, "read", path="src/big.py")).count == "read_unlocked"


def test_miss_without_target_unlocks_this_agents_last_refusal(tmp_path: Path) -> None:
    root = make_repo(tmp_path / "r")
    assert not decide(ev(root, "read", path="src/big.py", agent="a1")).allow
    assert not decide(ev(root, "search", tool="Grep", pattern="Board", agent="a2")).allow
    assert decide(ev(root, "miss", tool="Bash", agent="a1")) == Decision(
        True, "", "miss", "last_refusal"
    )
    assert decide(ev(root, "read", path="src/big.py", agent="a1")).allow
    assert not decide(ev(root, "search", tool="Grep", pattern="Board", agent="a1")).allow
    assert not decide(ev(root, "search", tool="Grep", pattern="Board", agent="a2")).allow


def test_no_names_file_means_allow(tmp_path: Path) -> None:
    root = make_repo(tmp_path / "r", names=())
    assert decide(ev(root, "read", path="src/big.py")).allow
    assert decide(ev(root, "search", tool="Grep", pattern="Board")).allow


def test_not_in_a_git_worktree_means_allow(tmp_path: Path) -> None:
    folder = tmp_path / "plain"
    (folder / ".ananke" / "context").mkdir(parents=True)
    (folder / ".ananke" / "context" / "names.txt").write_text("Board\n", encoding="utf-8")
    (folder / "big.py").write_text(BIG, encoding="utf-8")
    assert decide(ev(folder, "read", path="big.py")) == Decision(True)
    assert not (folder / ".git").exists()


def test_settings_off_advise_limit_suffixes_and_exempt(tmp_path: Path) -> None:
    root = make_repo(tmp_path / "r")
    config = root / ".ananke" / "config.toml"
    config.write_text('[context]\nenforce = "off"\n', encoding="utf-8")
    assert decide(ev(root, "read", path="src/big.py")) == Decision(True)
    config.write_text('[context]\nenforce = "advise"\n', encoding="utf-8")
    got = decide(ev(root, "read", path="src/big.py"))
    assert (
        got.allow
        and got.mode == "advise"
        and got.message.startswith("ananke: src/big.py has 360 lines.")
    )
    assert got.count == "read_advised"
    config.write_text("[context]\nread_limit = 400\n", encoding="utf-8")
    assert decide(ev(root, "read", path="src/big.py")).allow
    config.write_text('[context]\nsource_suffixes = [".rs"]\n', encoding="utf-8")
    assert decide(ev(root, "read", path="src/big.py")).allow
    config.write_text('[context]\nexempt = ["src/b*.py"]\n', encoding="utf-8")
    assert decide(ev(root, "read", path="src/big.py")).allow
    config.write_text("not toml [[[", encoding="utf-8")
    assert not decide(
        ev(root, "read", path="src/big.py")
    ).allow  # unreadable settings: the defaults


def test_settings_from_pyproject(tmp_path: Path) -> None:
    root = make_repo(tmp_path / "r")
    (root / "pyproject.toml").write_text(
        "[tool.ananke.context]\nread_limit = 1000\n", encoding="utf-8"
    )
    assert decide(ev(root, "read", path="src/big.py")).allow


def test_repository_is_found_from_the_target_in_a_linked_worktree_of_another_repo(
    tmp_path: Path,
) -> None:
    session_repo = make_repo(
        tmp_path / "a", names=()
    )  # the session sits here: no names, so it guards nothing
    other = make_repo(tmp_path / "b")
    _git(other, "add", "-A")
    _git(other, "commit", "-q", "-m", "init")
    linked = tmp_path / "b-feature"
    _git(other, "worktree", "add", "-q", str(linked), "-b", "feature")
    (linked / ".ananke" / "context").mkdir(parents=True, exist_ok=True)
    (linked / ".ananke" / "context" / "names.txt").write_text("Board\n", encoding="utf-8")
    target = linked / "src" / "big.py"
    got = decide(ev(session_repo, "read", path=str(target)))
    assert not got.allow
    assert got.message.startswith(
        "ananke: src/big.py has 360 lines. Run `ananke context outline src/big.py --project "
    )
    # outline run from the session's folder against the other worktree marks it there
    decide(ev(session_repo, "graph", tool="Bash", graph_command="outline", path=str(target)))
    assert decide(ev(session_repo, "read", path=str(target))).allow
    # the board is the other repository's shared one, not the session repository's
    assert Board.open(session_repo, create=False) is None
    assert counters(linked).get("read_refused") == 1
    assert counters(other).get("read_refused") == 1  # same common dir


def test_cwd_inside_a_sub_folder_names_the_project_so_the_command_works_from_there(
    tmp_path: Path,
) -> None:
    root = make_repo(tmp_path / "r")
    got = decide(ev(root / "src", "read", path="big.py"))
    project = f" --project {root}"
    assert got.message.startswith(
        f"ananke: src/big.py has 360 lines. Run `ananke context outline src/big.py{project}` first"
    )
    assert got.message.endswith(f"--target src/big.py{project}   — then read it.")


def test_edit_outside_claim(tmp_path: Path) -> None:
    root = make_repo(tmp_path / "r")
    board = Board.open(root)
    assert board is not None
    with board:
        assert board.claim("T1", ["src/small.py"], worktree=os.path.realpath(root)).ok
        assert board.claim("T2", ["src/big.py"], worktree="/elsewhere/w2").ok
        until = board.holder("src/big.py").lease_until  # type: ignore[union-attr]
    hhmm = core.clock_text(until)
    held = decide(ev(root, "edit", tool="Edit", path="src/big.py"))
    assert held == Decision(
        False,
        f"ananke: src/big.py is claimed by T2 (worktree /elsewhere/w2, until {hhmm}). Your task T1 owns: "
        "src/small.py\nAsk the coordinator to hand it over, or plan the change for after T2.",
        "edit_refused",
        "Edit",
    )
    free = decide(ev(root, "edit", tool="Write", path="README.md"))
    assert free.message == (
        "ananke: README.md is not in T1's claim. If it belongs to this task: ananke work claim T1 --add README.md"
        "   — then edit."
    )
    assert decide(ev(root, "edit", tool="Edit", path="src/small.py")) == Decision(
        True, "", "edit", "Edit"
    )


def test_edit_owns_list_is_cut_at_five(tmp_path: Path) -> None:
    root = make_repo(tmp_path / "r")
    board = Board.open(root)
    assert board is not None
    with board:
        board.claim("T1", [f"p{i}.py" for i in range(7)], worktree=os.path.realpath(root))
        board.claim("T2", ["src/big.py"], worktree="/w2")
    got = decide(ev(root, "edit", tool="Edit", path="src/big.py"))
    assert "Your task T1 owns: p0.py, p1.py, p2.py, p3.py, p4.py, ...\n" in got.message


def test_apply_patch_checks_every_file(tmp_path: Path) -> None:
    root = make_repo(tmp_path / "r")
    board = Board.open(root)
    assert board is not None
    with board:
        board.claim("T1", ["src/small.py"], worktree=os.path.realpath(root))
    command = "apply_patch <<'EOF'\n*** Begin Patch\n*** Update File: src/small.py\n*** Update File: README.md\nEOF"
    got = decide(ev(root, "edit", tool="Bash", path="src/small.py", command=command))
    assert not got.allow and got.message.startswith("ananke: README.md is not in T1's claim.")


def test_edit_without_board_or_task_is_allowed(tmp_path: Path) -> None:
    root = make_repo(tmp_path / "r")
    assert decide(ev(root, "edit", tool="Edit", path="src/big.py")).allow


def test_other_is_allowed_and_not_counted(tmp_path: Path) -> None:
    root = make_repo(tmp_path / "r")
    assert decide(ev(root, "other", tool="Bash", command="ls")) == Decision(True)
