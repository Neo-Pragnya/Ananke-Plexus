"""Per-client hook adapters and the ``ananke-guard`` entry point (docs/reference/graph-first.md §3.1-3.2)."""

from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import time
from collections.abc import Iterator
from pathlib import Path

import pytest

from ananke.plexus.board.store import Board
from ananke.plexus.guard import clients, core, main
from ananke.plexus.guard.clients import Answer, answer, parse
from ananke.plexus.guard.core import Decision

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


BIG = "".join(f"def f{i}():\n    return {i}\n\n" for i in range(120))


def make_repo(root: Path) -> Path:
    root.mkdir(parents=True)
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    (root / "big.py").write_text(BIG, encoding="utf-8")
    (root / ".ananke" / "context").mkdir(parents=True)
    (root / ".ananke" / "context" / "names.txt").write_text("Board\n", encoding="utf-8")
    return root


# ── parse ───────────────────────────────────────────────────────────────────────────────────────


def cc(tool: str, tool_input: dict[str, object], **extra: object) -> dict[str, object]:
    return {"session_id": "s", "cwd": "/w", "hook_event_name": "PreToolUse", "tool_name": tool,
            "tool_input": tool_input, **extra}  # fmt: skip


@pytest.mark.parametrize(
    ("payload", "action", "path"),
    [
        (cc("Read", {"file_path": "/w/a.py"}), "read", "/w/a.py"),
        (cc("Read", {"file_path": "/w/a.py", "offset": 10, "limit": 40}), "ranged_read", "/w/a.py"),
        (cc("Read", {"file_path": "/w/a.py", "limit": 40}), "ranged_read", "/w/a.py"),
        (cc("Grep", {"pattern": "Board", "path": "src"}), "search", "src"),
        (cc("Glob", {"pattern": "**/*.py"}), "other", None),
        (cc("Bash", {"command": "cat a.py"}), "read", "a.py"),
        (cc("Bash", {"command": "sed -n 1,80p a.py"}), "ranged_read", "a.py"),
        (
            cc("Edit", {"file_path": "/w/a.py", "old_string": "x", "new_string": "y"}),
            "edit",
            "/w/a.py",
        ),
        (cc("Write", {"file_path": "/w/b.py", "content": "x"}), "edit", "/w/b.py"),
        (cc("MultiEdit", {"file_path": "/w/a.py", "edits": []}), "edit", "/w/a.py"),
        (cc("NotebookEdit", {"notebook_path": "/w/n.ipynb"}), "edit", "/w/n.ipynb"),
        (cc("mcp__ananke__ananke.context.outline", {"path": "a.py"}), "graph", "a.py"),
        (cc("mcp__ananke__ananke_context_symbol", {"name": "Board"}), "graph", None),
        (cc("mcp__other__read_file", {"path": "a.py"}), "other", None),
        (cc("WebFetch", {"url": "https://example.invalid"}), "other", None),
    ],
)
def test_claude_code_parse(payload: dict[str, object], action: str, path: str | None) -> None:
    event = parse("claude-code", payload)
    assert (event.action, event.path, event.session, event.cwd) == (action, path, "s", "/w")


def test_claude_code_subagent_id_and_tool_server_miss() -> None:
    event = parse("claude-code", cc("mcp__ananke__ananke.context.miss", {"question": "q", "target": "Board"},
                                    agent_id="a7"))  # fmt: skip
    assert (event.action, event.target, event.agent) == ("miss", "Board", "a7")
    assert (
        parse("claude-code", cc("mcp__ananke__ananke.context.miss", {"question": ""})).action
        == "other"
    )


def test_graph_command_through_shell() -> None:
    event = parse("claude-code", cc("Bash", {"command": "ananke context outline a.py"}))
    assert (event.action, event.graph_command, event.path) == ("graph", "outline", "a.py")


def test_codex_parse_shell_argv_and_apply_patch() -> None:
    event = parse("codex", {"session_id": "s", "cwd": "/w", "tool_name": "Bash",
                            "tool_input": {"command": ["bash", "-lc", "cat a.py"]}})  # fmt: skip
    assert (event.action, event.path) == ("read", "a.py")
    patch = "*** Begin Patch\n*** Update File: src/a.py\n*** End Patch\n"
    event = parse("codex", {"session_id": "s", "cwd": "/w", "tool_name": "apply_patch",
                            "tool_input": {"input": patch}})  # fmt: skip
    assert (event.action, event.path, event.command) == ("edit", "src/a.py", patch)


