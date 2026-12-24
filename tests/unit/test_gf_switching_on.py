"""P11 "Switching on": enable records its state always, one guard hook rather than two, ``status --guard``.

Every test works in a scratch repository and a scratch HOME: nothing here reads or writes a real user-level file.
"""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import pytest
from typer.testing import CliRunner

from ananke.plexus import context_enable
from ananke.plexus.context import PROJECT_BLOCK, ContextError, disable, enable
from ananke.plexus.context_enable import enable_status, guard_status, hook_state
from ananke.plexus.guard.core import GuardEvent, decide

BIG = "".join(f"def f{i}():\n    return {i}\n\n" for i in range(120))
_ENV = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid", "GIT_COMMITTER_NAME": "t",
        "GIT_COMMITTER_EMAIL": "t@example.invalid"}  # fmt: skip
GUARD = "ananke-guard claude-code"


@pytest.fixture(autouse=True)
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    folder = tmp_path / "home"
    folder.mkdir()
    monkeypatch.setenv("HOME", str(folder))
    monkeypatch.setattr(context_enable, "_guard_on_path", lambda: True)
    return folder


def repo(root: Path) -> Path:
    root.mkdir(parents=True)
    for args in (["init", "-q", "-b", "main"],):
        subprocess.run(["git", "-C", str(root), *args], check=True, env={**os.environ, **_ENV})
    (root / "src").mkdir()
    (root / "src" / "big.py").write_text(BIG, encoding="utf-8")
    subprocess.run(["git", "-C", str(root), "add", "-A"], check=True)
    subprocess.run(
        ["git", "-C", str(root), "commit", "-q", "-m", "i"], check=True, env={**os.environ, **_ENV}
    )
    return root


def everything(*folders: Path) -> dict[str, tuple[bytes, int]]:
    """Every file under the folders (``.git`` included) with its bytes and modification time."""
    out: dict[str, tuple[bytes, int]] = {}
    for folder in folders:
        for p in sorted(folder.rglob("*")):
            if p.is_file() and not p.is_symlink():
                out[str(p)] = (p.read_bytes(), p.stat().st_mtime_ns)
    return out


def user_settings(home: Path, data: object, name: str = ".claude/settings.json") -> Path:
    path = home / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(data if isinstance(data, str) else json.dumps(data), encoding="utf-8")
    return path


def claude_hook(
    command: str = GUARD, matcher: str | None = "", event: str = "PreToolUse"
) -> dict[str, object]:
    entry: dict[str, object] = {"hooks": [{"type": "command", "command": command}]}
    if matcher is not None:
        entry["matcher"] = matcher
    return {"hooks": {event: [entry]}}


def read_refused(root: Path) -> bool:
    event = GuardEvent(client="claude-code", tool="Read", action="read", cwd=str(root), session="s",
                       path="src/big.py")  # fmt: skip
    return not decide(event).allow


# ── A and C: the state is recorded by enable itself ─────────────────────────────────────────────


def test_a_enable_without_hooks_switches_the_guard_on(tmp_path: Path) -> None:
    root = repo(tmp_path / "r")
    assert enable_status(root) == "off" and not read_refused(root)
    result = enable(root, clients=["claude-code"], local=True)
    assert result["changes"] == [
        "CLAUDE.local.md: add a short block on reading this repository (claude-code)"
    ]
    assert enable_status(root) == "on"
    assert read_refused(root)  # a guard installed at user level is now on here


def test_c_an_identical_note_still_records_the_state_and_says_so(tmp_path: Path) -> None:
    root = repo(tmp_path / "r")
    (root / "CLAUDE.md").write_text("# Project\n\n" + PROJECT_BLOCK, encoding="utf-8")
    result = enable(root, clients=["claude-code"])
    assert result["changes"] == [] and result["notes"] == [context_enable.SWITCHED_ON_NOTE]
    assert enable_status(root) == "on"


@pytest.mark.parametrize("flags", [{}, {"local": True}, {"hooks": True}, {"enforce": True}])
def test_enable_twice_changes_nothing_the_second_time_and_says_so(
    tmp_path: Path, flags: dict[str, bool]
) -> None:
    root = repo(tmp_path / "r")
    enable(root, clients=["claude-code"], **flags)
    before = everything(root)
    again = enable(root, clients=["claude-code"], **flags)
    assert all(line.endswith("already installed") for line in again["changes"])  # git hooks say so
    assert context_enable.ALREADY_ON_NOTE in again["notes"]
    assert {k: v[0] for k, v in everything(root).items()} == {k: v[0] for k, v in before.items()}
    state = str(context_enable._state_path(root))
    assert everything(root)[state] == before[state]  # the state file is not even rewritten
    disable(root)
    assert enable_status(root) == "off"


