"""Co-change history mined from git, extended incrementally, and its use in ``graph whatif``.

docs/reference/graph-first.md §1.1 (``co_changes``) and §2.3 (the planner's score). Scratch repositories under
``tmp_path`` only: mining writes into a repository's common git dir.
"""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path
from typing import Any

import pytest

from ananke.plexus.graph import history

REPO = Path(__file__).resolve().parents[2]


def _checkout_cache_entries() -> set[str]:
    from ananke.plexus.board.store import common_dir

    common = common_dir(REPO)
    base = None if common is None else common / "ananke" / "cache"
    if base is None or not base.is_dir():
        return set()
    return {p.relative_to(base).as_posix() for p in base.rglob("*")}


@pytest.fixture(autouse=True)
def _nothing_written_into_the_checkout_s_common_dir() -> Any:
    """Every test here works in tmp_path: none may add anything under the real repository's shared cache."""
    before = _checkout_cache_entries()
    yield
    added = _checkout_cache_entries() - before
    assert not added, f"a test wrote into the checkout's common git dir: {sorted(added)[:5]}"


def git(root: Path, *args: str) -> str:
    done = subprocess.run(
        ["git", "-C", str(root), *args], capture_output=True, text=True, check=True
    )
    return done.stdout


def init(root: Path) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    git(root, "init", "-q", "-b", "main")
    git(root, "config", "user.email", "t@example.invalid")
    git(root, "config", "user.name", "t")
    git(root, "config", "commit.gpgsign", "false")
    return root


def commit(root: Path, files: dict[str, str], message: str = "c") -> str:
    for rel, text in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text, encoding="utf-8")
    git(root, "add", "-A")
    git(root, "commit", "-qm", message)
    return git(root, "rev-parse", "HEAD").strip()


def story(root: Path) -> Path:
    """a.py changes with b.py three times, with c.py once; d.py alone."""
    init(root)
    commit(root, {"a.py": "1", "b.py": "1", "d.py": "1"})
    commit(root, {"a.py": "2", "b.py": "2"})
    commit(root, {"a.py": "3", "b.py": "3", "c.py": "3"})
    commit(root, {"a.py": "4", "b.py": "4"})
    commit(root, {"d.py": "5"})
    return root


def test_cochange_is_the_share_of_the_path_s_commits(tmp_path: Path) -> None:
    root = story(tmp_path / "r")
    out = history.cochange(root, "a.py", 5)
    assert out[0] == ("b.py", 1.0)
    assert dict(out)["c.py"] == 0.25
    assert dict(out)["d.py"] == 0.25
    assert history.cochange(root, "a.py", 1) == [("b.py", 1.0)]
    assert history.cochange(root, "never.py", 5) == []
    assert history.cochange(root, "./a.py", 1) == [("b.py", 1.0)]


def test_history_lives_in_the_common_git_dir_under_the_head(tmp_path: Path) -> None:
    root = story(tmp_path / "r")
    head = git(root, "rev-parse", "HEAD").strip()
    path = history.mine(root)
    assert (
        path == (root / ".git" / "ananke" / "cache" / "v1" / "history" / f"{head}.json").resolve()
    )
    data = json.loads(path.read_text())
    assert data["head"] == head and data["commits"] == 5
    assert not (root / ".ananke" / "history").exists()
    assert history.mine(root) == path  # already mined: nothing to do


def test_mining_resumes_from_the_last_mined_commit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = story(tmp_path / "r")
    first = history.mine(root)
    assert first is not None
    old_head = git(root, "rev-parse", "HEAD").strip()
    new_head = commit(root, {"a.py": "6", "c.py": "6"})
    seen: list[list[str]] = []
    real = history._git

    def spy(root_: Path, *args: str, **kw: Any) -> str | None:
        seen.append(list(args))
        return real(root_, *args, **kw)

    monkeypatch.setattr(history, "_git", spy)
    second = history.mine(root)
    assert second is not None and second.name == f"{new_head}.json"
    logs = [a for a in seen if a and a[0] == "log"]
    assert len(logs) == 1 and f"{old_head}..{new_head}" in logs[0]
    data = json.loads(second.read_text())
    assert data["commits"] == 6 and data["resumed_from"] == old_head
    assert dict(history.cochange(root, "a.py", 5))["c.py"] == 0.4
    kept = list(second.parent.glob("*.json"))
    assert (
        first in kept and len(kept) <= history.MAX_HISTORY_FILES
    )  # other worktrees may sit at the old head


def test_a_rewritten_history_is_mined_again_from_scratch(tmp_path: Path) -> None:
    root = story(tmp_path / "r")
    history.mine(root)
    git(root, "reset", "-q", "--hard", "HEAD~2")
    commit(root, {"x.py": "1", "y.py": "1"})
    path = history.mine(root)
    assert path is not None
    data = json.loads(path.read_text())
    assert data["resumed_from"] is None and data["commits"] == 4
    assert history.cochange(root, "x.py", 3) == [("y.py", 1.0)]


