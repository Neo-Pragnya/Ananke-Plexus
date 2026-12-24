"""``ananke work claim|release|list|check|handover|plan`` and the ``ananke.work.*`` tools (graph-first.md §2.3, §3.4).

Only scratch repositories under ``tmp_path``. An autouse fixture fails any test that adds or changes an entry under
the checkout's own ``<common git dir>/ananke/`` or ``<common git dir>/hooks/``.
"""

from __future__ import annotations

import json
import multiprocessing
import os
import signal
import sqlite3
import subprocess
import sys
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from ananke.plexus.board.store import Board, common_dir
from ananke.plexus.cli import work_cli
from ananke.plexus.cli.work_cli import work_app

runner = CliRunner()
_CHECKOUT_COMMON = common_dir(Path(__file__).resolve().parent)


def _checkout_snapshot() -> list[tuple[str, int, int]]:
    if _CHECKOUT_COMMON is None:
        return []
    found: list[tuple[str, int, int]] = []
    for sub in ("hooks", "ananke"):
        base = _CHECKOUT_COMMON / sub
        if not base.is_dir():
            continue
        for path in base.rglob("*"):
            rel = path.relative_to(_CHECKOUT_COMMON).as_posix()
            if rel.startswith("ananke/cache/"):
                continue  # the shared parse cache: any concurrent graph read may extend it
            if rel.startswith(
                "ananke/"
            ):  # the board: live hooks of other sessions write it, so names only
                if not path.name.startswith("board.sqlite-"):
                    found.append((rel, 0, 0))
                continue
            info = path.lstat()
            found.append((rel, info.st_size, info.st_mtime_ns))
    return sorted(found)


@pytest.fixture(autouse=True)
def checkout_untouched() -> Iterator[None]:
    before = _checkout_snapshot()
    yield
    assert _checkout_snapshot() == before, "a test wrote into the checkout's own git folder"


@pytest.fixture(autouse=True)
def hermetic_git(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    config = tmp_path / "global.gitconfig"
    config.write_text("[init]\n\tdefaultBranch = main\n", encoding="utf-8")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(config))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    for name in ("GIT_DIR", "GIT_COMMON_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE"):
        monkeypatch.delenv(name, raising=False)
    for who in ("AUTHOR", "COMMITTER"):
        monkeypatch.setenv(f"GIT_{who}_NAME", "Test")
        monkeypatch.setenv(f"GIT_{who}_EMAIL", "test@example.invalid")


