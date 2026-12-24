"""Misses and the usage ledger: ``ananke context miss | misses | usage``.

docs/reference/graph-first.md §2.2. Data lives in the board (:mod:`ananke.plexus.board.store`), the same file from
every worktree of a repository. The ledger is not a transcript: counts, command names, repository-relative paths.
Question text is stored only here, when an agent records a miss itself.

The unlock a miss grants is written by the guard hook, which sees the ``miss`` command with the session and agent
ids; this module only records the question. Usage groups therefore count the misses the hooks saw (per session and
agent); misses recorded outside a hooked session appear in ``misses`` and in the report's total line.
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
        "whole_reads": {"total": 0, **dict.fromkeys(_WHOLE.values(), 0)},
        "ranged_reads": 0,
        "code_searches": {"total": 0, **dict.fromkeys(_CODE.values(), 0)},
        "text_searches": 0,
        "edits": {"total": 0, **dict.fromkeys(_EDIT.values(), 0)},
        "misses": 0,
        "hook_failures": 0,
        "timeouts": 0,
        "graph_share": None,
    }


def _add(group: dict[str, Any], event: str, name: str, n: int) -> None:
    if event == "graph_call":
        calls = group["graph_calls"]
        calls["total"] += n
        calls[name or "?"] = calls.get(name or "?", 0) + n
    elif event in _WHOLE:
        group["whole_reads"]["total"] += n
        group["whole_reads"][_WHOLE[event]] += n
    elif event in _CODE:
        group["code_searches"]["total"] += n
        group["code_searches"][_CODE[event]] += n
    elif event in _EDIT:
        group["edits"]["total"] += n
        group["edits"][_EDIT[event]] += n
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


def _line(group: dict[str, Any], by: str) -> str:
    calls = group["graph_calls"]
    detail = ", ".join(f"{k} {v}" for k, v in calls.items() if k != "total")
    reads, code, edits = group["whole_reads"], group["code_searches"], group["edits"]
    share = group["graph_share"]
    lines = [
        f"{by} {group['group'] or '-'}",
        f"  graph calls {calls['total']}" + (f" ({detail})" if detail else ""),
        f"  whole reads {reads['total']}: refused {reads['refused']}, allowed {reads['allowed']}, "
        f"after outline {reads['after_outline']}, after miss {reads['after_miss']}"
        + (f", advised {reads['advised']}" if reads["advised"] else ""),
        f"  ranged reads {group['ranged_reads']}",
        f"  code-name searches {code['total']}: refused {code['refused']}, after miss {code['after_miss']}"
        + (f", advised {code['advised']}" if code["advised"] else ""),
        f"  text searches {group['text_searches']}",
    ]
    if edits["total"]:
        lines.append(
            f"  edits {edits['total']}: refused {edits['refused']}"
            + (f", advised {edits['advised']}" if edits["advised"] else "")
        )
    lines.append(
        f"  misses {group['misses']}, hook failures {group['hook_failures']}, "
        f"time-outs {group['timeouts']} (allowed)"
    )
    lines.append("  graph share " + ("-" if share is None else f"{share:.2f}"))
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


def report(root: Path, *, by: GroupBy = "session", since: date | None = None) -> dict[str, Any]:
    """``context usage [--by ...] [--since DATE]``: per group, graph calls by command, reads, searches, misses, hook
    failures and the graph share. Returns ``{"groups": [...], "text": str}``.

    Graph share = graph calls ÷ (graph calls + whole reads + code-name searches), all whole reads and code-name
    searches counted (refused, allowed, after an outline or a miss); ``None`` when that sum is 0."""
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
    groups: dict[str, dict[str, Any]] = {}
    for row in rows:
        key = str(row[by])
        group = groups.setdefault(key, _empty_group(key))
        _add(group, row["event"], row["name"], int(row["count"]))
    ordered = [groups[k] for k in sorted(groups)]
    for group in ordered:
        graph = group["graph_calls"]["total"]
        denominator = graph + group["whole_reads"]["total"] + group["code_searches"]["total"]
        group["graph_share"] = graph / denominator if denominator else None
    total = guard_totals(rows)
    if not ordered:
        text = "no usage recorded for this repository yet\n"
    else:
        text = "\n".join(_line(g, by) for g in ordered) + "\n"
        text += f"total: {totals_line(total)}\n"
    text += f"misses recorded in the board: {recorded}\n"
    return {"groups": ordered, "total": total, "misses_recorded": recorded, "text": text}
