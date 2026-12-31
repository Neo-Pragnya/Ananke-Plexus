"""Misses and the usage ledger: ``ananke context miss | misses | usage``.

docs/reference/graph-first.md §2.2. Data lives in the board (:mod:`ananke.plexus.board.store`), the same file from
every worktree of a repository. The ledger is not a transcript: counts, command names, repository-relative paths.
Question text is stored only here, when an agent records a miss itself.

The unlock a miss grants is written by the guard hook, which sees the ``miss`` command with the session and agent
ids; this module only records the question.

Who counts what (§2.2): every ``ananke`` process counts itself in ``calls`` (:mod:`ananke.plexus.calls`); the guard
counts reads, searches, edits, tool-server questions and, as ``graph_line``/``miss_line``, the shell lines that start a
graph command. Graph calls here are the processes' rows and the tool-server questions; lines are shown, never added.
"""

from __future__ import annotations

import json
import time
from collections.abc import Sequence
from datetime import date, datetime
from pathlib import Path
from typing import Any, Literal

from ananke.plexus.guard.core import GuardTimeout, find_root, worktree_id

_SPEC = "docs/reference/graph-first.md"

GroupBy = Literal["session", "agent", "worktree", "day"]
MAX_QUESTION_CHARS = 400

# ledger events written by the guard (ananke.plexus.guard.core) → report fields
_WHOLE = {
    "read_refused": "refused",
    "read_allowed": "allowed",
    "read_after_outline": "after_outline",
    "read_unlocked": "after_miss",
    "read_advised": "advised",
}
TIMEOUT_NAME = (
    GuardTimeout.__name__
)  # a ``hook_failure`` of this name: the guard passed its time budget, allowed
_RANGE = {"range_refused": "refused", "range_advised": "advised"}
_DIFF = {
    "text_diff": "allowed",
    "diff_refused": "refused",
    "diff_after_changed": "after_changed",
    "diff_unlocked": "after_miss",
    "diff_advised": "advised",
}
_CODE = {"search_refused": "refused", "search_unlocked": "after_miss", "search_advised": "advised"}
_EDIT = {"edit": "allowed", "edit_refused": "refused", "edit_advised": "advised"}


def _error(code: str, message: str) -> Exception:
    from ananke.plexus.context import ContextError

    return ContextError(code, message)


def _open(root: Path, *, create: bool) -> Any:
    from ananke.plexus.board.store import Board

    top = find_root(root)
    if top is None:
        return None
    return Board.open(top, create=create)


def record_miss(
    root: Path,
    question: str,
    *,
    ran: str | None = None,
    wanted: str | None = None,
    fallback: str | None = None,
    target: str | None = None,
    expect: Sequence[str] = (),
    session: str = "",
    agent: str = "",
) -> dict[str, Any]:
    """Record a miss in the board. Returns ``{"id", "target", "text"}``; ``text`` is the line the command prints.

    Raises ``ContextError`` (exit 2) when ``question`` is empty or longer than MAX_QUESTION_CHARS. Outside a git
    repository nothing is recorded (``id`` is ``None``) and the text says so; nothing is locked there either."""
    if not question.strip():
        raise _error("INVALID_REQUEST", "miss needs the question the graph could not answer")
    if len(question) > MAX_QUESTION_CHARS:
        raise _error(
            "INVALID_REQUEST",
            f"the question is {len(question)} characters; keep it to {MAX_QUESTION_CHARS}",
        )
    top = find_root(root)
    board = _open(root, create=True)
    if top is None or board is None:
        return {
            "id": None,
            "target": target,
            "text": f"miss not recorded: {root} is not in a git repository (nothing is locked there)",
        }
    with board:
        miss_id = board.add_miss(
            question=question,
            session=session,
            agent=agent,
            worktree=worktree_id(top),
            ran=ran,
            wanted=wanted,
            fallback=fallback,
            target=target,
            expect=list(expect) or None,
        )
    what = target or "your last refused action"
    return {
        "id": miss_id,
        "target": target,
        "text": f"miss recorded; {what} is unlocked for this session",
    }


def _since(since: date | None) -> float | None:
    return None if since is None else time.mktime(since.timetuple())


def misses(root: Path, *, since: date | None = None) -> list[dict[str, Any]]:
    """``context misses [--since DATE]``: recorded misses, oldest first, question text as written."""
    board = _open(root, create=False)
    if board is None:
        return []
    with board:
        rows = board.misses(since=_since(since))
    for row in rows:
        row["at"] = datetime.fromtimestamp(row["at"]).isoformat(timespec="seconds")
    return list(rows)


