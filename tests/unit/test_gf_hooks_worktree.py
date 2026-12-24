"""Git hooks installed where git reads them, and the claim check they run (docs/reference/graph-first.md §3.3).

Every repository here is a scratch repository under ``tmp_path``; git runs with a private global configuration, so
the machine's own settings (a global ``core.hooksPath``, signing, templates) never leak in. An autouse fixture fails
any test that adds or changes an entry under the checkout's own ``<common git dir>/hooks/`` or
``<common git dir>/ananke/``.
"""

from __future__ import annotations

import os
import stat
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path

import pytest

from ananke.plexus.board.store import Board, common_dir
from ananke.plexus.hooks import manager
from ananke.plexus.hooks.manager import (
    claim_check_enabled,
    hooks_dir,
    install_claim_hooks,
    install_hook,
    uninstall_claim_hooks,
    uninstall_hook,
)
from ananke.plexus.hooks.stages import run_stage

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="POSIX hook scripts")

_CHECKOUT_COMMON = common_dir(Path(__file__).resolve().parent)


def _checkout_snapshot() -> list[tuple[str, int, int]]:
    """Entries under the checkout's own hooks folder and ``ananke/`` folder (the shared parse cache, which any
    concurrent graph read in any worktree may extend, is compared by its top entry only)."""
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
                continue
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
def hermetic_git(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    config = tmp_path / "global.gitconfig"
    config.write_text("[init]\n\tdefaultBranch = main\n", encoding="utf-8")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(config))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    for name in ("GIT_DIR", "GIT_COMMON_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("GIT_AUTHOR_NAME", "Test")
    monkeypatch.setenv("GIT_AUTHOR_EMAIL", "test@example.invalid")
    monkeypatch.setenv("GIT_COMMITTER_NAME", "Test")
    monkeypatch.setenv("GIT_COMMITTER_EMAIL", "test@example.invalid")
    # the installed hooks call `ananke`: the one of the interpreter running the tests
    bindir = str(Path(sys.executable).parent)
    monkeypatch.setenv("PATH", bindir + os.pathsep + os.environ.get("PATH", ""))
    return config


def _git(cwd: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-C", str(cwd), *args],
        capture_output=True,
        text=True,
        check=check,
        timeout=60,
    )


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "main"
    root.mkdir()
    _git(root, "init", "-q")
    (root / "a.py").write_text("A = 1\n", encoding="utf-8")
    (root / "b.py").write_text("B = 1\n", encoding="utf-8")
    _git(root, "add", "a.py", "b.py")
    _git(root, "commit", "-q", "-m", "init")
    return root


@pytest.fixture
def linked(repo: Path, tmp_path: Path) -> Path:
    where = tmp_path / "linked wt"
    _git(repo, "worktree", "add", "-q", "-b", "side", str(where))
    return where


def _common(root: Path) -> Path:
    found = common_dir(root)
    assert found is not None
    return found


def _bind(root: Path, task: str, paths: list[str]) -> None:
    board = Board.open(root)
    assert board is not None
    with board:
        assert board.claim(task, paths, worktree=os.path.realpath(root)).ok


def _commit(root: Path, name: str, text: str = "x = 1\n") -> subprocess.CompletedProcess[str]:
    (root / name).parent.mkdir(parents=True, exist_ok=True)
    (root / name).write_text(text, encoding="utf-8")
    _git(root, "add", "--", name)
    return _git(root, "commit", "-q", "-m", f"change {name}", check=False)


# ── where hooks go ──────────────────────────────────────────────────────────────────────────────


def test_hooks_dir_of_a_linked_worktree_is_the_common_one(repo: Path, linked: Path) -> None:
    where, problem = hooks_dir(linked)
    assert problem == ""
    assert where == _common(repo) / "hooks"
    reported = _git(linked, "rev-parse", "--path-format=absolute", "--git-path", "hooks").stdout
    assert where == Path(reported.strip())


def test_install_hook_from_a_linked_worktree_writes_where_git_reads(
    repo: Path, linked: Path
) -> None:
    status = install_hook(linked, "pre-commit")
    assert status.installed
    assert Path(status.path) == _common(repo) / "hooks" / "pre-commit"
    private = _common(repo) / "worktrees"
    assert not any(p.name == "pre-commit" for p in private.rglob("*"))


def test_claim_hooks_installed_from_a_linked_worktree_fire_on_commit(
    repo: Path, linked: Path
) -> None:
    result = install_claim_hooks(linked)
    assert result["skipped"] == []
    _bind(linked, "T1", ["a.py"])
    refused = _commit(linked, "b.py", "B = 2\n")
    assert refused.returncode != 0
    assert "outside T1's claim: b.py (free)" in refused.stderr
    _git(linked, "reset", "-q")
    allowed = _commit(linked, "a.py", "A = 2\n")
    assert allowed.returncode == 0, allowed.stderr
    # the main worktree has no task: its commits pass
    assert _commit(repo, "c.py").returncode == 0


def test_local_core_hooks_path_is_honoured(repo: Path, linked: Path) -> None:
    _git(repo, "config", "core.hooksPath", ".githooks")
    where, problem = hooks_dir(linked)
    assert problem == ""
    assert where == Path(os.path.realpath(linked)) / ".githooks"
    install_claim_hooks(linked)
    assert (linked / ".githooks" / "pre-commit").is_file()
    assert not (_common(repo) / "hooks" / "pre-commit").exists()
    _bind(linked, "T1", ["a.py"])
    assert _commit(linked, "b.py").returncode != 0


def test_a_global_core_hooks_path_is_not_written(
    repo: Path, hermetic_git: Path, tmp_path: Path
) -> None:
    shared = tmp_path / "everyone-hooks"
    shared.mkdir()
    with hermetic_git.open("a", encoding="utf-8") as fh:
        fh.write(f"[core]\n\thooksPath = {shared}\n")
    where, problem = hooks_dir(repo)
    assert where is None
    assert "core.hooksPath" in problem and "global" in problem
    assert not install_hook(repo, "pre-commit").installed
    result = install_claim_hooks(repo)
    assert result["changes"] == []
    assert any("core.hooksPath" in line for line in result["skipped"])
    assert list(shared.iterdir()) == []
    assert not (_common(repo) / "hooks" / "pre-commit").exists()


# ── never over someone else's hook ──────────────────────────────────────────────────────────────


def _foreign(repo: Path, stage: str = "pre-commit") -> tuple[Path, bytes, int]:
    hook = _common(repo) / "hooks" / stage
    hook.parent.mkdir(exist_ok=True)
    data = b'#!/bin/sh\n# theirs\ntouch "$(git rev-parse --show-toplevel)/.foreign-ran"\n'
    hook.write_bytes(data)
    hook.chmod(0o750)
    return hook, data, stat.S_IMODE(hook.stat().st_mode)


def test_an_existing_hook_is_chained_and_put_back_byte_for_byte(repo: Path, linked: Path) -> None:
    hook, data, mode = _foreign(repo)
    result = install_claim_hooks(linked)
    assert any("pre-commit" in line and "chained" in line for line in result["changes"])
    _bind(linked, "T1", ["a.py"])
    assert _commit(linked, "a.py", "A = 3\n").returncode == 0
    assert (linked / ".foreign-ran").exists()  # their hook still runs, first
    undone = uninstall_claim_hooks(linked)
    assert undone["skipped"] == []
    assert hook.read_bytes() == data
    assert stat.S_IMODE(hook.stat().st_mode) == mode
    assert not (hook.parent / "pre-commit.ananke-backup").exists()
    assert not (hook.parent / "pre-push").exists()
    assert not claim_check_enabled(linked, "pre-commit")


def test_the_foreign_hook_failing_still_stops_the_commit(repo: Path) -> None:
    hook = _common(repo) / "hooks" / "pre-commit"
    hook.write_text("#!/bin/sh\necho theirs-refused >&2\nexit 3\n", encoding="utf-8")
    hook.chmod(0o755)
    install_claim_hooks(repo)
    done = _commit(repo, "c.py")
    assert done.returncode != 0 and "theirs-refused" in done.stderr


def test_a_stale_backup_makes_the_install_refuse(repo: Path) -> None:
    hook, data, _ = _foreign(repo)
    backup = hook.parent / "pre-commit.ananke-backup"
    backup.write_bytes(b"#!/bin/sh\nexit 0\n")
    result = install_claim_hooks(repo)
    assert any("pre-commit" in line and "backup" in line for line in result["skipped"])
    assert hook.read_bytes() == data
    assert backup.read_bytes() == b"#!/bin/sh\nexit 0\n"
    assert not install_hook(repo, "pre-commit", chain=True).installed
    assert hook.read_bytes() == data


def test_a_linked_hooks_folder_is_not_written_through(repo: Path, tmp_path: Path) -> None:
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    hooks = _common(repo) / "hooks"
    for child in hooks.iterdir():
        child.unlink()
    hooks.rmdir()
    hooks.symlink_to(elsewhere, target_is_directory=True)
    assert not install_hook(repo, "pre-commit").installed
    result = install_claim_hooks(repo)
    assert result["changes"] == [] and result["skipped"]
    assert list(elsewhere.iterdir()) == []


def test_a_linked_hook_file_is_not_written_through(repo: Path, tmp_path: Path) -> None:
    target = tmp_path / "their-hook"
    target.write_bytes(b"#!/bin/sh\nexit 0\n")
    hook = _common(repo) / "hooks" / "pre-commit"
    hook.symlink_to(target)
    assert not install_hook(repo, "pre-commit").installed
    assert not install_hook(repo, "pre-commit", chain=True).installed
    result = install_claim_hooks(repo)
    assert any("pre-commit" in line for line in result["skipped"])
    assert hook.is_symlink() and target.read_bytes() == b"#!/bin/sh\nexit 0\n"
    assert not (hook.parent / "pre-commit.ananke-backup").exists()


# ── the scripts themselves ──────────────────────────────────────────────────────────────────────


def test_hook_scripts_start_with_the_shebang_and_hold_no_path(tmp_path: Path) -> None:
    root = tmp_path / 'odd $(touch PWNED) "name"'
    root.mkdir()
    _git(root, "init", "-q")
    (root / "a.py").write_text("A = 1\n", encoding="utf-8")
    _git(root, "add", "a.py")
    _git(root, "commit", "-q", "-m", "init")
    hook, _, _ = _foreign(root)
    install_claim_hooks(root)
    install_hook(root, "post-commit")
    for stage in ("pre-commit", "pre-push", "post-commit"):
        text = (hook.parent / stage).read_text(encoding="utf-8")
        assert text.startswith("#!"), stage
        assert "ananke-managed-hook" in text.splitlines()[1]
        assert str(tmp_path) not in text and "PWNED" not in text, stage
    _bind(root, "T1", ["a.py", "c.py"])
    assert _commit(root, "c.py").returncode == 0
    assert not list(tmp_path.rglob("PWNED"))


def test_reinstalling_keeps_the_chain(repo: Path) -> None:
    hook, data, _ = _foreign(repo)
    assert install_hook(repo, "pre-commit", chain=True).chained
    assert install_hook(repo, "pre-commit", chain=True).chained
    assert install_hook(repo, "pre-commit").chained  # a managed hook over a backup still runs it
    assert "pre-commit.ananke-backup" in hook.read_text(encoding="utf-8")
    uninstall_hook(repo, "pre-commit")
    assert hook.read_bytes() == data


def test_an_old_format_managed_hook_is_still_ours(repo: Path) -> None:
    hook = _common(repo) / "hooks" / "pre-commit"
    hook.write_text(
        "# ananke-managed-hook\n#!/usr/bin/env sh\nexec ananke hooks run pre-commit\n",
        encoding="utf-8",
    )
    assert manager.hook_status(repo, "pre-commit").managed
    status = install_hook(repo, "pre-commit")
    assert status.installed and not status.chained
    assert hook.read_text(encoding="utf-8").startswith("#!")
    uninstall_hook(repo, "pre-commit")
    assert not hook.exists()


# ── fail open, fail closed ──────────────────────────────────────────────────────────────────────


def test_no_claim_means_no_refusal(repo: Path) -> None:
    install_claim_hooks(repo)
    done = _commit(repo, "c.py")
    assert done.returncode == 0, done.stderr
    assert "ananke" not in done.stderr


def test_a_broken_board_fails_open_and_says_so(repo: Path) -> None:
    install_claim_hooks(repo)
    _bind(repo, "T1", ["a.py"])
    folder = _common(repo) / "ananke"
    for path in folder.iterdir():
        path.unlink()
    (folder / "board.sqlite").write_bytes(b"this is not a database" * 100)
    done = _commit(repo, "c.py")
    assert done.returncode == 0, done.stderr
    assert "could not check" in done.stderr


def test_ananke_missing_from_path_fails_open(
    repo: Path, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    install_claim_hooks(repo)
    _bind(repo, "T1", ["a.py"])
    bare = tmp_path / "bin"
    bare.mkdir()
    git = subprocess.run(
        ["/usr/bin/which", "git"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    (bare / "git").symlink_to(git)
    (repo / "c.py").write_text("c = 1\n", encoding="utf-8")
    _git(repo, "add", "c.py")
    env = {**os.environ, "PATH": f"{bare}:/usr/bin:/bin"}
    done = subprocess.run(
        [git, "-C", str(repo), "commit", "-q", "-m", "c"],
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )
    assert done.returncode == 0, done.stderr
    assert "could not check" in done.stderr


def test_pre_push_refuses_a_branch_outside_its_claim(repo: Path, tmp_path: Path) -> None:
    remote = tmp_path / "remote.git"
    _git(tmp_path, "init", "-q", "--bare", str(remote))
    _git(repo, "remote", "add", "origin", str(remote))
    _git(repo, "push", "-q", "-u", "origin", "main")
    install_claim_hooks(repo)
    _bind(repo, "T1", ["a.py"])
    (repo / "b.py").write_text("B = 9\n", encoding="utf-8")
    _git(repo, "commit", "-q", "--no-verify", "-am", "outside")
    pushed = _git(repo, "push", "-q", "origin", "main", check=False)
    assert pushed.returncode != 0
    assert "outside T1's claim: b.py (free)" in pushed.stderr


# ── the stage behind the flag ───────────────────────────────────────────────────────────────────


def _names(root: Path, stage: str) -> list[str]:
    return [str(c["check"]) for c in run_stage(root, stage).checks]  # type: ignore[arg-type]


def test_existing_stages_are_unchanged_until_claims_are_enabled(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PATH", "/usr/bin:/bin")  # every external check reports UNAVAILABLE, quickly
    before = {stage: _names(repo, stage) for stage in ("pre-commit", "post-commit", "pre-push")}
    assert "claim-check" not in before["pre-commit"] + before["pre-push"]
    assert install_hook(
        repo, "pre-commit"
    ).installed  # the full managed hook, as `hooks install` writes it
    result = install_claim_hooks(repo)
    assert any("pre-commit" in line and "already" in line for line in result["changes"])
    assert "ananke hooks run pre-commit" in (_common(repo) / "hooks" / "pre-commit").read_text(
        encoding="utf-8"
    )
    assert _names(repo, "pre-commit") == [*before["pre-commit"], "claim-check"]
    assert _names(repo, "pre-push") == [*before["pre-push"], "claim-check"]
    assert _names(repo, "post-commit") == before["post-commit"]
    uninstall_claim_hooks(repo)
    assert (_common(repo) / "hooks" / "pre-commit").exists()  # `hooks install`'s hook stays
    assert {s: _names(repo, s) for s in before} == before


def test_the_claim_check_stage_blocks_only_on_a_finding(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PATH", "/usr/bin:/bin")
    install_claim_hooks(repo)
    _bind(repo, "T1", ["a.py"])
    (repo / "b.py").write_text("B = 5\n", encoding="utf-8")
    _git(repo, "add", "b.py")
    found = {str(c["check"]): c for c in run_stage(repo, "pre-commit").checks}
    assert found["claim-check"]["status"] == "BLOCKED"
    assert "b.py" in str(found["claim-check"]["summary"])
    board = _common(repo) / "ananke" / "board.sqlite"
    board.unlink()
    board.write_bytes(b"garbage" * 50)
    found = {str(c["check"]): c for c in run_stage(repo, "pre-commit").checks}
    assert found["claim-check"]["status"] == "UNAVAILABLE"
    assert "could not check" in str(found["claim-check"]["summary"])


def test_dry_run_writes_nothing(repo: Path) -> None:
    hooks = _common(repo) / "hooks"
    before = sorted(p.name for p in hooks.iterdir())
    result = install_claim_hooks(repo, dry_run=True)
    assert result["changes"]
    assert sorted(p.name for p in hooks.iterdir()) == before
    assert not (_common(repo) / "ananke").exists()
