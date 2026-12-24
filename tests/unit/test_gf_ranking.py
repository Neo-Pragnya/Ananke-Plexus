"""Lexical candidates (BM25) and seeded ranking (personalized PageRank) for ``ask``, ``ask --seed`` and ``map --rank``.

docs/reference/graph-first.md §2.1. Every test works in ``tmp_path``: scratch projects and scratch repositories only.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from ananke.plexus import ranking
from ananke.plexus.cli.app import app
from ananke.plexus.graph.models import GraphEdge, GraphNode, GraphSnapshot
from ananke.plexus.ranking import Ranked, bm25, rank

REPO = Path(__file__).resolve().parents[2]
FIXTURE = REPO / "tests" / "fixtures" / "graph_first"
runner = CliRunner()


def _checkout_cache_entries() -> set[str]:
    """Everything under this checkout's own ``<common git dir>/ananke/cache/`` (where ranking and history write)."""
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


def make_repo(root: Path, files: dict[str, str]) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    for rel, text in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text, encoding="utf-8")
    git(root, "init", "-q", "-b", "main")
    git(root, "config", "user.email", "t@example.invalid")
    git(root, "config", "user.name", "t")
    git(root, "add", "-A")
    git(root, "commit", "-qm", "init")
    return root


def fn(name: str, path: str = "m.py", line: int = 1, end: int = 3) -> GraphNode:
    return GraphNode(
        node_id=f"function:{path}:{name}",
        kind="function",
        name=name,
        path=path,
        metadata={"line": line, "end_line": end},
    )


def call(a: str, b: str, path: str = "m.py") -> GraphEdge:
    return GraphEdge(source=f"function:{path}:{a}", target=f"function:{path}:{b}", kind="calls")


# ── BM25 ────────────────────────────────────────────────────────────────────────────────────────


def test_bm25_weights_a_rare_word_above_a_common_one() -> None:
    docs = {
        "common_only": "stock stock level",
        "rare_only": "spoilage level",
        "neither": "level",
        "filler1": "stock count",
        "filler2": "stock price",
        "filler3": "stock total",
    }
    out = bm25(docs, "spoilage stock", top=3)
    assert out[0][0] == "rare_only"
    assert dict(out)["rare_only"] > dict(out)["common_only"] > 0
    assert "neither" not in dict(out)
    assert len(bm25(docs, "stock", top=2)) == 2
    assert bm25(docs, "the and of", top=3) == []
    assert bm25({}, "stock", top=3) == []


def test_bm25_splits_code_names_and_stems() -> None:
    out = bm25(
        {"a": "reserveItem", "b": "reserved_items list", "c": "other"}, "reserve item", top=5
    )
    assert {d for d, _ in out} == {"a", "b"}


# ── seeded ranking ──────────────────────────────────────────────────────────────────────────────


def _hub_graph() -> GraphSnapshot:
    names = ["seed", "callee", "hub", "lonely"] + [f"user{i}" for i in range(12)]
    nodes = [fn(n, line=i * 5 + 1, end=i * 5 + 4) for i, n in enumerate(names)]
    edges = [call("seed", "callee")] + [call(f"user{i}", "hub") for i in range(12)]
    edges += [call(f"user{i}", f"user{i + 1}") for i in range(11)]
    return GraphSnapshot(snapshot_id="s", nodes=nodes, edges=edges)


def test_seeded_ranking_puts_the_seed_s_direct_callee_above_an_unrelated_hub() -> None:
    out = rank(_hub_graph(), {"function:m.py:seed": 1.0}, budget=10_000)
    ids = [r.node_id for r in out]
    assert ids[0] == "function:m.py:seed"
    assert ids.index("function:m.py:callee") < (
        ids.index("function:m.py:hub") if "function:m.py:hub" in ids else len(ids)
    )
    assert all(isinstance(r, Ranked) and r.score > 0 for r in out)
    assert [r.score for r in out] == sorted((r.score for r in out), reverse=True)


