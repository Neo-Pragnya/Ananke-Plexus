"""Wave-0 seams of the graph-first work (docs/reference/graph-first.md §1-3).

Every interface wave 1 builds on is registered once and frozen here: the new commands are listed in help, the new
tools are advertised, every stub raises ``NotImplementedError`` naming its spec section, the moved enable/disable
code is importable from both modules, and the claims board is real (round trip, leases, and a race between two
writer processes that exactly one wins).
"""

from __future__ import annotations

import ast
import json
import multiprocessing
import os
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from ananke.plexus.cli.app import app

FIXTURE = Path(__file__).resolve().parent.parent / "fixtures" / "graph_first"
NEW_CONTEXT_COMMANDS = (
    "literal",
    "constant",
    "table",
    "config",
    "tests",
    "miss",
    "misses",
    "usage",
    "cache",
)
WORK_COMMANDS = ("plan", "claim", "release", "list", "check", "handover")
NEW_READ_ONLY_TOOLS = {
    "ananke.context.literal",
    "ananke.context.constant",
    "ananke.context.table",
    "ananke.context.config",
    "ananke.context.tests",
    "ananke.context.ask",
    "ananke.context.miss",
    "ananke.context.usage",
    "ananke.work.plan",
    "ananke.work.list",
    "ananke.work.check",
}
NEW_MUTATION_TOOLS = {"ananke.work.claim", "ananke.work.release", "ananke.work.handover"}

runner = CliRunner()


def _help(*args: str) -> str:
    result = runner.invoke(app, [*args, "--help"], env={"COLUMNS": "200", "TERM": "dumb"})
    assert result.exit_code == 0, result.output
    return result.output


# ── commands ────────────────────────────────────────────────────────────────────────────────────


def test_context_help_lists_every_new_command() -> None:
    from ananke.plexus.cli.context_cli import context_app

    names = {c.name for c in context_app.registered_commands} | {
        g.name for g in context_app.registered_groups
    }
    assert set(NEW_CONTEXT_COMMANDS) <= names
    text = _help("context")
    for name in NEW_CONTEXT_COMMANDS:
        assert name in text


def test_work_help_lists_every_command() -> None:
    from ananke.plexus.cli.work_cli import work_app

    assert {c.name for c in work_app.registered_commands} == set(WORK_COMMANDS)
    text = _help("work")
    for name in WORK_COMMANDS:
        assert name in text


def test_cache_and_misses_groups_list_their_commands() -> None:
    from ananke.plexus.cli.cache_cli import cache_app

    assert {c.name for c in cache_app.registered_commands} == {"status", "prune", "clear"}
    assert "export" in _help("context", "misses")


def test_new_options_are_registered_on_existing_commands() -> None:
    from ananke.plexus.cli.context_cli import context_app

    def options(command: str) -> set[str]:
        info = next(c for c in context_app.registered_commands if c.name == command)
        assert info.callback is not None
        import inspect

        found: set[str] = set()
        for param in inspect.signature(info.callback).parameters.values():
            default = param.default
            for decl in getattr(default, "param_decls", ()) or ():
                found.update(d for d in decl.split("/") if d.startswith("--"))
        return found

    assert {"--hooks", "--tool-server", "--git-hooks", "--enforce", "--user"} <= options("enable")
    assert "--dry-run" in options("disable")
    assert {"--by-class", "--gate", "--gate-class"} <= options("eval")
    assert "--seed" in options("ask")
    assert {"--rank", "--seed"} <= options("map")


def test_enable_without_new_flags_is_unchanged(tmp_path: Path) -> None:
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    result = runner.invoke(app, ["context", "enable", "--project", str(tmp_path), "--dry-run"])
    assert result.exit_code == 0, result.output
    assert json.loads(result.output) == {
        "clients": ["claude-code", "codex"],
        "changes": [
            "CLAUDE.md: add a short block on reading this repository (claude-code)",
            "AGENTS.md: add a short block on reading this repository (codex)",
        ],
        "skipped": [],
        "local": False,
        "dry_run": True,
        "enabled": True,
    }


# ── tools ───────────────────────────────────────────────────────────────────────────────────────


