"""The planner: predicted edits per task, conflicts, waves and chains (docs/reference/graph-first.md §2.3).

Two roads are tested: graph ties plus co-change history (the ranked what-if; history is faked here, so these tests do
not depend on the repository's own history), and the plain graph walk used when the ranking is not available or
raises. Only scratch projects under
``tmp_path``; an autouse fixture fails any test that writes into the checkout's own git folder.
"""

from __future__ import annotations

import json
import subprocess
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from ananke.plexus import planner
from ananke.plexus.board.store import common_dir
from ananke.plexus.context import ContextError
from ananke.plexus.graph import history
from ananke.plexus.insight import whatif
from ananke.plexus.planner import Conflict, Plan, PlannedTask, TaskSpec, load_tasks, plan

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
def hermetic(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    config = tmp_path / "global.gitconfig"
    config.write_text("[init]\n\tdefaultBranch = main\n", encoding="utf-8")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(config))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    for name in ("GIT_DIR", "GIT_COMMON_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE"):
        monkeypatch.delenv(name, raising=False)
    for who in ("AUTHOR", "COMMITTER"):
        monkeypatch.setenv(f"GIT_{who}_NAME", "Test")
        monkeypatch.setenv(f"GIT_{who}_EMAIL", "test@example.invalid")


def _unavailable(*args: Any, **kwargs: Any) -> Any:
    raise NotImplementedError("not built here")


@pytest.fixture
def graph_road(monkeypatch: pytest.MonkeyPatch) -> None:
    """The ranked what-if raises (as before the ranking package was built): the planner walks the graph."""
    monkeypatch.setattr(whatif, "graph_scores", _unavailable)


_FILES = {
    "pkg/__init__.py": "",
    "pkg/core.py": "def base():\n    return 1\n",
    "pkg/alpha.py": "from pkg.core import base\n\n\ndef alpha():\n    return base()\n",
    "pkg/beta.py": "from pkg.core import base\n\n\ndef beta():\n    return base() + 1\n",
    "pkg/gamma.py": "def gamma():\n    return 3\n",
    "pkg/delta.py": "from pkg.gamma import gamma\n\n\ndef delta():\n    return gamma()\n",
    "pkg/lonely.py": "def lonely():\n    return 0\n",
    "docs/notes.md": "notes\n",
}


@pytest.fixture
def project(tmp_path: Path) -> Path:
    root = tmp_path / "proj"
    for rel, text in _FILES.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text, encoding="utf-8")
    subprocess.run(["git", "-C", str(root), "init", "-q"], check=True)
    subprocess.run(["git", "-C", str(root), "add", "."], check=True)
    subprocess.run(
        ["git", "-C", str(root), "commit", "-q", "-m", "init"],
        check=True,
    )
    return root


def _task(plan_: Plan, task_id: str) -> PlannedTask:
    return next(t for t in plan_.tasks if t.id == task_id)


# ── waves and conflicts ─────────────────────────────────────────────────────────────────────────


def test_two_tasks_sharing_a_predicted_file_go_in_different_waves(
    project: Path, graph_road: None
) -> None:
    result = plan(
        project,
        [
            TaskSpec("T1", seeds=("pkg/alpha.py",)),
            TaskSpec("T2", seeds=("pkg/beta.py",)),
            TaskSpec("T3", seeds=("pkg/delta.py",)),
        ],
    )
    assert "pkg/core.py" in _task(result, "T1").edits
    assert "pkg/core.py" in _task(result, "T2").edits
    assert result.conflicts == (Conflict("T1", "T2", ("pkg/core.py",), declared=False),)
    assert result.waves == (("T1", "T3"), ("T2",))
    assert result.chains == (("T1", "T2"),)
    assert result.road == "graph"


def test_a_task_seeded_by_symbol_predicts_its_file(project: Path, graph_road: None) -> None:
    result = plan(project, [TaskSpec("T1", seeds=("delta",))])
    assert _task(result, "T1").edits[:2] == ("pkg/delta.py", "pkg/gamma.py")
    assert _task(result, "T1").scores["pkg/delta.py"] == 1.0


