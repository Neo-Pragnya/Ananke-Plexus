"""What-if change simulator (ADV03): what a change to a file or symbol would reach, before it's made.

The simulation walks the code graph backwards from what changes: who imports, calls, inherits from or tests it, then
who depends on those, up to a depth. Each impacted item carries the chain of edges that reaches it and a confidence
(the product of the edges' confidences; inferred and ambiguous edges count for less). Everything it says is
**simulated**: a prediction from the graph, never an observation.

It also names the routes whose handlers are reached, the tables they read or write, and the tests that would exercise
the change.

**Measured, not assumed:** ``backtest`` replays the repository's own history. For each recent commit that changed
several source files, it simulates a change to one of them and checks how many of the others the simulation
predicted, against a naive baseline (files in the same folder). The numbers say how far to trust the simulation in
this repository.
"""

from __future__ import annotations

import posixpath
from collections import deque
from pathlib import Path
from typing import Any

from ananke.plexus.graph.models import GraphSnapshot
from ananke.plexus.insight import InsightError, digest, git
from ananke.plexus.intel._common import is_test_file

SCHEMA = "ananke/whatif@1"
_BACKWARD = {"imports", "calls", "inherits", "implements", "tests", "depends_on"}
_ORIGIN_WEIGHT = {"extracted": 1.0, "declared": 1.0, "inferred": 0.7, "ambiguous": 0.4}
MAX_IMPACTED = 300
_SOURCE_SUFFIXES = (".py", ".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs", ".ipynb")
# Ranked files (docs/reference/graph-first.md §2.3): what a change will most likely touch, best first.
RANK_TOP = 8
RANK_DEPTH = 1  # measured best for predicting edits (the backtest: depth 1, both directions)
MIN_SCORE = 0.3  # a file below this is reach to watch, not a predicted edit
# each impacted symbol of a file adds this much evidence (noisy-or), times its confidence
GRAPH_EDGE = 0.3
# tried by the backtest; the best is this repository's weight
HISTORY_WEIGHTS = (0.0, 1.0, 3.0, 5.0)
DEFAULT_HISTORY_WEIGHT = 1.0
BACKTEST_HISTORY = 2000  # commits before the replayed ones that co-change counts are built from


def seeds(graph: GraphSnapshot, changes: list[str]) -> tuple[list[str], list[str]]:
    """Node ids for each change (a file path, a symbol name, ``Class.method`` or a node id), and the ones not found."""
    by_id = {n.node_id: n for n in graph.nodes}
    found: list[str] = []
    missing: list[str] = []
    for change in changes:
        hits = []
        if change in by_id:
            hits = [change]
        else:
            norm = change.strip("./")
            hits = [n.node_id for n in graph.nodes if n.kind == "file" and n.path == norm]
            if hits:  # a file stands for itself and everything defined in it
                hits += [n.node_id for n in graph.nodes if n.path == norm and n.kind != "file"]
            else:
                hits = [
                    n.node_id
                    for n in graph.nodes
                    if n.kind not in {"file", "module", "repository"}
                    and (n.name == change or n.node_id.endswith(f":{change}"))
                ]
        if hits:
            found += [h for h in hits if h not in found]
        else:
            missing.append(change)
    return found, missing


def simulate(
    graph: GraphSnapshot, start: list[str], depth: int = 3, *, both: bool = False
) -> dict[str, dict[str, Any]]:
    """Every node that reaches ``start`` within ``depth`` reverse edges (its dependants), with its chain and
    confidence. With ``both``, what ``start`` depends on is followed too, as a change often needs its callees to
    change with it."""
    into: dict[str, list[Any]] = {}
    for e in graph.edges:
        if e.kind in _BACKWARD:
            into.setdefault(e.target, []).append(e)
            if both:
                resolved = getattr(e, "resolved_target", "") or e.target
                flipped = e.model_copy(update={"source": resolved, "target": e.source})
                into.setdefault(e.source, []).append(flipped)
    nodes = {n.node_id: n for n in graph.nodes}
    # a file's own symbols are reached through the file, and the file through its symbols
    contains: dict[str, str] = {}
    for n in graph.nodes:
        if n.kind != "file" and n.path:
            contains[n.node_id] = f"file:{n.path}"
    best: dict[str, dict[str, Any]] = {}
    queue: deque[tuple[str, int, float, list[str]]] = deque((s, 0, 1.0, []) for s in start)
    while queue:
        nid, level, conf, chain = queue.popleft()
        if level >= depth:
            continue
        sources = list(into.get(nid, []))
        parent = contains.get(nid)
        if parent and parent in into:
            sources += into[parent]
        for e in sources:
            if e.source in start:
                continue
            weight = conf * e.confidence * _ORIGIN_WEIGHT.get(e.origin, 0.5)
            step = f"{e.source} {e.kind} {e.target}"
            seen = best.get(e.source)
            if seen is not None and seen["confidence"] >= weight:
                continue
            node = nodes.get(e.source)
            best[e.source] = {
                "id": e.source,
                "kind": node.kind if node else "",
                "path": node.path if node else "",
                "depth": level + 1,
                "confidence": round(weight, 3),
                "via": [*chain, step],
                "status": "simulated",
            }
            queue.append((e.source, level + 1, weight, [*chain, step]))
    return best


