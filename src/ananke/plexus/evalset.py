"""``ananke context evalset``: score a build on a question set kept outside any repository (graph-first.md §2.4.1).

A set is a JSONL file: one ``{"set": {"threshold": 0.8, "seconds": 60, "rev": "..."}}`` line and one line per
question, ``{"id": "q1", "class": "callers", "command": ["context", "callers", "bake"], "expect": {"rows_all":
[...], "rows_any": [...], "absent": [...], "found": true}}``. Expectations are row fragments, not whole outputs.

``run`` answers every question with this build (``python -I -m ananke``, so the repository cannot shadow it; one
subprocess each, with a time limit) in a clone of the repository at the commit asked, made in a work folder outside
it: the repository itself is only read (``git rev-parse`` and ``git clone``). The clone and the questions' git calls
read no user or system git settings and run no hook, file monitor or submodule; a clone kept in ``--work`` is reused
only when its origin is the repository asked. What it prints names question ids, counts and timings only, never a
question's text or an answer, so a private set's result can be shown anywhere.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
import time
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

MAX_QUESTIONS = 200
MAX_SECONDS = 300
DEFAULT_SECONDS = 60
MAX_FRAGMENTS = 50
MAX_PROBLEMS = 20
_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,39}")
_REV = re.compile(r"[A-Za-z0-9_./^~@{}-]{1,100}")
_KEYS = {"id", "class", "command", "expect", "from", "added"}
_EXPECT = {"rows_all", "rows_any", "absent", "found"}
_OWN = (
    "--project",
    "--rev",
)  # the run sets these (the parser takes no abbreviation of a long option)
# git in the clone (clone, fetch, checkout and the questions' own git calls) reads no user or system settings
# and runs no hook, monitor or submodule, so nothing the repository holds (an attribute naming a filter driver,
# a submodule) can make it run a program
_SEALED = {"core.hooksPath": "/dev/null", "core.fsmonitor": "false", "submodule.recurse": "false"}
_CLONE_KEYS = re.compile(
    r"core\.(repositoryformatversion|filemode|bare|logallrefupdates|ignorecase|precomposeunicode)"
    r"|remote\.origin\.(url|fetch)|branch\.[^=]+\.(remote|merge)"
)


class SetError(ValueError):
    """A set that cannot be run; the message names line numbers and reasons, never the set's text."""


@dataclass
class Question:
    id: str
    klass: str
    command: list[str]
    rows_all: list[str] = field(default_factory=list)
    rows_any: list[str] = field(default_factory=list)
    absent: list[str] = field(default_factory=list)
    found: bool | None = None


@dataclass
class QuestionSet:
    threshold: float
    seconds: int
    rev: str | None
    questions: list[Question]


def _inside_tool_repo(path: Path) -> bool:
    """Whether ``path`` lies in a git work tree of this tool's own (public) repository."""
    for parent in path.resolve().parents:
        project = parent / "pyproject.toml"
        if (parent / ".git").exists():
            try:
                text = project.read_text(encoding="utf-8") if project.is_file() else ""
            except OSError:
                text = ""
            return re.search(r'(?m)^name\s*=\s*"ananke-plexus"', text) is not None
    return False


