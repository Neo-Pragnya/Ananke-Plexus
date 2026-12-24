"""Answering a question about code with as few tokens as it needs (three-repo plan: CAP-context-retrieval-01..04).

``ask`` turns a question into a bounded bundle of source:

1. **Plan**: the question's words (``orderTotal`` and ``order_total`` count as *order* and *total*) are scored with
   BM25 against every symbol's name, docstring, path and body, every module-level constant, and the literal and
   constant facts a file's fragment carries when the facts extractor is present (docs/reference/graph-first.md §2.1).
   The best candidates, and any ``--seed`` the task starts from, then seed a personalized PageRank over the graph's
   calls, imports and inheritance, which lifts what they are connected to. Each candidate says which words it
   matched and where.
2. **Neighbourhood**: the best few symbols with their source, then the signatures of what calls them and what they
   call, until the token budget is spent. What didn't fit is counted, not silently dropped.
3. **No repeats, and a cache**: passages that overlap in the same file are merged, and the answer is kept for this
   snapshot of the repository (uncommitted edits included), so asking again is free until the code changes. The
   word index is kept per snapshot too.
4. **Measured**: ``evaluate`` runs a list of questions with the symbols each should find, and reports recall and the
   tokens spent against the naive way: reading every file that contains one of the question's words.

Everything comes from Ananke's own graph and the files; nothing is sent anywhere.
"""

from __future__ import annotations

import contextlib
import hashlib
import re
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ananke.plexus.context import (
    _read_cache,
    _write_cache,
    estimate_tokens,
    fresh_graph,
    source_state,
)
from ananke.plexus.ranking import (
    DEFAULT_EDGES,
    Lexicon,
    adjacency,
    field_weights,
    identifiers,
    literals,
    personalized_pagerank,
    resolve_seeds,
    stem,
    words,
)

SCHEMA = "ananke/context-answer@1"
SYMBOL_KINDS = ("function", "method", "class")
_TEST_PATH = re.compile(r"(^|/)(tests?|spec)/|(^|/)test_[^/]+$|_test\.py$")
PLANNER = "6"  # in the cache key: a change to how questions are planned must not serve old answers
LEXICON = "3"  # in the word index's cache name

# How much a matched word counts in each field (BM25F boosts). Chosen on the development question sets (see the
# package report); a name is the strongest evidence, a path the weakest.
BOOSTS = {"name": 3.0, "doc": 1.5, "path": 0.4, "body": 1.0, "facts": 2.0}
GRAPH_WEIGHT = 0.3  # how much the seeded PageRank adds to the lexical score (both normalised to 1)
SEED_SHARE = 0.6  # with --seed, the share of the PageRank restart mass on the given seeds
LEXICAL_CANDIDATES = 60
PAGERANK_FROM = 10  # the best lexical candidates that seed the PageRank
TEST_PENALTY = 0.5  # a test is rarely where something is done, unless the question asks for tests
NOT_TEST_PENALTY = 0.7  # ... and when it does, code that is not a test counts for less
PASSAGE_SHARE = (
    0.5  # a candidate shows its source only when it scores at least this share of the best
)
LIST_BOOST = 1.5  # a question about a list or a constant prefers module constants
SUBJECT_PENALTY = 0.35
_RELATION_WORDS = {
    "use", "uses", "used", "cover", "covers", "covered", "test", "tests", "call", "calls", "called", "enforce",
    "enforces", "exercise", "exercises", "read", "reads", "write", "writes", "check", "checks", "depend", "depends",
}  # fmt: skip
_LIST_WORDS = {"list", "lists", "listed", "constant", "constants", "members", "enumerated"}
MAX_BODY_WORDS = 3000
MAX_SOURCE_BYTES = 2_000_000
_BODY_STOP = {
    "return",
    "self",
    "none",
    "true",
    "false",
    "def",
    "import",
    "elif",
    "else",
    "while",
    "try",
    "except",
    "pass",
    "lambda",
    "not",
    "yield",
    "async",
    "await",
    "str",
    "int",
    "dict",
    "list",
    "bool",
    "float",
    "any",
    "len",
    "cls",
    "kwarg",
    "arg",
    "const",
    "let",
    "var",
    "pub",
    "impl",
    "mut",
    "struct",
    "string",
}
_CONSTANT = re.compile(r"^([A-Z][A-Z0-9_]*[A-Z0-9])\s*(?::[^=\n]*)?=(?!=)")
_BODY_SUFFIXES = (".py", ".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs", ".rs")


