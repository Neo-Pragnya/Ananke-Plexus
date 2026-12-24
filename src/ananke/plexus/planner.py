"""The planner: the files each task will likely touch, conflicts, waves and chains; and the work tools' entry point.

docs/reference/graph-first.md §2.3. Claims are stored in the board (:mod:`ananke.plexus.board.store`).

How a task's files are predicted, from its seeds (paths or symbol names):

- **Ranking road** (the default): each file's score is the ranked what-if score of :mod:`ananke.plexus.insight.whatif`
  — a noisy-or of its graph ties to the seeds (dependants and dependencies within ``depth``) and its co-change
  strength with the seed files in history, weighted by ``w_hist``. ``w_hist`` is taken from a stored backtest
  (``ranked_weight`` in ``.ananke/context/backtest.json``, written by ``ananke graph whatif --backtest N --json -o
  .ananke/context/backtest.json``) when there is one, else the default 1.0; the plan says which.
- **Graph-walk road** (when the ranking cannot run): the plain walk, each file scored by its best chain's confidence,
  ties broken by how many symbols tie it to the seeds; no history.

Predicted edits = the declared ``edits``, the seed files, then the best ``top`` other files scoring at least 0.3;
the rest of the reach is ``watch``. The prediction is a likelihood, measured by the backtest and often wrong in the
long tail: claims and ``ananke work check`` (the git hooks) are what keep parallel edits disjoint, not the plan.
"""

from __future__ import annotations

import json
import os
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

MIN_SCORE = 0.3  # below this a file is reach to watch, not a predicted edit (§2.3)
DEFAULT_HISTORY_WEIGHT = 1.0
BACKTEST_FILE = "backtest.json"  # in <worktree>/.ananke/context/
LIKELY_NOTE = (
    "predicted files are likely, not certain: claims and `ananke work check` (the git hooks) keep edits "
    "disjoint, not this plan"
)


@dataclass(frozen=True)
class TaskSpec:
    """One task of the input file: ``{"id", "title", "seeds", "edits"?, "shared"?}``."""

    id: str
    title: str = ""
    seeds: tuple[str, ...] = ()  # paths or symbol names
    edits: tuple[str, ...] = ()  # declared edits
    shared: tuple[str, ...] = ()  # files the task may share without conflict (e.g. CHANGELOG.md)


@dataclass(frozen=True)
class PlannedTask:
    id: str
    edits: tuple[str, ...]  # declared edits, seed files, then the top files above 0.3
    watch: tuple[str, ...]  # the rest of the reach
    scores: Mapping[str, float] = field(default_factory=dict)  # path → score


@dataclass(frozen=True)
class Conflict:
    a: str
    b: str
    files: tuple[str, ...]
    declared: bool = False  # both tasks declared these edits: no wave can hold both (exit 1)


@dataclass(frozen=True)
class Plan:
    tasks: tuple[PlannedTask, ...]
    conflicts: tuple[Conflict, ...]
    waves: tuple[tuple[str, ...], ...]  # task ids per wave; no two conflicting tasks in one wave
    chains: tuple[tuple[str, ...], ...]  # conflicting tasks in order
    notes: tuple[str, ...] = ()  # what the planner could not do, and how far to trust it
    road: str = "graph"  # "ranking" (graph ties + co-change) or "graph" (the plain walk)

    def to_json(self) -> dict[str, Any]:
        return {
            "tasks": [
                {
                    "id": t.id,
                    "edits": list(t.edits),
                    "watch": list(t.watch),
                    "scores": dict(t.scores),
                }
                for t in self.tasks
            ],
            "conflicts": [
                {"a": c.a, "b": c.b, "files": list(c.files), "declared": c.declared}
                for c in self.conflicts
            ],
            "waves": [list(w) for w in self.waves],
            "chains": [list(c) for c in self.chains],
            "notes": list(self.notes),
            "road": self.road,
        }


# ── input ───────────────────────────────────────────────────────────────────────────────────────


def _error(code: str, message: str) -> Exception:
    from ananke.plexus.context import ContextError

    return ContextError(code, message)


