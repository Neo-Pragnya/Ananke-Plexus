"""Replay of synthetic hook events: ranged reads and plain-text searches are never refused (spec §3.1, principle 2)."""

from __future__ import annotations

import random
import subprocess
from collections.abc import Iterator
from pathlib import Path

import pytest

from ananke.plexus.guard import clients, core

_HERE = Path(__file__).resolve().parent
_CHECKOUT_BOARD = (
    Path(
        subprocess.run(
            ["git", "-C", str(_HERE), "rev-parse", "--path-format=absolute", "--git-common-dir"],
            capture_output=True,
            text=True,
            check=False,
        ).stdout.strip()
        or _HERE
    )
    / "ananke"
)


def _listing() -> list[str]:
    if not _CHECKOUT_BOARD.is_dir():
        return []
    # entry names only, as the first-use tests do: live hooks of other sessions write the checkout's board while
    # the suite runs, so its size and time move (and its -wal/-shm files come and go); the shared parse cache is
    # extended by any graph read
    return sorted(
        p.relative_to(_CHECKOUT_BOARD).as_posix()
        for p in _CHECKOUT_BOARD.rglob("*")
        if "cache" not in p.relative_to(_CHECKOUT_BOARD).parts[:1]
        and not p.name.startswith("board.sqlite-")
    )


@pytest.fixture(autouse=True, scope="module")
def checkout_board_untouched() -> Iterator[None]:
    """Fails the module if anything here opened or wrote the checkout's own board."""
    before = _listing()
    yield
    assert _listing() == before, f"{_CHECKOUT_BOARD} changed during {__name__}"


NAMES = ("Board", "claim", "release", "MAX_ITEMS", "Planner", "load_tasks", "f7")
BIG = "".join(f"def f{i}():\n    return {i}\n\n" for i in range(150))
WORDS = (
    "timeout",
    "reason",
    "out of stock",
    "TODO",
    "error:",
    "board claim",
    "retry later",
    "shelf_full",
)


def synthetic_events(root: Path, n: int, seed: int = 7) -> list[tuple[str, dict[str, object], str]]:
    """(client, payload, kind) where kind is what the event must never be refused for, or ''."""
    rng = random.Random(seed)
    big, small = str(root / "pkg" / "big.py"), str(root / "pkg" / "small.py")
    out: list[tuple[str, dict[str, object], str]] = []
    for i in range(n):
        session, agent = f"s{rng.randrange(5)}", rng.choice(["", "", "a1", "a2"])
        roll = rng.randrange(15)
        name = rng.choice(NAMES)
        word = rng.choice(WORDS)
        line = rng.randrange(1, 400)
        cases: list[tuple[str, dict[str, object], str]] = [
            ("claude-code", {"tool_name": "Read", "tool_input": {"file_path": big, "offset": line, "limit": 40}}, "ranged"),
            ("claude-code", {"tool_name": "Bash", "tool_input": {"command": f"sed -n {line},{line + 30}p pkg/big.py"}}, "ranged"),
            ("claude-code", {"tool_name": "Bash", "tool_input": {"command": f"head -n {line % 200 + 1} {big}"}}, "ranged"),
            ("claude-code", {"tool_name": "Bash", "tool_input": {"command": f"cd {root} && tail -20 pkg/big.py"}}, "ranged"),
            ("copilot", {"toolName": "view", "toolArgs": {"path": big, "view_range": [line, line + 9]}}, "ranged"),
            ("claude-code", {"tool_name": "Grep", "tool_input": {"pattern": word}}, "text"),
            ("claude-code", {"tool_name": "Bash", "tool_input": {"command": f"rg -n '{word}' pkg"}}, "text"),
            ("cursor", {"hook_event_name": "beforeShellExecution", "command": f'grep -rn "{word}" .'}, "text"),
            ("claude-code", {"tool_name": "Read", "tool_input": {"file_path": rng.choice([big, small])}}, ""),
            ("claude-code", {"tool_name": "Grep", "tool_input": {"pattern": name}}, ""),
            ("claude-code", {"tool_name": "Bash", "tool_input": {"command": f"ananke context outline {big}"}}, ""),
            ("claude-code", {"tool_name": "Bash", "tool_input": {"command": f'ananke context miss "q{i}" --target {name}'}}, ""),
            ("claude-code", {"tool_name": "Bash", "tool_input": {"command": f"F=pkg/big.py; env -u X sed -n {line},{line + 30}p $F"}}, "ranged"),
            ("claude-code", {"tool_name": "Bash", "tool_input": {"command": f"P='{word}'; G=rg; $G -n \"$P\" pkg"}}, "text"),
            ("claude-code", {"tool_name": "Bash", "tool_input": {"command": f"A=/opt/tools/bin/ananke; $A context outline {big}"}}, ""),
        ]  # fmt: skip
        client, payload, kind = cases[roll]
        payload = {**payload, "cwd": str(root), "session_id": session, "agent_id": agent}
        if client == "cursor":
            payload["conversation_id"] = session
        out.append((client, payload, kind))
    return out


def make_repo(root: Path) -> Path:
    (root / "pkg").mkdir(parents=True)
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    (root / "pkg" / "big.py").write_text(BIG, encoding="utf-8")
    (root / "pkg" / "small.py").write_text("def tiny():\n    return 1\n", encoding="utf-8")
    (root / ".ananke" / "context").mkdir(parents=True)
    (root / ".ananke" / "context" / "names.txt").write_text(
        "\n".join(NAMES) + "\n", encoding="utf-8"
    )
    return root


def test_replay_never_refuses_ranged_reads_or_plain_text_searches(tmp_path: Path) -> None:
    root = make_repo(tmp_path / "r")
    refused: dict[str, int] = {"ranged": 0, "text": 0, "": 0}
    seen: dict[str, int] = {"ranged": 0, "text": 0, "": 0}
    for client, payload, kind in synthetic_events(root, 600):
        decision = core.decide(clients.parse(client, payload))
        seen[kind] += 1
        refused[kind] += not decision.allow
    assert seen["ranged"] > 100 and seen["text"] > 100
    assert refused["ranged"] == 0
    assert refused["text"] == 0
    assert refused[""] > 0  # the guard does refuse something in this replay