# ── the word index ──────────────────────────────────────────────────────────────────────────────


@dataclass
class Index:
    """The word index of one snapshot: one document per symbol and module constant."""

    docs: list[tuple[str, str, str, str, int, int]]  # id, name, kind, path, line, end_line
    lexicon: Lexicon[int]
    facts: dict[int, list[str]] = field(default_factory=dict)  # doc → words that came from facts
    by_id: dict[str, int] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.by_id = {d[0]: i for i, d in enumerate(self.docs)}

    def to_json(self) -> dict[str, Any]:
        return {
            "docs": [list(d) for d in self.docs],
            "n": self.lexicon.n_docs,
            "postings": {
                t: [[d, round(w, 3)] for d, w in p] for t, p in self.lexicon.postings.items()
            },
            "facts": {str(k): v for k, v in self.facts.items()},
        }

    @classmethod
    def from_json(cls, data: Mapping[str, Any]) -> Index:
        docs = [
            (str(a), str(b), str(c), str(d), int(e), int(f)) for a, b, c, d, e, f in data["docs"]
        ]
        postings = {str(t): [(int(d), float(w)) for d, w in p] for t, p in data["postings"].items()}
        facts = {int(k): [str(x) for x in v] for k, v in data.get("facts", {}).items()}
        return cls(docs, Lexicon.from_postings(postings, int(data["n"])), facts)


def _body_words(lines: list[str], start: int, end: int, skip: set[int] | None = None) -> list[str]:
    chosen = (
        lines[i]
        for i in range(max(0, start - 1), min(len(lines), end))
        if not skip or i not in skip
    )
    text = "\n".join(chosen)
    found = [w for w in words(text) if w not in _BODY_STOP] + identifiers(text) + literals(text)
    return found[:MAX_BODY_WORDS]


def _constants(lines: list[str]) -> list[tuple[str, int, int]]:
    """Module-level upper-case assignments by a line scan: (name, first line, last line), 1-based."""
    out = []
    i = 0
    while i < len(lines):
        m = _CONSTANT.match(lines[i])
        if not m:
            i += 1
            continue
        j = i + 1
        while j < len(lines):
            text = lines[j]
            if text.strip() == "" or text[:1] in (" ", "\t", ")", "]", "}"):
                j += 1
                continue
            break
        last = j - 1
        while last > i and not lines[last].strip():
            last -= 1
        out.append((m.group(1), i + 1, last + 1))
        i = j
    return out


def _facts_by_path(root: Path, paths: set[str]) -> dict[str, Any]:
    """The facts each Python file's fragment carries (docs/reference/graph-first.md §1.1), when the shared cache is in
    use and the facts extractor is present; ``{}`` otherwise. Facts only add words: ranking works without them."""
    import ast

    from ananke.plexus.graph import facts as facts_module

    try:
        facts_module.extract(ast.parse(""), "probe.py")
    except NotImplementedError:
        return {}
    except Exception:  # noqa: S110 - an extractor failing on an empty module may still work on real files
        pass
    try:
        from ananke.plexus.graph import fragments

        cache, _ = fragments.locate(root)
        if cache is None or not (cache / "files").is_dir():
            return {}
        out: dict[str, Any] = {}
        for rel, key in fragments.worktree_keys(root).items():
            if rel not in paths or not rel.endswith(".py") or not (root / rel).is_file():
                continue
            fragment = fragments.load_or_parse(root, rel, key.split("-", 1)[0])
            if fragment.facts is not None:
                out[rel] = fragment.facts
        return out
    except Exception:  # the cache only adds words; whatever goes wrong in it, rank without facts
        return {}