def _clean_path(value: object, where: str) -> str:
    if not isinstance(value, str) or not value.strip() or "\0" in value:
        raise _error("INVALID_REQUEST", f"{where}: a path must be a non-empty string")
    text = value.strip().replace("\\", "/")
    while text.startswith("./"):
        text = text[2:]
    if text.startswith("/") or os.path.isabs(text) or ".." in text.split("/"):
        raise _error(
            "PATH_ESCAPE",
            f"{where}: {value!r} leaves the repository; give a repository-relative path",
        )
    return text


def _strings(item: Mapping[str, Any], key: str, where: str) -> tuple[str, ...]:
    raw = item.get(key, [])
    if raw is None:
        return ()
    if not isinstance(raw, list):
        raise _error("INVALID_REQUEST", f"{where}: {key} must be a list")
    return tuple(dict.fromkeys(_clean_path(v, f"{where} {key}") for v in raw))


def tasks_from_data(data: object) -> list[TaskSpec]:
    """``{"tasks": [...]}`` as :class:`TaskSpec` s; raises ``ContextError`` on anything else."""
    from ananke.plexus.cli.work_cli import WorkError, check_task_id

    if not isinstance(data, dict) or not isinstance(data.get("tasks"), list):
        raise _error(
            "INVALID_REQUEST", 'the task file must be {"tasks": [{"id": ..., "seeds": [...]}, ...]}'
        )
    found: list[TaskSpec] = []
    seen: set[str] = set()
    for n, item in enumerate(data["tasks"], 1):
        where = f"task {n}"
        if not isinstance(item, dict) or not isinstance(item.get("id"), str):
            raise _error("INVALID_REQUEST", f"{where}: every task needs an id")
        try:
            task_id = check_task_id(item["id"])
        except WorkError as exc:
            raise _error(exc.code, f"{where}: {exc.message}") from exc
        if task_id in seen:
            raise _error("INVALID_REQUEST", f"{where}: task id {task_id} is used twice")
        seen.add(task_id)
        title = item.get("title", "")
        if not isinstance(title, str):
            raise _error("INVALID_REQUEST", f"{where}: title must be a string")
        found.append(
            TaskSpec(
                task_id,
                title,
                _strings(item, "seeds", where),
                _strings(item, "edits", where),
                _strings(item, "shared", where),
            )
        )
    return found


def load_tasks(path: Path) -> list[TaskSpec]:
    """Read ``TASKS.(json|yaml)``. Raises ``ContextError`` (exit 2) on input errors."""
    try:
        text = Path(path).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise _error("UNREADABLE", f"{path} can't be read: {exc}") from exc
    try:
        if Path(path).suffix.lower() in {".yaml", ".yml"}:
            import yaml

            data = yaml.safe_load(text)
        else:
            data = json.loads(text)
    except Exception as exc:  # yaml and json raise their own error types
        raise _error(
            "UNREADABLE", f"{path} is not valid {Path(path).suffix or 'JSON'}: {exc}"
        ) from exc
    return tasks_from_data(data)


# ── prediction ──────────────────────────────────────────────────────────────────────────────────


def _stored_weight(root: Path) -> float | None:
    """``ranked_weight`` of a backtest stored in ``<worktree>/.ananke/context/backtest.json``, if any."""
    path = root / ".ananke" / "context" / BACKTEST_FILE
    if path.is_symlink() or not path.is_file():
        return None
    try:
        value = json.loads(path.read_text(encoding="utf-8")).get("ranked_weight")
    except (OSError, ValueError, AttributeError):
        return None
    if isinstance(value, bool) or not isinstance(value, int | float) or value < 0:
        return None
    return float(value)


def _history_weight(root: Path) -> float:
    stored = _stored_weight(root)
    return DEFAULT_HISTORY_WEIGHT if stored is None else stored