def test_tool_list_includes_every_new_tool_and_mutations_stay_opt_in(tmp_path: Path) -> None:
    from ananke.plexus.mcp.jsonrpc import TOOL_SPECS, advertised_tools

    read_only = {t["name"] for t in advertised_tools(allow_mutations=False)}
    every = {t["name"] for t in advertised_tools(allow_mutations=True)}
    assert read_only >= NEW_READ_ONLY_TOOLS
    assert not (NEW_MUTATION_TOOLS & read_only)
    assert every >= NEW_MUTATION_TOOLS | NEW_READ_ONLY_TOOLS
    assert set(TOOL_SPECS) >= NEW_MUTATION_TOOLS | NEW_READ_ONLY_TOOLS


def test_a_mutating_work_tool_is_refused_without_allow_mutations(tmp_path: Path) -> None:
    from ananke.plexus.mcp.jsonrpc import handle_jsonrpc

    message = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/call",
        "params": {"name": "ananke.work.claim", "arguments": {"task": "T1"}},
    }
    reply = handle_jsonrpc(tmp_path, message)
    assert reply is not None
    assert reply["result"]["isError"] is True
    assert "--allow-mutations" in reply["result"]["content"][0]["text"]


@pytest.mark.parametrize(
    ("tool", "section"),
    [
        ("ananke.context.literal", "§2.1"),
        ("ananke.context.miss", "§2.2"),
        ("ananke.work.list", "§2.3"),
    ],
)
def test_new_tools_delegate_to_the_stubs(tmp_path: Path, tool: str, section: str) -> None:
    from ananke.plexus.mcp.tools import call_tool

    with pytest.raises(NotImplementedError, match=section):
        call_tool(tmp_path, tool, {"text": "x", "question": "q", "name": "X"})


# ── stubs ───────────────────────────────────────────────────────────────────────────────────────


def _stubs() -> list[tuple[str, Callable[[], object], str]]:
    from ananke.plexus import planner, questions, ranking, usage
    from ananke.plexus.graph import facts, fragments, history
    from ananke.plexus.graph.models import GraphSnapshot
    from ananke.plexus.guard import core, shell
    from ananke.plexus.guard import main as guard_main
    from ananke.plexus.guard.clients import answer, parse
    from ananke.plexus.guard.core import Decision, GuardEvent

    root = Path(".")
    event = GuardEvent(client="claude-code", tool="Read", action="read", cwd=".")
    return [
        ("facts.extract", lambda: facts.extract(ast.parse("x = 1"), "a.py"), "§1.1"),
        ("facts.is_test_path", lambda: facts.is_test_path("tests/test_a.py"), "§1.1"),
        (
            "fragments.load_or_parse",
            lambda: fragments.load_or_parse(root, "a.py", "0" * 40),
            "§1.1",
        ),
        ("fragments.blob_hash", lambda: fragments.blob_hash(b""), "§1.1"),
        ("fragments.cache_status", lambda: fragments.cache_status(root), "§1.1"),
        ("fragments.cache_prune", lambda: fragments.cache_prune(root, older_than_days=30), "§1.1"),
        ("fragments.cache_clear", lambda: fragments.cache_clear(root), "§1.1"),
        ("history.cochange", lambda: history.cochange(root, "a.py", 5), "§1.1"),
        ("history.mine", lambda: history.mine(root), "§1.1"),
        ("questions.literal", lambda: questions.literal(root, "x"), "§2.1"),
        ("questions.constant", lambda: questions.constant(root, "X"), "§2.1"),
        ("questions.table", lambda: questions.table(root, "t"), "§2.1"),
        ("questions.config", lambda: questions.config(root, "K"), "§2.1"),
        ("questions.tests", lambda: questions.tests(root, "f"), "§2.1"),
        (
            "ranking.rank",
            lambda: ranking.rank(GraphSnapshot(snapshot_id="s"), {"a": 1.0}, budget=100),
            "§2.1",
        ),
        ("ranking.bm25", lambda: ranking.bm25({"a": "x"}, "x", top=3), "§2.1"),
        ("ranking.ask_seeded", lambda: ranking.ask_seeded(root, "q", seeds=["a"]), "§2.1"),
        ("ranking.ranked_map", lambda: ranking.ranked_map(root), "§2.1"),
        ("usage.record_miss", lambda: usage.record_miss(root, "q"), "§2.2"),
        ("usage.misses", lambda: usage.misses(root), "§2.2"),
        ("usage.export_misses", lambda: usage.export_misses(root, Path("o.json")), "§2.2"),
        ("usage.report", lambda: usage.report(root), "§2.2"),
        ("planner.load_tasks", lambda: planner.load_tasks(Path("t.json")), "§2.3"),
        ("planner.plan", lambda: planner.plan(root, []), "§2.3"),
        ("planner.work_tool", lambda: planner.work_tool(root, "list", {}), "§2.3"),
        ("guard.core.decide", lambda: core.decide(event), "§3.1"),
        ("guard.shell.classify", lambda: shell.classify("cat a.py"), "§3.1"),
        ("guard.clients.parse", lambda: parse("claude-code", {}), "§3.2"),
        ("guard.clients.answer", lambda: answer("claude-code", Decision(allow=True)), "§3.2"),
        ("guard.main", lambda: guard_main(["claude-code"]), "§3.1"),
    ]