def build_index(graph: Any, root: Path | None = None) -> Index:
    """One document per symbol (name, docstring, path, and with ``root`` its body and facts) and per module-level
    constant, weighted per field (:data:`BOOSTS`)."""
    docs: list[tuple[str, str, str, str, int, int]] = []
    fields: list[dict[str, list[str]]] = []
    by_path: dict[str, list[int]] = defaultdict(list)
    for n in graph.nodes:
        if n.kind not in SYMBOL_KINDS:
            continue
        line = int(n.metadata.get("line") or 0)
        end = int(n.metadata.get("end_line") or line)
        by_path[n.path].append(len(docs))
        docs.append((n.node_id, n.name, n.kind, n.path, line, end))
        fields.append(
            {
                "name": words(n.name) + identifiers(n.name.rsplit(".", 1)[-1]),
                "doc": words(str(n.metadata.get("doc") or "")),
                "path": words(n.path),
            }
        )
    known_ids = {d[0] for d in docs}
    graph_constants = {n.node_id: n for n in graph.nodes if n.kind == "constant"}
    fact_words: dict[int, list[str]] = {}
    if root is not None:
        files = {n.path for n in graph.nodes if n.kind == "file" and n.path}
        for path in sorted(files):
            if not path.endswith(_BODY_SUFFIXES):
                continue
            try:
                target = root / path
                if target.stat().st_size > MAX_SOURCE_BYTES:
                    continue
                lines = target.read_text(encoding="utf-8", errors="replace").splitlines()
            except OSError:
                continue
            members = by_path.get(path, [])
            methods: dict[str, set[int]] = defaultdict(set)
            for i in members:
                nid, name, kind, _, line, end = docs[i]
                if kind == "method" and "." in name and line:
                    methods[name.rsplit(".", 1)[0]].update(range(line - 1, end))
            for i in members:
                nid, name, kind, _, line, end = docs[i]
                if not line:
                    continue
                skip = methods.get(name) if kind == "class" else None
                first = line
                while first > 1 and lines[first - 2].lstrip().startswith("@"):
                    first -= 1  # decorators, where a name is registered, belong to the body
                fields[i]["body"] = _body_words(lines, first, end, skip)
            if path.endswith(".py"):
                for name, line, end in _constants(lines):
                    cid = f"constant:{path}:{name}"
                    if cid in known_ids:
                        continue
                    known_ids.add(cid)
                    by_path[path].append(len(docs))
                    docs.append((cid, name, "constant", path, line, end))
                    text = lines[line - 1 : end]
                    text[0] = text[0].split("=", 1)[-1]
                    fields.append(
                        {
                            "name": words(name) + identifiers(name),
                            "path": words(path),
                            "body": _body_words(text, 1, len(text)),
                        }
                    )
        for nid, node in graph_constants.items():  # constants the graph itself carries
            if nid not in known_ids:
                known_ids.add(nid)
                line = int(node.metadata.get("line") or 0)
                docs.append(
                    (
                        nid,
                        node.name,
                        "constant",
                        node.path,
                        line,
                        int(node.metadata.get("end_line") or line),
                    )
                )
                fields.append({"name": words(node.name), "path": words(node.path)})
        fact_words = _add_facts(root, docs, fields, files)
    averages: dict[str, float] = {}
    for name in BOOSTS:
        lengths = [len(f[name]) for f in fields if f.get(name)]
        averages[name] = sum(lengths) / len(lengths) if lengths else 1.0
    weights = {i: field_weights(f, BOOSTS, averages) for i, f in enumerate(fields)}
    return Index(docs, Lexicon(weights), fact_words)


