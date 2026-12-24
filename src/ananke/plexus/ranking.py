"""Lexical candidates (BM25) and seeded ranking (personalized PageRank) within a token budget.

docs/reference/graph-first.md §2.1 (``ask --seed``, ``map --rank``). No model, no embedding, no download.

- :func:`bm25` scores documents for a query with Okapi BM25: a word found in few documents counts for more than one
  found in many, repeated words saturate, long documents are normalised. :class:`Lexicon` is the same scoring over
  weighted fields (names, docstrings, bodies, facts), the documents' term weights computed once and kept.
- :func:`rank` runs personalized PageRank from seed nodes over the graph's edges (both directions; edges back to a
  caller count for less), so what the seeds reach directly outranks a busy but unrelated hub. With no usable seed it
  is the global PageRank. The ranking is cut where the running token estimate would pass the budget.
- :func:`ask_seeded` and :func:`ranked_map` are ``context ask --seed`` and ``context map --rank``.
"""

from __future__ import annotations

import hashlib
import math
import re
from collections import defaultdict
from collections.abc import Collection, Hashable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Generic, TypeVar

from ananke.plexus.graph.models import GraphSnapshot

_SPEC = "docs/reference/graph-first.md"

# Edges the seeded walk follows by default (§2.1).
DEFAULT_EDGES: tuple[str, ...] = (
    "calls",
    "imports",
    "inherits",
    "uses_literal",
    "uses_constant",
    "reads_config",
    "reads_table",
    "writes_table",
    "registers",
)
K1 = 1.2  # BM25 term-frequency saturation
B = 0.75  # BM25 length normalisation
DAMPING = (
    0.85  # PageRank: the share of mass that follows an edge rather than returning to the seeds
)
BACKWARD = (
    0.5  # an edge walked against its direction (callee → caller) carries this share of the weight
)
TOKENS_PER_LINE = 9  # about 36 characters a line, 4 characters a token (estimate_tokens)
FILE_TOKENS = 12  # a file named in a list, not its source
_PUSH_EPSILON = 1e-5
_ITERATIONS = 40
_TOLERANCE = 1e-7

_STOP = set(
    [
        "the",
        "a",
        "an",
        "and",
        "or",
        "of",
        "to",
        "in",
        "on",
        "for",
        "with",
        "by",
        "from",
        "as",
        "at",
        "is",
        "are",
        "be",
        "it",
        "this",
        "that",
        "what",
        "where",
        "which",
        "who",
        "how",
        "why",
        "does",
        "do",
        "when",
        "then",
        "than",
        "there",
        "here",
        "into",
        "out",
        "up",
        "get",
        "set",
        "use",
        "used",
        "uses",
        "using",
        "code",
        "file",
        "files",
        "function",
        "functions",
        "class",
        "method",
        "methods",
        "call",
        "calls",
        "called",
        "work",
        "works",
        "happen",
        "happens",
    ]
)


_IDENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]{2,}")


def identifiers(text: str) -> list[str]:
    """Code names written whole (``SIDE_KINDS``, ``order_total``, ``orderTotal``), lower-cased and marked with ``=``,
    so a question that names one exactly matches it more strongly than its separate words would."""
    out = []
    for tok in _IDENT.findall(text):
        if (
            "_" in tok.strip("_")
            or re.search(r"[a-z][A-Z]", tok)
            or (tok.isupper() and len(tok) > 3)
        ):
            out.append("=" + tok.lower())
    return out


_LITERAL = re.compile(r"""(?<![A-Za-z0-9_])["'`]([^"'`\s\\]{2,100})["'`]""")


def literals(text: str) -> list[str]:
    """Quoted words without spaces (``"pr-create"``, ``'out_of_stock'``, ``"pyproject.toml"``), lower-cased and marked
    with ``'``: a string a question quotes matches the same string in the code exactly."""
    return ["'" + s.lower() for s in _LITERAL.findall(text)]


