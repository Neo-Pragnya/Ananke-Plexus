"""``context enable --hooks/--tool-server/--enforce/--user`` and ``disable`` (docs/reference/graph-first.md §3.2, §3.5)."""

from __future__ import annotations

import json
import subprocess
import tomllib
from collections.abc import Iterator
from pathlib import Path

import pytest

from ananke.plexus import context_enable
from ananke.plexus.context import ContextError, disable, enable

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


def _listing() -> list[tuple[str, int, int]]:
    if not _CHECKOUT_BOARD.is_dir():
        return []
    return sorted(
        (p.name, p.stat().st_size, p.stat().st_mtime_ns) for p in _CHECKOUT_BOARD.iterdir()
    )


@pytest.fixture(autouse=True, scope="module")
def checkout_board_untouched() -> Iterator[None]:
    """Fails the module if anything here opened or wrote the checkout's own board."""
    before = _listing()
    yield
    assert _listing() == before, f"{_CHECKOUT_BOARD} changed during {__name__}"


CLIENT_FILES = {
    "claude-code": {"hooks": ".claude/settings.json", "server": ".mcp.json"},
    "codex": {"hooks": ".codex/hooks.json", "server": ".codex/config.toml"},
    "copilot": {"hooks": ".github/hooks/ananke.json", "server": ".vscode/mcp.json"},
    "kiro": {"hooks": ".kiro/hooks/ananke-guard.json", "server": ".kiro/settings/mcp.json"},
    "cursor": {"hooks": ".cursor/hooks.json", "server": ".cursor/mcp.json"},
    "amazon-q": {"server": ".amazonq/mcp.json"},
}