def unrecorded(root: Path, *, since: date | None = None) -> list[dict[str, Any]]:
    """``context misses --unrecorded``: refusals the same agent worked around with a plain read, search or diff of the
    same target, without recording a miss; oldest first. ``after_graph``: a graph command had answered before."""
    board = _open(root, create=False)
    if board is None:
        return []
    with board:
        rows = board.followups(state="around")
        labels = board.labels()
    first = _since(since) or 0.0
    return [
        {
            "at": datetime.fromtimestamp(row["at"]).isoformat(timespec="seconds"),
            "session": row["session"],
            "agent": labels.get((row["session"], row["agent"]), row["agent"]),
            "worktree": row["worktree"],
            "refused": row["kind"],
            "target": row["target"],
            "path": row["path"] or None,
            "then": row["way"].partition(" ")[0],
            "after_graph": " " in row["way"],
        }
        for row in rows
        if row["at"] >= first
    ]


def export_misses(root: Path, out: Path, *, labelled_only: bool = False) -> int:
    """``context misses export OUT.json``: write misses as eval cases (``{"question", "expect", "class": "miss"}``);
    returns how many were written."""
    cases = [
        {"question": row["question"], "expect": list(row.get("expect") or []), "class": "miss"}
        for row in misses(root)
        if row.get("expect") or not labelled_only
    ]
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(cases, indent=1) + "\n", encoding="utf-8")
    return len(cases)


def _empty_group(key: str) -> dict[str, Any]:
    return {
        "group": key,
        "graph_calls": {"total": 0},
        "graph_lines": 0,
        "failed_calls": 0,
        "answered_tokens": 0,
        "other_commands": 0,
        "whole_reads": {"total": 0, **dict.fromkeys(_WHOLE.values(), 0)},
        "ranged_reads": 0,
        "ranges_inside_one": {"total": 0, **dict.fromkeys(_RANGE.values(), 0)},
        "text_diffs": {"total": 0, **dict.fromkeys(_DIFF.values(), 0)},
        "export_reads": {"total": 0, "refused": 0},
        "export_searches": {"total": 0, "refused": 0, "text": 0},
        "tool_server_calls": {},
        "code_searches": {"total": 0, **dict.fromkeys(_CODE.values(), 0)},
        "text_searches": 0,
        "edits": {"total": 0, **dict.fromkeys(_EDIT.values(), 0)},
        "misses": 0,
        "worked_around": 0,
        "hook_failures": 0,
        "timeouts": 0,
        "graph_share": None,
        "graph_share_all": None,
        "worktrees": [],
        "days": [],
    }


def _add(group: dict[str, Any], event: str, name: str, n: int) -> None:
    if event == "graph_call":
        calls = group["graph_calls"]
        calls["total"] += n
        calls[name or "?"] = calls.get(name or "?", 0) + n
    elif event == "graph_line":
        group["graph_lines"] += n
    elif event in _WHOLE:
        group["whole_reads"]["total"] += n
        group["whole_reads"][_WHOLE[event]] += n
    elif event in _CODE:
        group["code_searches"]["total"] += n
        group["code_searches"][_CODE[event]] += n
    elif event in _EDIT:
        group["edits"]["total"] += n
        group["edits"][_EDIT[event]] += n
    elif event in _RANGE:
        group["ranges_inside_one"]["total"] += n
        group["ranges_inside_one"][_RANGE[event]] += n
    elif event in _DIFF:
        group["text_diffs"]["total"] += n
        group["text_diffs"][_DIFF[event]] += n
    elif event in (
        "export_read",
        "export_search",
    ):  # ``name``: what the same call is counted as in a repository
        field = group["export_reads" if event == "export_read" else "export_searches"]
        field["total"] += n
        if name.endswith("_refused"):
            field["refused"] += n
        elif name == "text_search":
            field["text"] += n
    elif event == "worked_around":
        group["worked_around"] += n
    elif event == "ranged_read":
        group["ranged_reads"] += n
    elif event == "text_search":
        group["text_searches"] += n
    elif event == "miss":
        group["misses"] += n
    elif event == "hook_failure" and name == TIMEOUT_NAME:
        group["timeouts"] += n  # the guard passed its time budget and allowed (§3.1)
    elif event == "hook_failure":
        group["hook_failures"] += n


def _add_call(group: dict[str, Any], row: dict[str, Any]) -> None:
    """One row of ``calls``: what ``ananke`` processes counted themselves."""
    if row["kind"] == "graph":
        if row["answered"]:
            _add(group, "graph_call", row["command"], int(row["answered"]))
        group["failed_calls"] += int(row["failed"])
        group["answered_tokens"] += int(row["tokens"])
    elif row["kind"] == "miss":
        group["misses"] += int(row["answered"])
    else:
        group["other_commands"] += int(row["answered"]) + int(row["failed"])