def test_a_dry_run_records_no_state(tmp_path: Path) -> None:
    root = repo(tmp_path / "r")
    enable(root, clients=["claude-code"], dry_run=True)
    assert enable_status(root) == "off"


def test_the_state_of_enable_without_flags_names_no_file(tmp_path: Path) -> None:
    root = repo(tmp_path / "r")
    enable(root, clients=["claude-code"])
    state = json.loads(context_enable._state_path(root).read_text(encoding="utf-8"))
    assert state == {"version": 2, "user": False, "files": {}, "dirs": []}
    assert disable(root)["changes"] == [
        "CLAUDE.md: removed the block"
    ]  # disable's report is as before


# ── B: one hook, not two ────────────────────────────────────────────────────────────────────────

SPLIT = {"hooks": {"PreToolUse": [
    {"matcher": "Read|Grep|Glob", "hooks": [{"type": "command", "command": GUARD}]},
    {"matcher": "Bash|Edit|Write|MultiEdit|NotebookEdit|mcp__ananke__.*",
     "hooks": [{"type": "command", "command": "/usr/local/bin/ananke-guard claude-code"}]},
]}}  # fmt: skip


@pytest.mark.parametrize(
    "data",
    [claude_hook(), claude_hook(matcher="*"), claude_hook(matcher=None),
     claude_hook("/opt/tools/bin/ananke-guard claude-code"), claude_hook(f"{GUARD} --quiet"), SPLIT],
    ids=["empty-matcher", "star", "no-matcher", "path", "extra-args", "split-over-two-entries"],
)  # fmt: skip
def test_b_a_user_level_guard_hook_means_no_project_hook(
    tmp_path: Path, home: Path, data: object
) -> None:
    root = repo(tmp_path / "r")
    user = user_settings(home, data)
    before = everything(home)
    result = enable(root, clients=["claude-code"], hooks=True, local=True)
    assert not (root / ".claude").exists()
    assert result["skipped"] == [
        "claude-code: ~/.claude/settings.json already runs ananke-guard for these tools, so no project hook was "
        "written (--project-hooks writes one anyway)"
    ]
    assert everything(home) == before and user.is_file()  # read, never written
    assert enable_status(root) == "on"
    forced = enable(root, clients=["claude-code"], hooks=True, local=True, project_hooks=True)
    assert forced["changes"] == [
        ".claude/settings.local.json: run ananke-guard before reads, searches and edits (claude-code)"
    ]
    assert everything(home) == before


BAD_JSON = '{"hooks": {"PreToolUse": [ // ours\n]}}'
NEAR_MISSES = {
    "similar-name": claude_hook("ananke-guard-old claude-code"),
    "longer-name-in-path": claude_hook("/opt/x/ananke-guardian claude-code"),
    "another-program-first": claude_hook(f"echo {GUARD}"),
    "commented-out-command": claude_hook(f"# {GUARD}"),
    "commented-out-key": {"hooks": {"PreToolUse": [{"matcher": "", "hooks": [{"type": "command", "//command": GUARD}]}]}},
    "another-client": claude_hook("ananke-guard codex"),
    "other-tools-only": claude_hook(matcher="Bash"),
    "a-bad-matcher": claude_hook(matcher="Read|("),
    "after-tool-use": claude_hook(event="PostToolUse"),
    "all-hooks-disabled": {**claude_hook(), "disableAllHooks": True},
    "a-wrapper": claude_hook(f"sh -c '{GUARD}'"),
    "malformed": BAD_JSON,
    "not-an-object": "[]",
    "hooks-not-a-dict": '{"hooks": ["x"]}',
    "entries-not-dicts": '{"hooks": {"PreToolUse": ["x", 1, null]}}',
}  # fmt: skip


@pytest.mark.parametrize("case", sorted(NEAR_MISSES))
def test_b_near_misses_are_not_a_guard_hook(tmp_path: Path, home: Path, case: str) -> None:
    root = repo(tmp_path / "r")
    user_settings(home, NEAR_MISSES[case])
    before = everything(home)
    result = enable(root, clients=["claude-code"], hooks=True, local=True)
    assert result["changes"] == [
        "CLAUDE.local.md: add a short block on reading this repository (claude-code)",
        ".claude/settings.local.json: run ananke-guard before reads, searches and edits (claude-code)",
    ]
    assert everything(home) == before
    unreadable = [n for n in result["notes"] if "no usable user-level hook" in n]
    assert bool(unreadable) == (case in ("malformed", "not-an-object"))