def run(
    root: Path,
    changes: list[str],
    depth: int = 3,
    graph: GraphSnapshot | None = None,
    *,
    both: bool = False,
    rank: bool = False,
    top: int = RANK_TOP,
    w_hist: float | None = None,
) -> dict[str, Any]:
    """What ``changes`` would reach. With ``rank``, also ``ranked``: the files the change will most likely touch,
    each scored from the graph and from co-change history (:func:`rank_files`)."""
    from ananke.plexus.insight.timemachine import graph_of

    if not changes:
        raise InsightError(
            "name at least one change: a file path, a function or class name, or a node id"
        )
    if not 1 <= depth <= 8:
        raise InsightError("--depth takes 1 to 8")
    root = root.resolve()
    graph = graph or graph_of(root)
    start, missing = seeds(graph, changes)
    if not start:
        raise InsightError(
            f"none of {', '.join(changes)} is in the code graph; give a path relative to the project or a symbol "
            "name as `ananke context outline FILE` shows it"
        )
    impacted = simulate(graph, start, depth, both=both)
    rows = sorted(impacted.values(), key=lambda r: (-r["confidence"], r["depth"], r["id"]))
    files = sorted({r["path"] for r in rows if r["path"]} | {_path(graph, s) for s in start} - {""})
    tests = sorted({p for p in files if is_test_file(p)})
    routes, tables = _reach(root, impacted, start, graph)
    report: dict[str, Any] = {
        "schema": SCHEMA,
        "changes": changes,
        "not_found": missing,
        "seeds": start,
        "depth": depth,
        "directions": "dependants and dependencies" if both else "dependants",
        "summary": {
            "impacted": len(rows),
            "files": len(files),
            "tests": len(tests),
            "routes": len(routes),
            "tables": len(tables),
            "high_confidence": sum(1 for r in rows if r["confidence"] >= 0.5),
        },
        "impacted": rows[:MAX_IMPACTED],
        "files": files,
        "tests_to_run": tests,
        "routes": routes,
        "tables": tables,
        "limits": [
            "Simulated from the code graph: a prediction, not an observation. Run the tests it names to observe.",
            "Calls made by name at run time (reflection, dependency injection, string dispatch) aren't edges, so "
            "what they reach isn't predicted.",
            "Confidence multiplies along the chain; inferred edges count 0.7 and ambiguous ones 0.4.",
        ],
    }
    if rank:
        report["ranked"] = rank_files(root, changes, graph=graph, top=top, w_hist=w_hist)
    report["digest"] = digest(report)
    return report


def graph_scores(
    graph: GraphSnapshot, start: list[str], depth: int = RANK_DEPTH
) -> dict[str, float]:
    """Per file, how strongly the graph ties it to ``start`` (dependants and dependencies within ``depth``): a
    noisy-or over the file's impacted symbols, each worth ``GRAPH_EDGE`` times its confidence. Several ties beat one."""
    misses: dict[str, float] = {}
    for r in simulate(graph, start, depth, both=True).values():
        if r["path"]:
            misses[r["path"]] = misses.get(r["path"], 1.0) * (
                1 - GRAPH_EDGE * float(r["confidence"])
            )
    return {p: round(1 - m, 4) for p, m in misses.items()}


def combine(graph: float, share: float, w_hist: float) -> float:
    """One file's score from its graph evidence and its co-change share (weighted): a noisy-or of the two."""
    return 1 - (1 - graph) * (1 - min(1.0, max(0.0, w_hist * share)))