def _add_facts(
    root: Path,
    docs: list[tuple[str, str, str, str, int, int]],
    fields: list[dict[str, list[str]]],
    files: set[str],
) -> dict[int, list[str]]:
    """Words from literal, constant, config, table and registration facts, added to the symbols that hold them."""
    facts = _facts_by_path(root, files)
    if not facts:
        return {}
    by_name: dict[tuple[str, str], int] = {}
    by_short: dict[str, list[int]] = defaultdict(list)
    for i, (nid, name, _kind, path, _line, _end) in enumerate(docs):
        by_name[(path, name)] = i
        by_name[(path, nid)] = i
        by_short[name.rsplit(".", 1)[-1]].append(i)
    added: dict[int, list[str]] = defaultdict(list)

    def where(path: str, symbol: str) -> int | None:
        if not symbol:
            return None
        found = by_name.get((path, symbol))
        if found is None and "." in symbol:
            found = by_name.get((path, symbol.rsplit(".", 1)[-1]))
        if found is None:
            same = by_short.get(symbol.rsplit(".", 1)[-1].rsplit(":", 1)[-1], [])
            found = same[0] if len(same) == 1 else None
        return found

    def add(i: int | None, text: str) -> None:
        if i is None:
            return
        got = words(text)
        fields[i].setdefault("facts", []).extend(got)
        added[i].extend(got)

    for path, ff in facts.items():
        for lit in getattr(ff, "literals", ()):
            add(where(path, lit.symbol), lit.text)
        for use in getattr(ff, "constant_uses", ()):
            add(where(path, use.symbol), use.name)
        for cfg in getattr(ff, "configs", ()):
            add(where(path, cfg.symbol), cfg.key)
        for tab in getattr(ff, "tables", ()):
            add(where(path, tab.symbol), tab.name)
        for reg in getattr(ff, "registrations", ()):
            add(where(path, reg.target), reg.key or reg.registry)
        for const in getattr(ff, "constants", ()):
            cid = f"constant:{path}:{const.name}"
            at = by_name.get((path, cid))
            if at is None:
                at = len(docs)
                docs.append((cid, const.name, "constant", path, const.line, const.line))
                fields.append({"name": words(const.name), "path": words(path)})
                by_name[(path, cid)] = at
            add(at, " ".join(const.members))
    return {i: sorted(set(v)) for i, v in added.items()}


_MEMO: dict[tuple[str, str], Index] = {}


def index_for(root: Path, graph: Any, state: str) -> Index:
    """The word index of this snapshot: from memory, from ``.ananke/context``, or built and kept."""
    memo_key = (str(root), state)
    if memo_key in _MEMO:
        return _MEMO[memo_key]
    name = f"lexicon-v{LEXICON}.json"
    saved = _read_cache(root, name)
    index = None
    if isinstance(saved, dict) and saved.get("source_state") == state:
        try:
            index = Index.from_json(saved["index"])
        except (KeyError, TypeError, ValueError):
            index = None
    if index is None:
        index = build_index(graph, root)
        _write_cache(root, name, {"source_state": state, "index": index.to_json()})
        for stale in (root / ".ananke" / "context").glob("lexicon-v*.json"):
            if stale.name != name and not stale.is_symlink():
                with contextlib.suppress(OSError):
                    stale.unlink()  # an index of an older format is never read again
    if len(_MEMO) >= 4:
        _MEMO.pop(next(iter(_MEMO)))
    _MEMO[memo_key] = index
    return index


# ── planning ────────────────────────────────────────────────────────────────────────────────────