def load(path: Path) -> QuestionSet:
    """Read and check a set; :class:`SetError` lists what is wrong by line number."""
    if _inside_tool_repo(path):
        raise SetError(
            "the set lies inside a work tree of this tool's own repository; keep sets outside it"
        )
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeDecodeError) as exc:
        raise SetError(f"cannot read the set ({type(exc).__name__})") from exc
    from ananke.plexus.guard.shell import GRAPH_COMMANDS

    problems: list[str] = []
    header: dict[str, Any] | None = None
    questions: list[Question] = []
    ids: set[str] = set()
    for n, raw in enumerate(lines, 1):
        if not raw.strip():
            continue
        try:
            item = json.loads(raw)
        except ValueError:
            problems.append(f"line {n}: not JSON")
            continue
        if not isinstance(item, dict):
            problems.append(f"line {n}: not an object")
        elif "set" in item:
            if header is not None:
                problems.append(f"line {n}: a second set line")
            header = item["set"] if isinstance(item["set"], dict) else {}
            problems += [f"line {n}: {p}" for p in _header_problems(header)]
        else:
            why = _question_problems(item, GRAPH_COMMANDS, ids)
            ids.add(str(item.get("id")))
            problems += [f"line {n}: {p}" for p in why]
            if not why:
                expect = item["expect"]
                questions.append(Question(item["id"], str(item.get("class", "")), item["command"],
                                          list(expect.get("rows_all", [])), list(expect.get("rows_any", [])),
                                          list(expect.get("absent", [])), expect.get("found")))  # fmt: skip
    if header is None:
        problems.append('no {"set": {"threshold": ...}} line')
    if not questions and not problems:
        problems.append("no questions")
    if len(questions) > MAX_QUESTIONS:
        problems.append(f"{len(questions)} questions; at most {MAX_QUESTIONS}")
    if problems:
        more = len(problems) - MAX_PROBLEMS
        raise SetError(
            "\n".join(problems[:MAX_PROBLEMS] + ([f"... and {more} more"] if more > 0 else []))
        )
    header = header or {}
    return QuestionSet(float(header["threshold"]), int(header.get("seconds", DEFAULT_SECONDS)),
                       header.get("rev"), questions)  # fmt: skip


def _rev_ok(rev: str) -> bool:
    return _REV.fullmatch(rev) is not None and not rev.startswith("-")


def _header_problems(header: dict[str, Any]) -> list[str]:
    out = []
    threshold = header.get("threshold")
    if (
        not isinstance(threshold, (int, float))
        or isinstance(threshold, bool)
        or not 0 <= threshold <= 1
    ):
        out.append("threshold is a number from 0 to 1")
    seconds = header.get("seconds", DEFAULT_SECONDS)
    if not isinstance(seconds, int) or isinstance(seconds, bool) or not 1 <= seconds <= MAX_SECONDS:
        out.append(f"seconds is a whole number from 1 to {MAX_SECONDS}")
    rev = header.get("rev")
    if rev is not None and not (isinstance(rev, str) and _rev_ok(rev)):
        out.append("rev is a commit id, branch or tag, not starting with '-'")
    if set(header) - {"threshold", "seconds", "rev"}:
        out.append("the set line takes threshold, seconds and rev only")
    return out


def _question_problems(item: dict[str, Any], commands: frozenset[str], ids: set[str]) -> list[str]:
    out = []
    qid = item.get("id")
    if not (isinstance(qid, str) and _ID.fullmatch(qid)):
        out.append("id is 1 to 40 letters, digits, '_', '.' or '-'")
    elif qid in ids:
        out.append("an id used twice")
    if set(item) - _KEYS:
        out.append(f"keys are {', '.join(sorted(_KEYS))}")
    if not (isinstance(item.get("class", ""), str) and len(item.get("class", "")) <= 30):
        out.append("class is a short word")
    command = item.get("command")
    if not (
        isinstance(command, list)
        and 2 <= len(command) <= 40
        and all(isinstance(w, str) for w in command)
    ):
        out.append('command is a list of 2 to 40 words, starting "context"')
    elif command[0] != "context" or command[1] not in commands:
        out.append("command is a reading graph command: context " + "|".join(sorted(commands)))
    elif any(w.split("=", 1)[0] in _OWN for w in command):
        out.append("the run sets --project and --rev; leave them out of the command")
    expect = item.get("expect")
    if not isinstance(expect, dict) or set(expect) - _EXPECT:
        out.append(f"expect is an object of {', '.join(sorted(_EXPECT))}")
        return out
    for key in ("rows_all", "rows_any", "absent"):
        rows = expect.get(key, [])
        if not (isinstance(rows, list) and len(rows) <= MAX_FRAGMENTS
                and all(isinstance(r, str) and r.strip() for r in rows)):  # fmt: skip
            out.append(f"{key} is a list of at most {MAX_FRAGMENTS} non-empty strings")
    if expect.get("found") not in (None, True, False):
        out.append("found is true or false")
    if not (expect.get("rows_all") or expect.get("rows_any") or "found" in expect):
        out.append("expect needs rows_all, rows_any or found")
    return out