def test_every_stub_raises_with_its_spec_section() -> None:
    for name, call, section in _stubs():
        with pytest.raises(NotImplementedError) as caught:
            call()
        assert section in str(caught.value), name
        assert "graph-first.md" in str(caught.value), name


def test_stub_signatures_are_typed() -> None:
    import inspect

    from ananke.plexus import planner, questions, ranking, usage
    from ananke.plexus.graph import facts, fragments, history
    from ananke.plexus.guard import core

    for fn in (
        facts.extract,
        fragments.load_or_parse,
        history.cochange,
        questions.literal,
        questions.constant,
        questions.table,
        questions.config,
        questions.tests,
        ranking.rank,
        usage.record_miss,
        usage.report,
        core.decide,
        planner.plan,
    ):
        sig = inspect.signature(fn)
        assert sig.return_annotation is not inspect.Signature.empty, fn.__name__
        for param in sig.parameters.values():
            assert param.annotation is not inspect.Parameter.empty, (fn.__name__, param.name)


def test_file_facts_round_trip_through_json() -> None:
    from ananke.plexus.graph.facts import (
        ConfigRead,
        ConstantDef,
        ConstantUse,
        FileFacts,
        LiteralUse,
        Registration,
        TableUse,
    )

    facts = FileFacts(
        path="pkg/a.py",
        literals=(LiteralUse(text="out_of_stock", role="raises", symbol="reserve", line=3),),
        constants=(ConstantDef(name="KINDS", line=1, members=("dairy", "grain")),),
        constant_uses=(ConstantUse(name="KINDS", symbol="check", line=9),),
        configs=(ConfigRead(key="DB_URL", symbol="url", line=5),),
        tables=(TableUse(name="items", mode="reads", symbol="load", line=7),),
        registrations=(
            Registration(
                kind="decorator", registry="command", key="audit", target="audit", line=11
            ),
        ),
    )
    assert FileFacts.from_json(json.loads(json.dumps(facts.to_json()))) == facts


def test_guard_package_imports_no_heavy_modules() -> None:
    code = (
        "import sys, importlib.util\n"
        "for name in ('ananke.plexus.guard.core', 'ananke.plexus.guard.shell',"
        " 'ananke.plexus.guard.clients', 'ananke.plexus.board.store'):\n"
        "    spec = importlib.util.find_spec(name)\n"
        "    src = open(spec.origin, encoding='utf-8').read()\n"
        "    for banned in ('pydantic', 'typer', 'ananke.plexus.graph'):\n"
        "        assert banned not in src, (name, banned)\n"
    )
    subprocess.run([sys.executable, "-c", code], check=True)


def test_new_graph_kinds_are_declared() -> None:
    from typing import get_args

    from ananke.plexus.graph.models import EdgeKind, NodeKind

    assert {"literal", "constant", "table", "config", "test"} <= set(get_args(NodeKind))
    assert {
        "uses_literal",
        "member_of",
        "uses_constant",
        "reads_table",
        "writes_table",
        "reads_config",
        "registers",
        "co_changes",
    } <= set(get_args(EdgeKind))


# ── moved enable/disable ────────────────────────────────────────────────────────────────────────