def plan(
    question: str,
    graph: Any,
    *,
    limit: int = 8,
    index: Index | None = None,
    start: Sequence[str] = (),
) -> list[dict[str, Any]]:
    """Candidate symbols (and constants) for a question, best first, each with the words it matched and where.

    ``start`` are node ids the task starts from (``ask --seed``): they seed the PageRank with the candidates."""
    want = words(question) + identifiers(question) + literals(question)
    if not want and not start:
        return []
    index = index or build_index(graph)
    plain = set(re.findall(r"[a-z]+", question.lower()))
    asks_tests = bool({"test", "tests"} & plain)
    asks_list = bool(_LIST_WORDS & plain)
    # a code name the question writes whole is its subject; when it asks who uses, tests or calls it, the
    # subject itself is not the answer
    subjects = {t[1:] for t in want if t.startswith("=")} if _RELATION_WORDS & plain else set()
    lexical: dict[int, float] = {}
    for i, s in index.lexicon.search(want, top=LEXICAL_CANDIDATES):
        is_test = bool(_TEST_PATH.search(index.docs[i][3]))
        if is_test and not asks_tests:
            s *= TEST_PENALTY
        elif asks_tests and not is_test:
            s *= NOT_TEST_PENALTY
        if asks_list and index.docs[i][2] == "constant":
            s *= LIST_BOOST
        if subjects and index.docs[i][1].rsplit(".", 1)[-1].lower() in subjects:
            s *= SUBJECT_PENALTY
        lexical[i] = s
    top_lexical = max(lexical.values(), default=0.0)
    seeds: dict[str, float] = {}
    for i, s in sorted(lexical.items(), key=lambda x: -x[1])[:PAGERANK_FROM]:
        seeds[index.docs[i][0]] = s / top_lexical if top_lexical else 0.0
    given = [s for s in start if s]
    if given:
        lexical_mass = sum(seeds.values())
        scale = (1 - SEED_SHARE) / lexical_mass if lexical_mass else 0.0
        seeds = {k: v * scale for k, v in seeds.items()}
        for name in given:
            seeds[name] = seeds.get(name, 0.0) + SEED_SHARE / len(given)
    graph_score: dict[int, float] = {}
    if seeds:
        ppr = personalized_pagerank(_adjacency(graph), seeds)
        skip = set(given)
        scored = {
            index.by_id[nid]: s for nid, s in ppr.items() if nid in index.by_id and nid not in skip
        }
        top_graph = max(scored.values(), default=0.0)
        if top_graph > 0:
            graph_score = {i: s / top_graph for i, s in scored.items()}
    # a question that writes a code name or a quoted string whole is answered by where it is written; the graph
    # lifts neighbours of prose questions (a task) and of the seeds a task names
    exact = any(t[0] in "='" for t in want)
    graph_weight = GRAPH_WEIGHT if (given or not exact) else 0.0
    final: dict[int, float] = {}
    for i in set(lexical) | set(graph_score):
        lex = lexical.get(i, 0.0) / top_lexical if top_lexical else 0.0
        g = graph_score.get(i, 0.0)
        # reached only through the graph: tests and test helpers stay out unless asked for
        if not lex and bool(_TEST_PATH.search(index.docs[i][3])) != asks_tests:
            g *= TEST_PENALTY
        final[i] = lex + graph_weight * g
    order = sorted(final.items(), key=lambda x: (-x[1], index.docs[x[0]][3], index.docs[x[0]][4]))
    want_set = set(want)
    nodes = {n.node_id: n for n in graph.nodes}
    holding = {t: {d for d, _ in index.lexicon.postings.get(t, ())} for t in want_set}
    rows: list[dict[str, Any]] = []
    for i, score in order[: max(limit * 3, 24)]:
        nid, name, kind, path, line, end = index.docs[i]
        node = nodes.get(nid)
        doc = str(node.metadata.get("doc") or "") if node is not None else ""
        rows.append(
            {
                "id": nid,
                "name": name,
                "kind": kind,
                "path": path,
                "line": line,
                "end_line": end or line,
                "score": round(score, 3),
                "matched": _matched(
                    want_set,
                    name,
                    doc,
                    path,
                    index.facts.get(i, ()),
                    {t for t, held in holding.items() if i in held},
                    i in lexical,
                ),
            }
        )
    _promote_subjects(rows, graph)
    return rows[:limit]