def test_a_commit_touching_too_many_files_is_skipped_not_weighted(tmp_path: Path) -> None:
    root = init(tmp_path / "r")
    commit(root, {"a.py": "1", "b.py": "1"})
    many = {f"gen/f{i}.py": "x" for i in range(history.MAX_FILES_PER_COMMIT + 1)}
    commit(root, {**many, "a.py": "2"})
    data = json.loads(history.mine(root).read_text())  # type: ignore[union-attr]
    assert data["skipped_large"] == 1 and data["commits"] == 1
    assert history.cochange(root, "a.py", 5) == [("b.py", 1.0)]


def test_merges_are_not_counted(tmp_path: Path) -> None:
    root = init(tmp_path / "r")
    commit(root, {"a.py": "1", "b.py": "1"})
    git(root, "checkout", "-qb", "side")
    commit(root, {"a.py": "2", "c.py": "2"})
    git(root, "checkout", "-q", "main")
    commit(root, {"b.py": "3", "d.py": "3"})
    git(root, "merge", "-q", "--no-edit", "side")
    data = json.loads(history.mine(root).read_text())  # type: ignore[union-attr]
    assert data["commits"] == 3


@pytest.mark.parametrize("kind", ["not_git", "no_commits"])
def test_odd_repositories_give_nothing_and_never_raise(tmp_path: Path, kind: str) -> None:
    root = tmp_path / "r"
    root.mkdir()
    if kind == "no_commits":
        init(root)
    assert history.mine(root) is None
    assert history.cochange(root, "a.py", 5) == []


def test_a_shallow_clone_is_mined_as_far_as_it_goes(tmp_path: Path) -> None:
    src = story(tmp_path / "src")
    shallow = tmp_path / "shallow"
    subprocess.run(
        ["git", "clone", "-q", "--depth", "2", f"file://{src}", str(shallow)],
        check=True,
        capture_output=True,
    )
    path = history.mine(shallow)
    assert path is not None
    assert json.loads(path.read_text())["commits"] <= 2
    assert isinstance(history.cochange(shallow, "a.py", 5), list)