def _weight_note(root: Path, weight: float, given: float | None) -> str:
    if given is not None:
        return f"co-change history weight {weight:g} (given)"
    if _stored_weight(root) == weight:
        return f"co-change history weight {weight:g} (from the backtest in .ananke/context/{BACKTEST_FILE})"
    return (
        f"co-change history weight {weight:g} (the default; no stored backtest: `ananke graph whatif "
        f"--backtest 30 --json -o .ananke/context/{BACKTEST_FILE}` measures this repository's best)"
    )


def _ranked_scores(
    root: Path,
    graph: Any,
    start: list[str],
    seed_files: list[str],
    known: set[str],
    depth: int,
    weight: float,
) -> dict[str, float]:
    """The ranking road: graph ties and co-change strength, combined as the ranked what-if does."""
    from ananke.plexus.graph import history
    from ananke.plexus.insight import whatif

    ties = whatif.graph_scores(graph, start, depth) if start else {}
    shares: dict[str, float] = {}
    if weight > 0:
        for seed in seed_files:
            for other, tie in history.related(root, seed, known).items():
                shares[other] = max(shares.get(other, 0.0), float(tie))
    return {
        p: whatif.combine(ties.get(p, 0.0), shares.get(p, 0.0), weight)
        for p in set(ties) | set(shares)
    }


def _walk_scores(graph: Any, start: list[str], depth: int) -> dict[str, float]:
    """The graph-walk road: each file's best chain confidence, plus a little per extra tie (ordering only)."""
    from ananke.plexus.insight.whatif import simulate

    if not start:
        return {}
    best: dict[str, float] = {}
    ties: dict[str, int] = {}
    for row in simulate(graph, start, depth, both=True).values():
        path = row.get("path") or ""
        if path:
            best[path] = max(best.get(path, 0.0), float(row["confidence"]))
            ties[path] = ties.get(path, 0) + 1
    return {p: min(1.0, c * (0.97 + 0.01 * min(ties[p], 3))) for p, c in best.items()}


def _predict(
    root: Path,
    graph: Any,
    known: set[str],
    task: TaskSpec,
    *,
    top: int,
    depth: int,
    weight: float,
    use_ranking: bool = True,
) -> tuple[PlannedTask, list[str], str, str]:
    """(the planned task, seeds not found, road used, why the ranking road was not used)."""
    from ananke.plexus.insight.whatif import seeds as find_seeds

    start, missing = find_seeds(graph, list(task.seeds)) if task.seeds else ([], [])
    by_id = {n.node_id: n.path for n in graph.nodes}
    seed_files = sorted({by_id.get(s, "") for s in start} - {""})
    # a seed naming a file the graph does not parse (docs, data) still stands for itself
    for name in list(missing):
        if (root / name).is_file():
            seed_files.append(name)
            missing.remove(name)
    road, why = "graph", ""
    scores: dict[str, float] = {}
    if use_ranking:
        try:
            scores = _ranked_scores(root, graph, start, seed_files, known, depth, weight)
            road = "ranking"
        except Exception as exc:  # the ranking package is optional for the planner
            why = f"{type(exc).__name__}: {exc}"
    if road == "graph":
        scores = _walk_scores(graph, start, depth)
    fixed = list(dict.fromkeys([*task.edits, *seed_files]))
    others = sorted(
        (
            (p, s)
            for p, s in scores.items()
            if p not in fixed and s > 0 and (p in known or (root / p).is_file())
        ),
        key=lambda item: (-item[1], item[0]),
    )
    chosen = [p for p, s in others if s >= MIN_SCORE][: max(0, top)]
    watch = [p for p, _ in others if p not in chosen]
    table = dict.fromkeys(fixed, 1.0)
    table.update({p: round(s, 4) for p, s in others})
    return PlannedTask(task.id, tuple(fixed + chosen), tuple(watch), table), missing, road, why