def test_a_task_with_no_seed_is_planned_alone_and_says_so(project: Path, graph_road: None) -> None:
    result = plan(
        project,
        [
            TaskSpec("T1", seeds=("pkg/alpha.py",)),
            TaskSpec("T2", title="tidy up"),
            TaskSpec("T3", seeds=("pkg/delta.py",)),
        ],
    )
    assert result.waves == (("T1", "T3"), ("T2",))
    assert any("T2" in n and "no seed" in n and "alone" in n for n in result.notes)
    assert _task(result, "T2").edits == ()


def test_seeds_the_graph_does_not_know_are_named(project: Path, graph_road: None) -> None:
    result = plan(project, [TaskSpec("T1", seeds=("NoSuchThing",)), TaskSpec("T2")])
    assert result.waves == (("T1",), ("T2",))
    assert any("NoSuchThing" in n for n in result.notes)


def test_declared_edits_that_collide_are_a_declared_conflict(
    project: Path, graph_road: None
) -> None:
    result = plan(
        project,
        [
            TaskSpec("T1", edits=("pkg/lonely.py",)),
            TaskSpec("T2", edits=("pkg/lonely.py", "pkg/gamma.py")),
        ],
    )
    assert result.conflicts == (Conflict("T1", "T2", ("pkg/lonely.py",), declared=True),)
    assert result.waves == (("T1",), ("T2",))


def test_files_both_tasks_list_as_shared_do_not_conflict(project: Path, graph_road: None) -> None:
    result = plan(
        project,
        [
            TaskSpec("T1", edits=("CHANGELOG.md", "pkg/gamma.py"), shared=("CHANGELOG.md",)),
            TaskSpec("T2", edits=("CHANGELOG.md", "pkg/lonely.py"), shared=("CHANGELOG.md",)),
        ],
    )
    assert result.conflicts == ()
    assert result.waves == (("T1", "T2"),)


def test_top_caps_predicted_edits_beyond_the_declared_ones(project: Path, graph_road: None) -> None:
    result = plan(
        project, [TaskSpec("T1", seeds=("pkg/core.py",), edits=("docs/notes.md",))], top=1
    )
    task = _task(result, "T1")
    assert task.edits[0] == "docs/notes.md"
    assert task.edits[1] == "pkg/core.py"  # the seed file
    assert len(task.edits) == 3  # the declared edit, the seed, one predicted
    assert set(task.watch) >= {"pkg/alpha.py", "pkg/beta.py"} - set(task.edits)


def test_greedy_colouring_uses_as_few_waves_as_a_chain_needs(
    project: Path, graph_road: None
) -> None:
    result = plan(
        project,
        [
            TaskSpec("A", edits=("x.py",)),
            TaskSpec("B", edits=("x.py", "y.py")),
            TaskSpec("C", edits=("y.py",)),
        ],
    )
    assert result.waves == (("A", "C"), ("B",))
    assert result.chains == (("A", "B", "C"),)


# ── the two roads ───────────────────────────────────────────────────────────────────────────────


