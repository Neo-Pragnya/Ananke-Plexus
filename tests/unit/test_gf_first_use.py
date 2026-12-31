"""First use of the guard (docs/reference/graph-first.md §3.1): where Ananke is switched on, where it is not, a worktree
with no graph yet, a held file and a worktree without a task, and shell ranges wider than the read limit."""

from __future__ import annotations

import os
import subprocess
import time
from collections.abc import Iterator
from pathlib import Path

import pytest
from typer.testing import CliRunner

from ananke.plexus.board.store import Board
from ananke.plexus.cli.work_cli import check_change, hook_result, work_app
from ananke.plexus.context_enable import enable
from ananke.plexus.guard import clients, core
from ananke.plexus.guard.core import Decision, GuardEvent, decide
from ananke.plexus.guard.settings import load

_HERE = Path(__file__).resolve().parent
_CHECKOUT_ANANKE = (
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


def _checkout_listing() -> list[str]:
    if not _CHECKOUT_ANANKE.is_dir():
        return []
    return sorted(
        # names only: the board there is shared with live hooks of other sessions, so its size and time move
        p.relative_to(_CHECKOUT_ANANKE).as_posix()
        for p in _CHECKOUT_ANANKE.rglob("*")
        if p.relative_to(_CHECKOUT_ANANKE).parts[:1] != ("cache",)
        and not p.name.startswith("board.sqlite-")
    )


@pytest.fixture(autouse=True, scope="module")
def checkout_board_untouched() -> Iterator[None]:
    before = _checkout_listing()
    yield
    assert _checkout_listing() == before, f"{_CHECKOUT_ANANKE} changed during {__name__}"


@pytest.fixture(autouse=True)
def scratch_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    return home


BIG = "".join(f"def f{i}():\n    return {i}\n\n" for i in range(120))  # 360 lines
SMALL = "def tiny():\n    return 1\n"
_ENV = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid", "GIT_COMMITTER_NAME": "t",
        "GIT_COMMITTER_EMAIL": "t@example.invalid"}  # fmt: skip


def _git(cwd: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(cwd), *args],
        check=True,
        capture_output=True,
        text=True,
        env={**os.environ, **_ENV},
    ).stdout


def make_repo(root: Path) -> Path:
    """A plain git repository that never saw Ananke: no ``.ananke/``, no board, no enable state."""
    root.mkdir(parents=True)
    _git(root, "init", "-q", "-b", "main")
    (root / "src").mkdir()
    (root / "src" / "big.py").write_text(BIG, encoding="utf-8")
    (root / "src" / "small.py").write_text(SMALL, encoding="utf-8")
    (root / "README.md").write_text("# x\n" * 400, encoding="utf-8")
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "init")
    return root


def enable_status(root: Path) -> str:
    from ananke.plexus.context_enable import enable_status as status

    return status(root)


def common(root: Path) -> Path:
    return Path(_git(root, "rev-parse", "--path-format=absolute", "--git-common-dir").strip())


def enabled_repo(root: Path) -> Path:
    make_repo(root)
    enable(root, clients=["claude-code"], enforce=True)
    assert not (root / core.NAMES_FILE).exists()
    return root


def ev(root: Path, action: str, **kw: object) -> GuardEvent:
    base: dict[str, object] = {"client": "claude-code", "tool": "Read", "action": action, "cwd": str(root),
                               "session": "s1", "agent": ""}  # fmt: skip
    base.update(kw)
    return GuardEvent(**base)  # type: ignore[arg-type]


def listing(*folders: Path) -> dict[str, tuple[int, int]]:
    out: dict[str, tuple[int, int]] = {}
    for folder in folders:
        for p in folder.rglob("*"):
            info = p.lstat()
            out[str(p)] = (info.st_size, info.st_mtime_ns)
    return out


def counters(root: Path, **where: str) -> dict[str, int]:
    board = Board.open(root, create=False)
    assert board is not None
    with board:
        out: dict[str, int] = {}
        for row in board.counters(**where):
            out[row["event"]] = out.get(row["event"], 0) + row["count"]
        return out


READ_REFUSAL_START = (
    "ananke: src/big.py has 360 lines. Run `ananke context outline src/big.py --project "
)


def build_refusal(name: str) -> str:
    return (
        f"ananke: this worktree has no code graph yet, so {name} may be a symbol. Run `ananke context symbol "
        f"{name}` first: the first time it builds this worktree's graph ({core.BUILD_TIME}) and shows {name}'s "
        f"source; `ananke context callers {name}` then shows who uses it.\n"
        f'If it is plain text, search again (this is asked once), or: ananke context miss "<your question>" '
        f"--target {name}   — then search."
    )