def _matched(
    want: set[str],
    name: str,
    doc: str,
    path: str,
    facts: Sequence[str],
    held: set[str],
    lexical: bool,
) -> dict[str, list[str]]:
    """Which of the question's words matched where: name, docstring, path, body, facts; or only through the graph."""
    name_w, doc_w, path_w = set(words(name)), set(words(doc)), set(words(path))
    hits_name = want & name_w
    hits_doc = (want & doc_w) - name_w
    hits_path = (want & path_w) - name_w - doc_w
    from_facts = set(facts) & want
    hits_body = held - hits_name - hits_doc - hits_path - from_facts
    out = {"name": sorted(hits_name), "doc": sorted(hits_doc), "path": sorted(hits_path)}
    if hits_body:
        out["body"] = sorted(hits_body)
    if from_facts:
        out["facts"] = sorted(from_facts)
    if not lexical:
        out["graph"] = ["linked to the best matches"]
    return out


_ADJ: dict[int, tuple[Any, dict[str, list[tuple[str, float]]]]] = {}


def _adjacency(graph: Any) -> dict[str, list[tuple[str, float]]]:
    """The graph's weighted neighbours, kept for the graph object while it lives."""
    found = _ADJ.get(id(graph))
    if found is not None and found[0] is graph:
        return found[1]
    adj = adjacency(graph, DEFAULT_EDGES)
    _ADJ.clear()
    _ADJ[id(graph)] = (graph, adj)
    return adj


def _promote_subjects(scored: list[dict[str, Any]], graph: Any) -> None:
    """A test that matches the question points at its subject: the code it calls. That code takes the test's score
    (a little less), so a question worded like a test's name still lands on the implementation."""
    tests = [c for c in scored[:5] if _TEST_PATH.search(c["path"])]
    if not tests:
        return
    nodes = {n.node_id: n for n in graph.nodes}
    calls: dict[str, list[str]] = defaultdict(list)
    for e in graph.edges:
        if e.kind == "calls":
            calls[e.source].append(e.target)
    by_id = {c["id"]: c for c in scored}
    for t in tests:
        for target in calls.get(t["id"], []):
            n = nodes.get(target)
            if n is None or n.kind not in SYMBOL_KINDS or _TEST_PATH.search(n.path):
                continue
            score = round(t["score"] * 0.95, 3)
            if target in by_id:
                if by_id[target]["score"] < score:
                    by_id[target]["score"] = score
                    by_id[target]["matched"]["via_test"] = [t["name"]]
                continue
            row = {
                "id": n.node_id,
                "name": n.name,
                "kind": n.kind,
                "path": n.path,
                "line": int(n.metadata.get("line") or 0),
                "end_line": int(n.metadata.get("end_line") or n.metadata.get("line") or 0),
                "score": score,
                "matched": {"name": [], "doc": [], "path": [], "via_test": [t["name"]]},
            }
            scored.append(row)
            by_id[target] = row
    scored.sort(key=lambda c: (-c["score"], c["path"], c["line"]))


def _source(root: Path, path: str, start: int, end: int) -> str:
    try:
        lines = (root / path).read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return ""
    return "\n".join(lines[max(0, start - 1) : end])


def _merge(spans: list[tuple[str, int, int]]) -> list[tuple[str, int, int]]:
    """Overlapping or touching line ranges in one file become one passage."""
    out: list[tuple[str, int, int]] = []
    for path, a, b in sorted(spans):
        if out and out[-1][0] == path and a <= out[-1][2] + 1:
            out[-1] = (path, out[-1][1], max(out[-1][2], b))
        else:
            out.append((path, a, b))
    return out