def test_graph_ties_and_history_are_used_when_available(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: dict[str, Any] = {}

    def fake_related(root: Path, path: str, among: Any = None) -> dict[str, float]:
        seen["related"] = path
        return {
            "pkg/lonely.py": 0.8,
            "docs/notes.md": 0.9,
            "gone/file.py": 0.9,
            "pkg/gamma.py": 0.05,
        }

    monkeypatch.setattr(history, "related", fake_related)
    monkeypatch.setattr(planner, "_history_weight", lambda root: 1.0)
    result = plan(project, [TaskSpec("T1", seeds=("pkg/alpha.py",))])
    task = _task(result, "T1")
    assert result.road == "ranking"
    assert seen["related"] == "pkg/alpha.py"
    assert "pkg/core.py" in task.edits  # tied by the graph
    assert "pkg/lonely.py" in task.edits  # changed with the seed in history, no graph tie
    assert "docs/notes.md" in task.edits  # a file the graph does not parse still counts
    assert "gone/file.py" not in task.edits + task.watch  # not in the repository any more
    assert "pkg/gamma.py" in task.watch  # too weak a tie for a predicted edit
    assert any("co-change history weight" in n for n in result.notes)


def test_the_history_weight_comes_from_a_stored_backtest(project: Path) -> None:
    store = project / ".ananke" / "context"
    store.mkdir(parents=True, exist_ok=True)
    (store / "backtest.json").write_text(json.dumps({"ranked_weight": 3.0}), encoding="utf-8")
    assert planner._history_weight(project) == 3.0
    result = plan(project, [TaskSpec("T1", seeds=("pkg/alpha.py",))])
    assert any("weight 3 (from the backtest" in n for n in result.notes)
    (store / "backtest.json").write_text("not json", encoding="utf-8")
    assert planner._history_weight(project) == planner.DEFAULT_HISTORY_WEIGHT
    given = plan(project, [TaskSpec("T1", seeds=("pkg/alpha.py",))], w_hist=0.0)
    assert any("weight 0 (given)" in n for n in given.notes)


def test_history_weight_zero_ignores_co_change(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(history, "related", lambda root, path, among=None: {"docs/notes.md": 1.0})
    monkeypatch.setattr(planner, "_history_weight", lambda root: 0.0)
    task = _task(plan(project, [TaskSpec("T1", seeds=("pkg/gamma.py",))]), "T1")
    assert "docs/notes.md" not in task.edits


def test_ranking_that_raises_anything_falls_back_to_the_walk(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(*args: Any, **kwargs: Any) -> Any:
        raise RuntimeError("ranking broke")

    monkeypatch.setattr(whatif, "graph_scores", broken)
    result = plan(project, [TaskSpec("T1", seeds=("pkg/alpha.py",))])
    assert result.road == "graph"
    assert "pkg/core.py" in _task(result, "T1").edits
    assert any("graph walk" in n and "ranking broke" in n for n in result.notes)


def test_every_plan_says_its_files_are_likely(project: Path, graph_road: None) -> None:
    result = plan(project, [TaskSpec("T1", seeds=("pkg/alpha.py",))])
    assert result.notes[0] == planner.LIKELY_NOTE
    assert "likely" in planner.plan_text(result)


# ── output and input ────────────────────────────────────────────────────────────────────────────


def test_plan_to_json_is_plain_data(project: Path, graph_road: None) -> None:
    result = plan(
        project, [TaskSpec("T1", seeds=("pkg/alpha.py",)), TaskSpec("T2", seeds=("pkg/beta.py",))]
    )
    data = json.loads(json.dumps(result.to_json()))
    assert set(data) >= {"tasks", "conflicts", "waves", "chains", "notes", "road"}
    assert data["tasks"][0]["id"] == "T1"
    assert data["tasks"][0]["scores"]["pkg/alpha.py"] == 1.0
    assert data["conflicts"][0] == {
        "a": "T1",
        "b": "T2",
        "files": ["pkg/core.py"],
        "declared": False,
    }


def test_load_tasks_json_and_yaml(tmp_path: Path) -> None:
    js = tmp_path / "t.json"
    js.write_text(
        json.dumps({"tasks": [{"id": "T1", "title": "x", "seeds": ["a.py"], "shared": ["C.md"]}]}),
        encoding="utf-8",
    )
    assert load_tasks(js) == [TaskSpec("T1", "x", ("a.py",), (), ("C.md",))]
    ym = tmp_path / "t.yaml"
    ym.write_text("tasks:\n  - id: T1\n    edits: [a.py]\n  - id: T2\n", encoding="utf-8")
    assert load_tasks(ym) == [TaskSpec("T1", edits=("a.py",)), TaskSpec("T2")]


@pytest.mark.parametrize(
    "content",
    [
        "{not json",
        json.dumps([1, 2]),
        json.dumps({"tasks": "T1"}),
        json.dumps({"tasks": [{"title": "no id"}]}),
        json.dumps({"tasks": [{"id": "T1"}, {"id": "T1"}]}),
        json.dumps({"tasks": [{"id": "T1", "seeds": "a.py"}]}),
        json.dumps({"tasks": [{"id": "T1", "edits": ["../out.py"]}]}),
        json.dumps({"tasks": [{"id": "T1", "edits": ["/abs.py"]}]}),
        json.dumps({"tasks": [{"id": "two words"}]}),
    ],
)
def test_load_tasks_refuses_bad_input(tmp_path: Path, content: str) -> None:
    path = tmp_path / "t.json"
    path.write_text(content, encoding="utf-8")
    with pytest.raises(ContextError):
        load_tasks(path)


def test_load_tasks_missing_file(tmp_path: Path) -> None:
    with pytest.raises(ContextError):
        load_tasks(tmp_path / "nope.json")


def test_plan_of_no_tasks_is_empty(project: Path, graph_road: None) -> None:
    assert plan(project, []) == Plan((), (), (), (), notes=(), road="graph")