def test_enable_and_disable_are_importable_from_both_modules() -> None:
    from ananke.plexus import context, context_enable

    for name in (
        "enable",
        "disable",
        "_load_settings",
        "_hook_entries",
        "_detect_clients",
        "_choose_clients",
        "_is_our_hook",
        "_tracked",
        "_exclude_path",
        "_remove_exclude_block",
        "_exclude_locally",
        "_remove_hook",
    ):
        assert getattr(context, name) is getattr(context_enable, name), name


def test_moved_code_resolves_helpers_through_the_context_module(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from ananke.plexus import context

    seen: list[tuple[str, ...]] = []
    monkeypatch.setattr(context, "_git", lambda root, *args: seen.append(args) or None)
    with pytest.raises(context.ContextError, match="--local needs a Git repository"):
        context.enable(tmp_path, local=True)
    assert seen and seen[0][:2] == ("rev-parse", "--git-path")


def test_new_enable_flags_reach_the_p4_seam(tmp_path: Path) -> None:
    from ananke.plexus.context_enable import disable, enable

    with pytest.raises(NotImplementedError, match=r"§3\.2"):
        enable(tmp_path, hooks=True, dry_run=True)
    with pytest.raises(NotImplementedError, match=r"§3\.5"):
        disable(tmp_path, dry_run=True)


# ── board ───────────────────────────────────────────────────────────────────────────────────────


@pytest.fixture
def git_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    return repo


def _common(repo: Path) -> Path:
    return repo / ".git"


def test_board_lives_in_the_common_git_dir_and_round_trips(git_repo: Path) -> None:
    from ananke.plexus.board.store import SCHEMA_VERSION, Board

    board = Board.open(git_repo)
    assert board is not None
    with board:
        assert board.path == (_common(git_repo) / "ananke" / "board.sqlite").resolve()
        assert board.user_version() == SCHEMA_VERSION
        assert board.journal_mode() == "wal"
        board.add_plan("P1", source="tasks.json", plan_json='{"tasks": []}', now=1.0)
        board.add_task("T1", plan_id="P1", title="first", branch="b1", worktree=str(git_repo))
        result = board.claim("T1", ["src/a.py", "src/b.py"], worktree=str(git_repo), now=100.0)
        assert result.ok and result.claimed == ("src/a.py", "src/b.py")
        assert board.task("T1")["state"] == "claimed"
        assert [c.path for c in board.claims(now=101.0)] == ["src/a.py", "src/b.py"]
        holder = board.holder("src/a.py", now=101.0)
        assert holder is not None and holder.task_id == "T1"
        board.watch("T2", ["src/a.py"])
        assert board.watches() == [("src/a.py", "T2")]
        assert board.release("T1", ["src/b.py"]) == 1
        assert [c.path for c in board.claims(now=101.0)] == ["src/a.py"]
        board.add_task("T2", plan_id="P1", title="second", branch="b2", worktree="/elsewhere")
        assert board.handover("T1", "/elsewhere") == 1
        assert board.task("T1")["worktree"] == "/elsewhere"
        assert board.task("T1")["state"] == "handed_over"
        assert board.claims(now=101.0)[0].worktree == "/elsewhere"
        assert board.release("T1") == 1
        assert board.task("T1")["state"] == "released"
    # reopening sees the same data
    again = Board.open(git_repo)
    assert again is not None
    with again:
        assert again.task("T2")["title"] == "second"
        assert again.plan("P1")["json"] == '{"tasks": []}'


def test_board_claims_are_all_or_nothing_and_leases_expire(git_repo: Path) -> None:
    from ananke.plexus.board.store import Board

    board = Board.open(git_repo)
    assert board is not None
    with board:
        assert board.claim("T1", ["a.py", "b.py"], lease_seconds=60, now=0.0).ok
        clash = board.claim("T2", ["b.py", "c.py"], now=10.0)
        assert not clash.ok
        assert [(c.path, c.task_id) for c in clash.conflicts] == [("b.py", "T1")]
        assert board.holder("c.py", now=10.0) is None  # nothing of the losing claim was written
        # the same task re-claiming renews instead of conflicting
        assert board.claim("T1", ["b.py"], lease_seconds=60, now=30.0).ok
        assert board.holder("a.py", now=70.0) is None  # a.py's lease ran out at 60
        assert board.holder("b.py", now=70.0) is not None  # b.py was renewed to 90
        # an expired claim is free
        assert board.claim("T2", ["a.py", "c.py"], now=70.0).ok
        assert board.renew(worktree=None, task_id="T2", lease_seconds=100, now=80.0) == 2
        assert board.holder("a.py", now=150.0) is not None


def test_board_counters_misses_unlocks_and_outlines(git_repo: Path) -> None:
    from ananke.plexus.board.store import Board

    board = Board.open(git_repo)
    assert board is not None
    with board:
        key: dict[str, Any] = {
            "day": "2026-12-23",
            "session": "s1",
            "agent": "a1",
            "worktree": "/w",
            "event": "graph_call",
            "name": "outline",
        }
        board.count(**key, path="src/a.py")
        board.count(**key, path="src/a.py", n=2)
        board.count(**key)
        rows = board.counters(session="s1")
        assert {r["path"]: r["count"] for r in rows} == {None: 1, "src/a.py": 3}
        assert set(rows[0]) == {
            "day",
            "session",
            "agent",
            "worktree",
            "event",
            "name",
            "path",
            "count",
        }
        miss_id = board.add_miss(
            question="where is the reason word raised",
            session="s1",
            agent="a1",
            worktree="/w",
            target="src/a.py",
            expect=["reserve"],
            now=5.0,
        )
        assert miss_id == 1
        [miss] = board.misses()
        assert miss["expect"] == ["reserve"] and miss["question"].startswith("where")
        board.add_unlock(session="s1", agent="a1", target="src/a.py", until=100.0)
        assert board.unlocked("s1", "src/a.py", now=50.0)
        assert not board.unlocked("s1", "src/a.py", now=150.0)
        assert not board.unlocked("s2", "src/a.py", now=50.0)
        board.mark_outlined("s1", "src/a.py", now=1.0)
        assert board.outlined("s1", "src/a.py")
        assert not board.outlined("s1", "src/b.py")


def test_board_outside_git_is_none_and_writes_nothing(tmp_path: Path) -> None:
    from ananke.plexus.board.store import Board

    plain = tmp_path / "plain"
    plain.mkdir()
    assert Board.open(plain) is None
    assert list(plain.iterdir()) == []


def test_board_from_a_linked_worktree_is_shared(git_repo: Path, tmp_path: Path) -> None:
    from ananke.plexus.board.store import Board

    env = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid"}
    env |= {"GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.invalid"}
    subprocess.run(
        ["git", "-C", str(git_repo), "commit", "-q", "--allow-empty", "-m", "init"],
        check=True,
        env=env,
    )
    linked = tmp_path / "linked"
    subprocess.run(
        ["git", "-C", str(git_repo), "worktree", "add", "-q", "-b", "side", str(linked)],
        check=True,
    )
    from ananke.plexus.board.store import _git_common_dir, common_dir

    for where in (git_repo, linked, linked / "sub"):
        where.mkdir(exist_ok=True)
        assert common_dir(where) == _git_common_dir(where) is not None
    main_board = Board.open(git_repo)
    side_board = Board.open(linked)
    assert main_board is not None and side_board is not None
    with main_board, side_board:
        assert main_board.path == side_board.path
        assert side_board.claim("T9", ["x.py"], worktree=str(linked), now=1.0).ok
        holder = main_board.holder("x.py", now=2.0)
        assert holder is not None and holder.worktree == str(linked)
    assert not (linked / "ananke").exists()


@pytest.mark.skipif(sys.platform == "win32", reason="symbolic links need privileges on Windows")
def test_board_refuses_symbolic_links(git_repo: Path, tmp_path: Path) -> None:
    from ananke.plexus.board.store import Board, BoardError

    outside = tmp_path / "outside"
    outside.mkdir()
    folder = _common(git_repo) / "ananke"
    folder.symlink_to(outside, target_is_directory=True)
    with pytest.raises(BoardError, match="symbolic link"):
        Board.open(git_repo)
    assert list(outside.iterdir()) == []
    folder.unlink()
    folder.mkdir()
    (folder / "board.sqlite").symlink_to(outside / "elsewhere.sqlite")
    with pytest.raises(BoardError, match="symbolic link"):
        Board.open(git_repo)
    assert list(outside.iterdir()) == []


def _race_worker(root: str, task: str, paths: list[str], go: Any, out: Any) -> None:
    from ananke.plexus.board.store import Board

    board = Board.open(Path(root))
    assert board is not None
    go.wait(10)
    with board:
        result = board.claim(task, paths, now=time.time())
    out.put((task, result.ok))


def _race(root: Path, claims: list[tuple[str, list[str]]]) -> dict[str, bool]:
    ctx = multiprocessing.get_context("spawn")
    go, out = ctx.Event(), ctx.Queue()
    procs = [
        ctx.Process(target=_race_worker, args=(str(root), task, paths, go, out))
        for task, paths in claims
    ]
    for proc in procs:
        proc.start()
    time.sleep(0.5)
    go.set()
    results = dict(out.get(timeout=30) for _ in procs)
    for proc in procs:
        proc.join(30)
        assert proc.exitcode == 0
    return results


def test_two_writer_processes_racing_for_one_file_exactly_one_wins(git_repo: Path) -> None:
    from ananke.plexus.board.store import Board

    Board.open(git_repo).close()  # type: ignore[union-attr]  # create the schema once
    results = _race(git_repo, [("T1", ["shared.py"]), ("T2", ["shared.py"])])
    assert sorted(results.values()) == [False, True]
    winner = next(t for t, ok in results.items() if ok)
    board = Board.open(git_repo)
    assert board is not None
    with board:
        assert [(c.path, c.task_id) for c in board.claims()] == [("shared.py", winner)]


def test_racing_multi_file_claims_leave_the_loser_with_nothing(git_repo: Path) -> None:
    from ananke.plexus.board.store import Board

    results = _race(git_repo, [("T1", ["a.py", "b.py"]), ("T2", ["b.py", "c.py"])])
    assert sorted(results.values()) == [False, True]
    winner = next(t for t, ok in results.items() if ok)
    board = Board.open(git_repo)
    assert board is not None
    with board:
        assert {c.task_id for c in board.claims()} == {winner}


# ── fixture ─────────────────────────────────────────────────────────────────────────────────────


def test_the_synthetic_fixture_covers_every_class() -> None:
    cases = json.loads((FIXTURE / "eval.json").read_text(encoding="utf-8"))
    assert len(cases) >= 40
    classes = {c["class"] for c in cases}
    assert classes == {"string", "config", "sql", "list", "tests", "dynamic", "task", "doc"}
    for case in cases:
        assert case["question"] and case["expect"]
    files = [
        p for p in (FIXTURE / "project").rglob("*") if p.is_file() and "__pycache__" not in p.parts
    ]
    assert 12 <= len(files) <= 25
    for case in cases:
        for name in case["expect"]:
            short = name.rsplit(".", 1)[-1]
            assert any(short in p.read_text(encoding="utf-8") for p in files), name


def test_eval_by_class_reports_each_class(tmp_path: Path) -> None:
    cases = [
        {"question": "where is a thing", "expect": ["nothing_here"], "class": "string"},
        {"question": "where is another", "expect": ["nothing_either"], "class": "sql"},
        {"question": "unclassed", "expect": ["nope"]},
    ]
    path = tmp_path / "cases.json"
    path.write_text(json.dumps(cases), encoding="utf-8")
    project = tmp_path / "p"
    project.mkdir()
    (project / "a.py").write_text("def something():\n    return 1\n", encoding="utf-8")
    base = ["context", "eval", str(path), "--project", str(project)]
    result = runner.invoke(app, [*base, "--by-class"])
    assert result.exit_code == 0, result.output
    out = json.loads(result.output)
    assert set(out["by_class"]) == {"string", "sql", "unclassified"}
    assert out["by_class"]["string"] == {"cases": 1, "scored": 1, "recall": 0.0}
    assert {"questions", "recall", "tokens", "baseline_tokens", "saving"} <= set(out)
    plain = runner.invoke(app, base)
    assert "by_class" not in json.loads(plain.output)
    gated = runner.invoke(app, [*base, "--gate", "0.5"])
    assert gated.exit_code == 1
    assert "below the gate" in gated.stderr
    by_class_gate = runner.invoke(app, [*base, "--gate-class", "sql=0.1"])
    assert by_class_gate.exit_code == 1
    bad = runner.invoke(app, [*base, "--gate-class", "sql"])
    assert bad.exit_code == 2