def score(q: Question, code: int | None, out: str) -> str:
    """answered: every expectation met; partly: some expected row found; not: none (or an error or time-out)."""
    if code is None or code not in (0, 1):
        return "not"
    hits = [f in out for f in q.rows_all]
    some = [f in out for f in q.rows_any]
    whole = all(hits) and (not q.rows_any or any(some)) and not any(f in out for f in q.absent)
    if whole and (q.found is None or (code == 0) == q.found):
        return "answered"
    return "partly" if any(hits) or any(some) else "not"


def _sealed_env() -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1", GIT_TERMINAL_PROMPT="0",
               GIT_CONFIG_COUNT=str(len(_SEALED)))  # fmt: skip
    for i, (key, value) in enumerate(_SEALED.items()):
        env[f"GIT_CONFIG_KEY_{i}"], env[f"GIT_CONFIG_VALUE_{i}"] = key, value
    return env


def _git(*args: str, sealed: bool = False) -> str:
    env = _sealed_env() if sealed else None
    verb = next((w for w in args if not w.startswith("-") and "=" not in w and "/" not in w), "git")
    try:
        done = subprocess.run(  # noqa: S603 - fixed argv
            ["git", *args],  # noqa: S607 - git from PATH, like the rest of the harness
            capture_output=True, text=True, timeout=600, check=False, env=env,
        )  # fmt: skip
    except (OSError, subprocess.SubprocessError) as exc:
        raise SetError(f"git {verb} failed ({type(exc).__name__})") from exc
    if done.returncode:
        raise SetError(f"git {verb} failed ({done.returncode})")
    return done.stdout.strip()


def _reusable(clone: Path, repo: Path) -> bool:
    """Whether the work folder holds a clone to fetch into: one whose origin is ``repo`` and whose settings are
    only those a clone writes. Anything else there raises :class:`SetError`; it is never fetched from or deleted."""
    if not os.path.lexists(clone):
        return False
    config = clone / ".git" / "config"
    keys: dict[str, str] = {}
    if not any(p.is_symlink() for p in (clone, config.parent, config)) and config.is_file():
        with suppress(SetError):
            listed = _git("config", "--file", str(config), "--list", sealed=True)
            keys = dict(line.split("=", 1) for line in listed.splitlines() if "=" in line)
    origin = keys.get("remote.origin.url", "")
    if not (
        origin
        and Path(origin).is_absolute()
        and Path(origin).resolve() == repo
        and all(_CLONE_KEYS.fullmatch(k) for k in keys)
    ):
        raise SetError(
            f"the work folder already holds '{clone.name}', which is not a plain clone of this repository; "
            "it was left as it is: give another --work folder"
        )
    return True


@contextmanager
def _clone(repo: Path, rev: str, work: Path | None) -> Iterator[tuple[Path, str]]:
    """A clone of ``repo`` checked out at ``rev`` in the work folder (kept for the next run when given)."""
    sha = _git(
        "-C", str(repo), "rev-parse", "--verify", "--quiet", "--end-of-options", f"{rev}^{{commit}}"
    )
    with (
        tempfile.TemporaryDirectory(prefix="ananke-evalset-")
        if work is None
        else _kept(work) as base
    ):
        clone = Path(base) / "clone"
        if _reusable(clone, repo):
            _git("-C", str(clone), "fetch", "-q", "--no-recurse-submodules", "origin", sealed=True)
        else:
            _git(
                "clone",
                "-q",
                "--no-checkout",
                "--template=",
                "--",
                str(repo),
                str(clone),
                sealed=True,
            )
        _git("-C", str(clone), "checkout", "-q", "--force", "--no-recurse-submodules", "--detach", sha,
             sealed=True)  # fmt: skip
        yield clone, sha