def test_copilot_parse_camel_case_and_json_string_args() -> None:
    event = parse("copilot", {"sessionId": "s", "cwd": "/w", "toolName": "view", "agentId": "sub",
                              "toolArgs": json.dumps({"path": "/w/a.py"})})  # fmt: skip
    assert (event.action, event.path, event.agent) == ("read", "/w/a.py", "sub")
    event = parse(
        "copilot",
        {"cwd": "/w", "toolName": "view", "toolArgs": {"path": "a.py", "view_range": [1, 9]}},
    )
    assert event.action == "ranged_read"
    event = parse("copilot", {"cwd": "/w", "toolName": "grep", "toolArgs": {"pattern": "Board"}})
    assert (event.action, event.pattern) == ("search", "Board")
    event = parse("copilot", {"cwd": "/w", "ToolName": "bash", "ToolArgs": {"command": "rg Board"}})
    assert (event.action, event.pattern) == ("search", "Board")
    assert (
        parse("copilot", {"cwd": "/w", "toolName": "create", "toolArgs": {"path": "n.py"}}).action
        == "edit"
    )


def test_kiro_parse_reads_common_spellings() -> None:
    assert (
        parse("kiro", {"cwd": "/w", "tool_name": "fs_read", "tool_input": {"path": "a.py"}}).action
        == "read"
    )
    assert parse("kiro", {"cwd": "/w", "tool_name": "execute_bash",
                          "tool_input": {"command": "grep -n Board a.py"}}).action == "search"  # fmt: skip
    assert (
        parse("kiro", {"cwd": "/w", "tool_name": "fs_write", "tool_input": {"path": "a.py"}}).action
        == "edit"
    )
    assert parse("kiro", {"cwd": "/w", "tool_name": "unknown"}).action == "other"


def test_cursor_parse_each_hook() -> None:
    shell = parse("cursor", {"hook_event_name": "beforeShellExecution", "command": "cat a.py",
                             "conversation_id": "c1", "workspace_roots": ["/w"]})  # fmt: skip
    assert (shell.action, shell.path, shell.session, shell.cwd) == ("read", "a.py", "c1", "/w")
    read = parse("cursor", {"hook_event_name": "beforeReadFile", "file_path": "/w/a.py", "content": "secret",
                            "conversation_id": "c1"})  # fmt: skip
    assert (read.action, read.path) == ("read", "/w/a.py")
    tool = parse("cursor", {"hook_event_name": "preToolUse", "tool_name": "grep", "tool_input": {"pattern": "B"},
                            "cwd": "/w"})  # fmt: skip
    assert tool.action == "search"


@pytest.mark.parametrize("client", clients.CLIENTS)
@pytest.mark.parametrize("payload", [{}, {"tool_name": 3}, {"tool_input": "not json"}, []])
def test_parse_never_raises_on_odd_payloads(client: str, payload: object) -> None:
    assert parse(client, payload).action == "other"  # type: ignore[arg-type]


# ── answer ──────────────────────────────────────────────────────────────────────────────────────

DENY = Decision(False, "ananke: no")
ADVISE = Decision(True, "ananke: hint", mode="advise")


def test_answers_per_client() -> None:
    assert answer("claude-code", DENY) == Answer(2, "", "ananke: no\n")
    assert answer("kiro", DENY) == Answer(2, "", "ananke: no\n")
    codex = answer("codex", DENY)
    assert codex.exit_code == 0
    assert json.loads(codex.stdout) == {
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": "ananke: no",
        }
    }
    copilot = answer("copilot", DENY)
    assert copilot.exit_code == 0  # this client blocks on any non-zero exit
    assert json.loads(copilot.stdout) == {
        "permissionDecision": "deny",
        "permissionDecisionReason": "ananke: no",
    }
    cursor = answer("cursor", DENY)
    assert cursor.exit_code == 0
    assert json.loads(cursor.stdout) == {"permission": "deny", "agent_message": "ananke: no",
                                         "user_message": "ananke: no"}  # fmt: skip


@pytest.mark.parametrize("client", clients.CLIENTS)
def test_allow_is_exit_zero_and_never_a_permission_grant(client: str) -> None:
    got = answer(client, core.ALLOW)
    assert got.exit_code == 0 and got.stderr == ""
    if client == "cursor":
        assert json.loads(got.stdout) == {"permission": "allow"}
    else:
        assert got.stdout == ""
    advised = answer(client, ADVISE)
    assert advised.exit_code == 0
    assert "permissionDecision" not in advised.stdout


def test_unknown_client_never_blocks() -> None:
    assert answer("someone-else", DENY) == Answer(0)


# ── main ────────────────────────────────────────────────────────────────────────────────────────


class _CpuClock:
    """``time`` with ``monotonic`` read from this thread's CPU time: the guard's 120 ms budget (FOLLOW-UP 22) then
    counts the hook's own work, not the waits a loaded machine adds, and the product budget stays as it is."""

    monotonic = staticmethod(time.thread_time)

    def __getattr__(self, name: str) -> object:
        return getattr(time, name)


@pytest.fixture(autouse=True)
def cpu_clock(monkeypatch: pytest.MonkeyPatch) -> None:
    import ananke.plexus.guard as guard

    monkeypatch.setattr(guard, "time", _CpuClock())
    monkeypatch.setattr(core, "time", _CpuClock())