def ranked_paths(
    seeds: list[str],
    graph_by_file: dict[str, float],
    shares: dict[str, float],
    w_hist: float,
    top: int = RANK_TOP,
) -> list[dict[str, Any]]:
    """The seed files (score 1.0), then the ``top`` other files scoring at least ``MIN_SCORE``, best first."""
    rows = [{"path": p, "score": 1.0, "graph": 1.0, "cochange": 1.0} for p in seeds]
    others: list[dict[str, Any]] = []
    for p in set(graph_by_file) | set(shares):
        if p in seeds:
            continue
        g, c = graph_by_file.get(p, 0.0), shares.get(p, 0.0)
        score = combine(g, c, w_hist)
        if score >= MIN_SCORE:
            others.append({"path": p, "score": round(score, 4), "graph": g, "cochange": c})
    others.sort(key=lambda r: (-r["score"], r["path"]))
    return rows + others[: max(0, top)]


def rank_files(
    root: Path,
    changes: list[str],
    *,
    graph: GraphSnapshot | None = None,
    top: int = RANK_TOP,
    w_hist: float | None = None,
) -> list[dict[str, Any]]:
    """The files a change to ``changes`` will most likely touch: the changed files first (score 1), then the best
    ``top`` others by graph ties and co-change share (``w_hist``, default ``DEFAULT_HISTORY_WEIGHT``; the backtest
    measures the best weight for a repository). Each row: ``path``, ``score``, ``graph``, ``cochange``."""
    from ananke.plexus.graph import history
    from ananke.plexus.insight.timemachine import graph_of

    root = root.resolve()
    graph = graph or graph_of(root)
    start, _ = seeds(graph, changes)
    seed_files = sorted({_path(graph, s) for s in start} - {""})
    known = {n.path for n in graph.nodes if n.kind == "file"}
    shares: dict[str, float] = {}
    for f in seed_files:
        for other, tie in history.related(root, f, known).items():
            shares[other] = max(shares.get(other, 0.0), tie)
    weight = DEFAULT_HISTORY_WEIGHT if w_hist is None else w_hist
    return ranked_paths(seed_files, graph_scores(graph, start), shares, weight, top)


def _path(graph: GraphSnapshot, nid: str) -> str:
    return next((n.path for n in graph.nodes if n.node_id == nid), "")