# ── switched on or not ──────────────────────────────────────────────────────────────────────────


def test_a_repository_that_never_saw_ananke_is_left_alone(
    tmp_path: Path, scratch_home: Path
) -> None:
    root = make_repo(tmp_path / "plain")
    before = listing(root, scratch_home)
    events = [
        ev(root, "read", path="src/big.py"),
        ev(root, "ranged_read", path="src/big.py", span=5000),
        ev(root, "search", tool="Grep", pattern="Board"),
        ev(root, "search", tool="Grep", pattern="f1"),
        ev(root, "edit", tool="Edit", path="src/big.py"),
    ]
    for event in events:
        assert decide(event) == Decision(True)
    for command in ("cat src/big.py", "head -5000 src/big.py", "tail -n +1 src/big.py", "rg f1"):
        payload = {"tool_name": "Bash", "tool_input": {"command": command}, "cwd": str(root)}
        assert decide(clients.parse("claude-code", payload)) == Decision(True)
    assert listing(root, scratch_home) == before
    assert not (common(root) / "ananke").exists()
    assert Board.open(root, create=False) is None


def test_enabled_repository_without_a_graph_refuses_the_whole_read(tmp_path: Path) -> None:
    root = enabled_repo(tmp_path / "r")
    got = decide(ev(root, "read", path="src/big.py"))
    assert not got.allow and got.message.startswith(READ_REFUSAL_START)
    assert got.count == "read_refused"
    # ranged reads, small files and other files are as before
    assert decide(ev(root, "ranged_read", path="src/big.py")).allow
    assert decide(ev(root, "read", path="src/small.py")).allow
    assert decide(ev(root, "read", path="README.md")).allow


def test_enabled_repository_without_a_graph_refuses_a_name_search_once_with_the_build_command(
    tmp_path: Path,
) -> None:
    root = enabled_repo(tmp_path / "r")
    got = decide(ev(root, "search", tool="Grep", pattern="Board"))
    assert got == Decision(False, build_refusal("Board"), "search_refused", "Grep", "deny")
    # asked once: the same agent's next searches are allowed, never locked
    assert decide(ev(root, "search", tool="Grep", pattern="Board")).count == "text_search"
    assert decide(ev(root, "search", tool="Grep", pattern="claim")).allow
    # another agent is told once too
    assert not decide(ev(root, "search", tool="Grep", pattern="Board", agent="a1")).allow
    # plain text is never refused
    assert decide(ev(root, "search", tool="Grep", pattern="two words", agent="a2")).allow


def test_a_miss_unlocks_the_name_before_any_graph(tmp_path: Path) -> None:
    root = enabled_repo(tmp_path / "r")
    decide(ev(root, "miss", tool="Bash", target="Board"))
    assert decide(ev(root, "search", tool="Grep", pattern="Board")).count == "search_unlocked"


def test_after_the_build_command_the_normal_rules_apply(tmp_path: Path) -> None:
    from ananke.plexus.context import symbol

    root = enabled_repo(tmp_path / "r")
    assert not decide(ev(root, "search", tool="Grep", pattern="f1")).allow  # told once
    symbol(root, "f1")  # what `ananke context symbol f1` runs
    assert (root / core.NAMES_FILE).is_file()
    got = decide(ev(root, "search", tool="Grep", pattern="f1"))
    assert not got.allow and got.message.startswith("ananke: f1 is a symbol here.")
    assert (
        decide(ev(root, "search", tool="Grep", pattern="nothing_like_this")).count == "text_search"
    )


def test_a_second_worktree_of_an_enabled_repository_is_guarded_from_its_first_call(
    tmp_path: Path,
) -> None:
    main = enabled_repo(tmp_path / "r")
    assert enable_status(main) == "on"
    linked = tmp_path / "agent-wt"
    _git(main, "worktree", "add", "-q", "-b", "agent", str(linked))
    assert not (linked / ".ananke").exists()
    got = decide(ev(linked, "read", path="src/big.py"))
    assert not got.allow and got.message.startswith(READ_REFUSAL_START)
    assert decide(ev(linked, "search", tool="Grep", pattern="Board")) == Decision(
        False, build_refusal("Board"), "search_refused", "Grep", "deny"
    )