def ask(
    root: Path,
    question: str,
    *,
    budget: int = 2000,
    seeds: int = 3,
    start: Sequence[str] = (),
) -> dict[str, Any]:
    """The code a question is about within ``budget`` tokens. ``start`` names files or symbols the task starts from
    (``context ask --seed``); they rank what they reach higher."""
    root = root.resolve()
    state = source_state(root)
    key = (
        f"ask-v{PLANNER}-"
        + hashlib.sha256(f"{question}|{budget}|{seeds}|{chr(0).join(start)}".encode()).hexdigest()[
            :20
        ]
        + ".json"
    )
    cached = _read_cache(root, key)
    if isinstance(cached, dict) and cached.get("source_state") == state:
        return {**cached["answer"], "cached": True}
    graph = fresh_graph(root)
    start_ids, missing = resolve_seeds(graph, list(start)) if start else ([], [])
    index = index_for(root, graph, state)
    candidates = plan(question, graph, index=index, start=start_ids)
    nodes = {n.node_id: n for n in graph.nodes}
    callers: dict[str, set[str]] = defaultdict(set)
    callees: dict[str, set[str]] = defaultdict(set)
    for e in graph.edges:
        if e.kind == "calls" and e.target in nodes:
            callers[e.target].add(e.source)
            callees[e.source].add(e.target)
    best = candidates[0]["score"] if candidates else 0.0
    shown = [
        c for k, c in enumerate(candidates[:seeds]) if k == 0 or c["score"] >= PASSAGE_SHARE * best
    ]
    spans = [(c["path"], c["line"], c["end_line"]) for c in shown if c["line"]]
    passages: list[dict[str, Any]] = []
    used, omitted = 0, 0
    for path, a, b in _merge(spans):
        text = _source(root, path, a, b)
        cost = estimate_tokens(text)
        if used + cost > budget and passages:
            omitted += 1
            continue
        passages.append({"path": path, "lines": [a, b], "text": text})
        used += cost
    neighbours, seen = [], {c["id"] for c in shown}
    for c in shown:
        for rel, ids in (("called by", callers[c["id"]]), ("calls", callees[c["id"]])):
            for other in sorted(ids - seen):
                n = nodes[other]
                line = f"{c['name']} {rel} {n.name} ({n.path}:{n.metadata.get('line')}) {n.metadata.get('signature') or ''}".strip()
                cost = estimate_tokens(line)
                if used + cost > budget:
                    omitted += 1
                    continue
                neighbours.append(line)
                used += cost
                seen.add(other)
    diagnostics: dict[str, Any] = {
        "candidates": len(candidates),
        "passages": len(passages),
        "omitted_for_budget": omitted,
        "merged_spans": len(spans) - len(_merge(spans)),
    }
    if start:
        diagnostics["seeds"] = start_ids
        diagnostics["seeds_not_found"] = missing
    answer = {
        "schema": SCHEMA,
        "question": question,
        "plan": candidates,
        "passages": passages,
        "neighbours": neighbours,
        "tokens": used,
        "budget": budget,
        "diagnostics": diagnostics,
        "cached": False,
    }
    _write_cache(root, key, {"source_state": state, "answer": answer})
    return answer


def baseline_tokens(root: Path, question: str) -> int:
    """The naive way: read every source file containing one of the question's words."""
    want = set(words(question))
    total = 0
    for p in root.rglob("*.py"):
        if any(
            part.startswith(".") or part in ("node_modules", "venv")
            for part in p.relative_to(root).parts
        ):
            continue
        text = p.read_text(encoding="utf-8", errors="replace")
        if want & set(words(text)):
            total += estimate_tokens(text)
    return total