def _reach(
    root: Path, impacted: dict[str, Any], start: list[str], graph: GraphSnapshot
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    from ananke.plexus import intel

    hit = set(impacted) | set(start)
    sections = intel.analyze(root).get("sections") or {}
    routes = [
        {
            "route": r["id"],
            "handler": r.get("handler"),
            "evidence": r.get("evidence"),
            "status": "simulated",
        }
        for r in (sections.get("api") or {}).get("routes") or []
        if r.get("handler") in hit
    ]
    tables: dict[str, set[str]] = {}
    for e in graph.edges:
        if e.kind in {"reads", "writes"} and e.source in hit:
            tables.setdefault(e.target, set()).add(e.kind)
    for use in (sections.get("data") or {}).get("usage") or []:
        if isinstance(use, dict) and use.get("symbol") in hit:
            tables.setdefault(str(use.get("table")), set()).add(str(use.get("access") or "uses"))
    return routes, [
        {"table": t, "access": sorted(a), "status": "simulated"} for t, a in sorted(tables.items())
    ]


def backtest(root: Path, commits: int = 30, depth: int = 3) -> dict[str, Any]:
    """Replay recent commits: simulate a change to one changed source file and measure how many of the commit's other
    changed source files were predicted, against the same-folder baseline. Uses the current graph, so older commits
    are measured against today's structure (stated in the limits)."""
    from ananke.plexus.insight.timemachine import graph_of

    root = root.resolve()
    if not (root / ".git").exists():
        raise InsightError(f"{root} isn't a git repository; the backtest replays its history")
    if not 1 <= commits <= 500:
        raise InsightError("--backtest takes 1 to 500 commits")
    graph = graph_of(root)
    known = {n.path for n in graph.nodes if n.kind == "file"}
    log = git(
        root, "log", f"-{commits * 4}", "--no-merges", "--name-only", "--format=@@%H", timeout=120
    )
    cases: list[dict[str, Any]] = []
    starts: dict[str, list[str]] = {}
    for block in log.split("@@")[1:]:
        lines = [x.strip() for x in block.splitlines() if x.strip()]
        sha, changed = (
            lines[0],
            [p for p in lines[1:] if p.endswith(_SOURCE_SUFFIXES) and p in known],
        )
        if len(changed) < 2 or len(changed) > 40:
            continue
        sources = [p for p in changed if not is_test_file(p)] or changed
        seed = sorted(sources)[0]
        start, _ = seeds(graph, [seed])
        predicted = {r["path"] for r in simulate(graph, start, depth).values() if r["path"]} - {
            seed
        }
        both = {
            r["path"] for r in simulate(graph, start, depth, both=True).values() if r["path"]
        } - {seed}
        others = set(changed) - {seed}
        folder = posixpath.dirname(seed)
        baseline = {p for p in known if posixpath.dirname(p) == folder} - {seed}
        cases.append(
            {
                "commit": sha[:12],
                "seed": seed,
                "co_changed": len(others),
                "predicted": len(predicted),
                "hits": len(predicted & others),
                "both_predicted": len(both),
                "both_hits": len(both & others),
                "baseline_predicted": len(baseline),
                "baseline_hits": len(baseline & others),
                "_sha": sha,
                "_others": others,
            }
        )
        starts[sha] = start
        if len(cases) >= commits:
            break
    if not cases:
        raise InsightError(
            "no recent commit changed two or more source files the graph knows; nothing to replay"
        )
    shares = _shares_before(root, cases, commits * 4 + BACKTEST_HISTORY, known)
    by_weight = {w: [0, 0] for w in HISTORY_WEIGHTS}  # weight -> [hits, predicted]
    for case in cases:
        sha, seed, others = case.pop("_sha"), case["seed"], case.pop("_others")
        mine = {p: s for p, s in shares.get(sha, {}).items() if p in known}
        top_cc = {p for p, _ in sorted(mine.items(), key=lambda x: (-x[1], x[0]))[:RANK_TOP]}
        case["cochange_predicted"] = len(top_cc)
        case["cochange_hits"] = len(top_cc & others)
        g = graph_scores(graph, starts[sha])
        for w in HISTORY_WEIGHTS:
            got = {r["path"] for r in ranked_paths([seed], g, mine, w)[1:]}
            by_weight[w][0] += len(got & others)
            by_weight[w][1] += len(got)
            if w == DEFAULT_HISTORY_WEIGHT:
                case["ranked_predicted"] = len(got)
                case["ranked_hits"] = len(got & others)

    def rate(hits: str, total: str) -> float:
        t = sum(int(c[total]) for c in cases)
        return round(sum(int(c[hits]) for c in cases) / t, 3) if t else 0.0

    co_changed = sum(int(c["co_changed"]) for c in cases)
    weights = []
    for w, (n_hits, n_predicted) in by_weight.items():
        recall = round(n_hits / co_changed, 3) if co_changed else 0.0
        precision = round(n_hits / n_predicted, 3) if n_predicted else 0.0
        f1 = round(2 * recall * precision / (recall + precision), 3) if recall + precision else 0.0
        weights.append({"weight": w, "recall": recall, "precision": precision, "f1": f1})
    best = max(weights, key=lambda r: (r["f1"], -r["weight"]))
    result: dict[str, Any] = {
        "schema": "ananke/whatif-backtest@1",
        "commits": len(cases),
        "depth": depth,
        "recall": rate("hits", "co_changed"),
        "precision": rate("hits", "predicted"),
        "both_directions_recall": rate("both_hits", "co_changed"),
        "both_directions_precision": rate("both_hits", "both_predicted"),
        "baseline_recall": rate("baseline_hits", "co_changed"),
        "baseline_precision": rate("baseline_hits", "baseline_predicted"),
        "cochange_recall": rate("cochange_hits", "co_changed"),
        "cochange_precision": rate("cochange_hits", "cochange_predicted"),
        "ranked_top": RANK_TOP,
        "ranked_weight": best["weight"],
        "ranked_recall": best["recall"],
        "ranked_precision": best["precision"],
        "by_weight": weights,
        "cases": cases,
        "limits": [
            "Measured with today's graph; files that moved since a commit aren't matched.",
            "Files changed together aren't always dependent, so recall has a ceiling below 1.",
            "Co-change counts for each commit come only from the commits before it.",
            f"Ranked: the seed's top {RANK_TOP} other files scoring at least {MIN_SCORE} (graph at depth "
            f"{RANK_DEPTH}, both directions, and co-change); the weight shown is the one with the best F1 here, "
            "chosen on these same commits.",
        ],
    }
    result["digest"] = digest(result)
    return result


def _shares_before(
    root: Path, cases: list[dict[str, Any]], depth: int, known: set[str]
) -> dict[str, dict[str, float]]:
    """For each replayed commit, how strongly history ties each file to its seed (:func:`history.strengths`),
    counted from the commits before it only."""
    from ananke.plexus.graph import history

    log = history.log_commits(root, depth) or []
    wanted = {str(c["_sha"]): str(c["seed"]) for c in cases}
    files: dict[str, int] = {}
    pairs: dict[str, dict[str, int]] = {}
    recency = history.Recency()
    out: dict[str, dict[str, float]] = {}
    for sha, paths in reversed(log):
        seed = wanted.get(sha)
        if seed is not None:
            total = files.get(seed, 0)
            shares = {p: n / total for p, n in pairs.get(seed, {}).items()} if total else {}
            ties = history.strengths(shares, recency.row(seed), known)
            out[sha] = {p: s for p, s in ties.items() if s > 0}
        history.add_counts(files, pairs, paths)
        recency.add(paths)
    return out


def backtest_markdown(r: dict[str, Any]) -> str:
    """The backtest as text: every way of predicting, recall and precision."""
    lines = [
        f"{r['commits']} commits replayed at depth {r['depth']}.",
        f"  dependants only:   recall {r['recall']}, precision {r['precision']}",
        f"  both directions:   recall {r['both_directions_recall']}, precision {r['both_directions_precision']}",
        f"  same-folder baseline: recall {r['baseline_recall']}, precision {r['baseline_precision']}",
        f"  co-change top {r['ranked_top']} (history before each commit): recall {r['cochange_recall']}, "
        f"precision {r['cochange_precision']}",
        f"  ranked top {r['ranked_top']} (graph + co-change weight {r['ranked_weight']}): recall {r['ranked_recall']}, "
        f"precision {r['ranked_precision']}",
        "  by co-change weight: "
        + ", ".join(
            f"{w['weight']}: {w['recall']}/{w['precision']}" for w in r.get("by_weight", [])
        ),
    ]
    return "\n".join(lines) + "\n"


def to_markdown(report: dict[str, Any]) -> str:
    s = report["summary"]
    lines = [
        f"# What if {', '.join(report['changes'])} changes (simulated)",
        "",
        f"{s['impacted']} impacted ({s['high_confidence']} with confidence ≥ 0.5) in {s['files']} files; "
        f"{s['tests']} tests to run, {s['routes']} routes, {s['tables']} tables.",
        "",
    ]
    if report["not_found"]:
        lines += [f"Not in the graph: {', '.join(report['not_found'])}.", ""]
    if report.get("ranked"):  # ``--rank``: the likely files, graph and co-change together
        lines += [
            "## Likely files (ranked)",
            "",
            "| Score | Graph | Co-change | File |",
            "| --- | --- | --- | --- |",
            *(
                f"| {r['score']} | {r.get('graph', '')} | {r.get('cochange', '')} | `{r['path']}` |"
                for r in report["ranked"]
            ),
            "",
        ]
    if report["tests_to_run"]:
        lines += ["## Tests to run", "", *(f"- `{t}`" for t in report["tests_to_run"]), ""]
    if report["routes"]:
        lines += [
            "## Routes reached",
            "",
            *(f"- `{r['route']}` ({r['evidence']})" for r in report["routes"]),
            "",
        ]
    if report["tables"]:
        lines += [
            "## Tables touched",
            "",
            *(f"- `{t['table']}`: {', '.join(t['access'])}" for t in report["tables"]),
            "",
        ]
    lines += ["## Impacted", "", "| Confidence | Depth | Item | Via |", "| --- | --- | --- | --- |"]
    for r in report["impacted"][:60]:
        lines.append(f"| {r['confidence']} | {r['depth']} | `{r['id']}` | {r['via'][-1]} |")
    lines += [
        "",
        "## Limits",
        "",
        *(f"- {x}" for x in report["limits"]),
        "",
        f"Digest: `{report['digest']}`",
        "",
    ]
    return "\n".join(lines)