def test_enforce_named_in_the_settings_switches_it_on(tmp_path: Path) -> None:
    root = make_repo(tmp_path / "r")
    (root / "pyproject.toml").write_text(
        '[tool.ananke.context]\nenforce = "deny"\n', encoding="utf-8"
    )
    assert not decide(ev(root, "read", path="src/big.py")).allow
    (root / "pyproject.toml").write_text(
        '[tool.ananke.context]\nenforce = "advise"\n', encoding="utf-8"
    )
    got = decide(ev(root, "search", tool="Grep", pattern="Board", agent="x"))
    assert got.allow and got.mode == "advise" and got.count == "search_advised"
    (root / "pyproject.toml").write_text(
        "[tool.ananke.context]\nread_limit = 100\n", encoding="utf-8"
    )
    # a setting other than enforce does not switch it on by itself
    assert core.switched_on(root, load(root)) is None
    assert decide(ev(root, "read", path="src/big.py", session="s9")) == Decision(True)


def test_unreadable_enable_state_is_not_on_and_creates_no_board(tmp_path: Path) -> None:
    root = make_repo(tmp_path / "r")
    folder = common(root) / "ananke"
    folder.mkdir()
    (folder / "enable-main.json").write_text("not json", encoding="utf-8")
    assert enable_status(root) == "unknown"
    assert decide(ev(root, "read", path="src/big.py")) == Decision(True)
    assert Board.open(root, create=False) is None  # nothing created to record it
    # with a board already there, the failure is counted
    Board.open(root, create=True).close()  # type: ignore[union-attr]
    assert decide(ev(root, "read", path="src/big.py")) == Decision(True)
    assert counters(root, event="hook_failure") == {"hook_failure": 1}


def test_disable_switches_it_off_again(tmp_path: Path) -> None:
    from ananke.plexus.context_enable import disable

    root = enabled_repo(tmp_path / "r")
    disable(root)
    assert enable_status(root) == "off"
    assert decide(ev(root, "read", path="src/big.py")) == Decision(True)


# ── a held file, and a worktree without a task ──────────────────────────────────────────────────


def claimed_by_other_worktree(tmp_path: Path, *, lease: float = 3600.0) -> tuple[Path, Path]:
    main = enabled_repo(tmp_path / "r")
    other = tmp_path / "other-wt"
    _git(main, "worktree", "add", "-q", "-b", "other", str(other))
    board = Board.open(main, create=True)
    assert board is not None
    with board:
        assert board.claim(
            "T1", ["src/big.py"], worktree=os.path.realpath(other), lease_seconds=lease
        ).ok
    return main, other


def test_a_held_file_is_refused_to_a_worktree_without_a_task(tmp_path: Path) -> None:
    main, other = claimed_by_other_worktree(tmp_path)
    got = decide(ev(main, "edit", tool="Edit", path="src/big.py"))
    assert not got.allow and got.count == "edit_refused"
    assert got.message.startswith(
        f"ananke: src/big.py is claimed by T1 (worktree {os.path.realpath(other)}, until "
    )
    assert "This worktree has no task." in got.message
    assert "ananke work claim <task-id> --files <file>" in got.message
    assert f"ananke work handover T1 --to {os.path.realpath(main)}" in got.message
    # a free file stays free for a worktree without a task
    assert decide(ev(main, "edit", tool="Edit", path="src/small.py")).allow
    # the holder itself may edit it
    assert decide(ev(other, "edit", tool="Edit", path="src/big.py")).allow


def test_an_expired_lease_is_not_a_claim(tmp_path: Path) -> None:
    main, _ = claimed_by_other_worktree(tmp_path, lease=0.001)
    time.sleep(0.01)
    assert decide(ev(main, "edit", tool="Edit", path="src/big.py")).allow


def test_the_claim_check_does_not_need_the_graph(tmp_path: Path) -> None:
    main, _ = claimed_by_other_worktree(tmp_path)
    assert not (main / core.NAMES_FILE).exists()
    assert not decide(ev(main, "edit", tool="Edit", path="src/big.py")).allow


def test_claims_in_a_repository_that_is_not_switched_on_are_left_to_the_git_hooks(
    tmp_path: Path,
) -> None:
    root = make_repo(tmp_path / "r")
    board = Board.open(root, create=True)
    assert board is not None
    with board:
        board.claim("T1", ["src/big.py"], worktree="/elsewhere")
    assert decide(ev(root, "edit", tool="Edit", path="src/big.py")) == Decision(True)


def test_an_unreadable_board_says_the_claims_could_not_be_checked(tmp_path: Path) -> None:
    root = enabled_repo(tmp_path / "r")
    folder = common(root) / "ananke"
    (folder / "board.sqlite").write_bytes(b"this is not a database" * 100)
    got = decide(ev(root, "edit", tool="Edit", path="src/big.py"))
    assert got.allow
    assert got.message.startswith("ananke: could not check the claims on src/big.py (")
    assert got.message.endswith("); going ahead.")