def words(text: str) -> list[str]:
    """The words of a question or a name: ``orderTotal`` and ``order_total`` both give *order* and *total*,
    lower-cased and lightly stemmed, stop words and words under three letters left out."""
    spaced = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", text)
    found = re.findall(r"[a-z][a-z0-9]+", spaced.replace("_", " ").replace(".", " ").lower())
    return [stem(w) for w in found if w not in _STOP and len(w) > 2]


def stem(word: str) -> str:
    """A light stem, so promote/promoted, apply/applied and ship/shipped match; nothing finer is attempted."""
    if word.endswith(("ied", "ies")) and len(word) > 4:
        return word[:-3] + "y"
    for suffix in ("ing", "ed", "es", "s", "e"):
        if word.endswith(suffix) and len(word) - len(suffix) >= 3:
            base = word[: -len(suffix)]
            if (
                suffix in ("ing", "ed")
                and len(base) > 3
                and base[-1] == base[-2]
                and base[-1] not in "aeiouls"
            ):
                base = base[:-1]  # shipped → ship, running → run
            return base if len(base) >= 3 else word
    return word


@dataclass(frozen=True)
class Ranked:
    node_id: str
    name: str
    path: str
    score: float  # higher is more relevant; comparable only within one call
    tokens: int  # estimated cost of showing this node's source


# ── BM25 ────────────────────────────────────────────────────────────────────────────────────────


def idf(n_docs: int, df: int) -> float:
    """BM25's inverse document frequency, never negative."""
    return math.log(1.0 + (n_docs - df + 0.5) / (df + 0.5))


D = TypeVar("D", bound=Hashable)


class Lexicon(Generic[D]):
    """BM25 over prepared documents: ``weights[doc][term]`` is the term's weight in the document, already saturated
    and length-normalised per field (see :func:`field_weights`), so a query only adds ``idf * weight``."""

    def __init__(self, weights: Mapping[D, Mapping[str, float]]) -> None:
        self.postings: dict[str, list[tuple[D, float]]] = defaultdict(list)
        for doc, terms in weights.items():
            for term, w in terms.items():
                if w > 0:
                    self.postings[term].append((doc, w))
        self.n_docs = len(weights)

    @classmethod
    def from_postings(cls, postings: dict[str, list[tuple[D, float]]], n_docs: int) -> Lexicon[D]:
        """A lexicon from postings kept earlier (term → [(doc, weight)])."""
        made: Lexicon[D] = cls({})
        made.postings = defaultdict(list, postings)
        made.n_docs = n_docs
        return made

    def search(self, query: Iterable[str], *, top: int) -> list[tuple[D, float]]:
        scores: dict[D, float] = defaultdict(float)
        for term in set(query):
            posting = self.postings.get(term)
            if not posting:
                continue
            weight = idf(self.n_docs, len(posting))
            for doc, w in posting:
                scores[doc] += weight * w
        best = sorted(scores.items(), key=lambda x: (-x[1], str(x[0])))
        return best[: max(0, top)]


def field_weights(
    fields: Mapping[str, Sequence[str]],
    boosts: Mapping[str, float],
    averages: Mapping[str, float],
) -> dict[str, float]:
    """One document's term weights over several fields (BM25F): each field's count of a term is length-normalised
    against that field's average length and multiplied by the field's boost; the sum is saturated once, so a word
    repeated across fields does not count twice over."""
    combined: dict[str, float] = defaultdict(float)
    for name, terms in fields.items():
        if not terms:
            continue
        counts: dict[str, int] = defaultdict(int)
        for t in terms:
            counts[t] += 1
        norm = 1 - B + B * len(terms) / (averages.get(name) or 1.0)
        boost = boosts.get(name, 1.0)
        for t, c in counts.items():
            combined[t] += boost * c / norm
    return {t: tf * (K1 + 1) / (K1 + tf) for t, tf in combined.items()}