@contextmanager
def _kept(work: Path) -> Iterator[str]:
    work.mkdir(parents=True, exist_ok=True)
    yield str(work)


def run(set_path: Path, repo: Path, *, rev: str | None = None, build: str | None = None,
        work: Path | None = None) -> dict[str, Any]:  # fmt: skip
    """Answer every question of the set at the commit and score it (see the module doc)."""
    qs = load(set_path)
    if rev is not None and not _rev_ok(rev):
        raise SetError("--rev is a commit id, branch or tag, not starting with '-'")
    top = Path(_git("-C", str(repo), "rev-parse", "--show-toplevel")).resolve()
    if work is not None and (work.resolve() == top or top in work.resolve().parents):
        raise SetError("the work folder lies inside the repository it reads")
    rows: list[dict[str, Any]] = []
    env = _sealed_env()
    with _clone(top, rev or qs.rev or "HEAD", work) as (clone, sha):
        for q in qs.questions:
            start = time.monotonic()
            try:
                done = subprocess.run([sys.executable,  # noqa: S603 - this build, a checked graph command
                                      "-I", "-m", "ananke", *q.command, "--project", str(clone)],
                                      cwd=clone, capture_output=True, text=True, timeout=qs.seconds,
                                      stdin=subprocess.DEVNULL, env=env)  # fmt: skip
                code, out, note = (
                    done.returncode,
                    done.stdout,
                    "" if done.returncode in (0, 1) else "error",
                )
            except subprocess.TimeoutExpired:
                code, out, note = None, "", "time-out"
            status = score(q, code, out)
            rows.append({"id": q.id, "class": q.klass, "status": status, "note": note,
                         "seconds": round(time.monotonic() - start, 2)})  # fmt: skip
    counts = {s: sum(r["status"] == s for r in rows) for s in ("answered", "partly", "not")}
    share = counts["answered"] / len(rows)
    return {"build": build or "", "rev": sha[:12], "total": len(rows), **counts, "share": round(share, 3),
            "threshold": qs.threshold, "passed": share >= qs.threshold, "questions": rows}  # fmt: skip


def report(result: dict[str, Any]) -> str:
    """The score table: ids, counts and timings only."""
    build = f" (build {result['build']})" if result["build"] else ""
    lines = [f"evalset: {result['total']} questions at {result['rev']}{build}: {result['answered']} answered, "
             f"{result['partly']} partly, {result['not']} not; answered share {result['share']:.2f}, threshold "
             f"{result['threshold']:.2f}: {'PASS' if result['passed'] else 'FAIL'}"]  # fmt: skip
    lines += [f"{r['id']}  {r['status']}  {r['seconds']:.2f}s" + (f"  ({r['note']})" if r["note"] else "")
              for r in result["questions"]]  # fmt: skip
    classes: dict[str, list[int]] = {}
    for r in result["questions"]:
        c = classes.setdefault(r["class"] or "-", [0, 0])
        c[0] += r["status"] == "answered"
        c[1] += 1
    lines.append("by class: " + ", ".join(f"{k} {a}/{n}" for k, (a, n) in sorted(classes.items())))
    times = sorted(r["seconds"] for r in result["questions"])
    p95 = times[min(len(times) - 1, int(0.95 * len(times)))]
    lines.append(
        f"time: {sum(times):.1f}s in all, median {times[len(times) // 2]:.2f}s, P95 {p95:.2f}s"
    )
    return "\n".join(lines) + "\n"