def test_b_an_unreadable_user_file_is_reported_and_never_a_crash(
    tmp_path: Path, home: Path
) -> None:
    root = repo(tmp_path / "r")
    (home / ".claude" / "settings.json").mkdir(parents=True)  # a folder where the file would be
    result = enable(root, clients=["claude-code"], hooks=True, local=True)
    assert any(
        n.startswith("claude-code: ~/.claude/settings.json unreadable") for n in result["notes"]
    )
    assert (root / ".claude" / "settings.local.json").is_file()
    fifo = home / ".codex" / "hooks.json"
    fifo.parent.mkdir()
    os.mkfifo(fifo)  # would block a plain read
    assert hook_state(fifo, "codex").startswith("unreadable")


def test_b_other_clients_follow_the_same_rule(tmp_path: Path, home: Path) -> None:
    root = repo(tmp_path / "r")
    events = ("preToolUse", "beforeShellExecution", "beforeReadFile")
    user_settings(home, {"version": 1, "hooks": {e: [{"command": "ananke-guard cursor"}] for e in events}},
                  ".cursor/hooks.json")  # fmt: skip
    # a cursor entry in the codex file: not for codex
    user_settings(home, {"version": 1, "hooks": {"preToolUse": [{"command": "ananke-guard cursor"}]}},
                  ".codex/hooks.json")  # fmt: skip
    result = enable(root, clients=["cursor", "codex"], hooks=True)
    assert any(s.startswith("cursor: ~/.cursor/hooks.json already runs") for s in result["skipped"])
    assert (
        ".codex/hooks.json: run ananke-guard before reads, searches and edits (codex)"
        in result["changes"]
    )
    assert not (root / ".cursor" / "hooks.json").exists()


def test_b_project_hooks_needs_hooks(tmp_path: Path) -> None:
    root = repo(tmp_path / "r")
    with pytest.raises(ContextError) as caught:
        enable(root, clients=["claude-code"], project_hooks=True)
    assert caught.value.code == "INVALID_REQUEST"


# ── status --guard: a plain answer that changes nothing ─────────────────────────────────────────


def status_text(root: Path) -> str:
    from ananke.plexus.cli.context_cli import context_app

    out = CliRunner().invoke(context_app, ["status", "--guard", "--project", str(root)])
    assert out.exit_code == 0, out.output
    return out.output


def test_status_guard_answers_and_changes_nothing(tmp_path: Path, home: Path) -> None:
    root = repo(tmp_path / "r")
    first = everything(root, home)
    assert status_text(root) == (
        "switched on: no\nsources: graph no, settings no, enable state off\n"
        "hooks: none runs ananke-guard, so nothing is checked even when switched on\n"
    )
    assert everything(root, home) == first
    user_settings(home, claude_hook())
    enable(root, clients=["claude-code"], hooks=True, local=True, project_hooks=True)
    before = everything(root, home)
    text = status_text(root)
    assert text == (
        "switched on: yes (ananke context enable ran in this repository); enforce = deny\n"
        "sources: graph no, settings no, enable state on\n"
        "hook: claude-code, user level, ~/.claude/settings.json: runs ananke-guard\n"
        "hook: claude-code, project level, .claude/settings.local.json: runs ananke-guard\n"
        "note: claude-code runs ananke-guard from 2 hook files: 2 times per tool call\n"
    )
    assert guard_status(root)["by"] == "enable"
    assert (
        everything(root, home) == before
    )  # tree, git dir and home byte-identical, times unchanged


def test_status_guard_names_each_source(tmp_path: Path, home: Path) -> None:
    root = repo(tmp_path / "r")
    (root / "pyproject.toml").write_text(
        '[tool.ananke.context]\nenforce = "advise"\n', encoding="utf-8"
    )
    assert guard_status(root)["text"].startswith(
        "switched on: yes (the settings name enforce); enforce = advise"
    )
    (root / ".ananke" / "context").mkdir(parents=True)
    (root / ".ananke" / "context" / "names.txt").write_text("f1\n", encoding="utf-8")
    assert guard_status(root)["by"] == "graph"
    (root / "pyproject.toml").write_text(
        '[tool.ananke.context]\nenforce = "off"\n', encoding="utf-8"
    )
    assert guard_status(root)["text"].startswith(
        "switched on: no (its graph was built here); enforce = off"
    )
    user_settings(home, claude_hook(matcher="Bash"))
    assert (
        "~/.claude/settings.json: runs ananke-guard for some tools only"
        in guard_status(root)["text"]
    )
    user_settings(home, BAD_JSON)
    assert "~/.claude/settings.json: unreadable (JSONDecodeError)" in guard_status(root)["text"]
    plain = tmp_path / "plain"
    plain.mkdir()
    assert (
        guard_status(plain)["text"] == "not in a git worktree: the guard allows everything here\n"
    )