@pytest.fixture(autouse=True)
def guard_installed(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(context_enable, "_guard_on_path", lambda: True)


@pytest.fixture
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    folder = tmp_path / "home"
    folder.mkdir()
    monkeypatch.setenv("HOME", str(folder))
    return folder


def repo(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-q", str(path)], check=True)
    return path


def snapshot(root: Path) -> dict[str, bytes]:
    return {
        p.relative_to(root).as_posix(): p.read_bytes()
        for p in sorted(root.rglob("*"))
        if p.is_file() and ".git" not in p.relative_to(root).parts
    }


def dirs(root: Path) -> set[str]:
    return {
        p.relative_to(root).as_posix()
        for p in root.rglob("*")
        if p.is_dir() and ".git" not in p.relative_to(root).parts
    }


# ── golden round trips ──────────────────────────────────────────────────────────────────────────

EXISTING = {
    ".claude/settings.json": '{\n    "permissions": {"allow": ["Bash(ls)"]},\n    "hooks": {"PreToolUse": '
    '[{"matcher": "Bash", "hooks": [{"type": "command", "command": "my-check"}]}]}\n}\n',
    ".mcp.json": '{"mcpServers": {"other": {"command": "other-server"}}}',
    ".codex/hooks.json": '{"hooks": {"PreToolUse": []}}\n',
    ".codex/config.toml": 'model = "x"\n\n[mcp_servers.other]\ncommand = "o"\n',
    ".vscode/mcp.json": '{\n\t"servers": {\n\t\t"other": {"type": "stdio", "command": "o"}\n\t}\n}\n',
    ".kiro/settings/mcp.json": '{"mcpServers": {}}\n',
    ".cursor/hooks.json": '{"version": 1, "hooks": {"afterFileEdit": [{"command": "fmt"}]}}\n',
    ".cursor/mcp.json": "{}\n",
    ".amazonq/mcp.json": '{ "mcpServers": { } }\n',
    "CLAUDE.md": "# Project\n\nOwn words.\n",
}


@pytest.mark.parametrize("client", sorted(CLIENT_FILES))
@pytest.mark.parametrize("existing", [False, True])
def test_enforce_then_disable_is_byte_identical(
    tmp_path: Path, client: str, existing: bool
) -> None:
    root = repo(tmp_path / "r")
    if existing:
        for rel, text in EXISTING.items():
            (root / rel).parent.mkdir(parents=True, exist_ok=True)
            (root / rel).write_text(text, encoding="utf-8")
    before, before_dirs = snapshot(root), dirs(root)
    result = enable(root, clients=[client], enforce=True)
    for kind, rel in CLIENT_FILES[client].items():
        assert (root / rel).is_file(), (kind, rel)
        assert any(c.startswith(rel + ":") for c in result["changes"]), (rel, result["changes"])
    assert snapshot(root) != before
    disable(root)
    assert snapshot(root) == before
    assert dirs(root) == before_dirs


@pytest.mark.parametrize("client", sorted(CLIENT_FILES))
def test_disable_after_someone_else_changed_the_file_removes_only_ours(
    tmp_path: Path, client: str
) -> None:
    root = repo(tmp_path / "r")
    enable(root, clients=[client], hooks=True, tool_server=True)
    server = root / CLIENT_FILES[client]["server"]
    if server.suffix == ".json":
        data = json.loads(server.read_text(encoding="utf-8"))
        key = "servers" if client == "copilot" else "mcpServers"
        data[key]["theirs"] = {"command": "theirs"}
        server.write_text(json.dumps(data), encoding="utf-8")
    else:
        server.write_text(
            server.read_text(encoding="utf-8") + '\n[mcp_servers.theirs]\ncommand = "t"\n'
        )
    disable(root)
    assert server.is_file()
    text = server.read_text(encoding="utf-8")
    assert "theirs" in text and '"ananke"' not in text and "mcp_servers.ananke" not in text


def test_claude_code_entries(tmp_path: Path) -> None:
    root = repo(tmp_path / "r")
    result = enable(root, clients=["claude-code"], hooks=True, tool_server=True)
    settings = json.loads((root / ".claude/settings.json").read_text(encoding="utf-8"))
    assert settings["hooks"]["PreToolUse"] == [
        {
            "matcher": "Read|Grep|Glob|Bash|Edit|Write|MultiEdit|NotebookEdit|mcp__ananke__.*",
            "hooks": [{"type": "command", "command": "ananke-guard claude-code"}],
        }
    ]
    server = json.loads((root / ".mcp.json").read_text(encoding="utf-8"))
    assert server == {
        "mcpServers": {"ananke": {"command": "ananke", "args": ["serve-mcp", "--project", "."]}}
    }
    assert "start new sessions to pick this up" in result["notes"]
    assert (root / "CLAUDE.md").is_file()  # the instruction block, as today


def test_enable_twice_adds_nothing_the_second_time(tmp_path: Path) -> None:
    root = repo(tmp_path / "r")
    enable(root, clients=["claude-code", "cursor", "codex"], enforce=True)
    first = snapshot(root)
    again = enable(root, clients=["claude-code", "cursor", "codex"], enforce=True)
    assert snapshot(root) == first
    assert not [c for c in again["changes"] if "ananke-guard" in c or "tool server" in c]


def test_other_entries_are_kept(tmp_path: Path) -> None:
    root = repo(tmp_path / "r")
    (root / ".claude").mkdir()
    (root / ".claude/settings.json").write_text(EXISTING[".claude/settings.json"], encoding="utf-8")
    enable(root, clients=["claude-code"], hooks=True)
    hooks = json.loads((root / ".claude/settings.json").read_text(encoding="utf-8"))["hooks"][
        "PreToolUse"
    ]
    assert hooks[0]["hooks"][0]["command"] == "my-check"
    assert hooks[1]["hooks"][0]["command"] == "ananke-guard claude-code"


def test_codex_config_is_valid_toml_and_notes_trust(tmp_path: Path) -> None:
    root = repo(tmp_path / "r")
    (root / ".codex").mkdir()
    (root / ".codex/config.toml").write_text(EXISTING[".codex/config.toml"], encoding="utf-8")
    result = enable(root, clients=["codex"], hooks=True, tool_server=True)
    data = tomllib.loads((root / ".codex/config.toml").read_text(encoding="utf-8"))
    assert data["mcp_servers"]["ananke"] == {
        "command": "ananke",
        "args": ["serve-mcp", "--project", "."],
    }
    assert data["mcp_servers"]["other"] == {"command": "o"}
    assert any("trusted" in note for note in result["notes"])
    hooks = json.loads((root / ".codex/hooks.json").read_text(encoding="utf-8"))
    assert hooks["hooks"]["PreToolUse"][0]["hooks"][0]["command"] == "ananke-guard codex"


def test_copilot_kiro_cursor_entries(tmp_path: Path) -> None:
    root = repo(tmp_path / "r")
    enable(root, clients=["copilot", "kiro", "cursor"], hooks=True, tool_server=True)
    copilot = json.loads((root / ".github/hooks/ananke.json").read_text(encoding="utf-8"))
    assert copilot["hooks"]["preToolUse"][0]["bash"] == "ananke-guard copilot"
    vscode = json.loads((root / ".vscode/mcp.json").read_text(encoding="utf-8"))
    assert vscode["servers"]["ananke"]["command"] == "ananke"
    kiro = json.loads((root / ".kiro/hooks/ananke-guard.json").read_text(encoding="utf-8"))
    assert {h["matcher"] for h in kiro["hooks"]} == {"read", "write", "shell"}
    assert {h["trigger"] for h in kiro["hooks"]} == {"PreToolUse"}
    assert {h["action"]["command"] for h in kiro["hooks"]} == {"ananke-guard kiro"}
    cursor = json.loads((root / ".cursor/hooks.json").read_text(encoding="utf-8"))
    assert set(cursor["hooks"]) == {"preToolUse", "beforeShellExecution", "beforeReadFile"}
    assert cursor["hooks"]["preToolUse"] == [{"command": "ananke-guard cursor"}]


def test_amazon_q_hooks_are_skipped_with_the_spec_text(tmp_path: Path) -> None:
    root = repo(tmp_path / "r")
    result = enable(root, clients=["amazon-q"], hooks=True)
    assert "amazon-q: no first-party deny contract confirmed; skipped" in result["skipped"]


def test_enforce_writes_the_stronger_instruction_block(tmp_path: Path) -> None:
    root = repo(tmp_path / "r")
    enable(root, clients=["claude-code"])
    plain = (root / "CLAUDE.md").read_text(encoding="utf-8")
    enable(root, clients=["claude-code"], enforce=True)
    strong = (root / "CLAUDE.md").read_text(encoding="utf-8")
    assert strong != plain
    assert "ananke context miss" in strong and "200 lines" in strong
    assert strong.count("<!-- ananke-context:start -->") == 1
    disable(root)
    assert not (root / "CLAUDE.md").exists()


def test_git_hooks_flag_is_accepted_and_says_it_arrives_later(tmp_path: Path) -> None:
    root = repo(tmp_path / "r")
    result = enable(root, clients=["claude-code"], git_hooks=True)
    assert any("--git-hooks" in s for s in result["skipped"])
    assert not (root / ".git" / "hooks" / "pre-commit").exists()


# ── dry runs, local, user, failures ─────────────────────────────────────────────────────────────


def test_dry_run_writes_nothing(tmp_path: Path) -> None:
    root = repo(tmp_path / "r")
    before = snapshot(root)
    result = enable(root, clients=["claude-code"], hooks=True, local=True, dry_run=True)
    assert snapshot(root) == before
    assert any(
        c.startswith(".claude/settings.local.json:") and "ananke-guard" in c
        for c in result["changes"]
    )
    enable(root, clients=["claude-code"], hooks=True, local=True)
    listed = disable(root, dry_run=True)
    assert any(".claude/settings.local.json" in c for c in listed["changes"])
    assert (root / ".claude/settings.local.json").is_file()  # still there after a dry run


def test_local_hooks_go_to_settings_local_and_stay_out_of_commits(tmp_path: Path) -> None:
    root = repo(tmp_path / "r")
    enable(root, clients=["claude-code", "cursor"], hooks=True, local=True)
    assert (root / ".claude/settings.local.json").is_file()
    assert not (root / ".claude/settings.json").exists()
    exclude = (root / ".git/info/exclude").read_text(encoding="utf-8")
    assert "/.claude/settings.local.json" in exclude and "/.cursor/hooks.json" in exclude
    status = subprocess.run(
        ["git", "-C", str(root), "status", "--porcelain"], capture_output=True, text=True
    )
    assert status.stdout.strip() == ""
    disable(root)
    assert "ananke" not in (root / ".git/info/exclude").read_text(encoding="utf-8")


def test_local_leaves_a_tracked_file_alone(tmp_path: Path) -> None:
    root = repo(tmp_path / "r")
    (root / ".cursor").mkdir()
    (root / ".cursor/hooks.json").write_text("{}\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(root), "add", ".cursor/hooks.json"], check=True)
    result = enable(root, clients=["cursor"], hooks=True, local=True)
    assert (root / ".cursor/hooks.json").read_text(encoding="utf-8") == "{}\n"
    assert any(s.startswith(".cursor/hooks.json: Git tracks it") for s in result["skipped"])


@pytest.mark.parametrize(
    "rel", [".claude/settings.json", ".mcp.json", ".cursor/hooks.json", ".codex/config.toml"]
)
def test_unreadable_settings_are_left_alone(tmp_path: Path, rel: str) -> None:
    root = repo(tmp_path / "r")
    target = root / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("{ not json = [", encoding="utf-8")
    before = snapshot(root)
    with pytest.raises(ContextError) as caught:
        enable(root, clients=["claude-code", "cursor", "codex"], hooks=True, tool_server=True)
    assert caught.value.code == "SETTINGS_UNREADABLE"
    assert snapshot(root) == before  # nothing written, not even the other files


def test_hooks_are_not_written_when_the_guard_is_not_installed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(context_enable, "_guard_on_path", lambda: False)
    root = repo(tmp_path / "r")
    result = enable(root, clients=["claude-code"], hooks=True, tool_server=True)
    assert not (root / ".claude/settings.json").exists()
    assert (root / ".mcp.json").is_file()
    assert any("ananke-guard" in s and "PATH" in s for s in result["skipped"])


def test_user_writes_only_under_home_and_disable_removes_it(tmp_path: Path, home: Path) -> None:
    root = repo(tmp_path / "r")
    before_project = snapshot(root)
    result = enable(
        root, clients=["claude-code", "cursor", "codex"], hooks=True, tool_server=True, user=True
    )
    assert (home / ".claude/settings.json").is_file()
    assert (home / ".cursor/hooks.json").is_file() and (home / ".cursor/mcp.json").is_file()
    assert (home / ".codex/hooks.json").is_file() and (home / ".codex/config.toml").is_file()
    assert not (home / ".claude.json").exists()  # that client manages its own user-level servers
    assert any("claude mcp add" in s for s in result["skipped"])
    project_files = {k for k in snapshot(root) if not k.startswith(".ananke/")}
    assert project_files == set(before_project) | {
        "CLAUDE.md",
        "AGENTS.md",
        ".cursor/rules/ananke-context.mdc",
    }
    disable(root)
    assert {p for p in home.rglob("*") if p.is_file()} == set()


def test_user_without_hooks_or_tool_server_is_refused(tmp_path: Path, home: Path) -> None:
    root = repo(tmp_path / "r")
    with pytest.raises(ContextError) as caught:
        enable(root, clients=["claude-code"], user=True)
    assert caught.value.code == "INVALID_REQUEST"


def test_without_new_flags_nothing_new_is_written(tmp_path: Path) -> None:
    root = repo(tmp_path / "r")
    result = enable(root, clients=["claude-code", "cursor"])
    assert set(result) == {"clients", "changes", "skipped", "local", "dry_run", "enabled"}
    assert set(snapshot(root)) == {"CLAUDE.md", ".cursor/rules/ananke-context.mdc"}