def test_without_seeds_the_ranking_is_global_and_the_hub_leads() -> None:
    out = rank(_hub_graph(), {}, budget=10_000)
    assert out[0].node_id == "function:m.py:hub"


def test_ranking_is_cut_at_the_token_budget() -> None:
    out = rank(_hub_graph(), {}, budget=60)
    assert out and sum(r.tokens for r in out) <= 60
    assert len(out) < len(rank(_hub_graph(), {}, budget=10_000))
    assert rank(_hub_graph(), {}, budget=1)[:1] == rank(_hub_graph(), {}, budget=1)  # never raises


def test_ranking_follows_only_the_edges_named() -> None:
    g = _hub_graph()
    g.edges.append(
        GraphEdge(source="function:m.py:seed", target="function:m.py:lonely", kind="reads")
    )
    plain = [r.node_id for r in rank(g, {"function:m.py:seed": 1.0}, budget=10_000)]
    assert "function:m.py:lonely" not in plain[:3]
    wide = rank(g, {"function:m.py:seed": 1.0}, budget=10_000, edges=("reads",))
    assert [r.node_id for r in wide][:2] == ["function:m.py:seed", "function:m.py:lonely"]


def test_unknown_seeds_and_an_empty_graph_are_harmless() -> None:
    assert rank(GraphSnapshot(snapshot_id="s"), {"x": 1.0}, budget=100) == []
    out = rank(_hub_graph(), {"function:m.py:nowhere": 1.0}, budget=10_000)
    assert out and out[0].node_id == "function:m.py:hub"  # falls back to the global ranking


# ── ask ─────────────────────────────────────────────────────────────────────────────────────────

SHOP = {
    "shop/__init__.py": "",
    "shop/stock.py": (
        "class OutOfStock(Exception):\n    pass\n\n\n"
        "def reserve(item, qty):\n"
        "    if qty > item.count:\n"
        "        raise OutOfStock('out_of_stock')\n"
        "    item.count -= qty\n\n\n"
        "def restock(item, qty):\n    item.count += qty\n"
    ),
    "shop/pricing.py": (
        "FRUIT_KINDS = (\n    'apple',\n    'pear',\n)\n\n\n"
        "def price(order):\n"
        '    """Sum the order lines."""\n'
        "    return sum(line.cost for line in order)\n\n\n"
        "def is_fruit(kind):\n    return kind in FRUIT_KINDS\n"
    ),
    "tests/test_stock.py": (
        "from shop.stock import reserve\n\n\n"
        "def test_reserving_too_much_is_refused():\n    reserve(None, 1)\n"
    ),
}


def test_ask_finds_a_string_in_a_body_and_the_test_of_a_symbol(tmp_path: Path) -> None:
    from ananke.plexus.retrieval import ask

    root = make_repo(tmp_path / "r", SHOP)
    out = ask(root, "which code raises the out_of_stock reason")
    assert out["plan"][0]["name"] == "reserve"
    tests = ask(root, "which tests cover reserve")
    assert "test_reserving_too_much_is_refused" in [c["name"] for c in tests["plan"][:3]]
    assert {"id", "name", "kind", "path", "line", "end_line", "score", "matched"} <= set(
        out["plan"][0]
    )
    assert out["tokens"] <= out["budget"]


def test_ask_lists_a_module_constant_without_facts(tmp_path: Path) -> None:
    from ananke.plexus.retrieval import ask

    root = make_repo(tmp_path / "r", SHOP)
    out = ask(root, "where are the fruit kinds listed")
    top = out["plan"][0]
    assert (top["name"], top["kind"], top["path"]) == ("FRUIT_KINDS", "constant", "shop/pricing.py")
    assert top["id"] == "constant:shop/pricing.py:FRUIT_KINDS"
    assert out["passages"][0]["text"].startswith("FRUIT_KINDS = (")