def _timed_out(root: Path) -> bool:
    """Whether the guard of this scratch repository passed its time budget (counted as a hook failure)."""
    board = Board.open(root, create=False)
    if board is None:
        return False
    with board:
        return any(r["name"] == "GuardTimeout" for r in board.counters(event="hook_failure"))


def run_main(monkeypatch: pytest.MonkeyPatch, client: str, payload: object) -> tuple[int, str, str]:
    stdin = io.TextIOWrapper(io.BytesIO(json.dumps(payload).encode()), encoding="utf-8")
    out, err = io.StringIO(), io.StringIO()
    monkeypatch.setattr(sys, "stdin", stdin)
    monkeypatch.setattr(sys, "stdout", out)
    monkeypatch.setattr(sys, "stderr", err)
    code = main([client])
    return code, out.getvalue(), err.getvalue()


def test_main_refuses_through_the_client_channel(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = make_repo(tmp_path / "r")
    payload = {
        "session_id": "s",
        "cwd": str(root),
        "tool_name": "Read",
        "tool_input": {"file_path": "big.py"},
    }
    code, out, err = run_main(monkeypatch, "claude-code", payload)
    assert (code, out) == (2, "")
    assert err.startswith("ananke: big.py has 360 lines.")
    code, out, _ = run_main(monkeypatch, "copilot", {"cwd": str(root), "toolName": "view",
                                                     "toolArgs": {"path": "big.py"}})  # fmt: skip
    assert code == 0 and json.loads(out)["permissionDecision"] == "deny"


def test_exception_inside_decide_allows_and_counts_a_hook_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = make_repo(tmp_path / "r")

    def broken(event: object) -> Decision:
        raise RuntimeError("boom")

    monkeypatch.setattr(core, "decide", broken)
    payload = {
        "session_id": "s",
        "cwd": str(root),
        "tool_name": "Read",
        "tool_input": {"file_path": "big.py"},
    }
    for client in clients.CLIENTS:
        code, out, err = run_main(monkeypatch, client, payload)
        assert code == 0 and err == ""
        assert out == ("" if client != "cursor" else '{"permission": "allow"}\n')
    board = Board.open(root, create=False)
    assert board is not None
    with board:
        rows = board.counters(event="hook_failure")
    assert sum(r["count"] for r in rows) == len(clients.CLIENTS)
    assert {r["name"] for r in rows} == {"RuntimeError"}


def test_bad_json_on_stdin_allows(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(b"{not json"), encoding="utf-8"))
    monkeypatch.setattr(sys, "stdout", io.StringIO())
    monkeypatch.chdir(tmp_path)
    assert main(["claude-code"]) == 0


def test_time_budget_passed_allows(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = make_repo(tmp_path / "r")
    monkeypatch.setattr(core, "BUDGET_SECONDS", -1.0)
    monkeypatch.setattr(core.arm, "__defaults__", (-1.0,))
    payload = {
        "session_id": "s",
        "cwd": str(root),
        "tool_name": "Read",
        "tool_input": {"file_path": "big.py"},
    }
    code, _, err = run_main(monkeypatch, "claude-code", payload)
    assert (code, err) == (0, "")


def test_a_wait_on_a_loaded_machine_does_not_pass_the_budget(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """FOLLOW-UP 22: in these tests the budget counts CPU time, so a 0.2 s wait (as under load) still refuses."""
    root = make_repo(tmp_path / "r")
    parse_ = clients.parse

    def slow(client: str, payload: object) -> object:
        time.sleep(0.2)
        return parse_(client, payload)  # type: ignore[arg-type]

    monkeypatch.setattr(clients, "parse", slow)
    payload = {
        "session_id": "s",
        "cwd": str(root),
        "tool_name": "Grep",
        "tool_input": {"pattern": "Board"},
    }
    code, _, err = run_main(monkeypatch, "claude-code", payload)
    assert code == 2 and err.startswith("ananke: Board is a symbol here.")
    assert not _timed_out(root)


def test_help() -> None:
    assert main(["--help"]) == 0


def test_console_script_runs_as_a_process(tmp_path: Path) -> None:
    root = make_repo(tmp_path / "r")
    payload = {
        "session_id": "s",
        "cwd": str(root),
        "tool_name": "Grep",
        "tool_input": {"pattern": "Board"},
    }
    for _attempt in range(
        3
    ):  # a separate process counts wall time from its start: a loaded machine may pass it
        done = subprocess.run(
            [sys.executable, "-c", "import sys; from ananke.plexus.guard import main; sys.exit(main())", "claude-code"],
            input=json.dumps(payload), capture_output=True, text=True, timeout=60,
            env={**os.environ, "PYTHONWARNINGS": "ignore"},
        )  # fmt: skip
        if done.returncode != 0 or not _timed_out(root):
            break
    assert done.returncode == 2
    assert done.stderr.startswith("ananke: Board is a symbol here.")