def test_a_failing_git_is_harmless(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = story(tmp_path / "r")

    def broken(*args: Any, **kw: Any) -> Any:
        raise subprocess.TimeoutExpired(cmd="git", timeout=1)

    monkeypatch.setattr(history.subprocess, "run", broken)
    assert history.mine(root) is None
    assert history.cochange(root, "a.py", 5) == []


def test_an_unreadable_object_is_harmless(tmp_path: Path) -> None:
    root = story(tmp_path / "r")
    objects = root / ".git" / "objects"
    blob = git(root, "rev-parse", "HEAD~1:a.py").strip()
    (objects / blob[:2] / blob[2:]).unlink()  # --name-only needs trees, not blobs: still mined
    tree = git(root, "rev-parse", "HEAD~2^{tree}").strip()
    target = objects / tree[:2] / tree[2:]
    target.chmod(0o644)
    target.write_bytes(b"garbage")  # a damaged tree: git log fails part way
    out = history.mine(root)
    assert out is None or out.is_file()
    assert isinstance(history.cochange(root, "a.py", 5), list)


def test_git_runs_with_a_fixed_argument_list_and_no_shell(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = story(tmp_path / "r")
    calls: list[tuple[Any, dict[str, Any]]] = []
    real = subprocess.run

    def spy(cmd: Any, *args: Any, **kw: Any) -> Any:
        calls.append((cmd, kw))
        return real(cmd, *args, **kw)

    monkeypatch.setattr(history.subprocess, "run", spy)
    history.mine(root)
    assert calls
    for cmd, kw in calls:
        assert isinstance(cmd, list) and cmd[0] == "git"
        assert not kw.get("shell") and kw.get("timeout")


def test_mining_is_bounded_by_commit_count(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = story(tmp_path / "r")
    monkeypatch.setattr(history, "MAX_COMMITS", 2)
    data = json.loads(history.mine(root).read_text())  # type: ignore[union-attr]
    assert data["commits"] <= 2


def test_a_linked_worktree_shares_the_history(tmp_path: Path) -> None:
    root = story(tmp_path / "r")
    path = history.mine(root)
    other = tmp_path / "wt"
    git(root, "worktree", "add", "-q", "-b", "side", str(other))
    assert history.mine(other) == path
    assert history.cochange(other, "a.py", 1) == [("b.py", 1.0)]


@pytest.mark.skipif(os.name == "nt", reason="symbolic links need privileges on Windows")
def test_a_linked_history_folder_is_not_followed(tmp_path: Path) -> None:
    root = story(tmp_path / "r")
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    cache = root / ".git" / "ananke" / "cache" / "v1"
    cache.mkdir(parents=True)
    (cache / "history").symlink_to(elsewhere, target_is_directory=True)
    assert history.mine(root) is None
    assert list(elsewhere.iterdir()) == []
    assert history.cochange(root, "a.py", 5) == []


def test_a_damaged_history_file_is_mined_again(tmp_path: Path) -> None:
    root = story(tmp_path / "r")
    path = history.mine(root)
    assert path is not None
    path.write_text("{not json")
    assert history.cochange(root, "a.py", 1) == [("b.py", 1.0)]


# ── graph whatif: ranked scores and the co-change baseline in the backtest ──────────────────────


def _project(root: Path) -> Path:
    """pricing ↔ orders call each other's files; notes.py changes with pricing in history but has no edge."""
    init(root)
    files = {
        "app/__init__.py": "",
        "app/pricing.py": "def total(items):\n    return sum(items)\n",
        "app/orders.py": "from app.pricing import total\n\n\ndef place(items):\n    return total(items)\n",
        "app/notes.py": "NOTE = 1\n",
        "app/other.py": "def other():\n    return 2\n",
    }
    commit(root, files, "init")
    for i in range(4):
        commit(
            root,
            {
                "app/pricing.py": f"def total(items):\n    return sum(items) + {i}\n",
                "app/notes.py": f"NOTE = {i}\n",
            },
            f"price {i}",
        )
        commit(
            root,
            {
                "app/orders.py": "from app.pricing import total\n\n\n"
                f"def place(items):\n    return total(items) * {i}\n",
                "app/pricing.py": f"def total(items):\n    return sum(items) - {i}\n",
            },
            f"order {i}",
        )
    return root


def test_whatif_ranks_files_by_graph_and_co_change(tmp_path: Path) -> None:
    from ananke.plexus.insight.whatif import rank_files

    root = _project(tmp_path / "r")
    ranked = rank_files(root, ["app/pricing.py"], top=8)
    paths = [r["path"] for r in ranked]
    assert paths[0] == "app/pricing.py" and ranked[0]["score"] == 1.0
    assert "app/orders.py" in paths and "app/notes.py" in paths
    assert "app/other.py" not in paths
    notes = next(r for r in ranked if r["path"] == "app/notes.py")
    assert notes["cochange"] > 0 and notes["graph"] == 0
    assert [r["score"] for r in ranked] == sorted((r["score"] for r in ranked), reverse=True)
    graph_only = rank_files(root, ["app/pricing.py"], top=8, w_hist=0.0)
    assert "app/notes.py" not in [r["path"] for r in graph_only]


def test_whatif_run_adds_ranked_files_only_when_asked(tmp_path: Path) -> None:
    from ananke.plexus.insight.whatif import run

    root = _project(tmp_path / "r")
    plain = run(root, ["app/pricing.py"], depth=1, both=True)
    assert "ranked" not in plain
    ranked = run(root, ["app/pricing.py"], depth=1, both=True, rank=True, top=3)
    assert len(ranked["ranked"]) <= 3 and ranked["ranked"][0]["path"] == "app/pricing.py"


def test_backtest_adds_a_co_change_baseline_and_ranked_figures(tmp_path: Path) -> None:
    from ananke.plexus.insight.whatif import backtest, backtest_markdown

    root = _project(tmp_path / "r")
    result = backtest(root, commits=8, depth=1)
    for key in ("recall", "precision", "both_directions_recall", "baseline_recall", "cases"):
        assert key in result  # the existing keys stay
    for key in (
        "cochange_recall",
        "cochange_precision",
        "ranked_recall",
        "ranked_precision",
        "ranked_top",
        "ranked_weight",
        "by_weight",
    ):
        assert key in result, key
    assert 0 <= result["ranked_precision"] <= 1 and result["ranked_top"] == 8
    assert {w["weight"] for w in result["by_weight"]} >= {0.0, 1.0}
    case = result["cases"][0]
    assert {"cochange_predicted", "cochange_hits", "ranked_predicted", "ranked_hits"} <= set(case)
    text = backtest_markdown(result)
    assert "co-change" in text and "ranked" in text


def test_backtest_co_change_uses_only_history_before_each_commit(tmp_path: Path) -> None:
    from ananke.plexus.insight.whatif import backtest

    root = init(tmp_path / "r")
    commit(root, {"a.py": "def a():\n    return 1\n", "b.py": "def b():\n    return 1\n"}, "one")
    commit(root, {"a.py": "def a():\n    return 2\n", "b.py": "def b():\n    return 2\n"}, "two")
    result = backtest(root, commits=5, depth=1)
    oldest = result["cases"][-1]
    assert oldest["cochange_predicted"] == 0  # nothing came before the first commit
    newest = result["cases"][0]
    assert newest["cochange_hits"] == 1