def test_ask_uses_facts_when_the_facts_carry_them(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A literal only the facts know of (not in the source text) reaches ``ask`` through the facts index."""
    from ananke.plexus.graph import facts
    from ananke.plexus.retrieval import ask

    def extract(tree: object, rel: str) -> facts.FileFacts:
        if rel != "shop/stock.py":
            return facts.FileFacts(path=rel)
        return facts.FileFacts(
            path=rel,
            literals=(facts.LiteralUse("zebra_quantum", "raises", "restock", 12),),
            constants=(facts.ConstantDef("SHELF_ZONES", 1, ("cold", "dry")),),
        )

    root = make_repo(tmp_path / "with", SHOP)
    bare = ask(root, "which code raises zebra quantum")
    assert "restock" not in [c["name"] for c in bare["plan"][:3]]
    from ananke.plexus import questions

    monkeypatch.setattr(facts, "extract", extract)
    monkeypatch.setattr(questions, "extract", extract)  # the facts index the question commands keep
    root2 = make_repo(
        tmp_path / "with2", SHOP
    )  # its own repository: its fragments are parsed with the facts
    out = ask(root2, "which code raises zebra quantum")
    assert out["plan"][0]["name"] == "restock"
    assert "zebra" in " ".join(out["plan"][0]["matched"].get("facts", []))
    zones = ask(root2, "which list holds the shelf zones like cold")
    assert zones["plan"][0]["name"] == "SHELF_ZONES"


def test_ask_answers_are_kept_per_snapshot_with_the_new_planner(tmp_path: Path) -> None:
    from ananke.plexus.retrieval import ask

    root = make_repo(tmp_path / "r", SHOP)
    assert not ask(root, "where is restocking done")["cached"]
    assert ask(root, "where is restocking done")["cached"]
    (root / "shop" / "stock.py").write_text(SHOP["shop/stock.py"] + "\n# edit\n")
    assert not ask(root, "where is restocking done")["cached"]


# ── ask --seed ──────────────────────────────────────────────────────────────────────────────────

TWINS = {
    "app/__init__.py": "",
    "app/alpha.py": "def save_record(x):\n    return x\n",
    "app/beta.py": "def save_record(x):\n    return x\n",
    "app/flow.py": "from app.beta import save_record\n\n\ndef run(x):\n    return save_record(x)\n",
}


def test_ask_seed_ranks_from_the_task_s_own_seeds(tmp_path: Path) -> None:
    from ananke.plexus.retrieval import ask

    root = make_repo(tmp_path / "r", TWINS)
    plain = ask(root, "where is a record saved")
    seeded = ranking.ask_seeded(root, "where is a record saved", seeds=["app/flow.py"])
    assert set(seeded) == set(plain)
    assert seeded["plan"][0]["path"] == "app/beta.py"
    by_name = ranking.ask_seeded(root, "where is a record saved", seeds=["run"])
    assert by_name["plan"][0]["path"] == "app/beta.py"
    assert seeded["diagnostics"]["seeds"] == ["file:app/flow.py", "function:app/flow.py:run"]
    unknown = ranking.ask_seeded(root, "where is a record saved", seeds=["nowhere.py"])
    assert unknown["diagnostics"]["seeds_not_found"] == ["nowhere.py"]


def test_ask_seed_cli(tmp_path: Path) -> None:
    root = make_repo(tmp_path / "r", TWINS)
    args = ["context", "ask", "where is a record saved", "--project", str(root)]
    res = runner.invoke(app, [*args, "--seed", "app/flow.py", "--json"])
    assert res.exit_code == 0, res.output
    assert json.loads(res.output)["plan"][0]["path"] == "app/beta.py"


# ── map --rank ──────────────────────────────────────────────────────────────────────────────────

MAPPED = {
    "pyproject.toml": "[project]\nname = 'mapped'\n",
    "core/__init__.py": "",
    "core/util.py": "def helper(x):\n    return x\n",
    "core/a.py": "from core.util import helper\n\n\ndef a():\n    return helper(1)\n",
    "core/b.py": "from core.util import helper\n\n\ndef b():\n    return helper(2)\n",
    "core/c.py": "from core.util import helper\n\n\ndef c():\n    return helper(3)\n",
    "core/lone.py": "def lone():\n    return 0\n",
    "engine/Cargo.toml": '[package]\nname = "fast-engine"\nversion = "0.1.0"\n',
    "engine/src/lib.rs": "pub fn run() { helper(); }\nfn helper() {}\n",
}


def test_ranked_map_orders_by_importance_and_lists_rust_crates(tmp_path: Path) -> None:
    root = make_repo(tmp_path / "r", MAPPED)
    out = ranking.ranked_map(root)
    text = out["map"]
    assert "## Rust crates" in text and "fast-engine" in text and "engine" in text
    files = [ln for ln in text.splitlines() if ln.startswith("- core/")]
    assert files and files[0].startswith("- core/util.py")
    assert out["tokens_estimate"] <= out["budget"] + 50
    seeded = ranking.ranked_map(root, seeds=["core/lone.py"])["map"]
    first = next(ln for ln in seeded.splitlines() if ln.startswith("- core/"))
    assert first.startswith("- core/lone.py")
    assert ranking.ranked_map(root)["cached"] is True


def test_map_without_rank_is_unchanged(tmp_path: Path) -> None:
    from ananke.plexus.context import repo_map

    root = make_repo(tmp_path / "r", MAPPED)
    res = runner.invoke(app, ["context", "map", "--project", str(root)])
    assert res.exit_code == 0
    assert res.output == repo_map(root)["map"] + "\n"
    ranked = runner.invoke(app, ["context", "map", "--rank", "--project", str(root)])
    assert ranked.exit_code == 0 and "## Rust crates" in ranked.output


def test_rust_crates_are_found_from_their_manifests(tmp_path: Path) -> None:
    from ananke.plexus.intel.overview import rust_crates

    root = tmp_path / "r"
    for rel, text in {
        "Cargo.toml": '[workspace]\nmembers = ["a"]\n',
        "a/Cargo.toml": '[package]\nname = "alpha"\n',
        "a/src/lib.rs": "pub fn x() {}\n",
        "a/src/more.rs": "pub fn y() {}\n",
        "b/Cargo.toml": "not [valid toml",
        "b/src/main.rs": "fn main() {}\n",
    }.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    crates = rust_crates(root, ["a/src/lib.rs", "a/src/more.rs", "b/src/main.rs"])
    assert crates == [
        {"name": "alpha", "path": "a", "files": 2, "evidence": "a/Cargo.toml"},
        {"name": "b", "path": "b", "files": 1, "evidence": "b/Cargo.toml"},
    ]


# ── the synthetic fixture must not fall below W0's baseline in any class ──────────────────────

W0_BASELINE = {
    "config": 1.0,
    "doc": 1.0,
    "dynamic": 1.0,
    "list": 0.25,
    "sql": 0.833,
    "string": 0.714,
    "task": 0.833,
    "tests": 1.0,
}


def test_the_fixture_s_classes_do_not_fall_below_the_wave_0_baseline(tmp_path: Path) -> None:
    project = tmp_path / "project"
    shutil.copytree(FIXTURE / "project", project)
    cases = tmp_path / "eval.json"
    shutil.copy(FIXTURE / "eval.json", cases)
    res = runner.invoke(
        app, ["context", "eval", str(cases), "--by-class", "--project", str(project)]
    )
    assert res.exit_code == 0, res.output
    by_class = json.loads(res.stdout)["by_class"]
    for name, floor in W0_BASELINE.items():
        assert by_class[name]["recall"] >= floor, (name, by_class[name])