def test_work_check_refuses_a_held_file_to_a_worktree_without_a_task(tmp_path: Path) -> None:
    main, _ = claimed_by_other_worktree(tmp_path)
    (main / "src" / "big.py").write_text(BIG + "# change\n", encoding="utf-8")
    (main / "src" / "small.py").write_text(SMALL + "# change\n", encoding="utf-8")
    _git(main, "add", "src/big.py", "src/small.py")
    result = check_change(main, staged=True)
    assert not result["ok"] and result["task"] is None
    assert [o["path"] for o in result["outside"]] == ["src/big.py"]  # the free file is not listed
    text = result["text"]
    assert text.startswith(
        "ananke: these staged files are claimed by another task: src/big.py (held by T1 until "
    )
    assert "This worktree has no task." in text and "ananke work handover T1 --to " in text
    ok, hook_text = hook_result(main, "pre-commit")
    assert ok is False and hook_text == text
    plain = CliRunner().invoke(work_app, ["check", "--staged", "--project", str(main)])
    assert plain.exit_code == 1 and "claimed by another task" in plain.output
    hooked = CliRunner().invoke(work_app, ["check", "--hook", "pre-commit", "--project", str(main)])
    assert hooked.exit_code == 1


def test_work_check_lets_free_files_through_without_a_task(tmp_path: Path) -> None:
    main, _ = claimed_by_other_worktree(tmp_path)
    (main / "src" / "small.py").write_text(SMALL + "# change\n", encoding="utf-8")
    _git(main, "add", "src/small.py")
    result = check_change(main, staged=True)
    assert result["ok"] and result["claim"] is False
    assert (
        result["text"]
        == "no claim for this worktree; none of the 1 staged files is claimed by another task"
    )
    assert hook_result(main, "pre-commit") == (True, "")


def test_work_check_with_an_expired_lease_passes(tmp_path: Path) -> None:
    main, _ = claimed_by_other_worktree(tmp_path, lease=0.001)
    time.sleep(0.01)
    (main / "src" / "big.py").write_text(BIG + "# change\n", encoding="utf-8")
    _git(main, "add", "src/big.py")
    assert check_change(main, staged=True)["ok"]


def test_work_check_with_an_unreadable_board_fails_open_in_the_hook_and_says_so(
    tmp_path: Path,
) -> None:
    root = make_repo(tmp_path / "r")
    folder = common(root) / "ananke"
    folder.mkdir()
    (folder / "board.sqlite").write_bytes(b"this is not a database" * 100)
    (root / "src" / "big.py").write_text(BIG + "# change\n", encoding="utf-8")
    _git(root, "add", "src/big.py")
    ok, text = hook_result(root, "pre-commit")
    assert (
        ok is None
        and text.startswith("ananke: could not check the claim (")
        and text.endswith("going ahead")
    )
    plain = CliRunner().invoke(work_app, ["check", "--staged", "--project", str(root)])
    assert plain.exit_code == 2 and "no claim" not in plain.output


def test_no_board_means_no_claims(tmp_path: Path) -> None:
    root = make_repo(tmp_path / "r")
    (root / "src" / "big.py").write_text(BIG + "# change\n", encoding="utf-8")
    _git(root, "add", "src/big.py")
    assert check_change(root, staged=True)["text"] == "no claim for this worktree"
    assert Board.open(root, create=False) is None


# ── shell ranges wider than the read limit ──────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("command", "refused"),
    [
        ("head -5000 src/big.py", True),
        ("head -n 201 src/big.py", True),
        ("tail -n +1 src/big.py", True),
        ("tail +1 src/big.py", True),
        ("head -n -5 src/big.py", True),
        ("cat src/big.py | head -5000", True),
        ("sed -n 1,5000p src/big.py", True),
        ("sed -n '1,$p' src/big.py", True),
        ("head -50 src/big.py", False),
        ("head -n 200 src/big.py", False),
        ("tail -20 src/big.py", False),
        ("tail -n +100 src/big.py", False),
        ("sed -n 1,80p src/big.py", False),
        ("cat src/big.py | head -40", False),
        ("head -5000 README.md", False),
    ],
)
def test_head_and_tail_wider_than_the_limit_are_whole_reads(
    tmp_path: Path, command: str, refused: bool
) -> None:
    root = enabled_repo(tmp_path / "r")
    payload = {
        "tool_name": "Bash",
        "tool_input": {"command": command},
        "cwd": str(root),
        "session_id": "s",
    }
    got = decide(clients.parse("claude-code", payload))
    assert got.allow is not refused
    if refused:
        assert got.message.startswith(READ_REFUSAL_START)