def _git(cwd: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(
        ["git", "-C", str(cwd), *args],
        capture_output=True,
        check=check,
        timeout=60,
    )


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "main"
    (root / "src").mkdir(parents=True)
    _git(root, "init", "-q")
    for name in ("src/a.py", "src/b.py", "README.md"):
        (root / name).write_text(f"# {name}\n", encoding="utf-8")
    _git(root, "add", "src/a.py", "src/b.py", "README.md")
    _git(root, "commit", "-q", "-m", "init")
    return root


@pytest.fixture
def linked(repo: Path, tmp_path: Path) -> Path:
    where = tmp_path / "side"
    _git(repo, "worktree", "add", "-q", "-b", "side", str(where))
    return where


def _run(*args: str) -> Any:
    return runner.invoke(work_app, list(args))


def _real(path: Path) -> str:
    return os.path.realpath(path)


# ── claim ───────────────────────────────────────────────────────────────────────────────────────


def test_claim_binds_the_task_to_this_worktree_and_lists_it(repo: Path) -> None:
    done = _run("claim", "T1", "--files", "src/a.py", "--project", str(repo))
    assert done.exit_code == 0, done.output
    assert "T1" in done.output and "src/a.py" in done.output
    listed = _run("list", "--json", "--project", str(repo))
    data = json.loads(listed.output)
    (task,) = data["tasks"]
    assert task["task_id"] == "T1" and task["worktree"] == _real(repo)
    assert [c["path"] for c in task["claims"]] == ["src/a.py"]


def test_a_held_file_refuses_the_whole_claim_and_names_the_holder(repo: Path, linked: Path) -> None:
    assert _run("claim", "T1", "--files", "src/a.py", "--project", str(repo)).exit_code == 0
    done = _run(
        "claim", "T2", "--files", "src/b.py", "--files", "src/a.py", "--project", str(linked)
    )
    assert done.exit_code == 1
    assert f"src/a.py is claimed by T1 (worktree {_real(repo)}, until " in done.output
    board = Board.open(repo)
    assert board is not None
    with board:
        assert [(c.path, c.task_id) for c in board.claims()] == [("src/a.py", "T1")]


def test_paths_are_stored_relative_to_the_repository(repo: Path) -> None:
    done = _run("claim", "T1", "--files", str(repo / "src" / "a.py"), "--project", str(repo))
    assert done.exit_code == 0, done.output
    board = Board.open(repo)
    assert board is not None
    with board:
        assert [c.path for c in board.claims()] == ["src/a.py"]


@pytest.mark.parametrize("given", ["../outside.py", "src/../../outside.py", "/etc/hosts"])
def test_a_claim_outside_the_repository_is_refused(repo: Path, given: str) -> None:
    done = _run("claim", "T1", "--files", "src/a.py", "--files", given, "--project", str(repo))
    assert done.exit_code == 2
    assert "PATH_ESCAPE" in done.output
    assert Board.open(repo, create=False) is None or not _claims(repo)


def test_a_claim_through_a_link_out_of_the_repository_is_refused(
    repo: Path, tmp_path: Path
) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    (repo / "out").symlink_to(outside, target_is_directory=True)
    done = _run("claim", "T1", "--files", "out/x.py", "--project", str(repo))
    assert done.exit_code == 2 and "PATH_ESCAPE" in done.output


def test_an_expired_lease_is_free(repo: Path, linked: Path) -> None:
    board = Board.open(repo)
    assert board is not None
    with board:
        old = time.time() - 10_000
        assert board.claim("T1", ["src/a.py"], worktree=_real(repo), lease_seconds=5, now=old).ok
    done = _run("claim", "T2", "--files", "src/a.py", "--project", str(linked))
    assert done.exit_code == 0, done.output
    assert [(c.path, c.task_id) for c in _claims(repo)] == [("src/a.py", "T2")]


def test_add_extends_and_lease_is_parsed(repo: Path) -> None:
    assert (
        _run(
            "claim", "T1", "--files", "src/a.py", "--lease", "30m", "--project", str(repo)
        ).exit_code
        == 0
    )
    assert _run("claim", "T1", "--add", "src/b.py", "--project", str(repo)).exit_code == 0
    claims = _claims(repo)
    assert [c.path for c in claims] == ["src/a.py", "src/b.py"]
    assert claims[0].lease_until - time.time() < 31 * 60
    assert (
        _run("claim", "T1", "--lease", "soon", "--add", "x", "--project", str(repo)).exit_code == 2
    )


def test_one_worktree_holds_one_live_task(repo: Path) -> None:
    assert _run("claim", "T1", "--files", "src/a.py", "--project", str(repo)).exit_code == 0
    done = _run("claim", "T2", "--files", "src/b.py", "--project", str(repo))
    assert done.exit_code == 1
    assert "already has task T1" in done.output


def test_claim_needs_files(repo: Path) -> None:
    assert _run("claim", "T1", "--project", str(repo)).exit_code == 2


@pytest.mark.parametrize("task", ["", "two words", "new\nline", "x" * 200])
def test_a_task_id_must_be_one_short_printable_word(repo: Path, task: str) -> None:
    assert _run("claim", task, "--files", "src/a.py", "--project", str(repo)).exit_code == 2


def test_another_repository_is_not_a_worktree_to_bind(repo: Path, tmp_path: Path) -> None:
    other = tmp_path / "other"
    other.mkdir()
    _git(other, "init", "-q")
    done = _run(
        "claim", "T1", "--files", "src/a.py", "--worktree", str(other), "--project", str(repo)
    )
    assert done.exit_code == 2


def _claims(root: Path) -> list[Any]:
    board = Board.open(root, create=False)
    if board is None:
        return []
    with board:
        return board.claims()


# ── release, handover ───────────────────────────────────────────────────────────────────────────


def test_release_frees_some_or_all(repo: Path) -> None:
    _run("claim", "T1", "--files", "src/a.py", "--files", "src/b.py", "--project", str(repo))
    done = _run("release", "T1", "--files", "src/a.py", "--project", str(repo))
    assert done.exit_code == 0 and "1" in done.output
    assert [c.path for c in _claims(repo)] == ["src/b.py"]
    assert _run("release", "T1", "--project", str(repo)).exit_code == 0
    assert _claims(repo) == []


def test_handover_moves_the_task_and_its_claims(repo: Path, linked: Path) -> None:
    _run("claim", "T1", "--files", "src/a.py", "--files", "src/b.py", "--project", str(repo))
    done = _run("handover", "T1", "--to", str(linked), "--project", str(repo))
    assert done.exit_code == 0, done.output
    assert {c.worktree for c in _claims(repo)} == {_real(linked)}
    assert "no claim for this worktree" in _run("check", "--project", str(repo)).output
    assert _run("handover", "T9", "--to", str(linked), "--project", str(repo)).exit_code == 2


def _handover_forever(root: str, a: str, b: str) -> None:
    from ananke.plexus.cli.work_cli import handover_task

    flip = False
    while True:
        handover_task(Path(root), "T1", Path(b if flip else a))
        flip = not flip


def test_handover_killed_midway_is_before_or_after_never_half(repo: Path, linked: Path) -> None:
    files = [f"src/f{i}.py" for i in range(40)]
    assert (
        _run(
            "claim", "T1", *[arg for f in files for arg in ("--files", f)], "--project", str(repo)
        ).exit_code
        == 0
    )
    ctx = multiprocessing.get_context("spawn")
    for round_ in range(12):
        proc = ctx.Process(target=_handover_forever, args=(str(repo), _real(repo), _real(linked)))
        proc.start()
        time.sleep(0.6 + 0.037 * round_)
        assert proc.pid is not None
        os.kill(proc.pid, signal.SIGKILL)
        proc.join(10)
        board = Board.open(repo)
        assert board is not None
        with board:
            assert board._conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
            task = board.task("T1")
            assert task is not None and task["worktree"] in {_real(repo), _real(linked)}
            claims = board.claims()
            assert sorted(c.path for c in claims) == sorted(files)
            assert {c.worktree for c in claims} == {task["worktree"]}


# ── two processes racing ────────────────────────────────────────────────────────────────────────


def _racer(root: str, task: str, rounds: int, barrier: Any, out: Any) -> None:
    from ananke.plexus.cli.work_cli import claim_files

    wins = []
    for n in range(rounds):
        barrier.wait(30)
        result = claim_files(Path(root), task, [f"race/{n}.py"], worktree=None)
        wins.append(bool(result["ok"]))
    out.put((task, wins))


def test_two_processes_racing_for_one_file_200_rounds_never_double_grant(
    repo: Path, linked: Path
) -> None:
    Board.open(repo).close()  # type: ignore[union-attr]
    rounds = 200
    ctx = multiprocessing.get_context("spawn")
    barrier, out = ctx.Barrier(2), ctx.Queue()
    procs = [
        ctx.Process(target=_racer, args=(str(repo), "T1", rounds, barrier, out)),
        ctx.Process(target=_racer, args=(str(linked), "T2", rounds, barrier, out)),
    ]
    for proc in procs:
        proc.start()
    results = dict(out.get(timeout=240) for _ in procs)
    for proc in procs:
        proc.join(30)
        assert proc.exitcode == 0
    doubles = sum(1 for a, b in zip(results["T1"], results["T2"], strict=True) if a and b)
    nones = sum(1 for a, b in zip(results["T1"], results["T2"], strict=True) if not a and not b)
    assert (doubles, nones) == (0, 0)
    holders = {c.path: c.task_id for c in _claims(repo)}
    assert len(holders) == rounds
    for n in range(rounds):
        winner = "T1" if results["T1"][n] else "T2"
        assert holders[f"race/{n}.py"] == winner


# ── check ───────────────────────────────────────────────────────────────────────────────────────


def test_check_without_a_board_or_task_passes(repo: Path) -> None:
    done = _run("check", "--staged", "--project", str(repo))
    assert done.exit_code == 0
    assert "no claim for this worktree" in done.output
    assert not (common_dir(repo) / "ananke").exists()  # type: ignore[operator]


def test_check_staged_lists_every_unclaimed_file_and_exits_1(repo: Path, linked: Path) -> None:
    _run("claim", "T1", "--files", "src/a.py", "--project", str(linked))
    _run("claim", "T2", "--files", "src/b.py", "--project", str(repo))
    for name in ("src/a.py", "src/b.py", "new.py"):
        (linked / name).write_text("changed = 1\n", encoding="utf-8")
    _git(linked, "add", "src/a.py", "src/b.py", "new.py")
    done = _run("check", "--staged", "--project", str(linked))
    assert done.exit_code == 1
    assert (
        "ananke: these staged files are outside T1's claim: new.py (free), src/b.py (held by T2). "
        "Claim them (ananke work claim T1 --add new.py) or unstage them." in done.output
    )
    data = json.loads(_run("check", "--staged", "--json", "--project", str(linked)).output)
    assert data["task"] == "T1"
    assert {(o["path"], o["holder"]) for o in data["outside"]} == {
        ("new.py", None),
        ("src/b.py", "T2"),
    }


def test_check_staged_passes_inside_the_claim(repo: Path) -> None:
    _run("claim", "T1", "--files", "src/a.py", "--project", str(repo))
    (repo / "src/a.py").write_text("x = 2\n", encoding="utf-8")
    (repo / "src/b.py").write_text("x = 2\n", encoding="utf-8")  # changed, not staged
    _git(repo, "add", "src/a.py")
    done = _run("check", "--staged", "--project", str(repo))
    assert done.exit_code == 0, done.output
    assert _run("check", "--project", str(repo)).exit_code == 1  # default: every uncommitted change


def test_check_a_rename_counts_both_sides(repo: Path) -> None:
    _run("claim", "T1", "--files", "src/c.py", "--project", str(repo))
    _git(repo, "mv", "src/a.py", "src/c.py")
    data = json.loads(_run("check", "--staged", "--json", "--project", str(repo)).output)
    assert [o["path"] for o in data["outside"]] == ["src/a.py"]


def test_check_base_covers_the_branch_and_uncommitted(repo: Path, linked: Path) -> None:
    _run("claim", "T1", "--files", "src/a.py", "--project", str(linked))
    (linked / "src/b.py").write_text("y = 1\n", encoding="utf-8")
    _git(linked, "commit", "-q", "-am", "b")
    (linked / "README.md").write_text("changed\n", encoding="utf-8")
    data = json.loads(_run("check", "--base", "main", "--json", "--project", str(linked)).output)
    assert sorted(o["path"] for o in data["outside"]) == ["README.md", "src/b.py"]
    assert _run("check", "--base", "no-such-ref", "--project", str(linked)).exit_code == 2


def test_check_names_with_spaces_and_newlines_come_through_whole(repo: Path) -> None:
    _run("claim", "T1", "--files", "with space.py", "--project", str(repo))
    for name in ("with space.py", "line\nbreak.py", "semi;colon $(x).py"):
        (repo / name).write_text("z = 1\n", encoding="utf-8")
        _git(repo, "add", "--", name)
    data = json.loads(_run("check", "--staged", "--json", "--project", str(repo)).output)
    assert sorted(o["path"] for o in data["outside"]) == ["line\nbreak.py", "semi;colon $(x).py"]
    text = _run("check", "--staged", "--project", str(repo)).output
    assert "line\nbreak.py" not in text  # shown escaped: a name never forges a line of output
    assert '"line\\nbreak.py"' in text


def test_check_non_utf8_names(repo: Path) -> None:
    raw = b"caf\xe9.py"
    try:
        with open(os.path.join(os.fsencode(repo), raw), "wb") as fh:
            fh.write(b"x = 1\n")
    except OSError:
        pytest.skip("this file system refuses names that are not UTF-8")
    _run("claim", "T1", "--files", "src/a.py", "--project", str(repo))
    subprocess.run(
        [b"git", b"-C", os.fsencode(repo), b"add", b"--", raw],
        check=True,
        capture_output=True,
    )
    done = _run("check", "--staged", "--project", str(repo))
    assert done.exit_code == 1
    assert "caf\\xe9.py" in done.output


def test_nul_split_keeps_raw_bytes() -> None:
    names = work_cli._split_z(b"a b.py\0line\nx.py\0caf\xe9.py\0")
    assert names == ["a b.py", "line\nx.py", os.fsdecode(b"caf\xe9.py")]
    assert work_cli._show(os.fsdecode(b"caf\xe9.py")) == '"caf\\xe9.py"'


@pytest.mark.parametrize("bad", ["../escape.py", "/etc/passwd", "a/../../x.py"])
def test_check_refuses_a_staged_path_that_leaves_the_repository(
    repo: Path, monkeypatch: pytest.MonkeyPatch, bad: str
) -> None:
    _run("claim", "T1", "--files", "src/a.py", "--project", str(repo))
    monkeypatch.setattr(work_cli, "_staged", lambda root: ["src/a.py", bad])
    done = _run("check", "--staged", "--json", "--project", str(repo))
    assert done.exit_code == 1
    data = json.loads(done.output)
    assert [(o["path"], o["reason"]) for o in data["outside"]] == [(bad, "leaves the repository")]


def test_check_refuses_a_staged_path_through_a_link(repo: Path, tmp_path: Path) -> None:
    _run("claim", "T1", "--files", "d/x.py", "--project", str(repo))
    (repo / "d").mkdir()
    (repo / "d" / "x.py").write_text("x = 1\n", encoding="utf-8")
    _git(repo, "add", "d/x.py")
    outside = tmp_path / "outside"
    outside.mkdir()
    (repo / "d" / "x.py").rename(outside / "x.py")
    (repo / "d").rmdir()
    (repo / "d").symlink_to(outside, target_is_directory=True)
    data = json.loads(_run("check", "--staged", "--json", "--project", str(repo)).output)
    assert [(o["path"], o["reason"]) for o in data["outside"]] == [
        ("d/x.py", "leaves the repository")
    ]


def test_hook_mode_fails_open_on_its_own_errors(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _run("claim", "T1", "--files", "src/a.py", "--project", str(repo))

    def broken(root: Path) -> list[str]:
        raise RuntimeError("disk on fire")

    monkeypatch.setattr(work_cli, "_staged", broken)
    done = _run("check", "--hook", "pre-commit", "--project", str(repo))
    assert done.exit_code == 0
    assert "could not check" in done.output


def test_hook_mode_fails_closed_on_a_finding(repo: Path) -> None:
    _run("claim", "T1", "--files", "src/a.py", "--project", str(repo))
    (repo / "src/b.py").write_text("q = 1\n", encoding="utf-8")
    _git(repo, "add", "src/b.py")
    assert _run("check", "--hook", "pre-commit", "--project", str(repo)).exit_code == 1


# ── plan ────────────────────────────────────────────────────────────────────────────────────────


def _tasks_file(tmp_path: Path, tasks: list[dict[str, Any]], name: str = "tasks.json") -> Path:
    path = tmp_path / name
    path.write_text(json.dumps({"tasks": tasks}), encoding="utf-8")
    return path


def test_plan_prints_waves_and_writes_the_board(repo: Path, tmp_path: Path) -> None:
    tasks = _tasks_file(
        tmp_path,
        [
            {"id": "T1", "seeds": ["src/a.py"], "edits": ["src/a.py"]},
            {"id": "T2", "seeds": ["src/b.py"], "edits": ["src/b.py"]},
        ],
    )
    # both files changed in one commit: history alone would tie them, so it is left out here
    done = _run("plan", str(tasks), "--json", "--write", "--w-hist", "0", "--project", str(repo))
    assert done.exit_code == 0, done.output
    data = json.loads(done.output)
    assert data["waves"] == [["T1", "T2"]]
    board = Board.open(repo)
    assert board is not None
    with board:
        assert {t["task_id"]: t["state"] for t in board.tasks()} == {
            "T1": "planned",
            "T2": "planned",
        }
    claimed = _run("claim", "T1", "--from-plan", "--project", str(repo))
    assert claimed.exit_code == 0, claimed.output
    assert [c.path for c in _claims(repo)] == ["src/a.py"]
    text = _run("plan", str(tasks), "--w-hist", "0", "--project", str(repo)).output
    assert "wave 1: T1, T2" in text


def test_plan_exits_1_when_declared_edits_collide(repo: Path, tmp_path: Path) -> None:
    tasks = _tasks_file(
        tmp_path,
        [{"id": "T1", "edits": ["src/a.py"]}, {"id": "T2", "edits": ["src/a.py"]}],
    )
    done = _run("plan", str(tasks), "--json", "--project", str(repo))
    assert done.exit_code == 1
    data = json.loads(done.output)
    assert data["conflicts"] == [{"a": "T1", "b": "T2", "files": ["src/a.py"], "declared": True}]


def test_plan_bad_input_exits_2(repo: Path, tmp_path: Path) -> None:
    bad = tmp_path / "bad.json"
    bad.write_text("{not json", encoding="utf-8")
    assert _run("plan", str(bad), "--project", str(repo)).exit_code == 2
    assert _run("plan", str(tmp_path / "missing.json"), "--project", str(repo)).exit_code == 2


# ── tools ───────────────────────────────────────────────────────────────────────────────────────


def test_work_tools_round_trip(repo: Path, linked: Path) -> None:
    from ananke.plexus.planner import work_tool

    claimed = work_tool(repo, "claim", {"task": "T1", "files": ["src/a.py"]})
    assert claimed["ok"] is True
    refused = work_tool(linked, "claim", {"task": "T2", "files": ["src/a.py"]})
    assert refused["ok"] is False and "claimed by T1" in str(refused["summary"])
    listed = work_tool(repo, "list", {})
    assert listed["ok"] and listed["details"]["tasks"][0]["task_id"] == "T1"  # type: ignore[index]
    (repo / "src/b.py").write_text("b = 2\n", encoding="utf-8")
    _git(repo, "add", "src/b.py")
    checked = work_tool(repo, "check", {"staged": True})
    assert checked["ok"] is False and "src/b.py" in str(checked["summary"])
    moved = work_tool(repo, "handover", {"task": "T1", "to": str(linked)})
    assert moved["ok"] is True
    released = work_tool(repo, "release", {"task": "T1"})
    assert released["ok"] is True and _claims(repo) == []
    escaped = work_tool(repo, "claim", {"task": "T3", "files": ["../x.py"]})
    assert escaped["ok"] is False and "PATH_ESCAPE" in str(escaped["summary"])
    unknown = work_tool(repo, "nonsense", {})
    assert unknown["ok"] is False


def test_plan_tool_takes_json_text_or_a_file_inside_the_project(repo: Path, tmp_path: Path) -> None:
    from ananke.plexus.planner import work_tool

    text = json.dumps({"tasks": [{"id": "T1", "edits": ["src/a.py"]}]})
    done = work_tool(repo, "plan", {"tasks": text})
    assert done["ok"] is True and done["details"]["waves"] == [["T1"]]  # type: ignore[index]
    (repo / "tasks.json").write_text(text, encoding="utf-8")
    assert work_tool(repo, "plan", {"tasks": "tasks.json"})["ok"] is True
    outside = _tasks_file(tmp_path, [{"id": "T1"}], "outside.json")
    refused = work_tool(repo, "plan", {"tasks": str(outside)})
    assert refused["ok"] is False and "PATH_ESCAPE" in str(refused["summary"])
    board = Board.open(repo, create=False)
    assert board is None  # the read-only tool never writes the board


def test_legacy_protocol_lists_work_tools_with_least_privilege() -> None:
    from ananke.plexus.mcp.auth import DEFAULT_PERMISSION_MAP
    from ananke.plexus.mcp.tools import GRAPH_FIRST_MUTATION_TOOLS, GRAPH_FIRST_READ_ONLY_TOOLS

    assert DEFAULT_PERMISSION_MAP.read_only_tools >= GRAPH_FIRST_READ_ONLY_TOOLS
    assert DEFAULT_PERMISSION_MAP.mutation_tools >= GRAPH_FIRST_MUTATION_TOOLS
    assert not GRAPH_FIRST_MUTATION_TOOLS & DEFAULT_PERMISSION_MAP.read_only_tools
    for tool in GRAPH_FIRST_MUTATION_TOOLS:
        assert DEFAULT_PERMISSION_MAP.can_call(tool) == (False, "mutation_tool_blocked")
        assert DEFAULT_PERMISSION_MAP.can_call(tool, allow_mutations=True) == (True, "allowed")
    assert DEFAULT_PERMISSION_MAP.can_call("ananke.work.check") == (True, "allowed")


def test_board_file_is_sqlite_after_claim(repo: Path) -> None:
    _run("claim", "T1", "--files", "src/a.py", "--project", str(repo))
    path = common_dir(repo) / "ananke" / "board.sqlite"  # type: ignore[operator]
    with sqlite3.connect(path) as conn:
        assert conn.execute("SELECT COUNT(*) FROM claims").fetchone()[0] == 1


def test_cli_entry_in_a_subprocess(repo: Path) -> None:
    done = subprocess.run(
        [sys.executable, "-m", "ananke.plexus.cli.work_cli", "check", "--project", str(repo)],
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )
    assert done.returncode == 0, done.stderr
    assert "no claim for this worktree" in done.stdout