def _answered(group: dict[str, Any], detail: str) -> str:
    """The brackets after the number of graph calls: by command, tokens printed, calls refused."""
    parts = [detail] if detail else []
    if group["answered_tokens"]:
        parts.append(f"about {group['answered_tokens']:,} tokens")
    if group["failed_calls"]:
        parts.append(f"{group['failed_calls']} more failed")
    if asked := group["tool_server_calls"]:
        named = ", ".join(
            f"{k} {v}" for k, v in sorted(asked.items(), key=lambda kv: (-kv[1], kv[0]))
        )
        parts.append(f"{sum(asked.values())} of them through the tool server: {named}")
    return f" ({'; '.join(parts)})" if parts else ""


def _agent_line(group: dict[str, Any]) -> str:
    """One agent, one line, fit for a hand-back. The worktrees and days say which agent it is: an agent does not
    know its own id."""

    def part(label: str, field: dict[str, int]) -> str:
        return f"{label} {field['total']}" + (
            f" ({field['refused']} refused)" if field["refused"] else ""
        )

    calls = group["graph_calls"]
    detail = ", ".join(
        f"{k} {v}" for k, v in sorted(calls.items(), key=lambda kv: (-kv[1], kv[0])) if k != "total"
    )
    ranged = {
        "total": group["ranged_reads"] + group["ranges_inside_one"]["total"],
        "refused": group["ranges_inside_one"]["refused"],
    }
    parts = [
        f"graph calls {calls['total']}" + _answered(group, detail),
        part("whole reads", group["whole_reads"]),
        part("ranged reads", ranged),
        part("code-name searches", group["code_searches"]),
        f"text searches {group['text_searches']}",
        part("text diffs", group["text_diffs"]),
    ]
    if group["export_reads"]["total"] or group["export_searches"]["total"]:
        parts += [
            part("export reads", group["export_reads"]),
            part("export searches", group["export_searches"]),
        ]
    parts.append(f"misses {group['misses']}, worked around {group['worked_around']}")
    share, every = group["graph_share"], group["graph_share_all"]
    parts.append(
        "graph share "
        + ("-" if share is None else f"{share:.2f}")
        + ("" if every is None else f" (of all code reading {every:.2f})")
    )
    days = group["days"]
    when = days[0] if len(days) == 1 else f"{days[0]} to {days[-1]}"
    return (
        f"agent {group['group'] or '- (main)'} [{', '.join(group['worktrees'])}; {when}]: "
        + "; ".join(parts)
    )


def _line(group: dict[str, Any], by: str) -> str:
    calls = group["graph_calls"]
    detail = ", ".join(f"{k} {v}" for k, v in calls.items() if k != "total")
    reads, code, edits = group["whole_reads"], group["code_searches"], group["edits"]
    share, inside, diffs = group["graph_share"], group["ranges_inside_one"], group["text_diffs"]
    lines = [
        f"{by} {group['group'] or '-'}",
        f"  graph calls {calls['total']}" + _answered(group, detail),
        f"  whole reads {reads['total']}: refused {reads['refused']}, allowed {reads['allowed']}, "
        f"after outline {reads['after_outline']}, after miss {reads['after_miss']}"
        + (f", advised {reads['advised']}" if reads["advised"] else ""),
        f"  ranged reads {group['ranged_reads']}"
        + (
            f", inside one definition: refused {inside['refused']}, advised {inside['advised']}"
            if inside["total"]
            else ""
        ),
        f"  code-name searches {code['total']}: refused {code['refused']}, after miss {code['after_miss']}"
        + (f", advised {code['advised']}" if code["advised"] else ""),
        f"  text searches {group['text_searches']}",
    ]
    if diffs["total"]:
        lines.append(
            f"  text diffs of code {diffs['total']}: refused {diffs['refused']}, allowed {diffs['allowed']}, "
            f"after changed {diffs['after_changed']}, after miss {diffs['after_miss']}"
            + (f", advised {diffs['advised']}" if diffs["advised"] else "")
        )
    out_reads, out_searches = group["export_reads"], group["export_searches"]
    if out_reads["total"] or out_searches["total"]:
        lines.append(
            f"  in marked exports: reads {out_reads['total']} (refused {out_reads['refused']}), searches "
            f"{out_searches['total']} (refused {out_searches['refused']}, text {out_searches['text']})"
        )
    if edits["total"]:
        lines.append(
            f"  edits {edits['total']}: refused {edits['refused']}"
            + (f", advised {edits['advised']}" if edits["advised"] else "")
        )
    lines.append(
        f"  misses {group['misses']}, hook failures {group['hook_failures']}, "
        f"time-outs {group['timeouts']} (allowed)"
    )
    if group["worked_around"]:
        lines.append(
            f"  refusals worked around {group['worked_around']} (ananke context misses --unrecorded)"
        )
    every = group["graph_share_all"]
    lines.append(
        "  graph share "
        + ("-" if share is None else f"{share:.2f}")
        + ("" if every is None else f" (of all code reading {every:.2f})")
    )
    return "\n".join(lines)