def plan(
    root: Path,
    tasks: Sequence[TaskSpec],
    top: int = 8,
    depth: int = 1,
    *,
    w_hist: float | None = None,
) -> Plan:
    """Score every file per task (seed files, graph reach, co-change), predict edits, find conflicts, colour waves.

    A task with no seed and no declared edit (or only seeds the graph does not know) cannot be predicted: it is put
    in a wave of its own and the plan says so.
    """
    if not tasks:
        return Plan((), (), (), (), notes=(), road="graph")
    from ananke.plexus.context import fresh_graph

    root = Path(root).resolve()
    graph = fresh_graph(root)
    known = {n.path for n in graph.nodes if n.kind == "file" and n.path}
    weight = _history_weight(root) if w_hist is None else max(0.0, float(w_hist))
    notes: list[str] = [LIKELY_NOTE]
    planned: list[PlannedTask] = []
    alone: list[str] = []
    roads: set[str] = set()
    failures: set[str] = set()
    for task in tasks:
        item, missing, road, why = _predict(
            root, graph, known, task, top=top, depth=depth, weight=weight
        )
        roads.add(road)
        if why:
            failures.add(why)
        if missing:
            notes.append(f"{task.id}: not in the code graph: {', '.join(missing)}")
        if not item.edits:
            alone.append(task.id)
            reason = "no seed" if not task.seeds else "no seed the graph knows"
            notes.append(
                f"{task.id} has {reason} and no declared edits: its files can't be predicted, so it is "
                "planned alone"
            )
        planned.append(item)
    road = "ranking" if roads == {"ranking"} else "graph"
    if road == "ranking":
        notes.append(
            "predicted from graph ties and co-change history; " + _weight_note(root, weight, w_hist)
        )
    else:
        detail = f" ({sorted(failures)[0]})" if failures else ""
        notes.append(f"predicted from the graph walk only: the ranking could not run{detail}")
    conflicts = _conflicts(tasks, planned)
    waves, chains = _colour([t.id for t in tasks], alone, conflicts)
    return Plan(tuple(planned), tuple(conflicts), waves, chains, tuple(notes), road)


def _conflicts(tasks: Sequence[TaskSpec], planned: Sequence[PlannedTask]) -> list[Conflict]:
    pairs = list(zip(tasks, planned, strict=True))
    found: list[Conflict] = []
    for i, (a, pa) in enumerate(pairs):
        for b, pb in pairs[i + 1 :]:
            free = set(a.shared) & set(b.shared)
            files = (set(pa.edits) & set(pb.edits)) - free
            if files:
                declared = (set(a.edits) & set(b.edits)) - free
                found.append(Conflict(a.id, b.id, tuple(sorted(files)), declared=bool(declared)))
    return found


def _colour(
    order: list[str], alone: list[str], conflicts: Sequence[Conflict]
) -> tuple[tuple[tuple[str, ...], ...], tuple[tuple[str, ...], ...]]:
    """Greedy colouring in input order (no two conflicting tasks share a wave); tasks planned alone come last, one
    wave each. Chains: the connected groups of conflicting tasks, in input order."""
    near: dict[str, set[str]] = {t: set() for t in order}
    for c in conflicts:
        near[c.a].add(c.b)
        near[c.b].add(c.a)
    waves: list[list[str]] = []
    for task in order:
        if task in alone:
            continue
        for wave in waves:
            if not near[task] & set(wave):
                wave.append(task)
                break
        else:
            waves.append([task])
    waves += [[t] for t in order if t in alone]
    chains: list[tuple[str, ...]] = []
    placed: set[str] = set()
    for task in order:
        if task in placed or not near[task]:
            continue
        group: set[str] = set()
        todo = [task]
        while todo:
            t = todo.pop()
            if t not in group:
                group.add(t)
                todo.extend(near[t] - group)
        placed |= group
        chains.append(tuple(t for t in order if t in group))
    return tuple(tuple(w) for w in waves), tuple(chains)


def plan_text(result: Plan) -> str:
    """The plan as a few lines for a person: waves, each task's likely edits, conflicts, chains, notes."""
    lines = [f"wave {n}: {', '.join(w)}" for n, w in enumerate(result.waves, 1)]
    for task in result.tasks:
        edits = ", ".join(task.edits) or "(none predicted)"
        watch = f"  (watch {len(task.watch)})" if task.watch else ""
        lines.append(f"{task.id}  likely edits: {edits}{watch}")
    for c in result.conflicts:
        both = "  [both declared]" if c.declared else ""
        lines.append(f"conflict {c.a} ~ {c.b}: {', '.join(c.files)}{both}")
    lines += [f"chain: {' -> '.join(c)}" for c in result.chains]
    lines += [f"note: {n}" for n in result.notes]
    return "\n".join(lines)