def bm25(docs: Mapping[str, str], query: str, *, top: int) -> list[tuple[str, float]]:
    """The ``top`` documents (id → text over names, docstrings, literals, constants) for ``query``, best first."""
    tokens = {d: words(text) for d, text in docs.items()}
    avg = sum(len(t) for t in tokens.values()) / len(tokens) if tokens else 1.0
    lexicon: Lexicon[str] = Lexicon(
        {d: field_weights({"text": t}, {}, {"text": avg}) for d, t in tokens.items()}
    )
    return [(d, round(s, 6)) for d, s in lexicon.search(words(query), top=top)]


# ── personalized PageRank ───────────────────────────────────────────────────────────────────────


def adjacency(graph: GraphSnapshot, edges: Collection[str]) -> dict[str, list[tuple[str, float]]]:
    """Weighted neighbours of every node over ``edges``: forward edges at their confidence, backward at
    ``BACKWARD`` * confidence; edges to nodes outside the graph (unresolved modules) are dropped."""
    known = {n.node_id for n in graph.nodes}
    wanted = set(edges)
    out: dict[str, dict[str, float]] = defaultdict(dict)
    for e in graph.edges:
        if e.kind not in wanted:
            continue
        target = e.resolved_target or e.target
        if e.source not in known or target not in known or e.source == target:
            continue
        w = max(0.05, float(e.confidence))
        out[e.source][target] = out[e.source].get(target, 0.0) + w
        out[target][e.source] = out[target].get(e.source, 0.0) + w * BACKWARD
    return {n: list(nbrs.items()) for n, nbrs in out.items()}


def personalized_pagerank(
    adj: Mapping[str, Sequence[tuple[str, float]]], seeds: Mapping[str, float]
) -> dict[str, float]:
    """Approximate personalized PageRank by local push: only nodes near the seeds are touched, so it costs little
    on a large graph. ``seeds`` need not sum to one."""
    total = sum(w for w in seeds.values() if w > 0)
    if total <= 0:
        return {}
    alpha = 1.0 - DAMPING
    rank: dict[str, float] = defaultdict(float)
    residual: dict[str, float] = {s: w / total for s, w in seeds.items() if w > 0}
    out_weight = {n: sum(w for _, w in nbrs) for n, nbrs in adj.items()}
    queue = list(residual)
    pushes = 0
    while queue and pushes < 200_000:
        node = queue.pop()
        r = residual.get(node, 0.0)
        degree = max(1, len(adj.get(node, ())))
        if r < _PUSH_EPSILON * degree:
            continue
        pushes += 1
        rank[node] += alpha * r
        residual[node] = 0.0
        nbrs = adj.get(node)
        if not nbrs:  # a dead end returns its mass to the seeds, as the walk restarts there
            for s, w in seeds.items():
                if w > 0:
                    residual[s] = residual.get(s, 0.0) + (1 - alpha) * r * w / total
                    queue.append(s)
            continue
        share = (1 - alpha) * r / out_weight[node]
        for other, w in nbrs:
            before = residual.get(other, 0.0)
            residual[other] = before + share * w
            if before < _PUSH_EPSILON * max(1, len(adj.get(other, ()))) <= residual[other]:
                queue.append(other)
    return dict(rank)


def global_pagerank(
    nodes: Sequence[str], adj: Mapping[str, Sequence[tuple[str, float]]]
) -> dict[str, float]:
    """PageRank with a uniform restart, by power iteration."""
    if not nodes:
        return {}
    n = len(nodes)
    rank = dict.fromkeys(nodes, 1.0 / n)
    out_weight = {u: sum(w for _, w in adj.get(u, ())) for u in nodes}
    for _ in range(_ITERATIONS):
        nxt = dict.fromkeys(nodes, (1 - DAMPING) / n)
        dangling = sum(rank[u] for u in nodes if not out_weight[u])
        for u in nodes:
            ow = out_weight[u]
            if not ow:
                continue
            share = DAMPING * rank[u] / ow
            for v, w in adj[u]:
                if v in nxt:
                    nxt[v] += share * w
        spread = DAMPING * dangling / n
        delta = 0.0
        for u in nodes:
            nxt[u] += spread
            delta += abs(nxt[u] - rank[u])
        rank = nxt
        if delta < _TOLERANCE:
            break
    return rank