def guard_totals(rows: Sequence[Any]) -> dict[str, Any]:
    """Over ledger rows: guard calls counted (every event, failures included), time-outs, other hook failures and
    the time-outs' share of the calls (``None`` when nothing was counted)."""
    calls = timeouts = failures = 0
    for row in rows:
        n = int(row["count"])
        calls += n
        if row["event"] == "hook_failure":
            if row["name"] == TIMEOUT_NAME:
                timeouts += n
            else:
                failures += n
    share = timeouts / calls if calls else None
    return {"calls": calls, "timeouts": timeouts, "hook_failures": failures, "timeout_share": share}


def totals_line(total: dict[str, Any]) -> str:
    share = total["timeout_share"]
    return (
        f"guard calls counted {total['calls']}: time-outs {total['timeouts']} (allowed"
        + ("" if share is None else f", {100 * share:.2f} % of calls")
        + f"), hook failures {total['hook_failures']}"
    )


def report(
    root: Path, *, by: GroupBy = "session", since: date | None = None, agent: str | None = None
) -> dict[str, Any]:
    """``context usage [--by ...] [--since DATE] [--agent NAME]``: per group, graph calls by command, reads, searches, misses, hook
    failures and the graph share. Returns ``{"groups": [...], "text": str}``.

    Graph share = graph calls ÷ (graph calls + whole reads + code-name searches), all whole reads and code-name
    searches counted (refused, allowed, after an outline or a miss); ``None`` when that sum is 0.

    ``agent``: that agent alone (its ``ANANKE_AGENT`` label, or the client's id), as its one hand-back line."""
    if agent is not None:
        by = "agent"
    board = _open(root, create=False)
    if board is None:
        return {
            "groups": [],
            "total": guard_totals([]),
            "misses_recorded": 0,
            "text": "no usage recorded for this repository yet\n",
        }
    first_day = since.isoformat() if since else ""
    with board:
        rows = [r for r in board.counters() if r["day"] >= first_day]
        recorded = len(board.misses(since=_since(since)))
        made = [r for r in board.calls() if r["day"] >= first_day]
    groups: dict[str, dict[str, Any]] = {}
    for row in rows:
        key = str(row[by])
        group = groups.setdefault(key, _empty_group(key))
        _add(group, row["event"], row["name"], int(row["count"]))
        if (
            row["event"] == "graph_call"
        ):  # a process counts itself: what the guard counts is a tool-server question
            asked = group["tool_server_calls"]
            asked[row["name"] or "?"] = asked.get(row["name"] or "?", 0) + int(row["count"])
        for field, value in (("worktrees", row["worktree"]), ("days", row["day"])):
            if value not in group[field]:
                group[field].append(value)
    for row in sorted(made, key=lambda r: r["kind"] == "other"):
        key = str(row[by])
        if row["kind"] == "other" and key not in groups:
            continue  # `ananke context usage` alone is no use of the graph
        group = groups.setdefault(key, _empty_group(key))
        _add_call(group, row)
        for field, value in (("worktrees", row["worktree"]), ("days", row["day"])):
            if value not in group[field]:
                group[field].append(value)
    ordered = [groups[k] for k in sorted(groups) if agent is None or k == agent]
    for group in ordered:
        graph = group["graph_calls"]["total"]
        denominator = graph + group["whole_reads"]["total"] + group["code_searches"]["total"]
        group["graph_share"] = graph / denominator if denominator else None
        for field in ("ranges_inside_one", "text_diffs", "export_reads", "export_searches"):
            denominator += group[field]["total"]
        denominator += group["ranged_reads"] - group["export_searches"]["text"]
        group["graph_share_all"] = graph / denominator if denominator else None
        group["worktrees"].sort()
        group["days"].sort()
    total = guard_totals(rows)
    if agent is not None:
        text = (
            "".join(_agent_line(g) + "\n" for g in ordered)
            or f"no usage recorded for agent {agent}\n"
        )
        return {"groups": ordered, "total": total, "misses_recorded": recorded, "text": text}
    if not ordered:
        text = "no usage recorded for this repository yet\n"
    else:
        text = "\n".join(_agent_line(g) if by == "agent" else _line(g, by) for g in ordered) + "\n"
        text += f"total: {totals_line(total)}\n"
    text += f"misses recorded in the board: {recorded}\n"
    return {"groups": ordered, "total": total, "misses_recorded": recorded, "text": text}