def evaluate(root: Path, cases: list[dict[str, Any]], *, budget: int = 2000) -> dict[str, Any]:
    """Recall of the expected symbols and tokens against the naive baseline, per question and overall."""
    rows = []
    for case in cases:
        out = ask(root, case["question"], budget=budget)
        found = [c["name"].rsplit(".", 1)[-1] for c in out["plan"][:3]]
        expected = {e.rsplit(".", 1)[-1] for e in case.get("expect", [])}
        # a hit is the name itself, or the name as a whole word of a found one (gaps in workflow_gaps)
        hits = {e for e in expected if any(f == e or e in f.split("_") for f in found)}
        hit = len(hits)
        base = baseline_tokens(root, case["question"])
        rows.append(
            {
                "question": case["question"],
                "recall": round(hit / len(expected), 3) if expected else None,
                "missing": sorted(expected - hits),
                "tokens": out["tokens"],
                "baseline_tokens": base,
                "saving": round(1 - out["tokens"] / base, 3) if base else None,
            }
        )
    scored = [r for r in rows if r["recall"] is not None]
    spent, base = sum(r["tokens"] for r in rows), sum(r["baseline_tokens"] for r in rows)
    return {
        "questions": rows,
        "recall": round(sum(r["recall"] for r in scored) / len(scored), 3) if scored else None,
        "tokens": spent,
        "baseline_tokens": base,
        "saving": round(1 - spent / base, 3) if base else None,
    }


def by_class(
    cases: Sequence[Mapping[str, Any]], rows: Sequence[Mapping[str, Any]]
) -> dict[str, dict[str, Any]]:
    """Recall per ``class`` of case (``unclassified`` when a case has none); rows are in the order of the cases
    (docs/reference/graph-first.md §2.4)."""
    grouped: dict[str, list[float | None]] = {}
    for case, row in zip(cases, rows, strict=True):
        recall = row.get("recall")
        grouped.setdefault(str(case.get("class") or "unclassified"), []).append(
            float(recall) if isinstance(recall, int | float) else None
        )
    out: dict[str, dict[str, Any]] = {}
    for name in sorted(grouped):
        scored = [r for r in grouped[name] if r is not None]
        out[name] = {
            "cases": len(grouped[name]),
            "scored": len(scored),
            "recall": round(sum(scored) / len(scored), 3) if scored else None,
        }
    return out


def gate_failures(
    overall: object,
    groups: Mapping[str, Mapping[str, Any]],
    gate: float | None,
    class_gates: Mapping[str, float],
) -> list[str]:
    """One line per gate missed: overall recall below ``gate``, or a named class below its own (a class with no
    scored case is below any gate)."""
    failures = []
    if gate is not None and not (isinstance(overall, int | float) and overall >= gate):
        failures.append(f"recall {overall} is below the gate {gate}")
    for name, wanted in sorted(class_gates.items()):
        got = groups.get(name, {}).get("recall")
        if not (isinstance(got, int | float) and got >= wanted):
            failures.append(f"class {name}: recall {got} is below the gate {wanted}")
    return failures


def to_text(answer: dict[str, Any]) -> str:
    out = [f"# {answer['question']}", ""]
    for c in answer["plan"][:5]:
        why = ", ".join(f"{k}: {' '.join(v)}" for k, v in c["matched"].items() if v)
        out.append(f"- {c['kind']} {c['name']} ({c['path']}:{c['line']}) matched {why}")
    for p in answer["passages"]:
        out += ["", f"## {p['path']}:{p['lines'][0]}-{p['lines'][1]}", "```", p["text"], "```"]
    if answer["neighbours"]:
        out += ["", "## Around it", ""] + [f"- {n}" for n in answer["neighbours"]]
    d = answer["diagnostics"]
    out += [
        "",
        f"{answer['tokens']} of {answer['budget']} tokens; {d['candidates']} candidates, {d['omitted_for_budget']} left out "
        f"for the budget{', from the cache' if answer.get('cached') else ''}.",
    ]
    return "\n".join(out) + "\n"


__all__ = [
    "SCHEMA",
    "ask",
    "baseline_tokens",
    "build_index",
    "by_class",
    "evaluate",
    "gate_failures",
    "plan",
    "stem",
    "to_text",
    "words",
]