# ── the tool server's ananke.work.* tools ───────────────────────────────────────────────────────


def _tool_error(code: str, message: str) -> dict[str, object]:
    return {"ok": False, "summary": f"{message} ({code})", "details": {"code": code}}


def _int(args: Mapping[str, object], key: str, default: int) -> int:
    value = args.get(key, default)
    return value if isinstance(value, int) and not isinstance(value, bool) else default


def _str(args: Mapping[str, object], key: str) -> str | None:
    value = args.get(key)
    return value if isinstance(value, str) and value else None


def _files(args: Mapping[str, object]) -> list[str]:
    value = args.get("files") or []
    if isinstance(value, str):
        return [value]
    return [str(v) for v in value] if isinstance(value, list) else []


def work_tool(root: Path, name: str, args: Mapping[str, object]) -> dict[str, object]:
    """The tool server's ``ananke.work.<name>`` tools (plan, list, check; claim, release, handover with
    ``--allow-mutations``). Returns the tool-result dict (``ok``, ``summary``, ``details``). ``plan`` never writes
    the board (it is a read-only tool); ``tasks`` is the JSON text of a task list or a file inside the project."""
    from ananke.plexus.board.store import BoardError
    from ananke.plexus.cli import work_cli
    from ananke.plexus.context import ContextError

    root = Path(root)
    done: dict[str, Any]
    try:
        if name == "plan":
            given = _str(args, "tasks")
            if given is None:
                return _tool_error(
                    "INVALID_REQUEST", "tasks: give the task list as JSON text or a file path"
                )
            if given.lstrip().startswith("{"):
                try:
                    specs = tasks_from_data(json.loads(given))
                except ValueError as exc:
                    return _tool_error("UNREADABLE", f"tasks is not valid JSON: {exc}")
            else:
                top_dir = work_cli.worktree_root(root)
                specs = load_tasks(top_dir / work_cli.relative_path(top_dir, given))
            result = plan(root, specs, top=_int(args, "top", 8), depth=_int(args, "depth", 1))
            declared = [c for c in result.conflicts if c.declared]
            summary = f"{len(result.tasks)} task(s) in {len(result.waves)} wave(s)" + (
                f"; {len(declared)} conflict(s) between declared edits" if declared else ""
            )
            return {"ok": True, "summary": summary, "details": result.to_json()}
        if name == "list":
            listing = work_cli.board_listing(root)
            return {"ok": True, "summary": listing["text"], "details": {"tasks": listing["tasks"]}}
        if name == "check":
            done = work_cli.check_change(
                root, _str(args, "task"), staged=args.get("staged") is True, base=_str(args, "base")
            )
        elif name == "claim":
            worktree = _str(args, "worktree")
            done = work_cli.claim_files(
                root,
                _str(args, "task") or "",
                _files(args),
                worktree=Path(worktree) if worktree else None,
                lease=_str(args, "lease") or "4h",
                from_plan=args.get("from_plan") is True,
            )
        elif name == "release":
            done = work_cli.release_files(root, _str(args, "task") or "", _files(args) or None)
        elif name == "handover":
            to = _str(args, "to")
            if to is None:
                return _tool_error(
                    "INVALID_REQUEST", "to: name the worktree that takes the task over"
                )
            done = work_cli.handover_task(root, _str(args, "task") or "", Path(to))
        else:
            return _tool_error("UNKNOWN_TOOL", f"no tool ananke.work.{name}")
    except (work_cli.WorkError, BoardError, ContextError) as exc:
        return _tool_error(exc.code, exc.message)
    details = {k: v for k, v in done.items() if k != "text"}
    return {"ok": bool(done["ok"]), "summary": str(done["text"]), "details": details}