def node_tokens(kind: str, metadata: Mapping[str, object]) -> int:
    """Estimated tokens to show a node: its line span for a symbol, a short mention for a file."""
    if kind == "file":
        return FILE_TOKENS
    line = metadata.get("line")
    end = metadata.get("end_line") or line
    if isinstance(line, int) and isinstance(end, int) and end >= line > 0:
        return (end - line + 1) * TOKENS_PER_LINE
    return TOKENS_PER_LINE


def rank(
    graph: GraphSnapshot,
    seeds: Mapping[str, float],
    *,
    budget: int,
    edges: Collection[str] = DEFAULT_EDGES,
) -> list[Ranked]:
    """Nodes ranked by personalized PageRank from ``seeds`` (node id → weight) over ``edges``, best first, cut where
    the running sum of ``Ranked.tokens`` would pass ``budget``."""
    nodes = {n.node_id: n for n in graph.nodes}
    if not nodes:
        return []
    adj = adjacency(graph, edges)
    usable = {s: w for s, w in seeds.items() if s in nodes and w > 0}
    scores = personalized_pagerank(adj, usable) if usable else {}
    if not scores:
        scores = global_pagerank(list(nodes), adj)
    out: list[Ranked] = []
    used = 0
    for nid, score in sorted(scores.items(), key=lambda x: (-x[1], x[0])):
        if score <= 0:
            break
        n = nodes[nid]
        tokens = node_tokens(n.kind, n.metadata)
        if used + tokens > budget:
            break
        used += tokens
        out.append(Ranked(nid, n.name, n.path, round(score, 8), tokens))
    return out


# ── seeds named by the user ─────────────────────────────────────────────────────────────────────


def resolve_seeds(graph: GraphSnapshot, names: Sequence[str]) -> tuple[list[str], list[str]]:
    """Node ids for each seed (a file path, a symbol name, ``Class.method`` or a node id), and the names not found.
    A file stands for itself and every symbol defined in it."""
    from ananke.plexus.insight.whatif import seeds as whatif_seeds

    return whatif_seeds(graph, [n for n in names if n.strip()])


def ask_seeded(
    root: Path, question: str, *, seeds: Sequence[str], budget: int = 2000
) -> dict[str, Any]:
    """``context ask QUESTION --seed NAME|FILE ...``: the same result shape as ``retrieval.ask``."""
    from ananke.plexus.retrieval import ask

    return ask(root, question, budget=budget, start=tuple(seeds))


# ── context map --rank ──────────────────────────────────────────────────────────────────────────

MAP_SCHEMA = "1"


def ranked_map(
    root: Path, *, seeds: Sequence[str] = (), budget: int = 1500, refresh: bool = False
) -> dict[str, Any]:
    """``context map --rank [--seed ...]``: the same result shape as ``context.repo_map`` (key ``"map"``), files and
    symbols ordered by importance, Rust crates listed."""
    from ananke.plexus.context import (
        MAX_BUDGET,
        ContextError,
        _read_cache,
        _write_cache,
        estimate_tokens,
        fresh_graph,
        source_state,
    )

    if not 200 <= budget <= MAX_BUDGET:
        raise ContextError("INVALID_REQUEST", f"budget must be 200 to {MAX_BUDGET}, not {budget}")
    root = root.resolve()
    state = source_state(root)
    key = hashlib.sha256("\0".join(seeds).encode()).hexdigest()[:12]
    name = f"map-rank-v{MAP_SCHEMA}-{budget}-{key}.json"
    if not refresh:
        saved = _read_cache(root, name)
        if isinstance(saved, dict) and saved.get("source_state") == state:
            return {**saved, "cached": True}
    graph = fresh_graph(root)
    start, missing = resolve_seeds(graph, list(seeds))
    text = _render_ranked_map(root, graph, start, missing, budget, state)
    result = {
        "source_state": state,
        "budget": budget,
        "tokens_estimate": estimate_tokens(text),
        "map": text,
        "seeds": start,
        "seeds_not_found": missing,
    }
    _write_cache(root, name, result)
    return {**result, "cached": False}


_SYMBOLS = ("function", "method", "class")


def _render_ranked_map(
    root: Path,
    graph: GraphSnapshot,
    start: list[str],
    missing: list[str],
    budget: int,
    state: str,
) -> str:
    from ananke.plexus.context import estimate_tokens
    from ananke.plexus.intel.overview import rust_crates

    nodes = {n.node_id: n for n in graph.nodes}
    adj = adjacency(graph, DEFAULT_EDGES)
    scores = personalized_pagerank(adj, dict.fromkeys(start, 1.0)) if start else {}
    if not scores:
        scores = global_pagerank(list(nodes), adj)
    per_file: dict[str, float] = defaultdict(float)
    for nid, s in scores.items():
        n = nodes.get(nid)
        if n is not None and n.path:
            per_file[n.path] += s
    files = sorted(per_file.items(), key=lambda x: (-x[1], x[0]))
    symbols = sorted(
        ((nid, s) for nid, s in scores.items() if nid in nodes and nodes[nid].kind in _SYMBOLS),
        key=lambda x: (-x[1], x[0]),
    )
    file_paths = [n.path for n in graph.nodes if n.kind == "file"]
    crates = rust_crates(root, file_paths)
    head = [f"# {root.name}: ranked map", ""]
    counted = sum(1 for n in graph.nodes if n.kind == "file")
    how = (
        f"from {', '.join(start[:4])}{' …' if len(start) > 4 else ''}"
        if start
        else "by global importance (PageRank over calls, imports and inheritance)"
    )
    head.append(f"{counted} files in the graph, ranked {how}.")
    if missing:
        head.append(f"Seeds not in the graph: {', '.join(missing)}.")
    tail = [
        "",
        f"Ranked map of source state {state}. Unranked: `ananke context map`; from a task: `--seed FILE|SYMBOL`.",
    ]
    room = budget - estimate_tokens("\n".join(head + tail))
    sections: list[tuple[str, list[str]]] = []
    if crates:
        sections.append(
            (
                "## Rust crates",
                [
                    f"- {c['name']}: {c['path']}, {c['files']} file{'s' if c['files'] != 1 else ''}"
                    for c in crates
                ],
            )
        )
    sections.append(("## Files by importance", [f"- {p} ({s * 1000:.1f})" for p, s in files]))
    symbol_rows = []
    for nid, s in symbols:
        n = nodes[nid]
        sig = str(n.metadata.get("signature") or "").strip()
        line = n.metadata.get("line")
        row = f"- {n.name} ({n.path}:{line})"
        if sig and len(sig) <= 90:
            row += f" {sig}"
        symbol_rows.append(row + f" ({s * 1000:.1f})")
    sections.append(("## Symbols by importance", symbol_rows))
    lines = list(head)
    shares = {
        "## Rust crates": 0.15,
        "## Files by importance": 0.4,
        "## Symbols by importance": 0.45,
    }
    for heading, rows in sections:
        cap = max(40, int(room * shares[heading]))
        taken: list[str] = []
        used = estimate_tokens(heading)
        for row in rows:
            cost = estimate_tokens(row) + 1
            if used + cost > cap:
                break
            taken.append(row)
            used += cost
        if taken:
            left = len(rows) - len(taken)
            lines += ["", heading, *taken]
            if left:
                lines.append(f"- … {left} more")
    lines += tail
    return "\n".join(lines) + "\n"


__all__ = [
    "DEFAULT_EDGES",
    "Lexicon",
    "Ranked",
    "adjacency",
    "ask_seeded",
    "bm25",
    "field_weights",
    "global_pagerank",
    "personalized_pagerank",
    "rank",
    "ranked_map",
    "resolve_seeds",
    "stem",
    "words",
]
