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


@pytest.fixture(autouse=True)
def scratch_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """No test here reads or writes a real user-level file: enable --hooks reads the user-level hook files."""
    folder = tmp_path / "scratch-home"
    folder.mkdir()
    monkeypatch.setenv("HOME", str(folder))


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
@pytest.mark.parametrize("existing", [False, True])
def test_disable_dry_run_lists_exactly_what_disable_does(
    tmp_path: Path, client: str, existing: bool
) -> None:
    """A file the dry run already lists as put back is not listed a second time as a block removal."""
    root = repo(tmp_path / "r")
    if existing:
        for rel, text in EXISTING.items():
            (root / rel).parent.mkdir(parents=True, exist_ok=True)
            (root / rel).write_text(text, encoding="utf-8")
    enable(root, clients=[client], enforce=True)
    planned = disable(root, dry_run=True)["changes"]
    assert planned == disable(root)["changes"]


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


def test_git_hooks_flag_installs_the_claim_checks_and_disable_removes_them(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(tmp_path / "no-global"))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    root = repo(tmp_path / "r")
    hooks = root / ".git" / "hooks"
    theirs = b"#!/bin/sh\nexit 0\n"
    (hooks / "pre-commit").write_bytes(theirs)
    planned = enable(root, clients=["claude-code"], git_hooks=True, dry_run=True)
    assert any(
        c.startswith("git hooks: pre-push: claim check installed") for c in planned["changes"]
    )
    assert not (hooks / "pre-push").exists()
    result = enable(root, clients=["claude-code"], git_hooks=True)
    assert any("pre-commit" in c and "chained" in c for c in result["changes"])
    assert "ananke work check --hook pre-push" in (hooks / "pre-push").read_text(encoding="utf-8")
    undone = disable(root)
    assert any(
        c.startswith("git hooks: pre-commit: claim check removed") for c in undone["changes"]
    )
    assert (hooks / "pre-commit").read_bytes() == theirs
    assert not (hooks / "pre-push").exists()
    assert not (hooks / "pre-commit.ananke-backup").exists()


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


# ── F1: the state never keeps earlier content where a commit, an archive or another user can read it ─────────

SECRET = "sk-test-0123456789abcdefSECRETVALUE"
SECRET_FILES = {
    ".claude/settings.json": '{\n "env": {"API_TOKEN": "' + SECRET + '"},\n "permissions": {}\n}\n',
    ".mcp.json": '{"mcpServers": {"other": {"command": "o", "headers": {"Authorization": "Bearer '
    + SECRET
    + '"}}}}',
    ".codex/config.toml": 'model = "x"\n[mcp_servers.other]\ncommand = "o"\nenv = { TOKEN = "'
    + SECRET
    + '" }\n',
}


def holding(root: Path, text: str) -> set[str]:
    """Every file under ``root`` (outside ``.git``) whose bytes contain ``text``."""
    return {rel for rel, data in snapshot(root).items() if text.encode() in data}


def plain_folder(tmp_path: Path) -> Path:
    root = tmp_path / "plain"
    root.mkdir()
    assert context_enable._in_common_dir(root) is False
    return root


def test_state_file_is_private_and_lives_in_the_common_git_dir(tmp_path: Path) -> None:
    import stat

    root = repo(tmp_path / "r")
    for rel, text in SECRET_FILES.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text, encoding="utf-8")
    enable(root, clients=["claude-code", "codex"], enforce=True)
    state = context_enable._state_path(root)
    assert state.parent == root / ".git" / "ananke"
    assert stat.S_IMODE(state.stat().st_mode) == 0o600
    assert stat.S_IMODE(state.parent.stat().st_mode) == 0o700
    assert not list(state.parent.glob("*.tmp"))  # the temp file was renamed over, not left behind


@pytest.mark.parametrize("git", [True, False])
def test_a_secret_in_a_settings_file_never_lands_anywhere_else_in_the_project(
    tmp_path: Path, git: bool
) -> None:
    root = repo(tmp_path / "r") if git else plain_folder(tmp_path)
    for rel, text in SECRET_FILES.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text, encoding="utf-8")
    before = holding(root, SECRET)
    result = enable(root, clients=["claude-code", "codex"], enforce=True)
    assert (
        holding(root, SECRET) <= before
    )  # only the files that held it already (scanning every file outside .git)
    if git:
        disable(root)
        assert holding(root, SECRET) == before
        assert all((root / rel).read_text(encoding="utf-8") == t for rel, t in SECRET_FILES.items())
    else:
        assert context_enable.STRUCTURAL_NOTE in result["notes"]


def test_a_secret_in_a_user_level_file_never_reaches_the_project(
    tmp_path: Path, home: Path
) -> None:
    root = repo(tmp_path / "r")
    user_file = home / ".codex" / "config.toml"
    user_file.parent.mkdir(parents=True)
    user_file.write_text(SECRET_FILES[".codex/config.toml"], encoding="utf-8")
    cursor = home / ".cursor" / "mcp.json"
    cursor.parent.mkdir(parents=True)
    cursor.write_text(SECRET_FILES[".mcp.json"], encoding="utf-8")
    enable(root, clients=["codex", "cursor"], tool_server=True, user=True)
    assert holding(root, SECRET) == set()
    assert SECRET in cursor.read_text(encoding="utf-8")
    disable(root)
    assert user_file.read_text(encoding="utf-8") == SECRET_FILES[".codex/config.toml"]
    assert cursor.read_text(encoding="utf-8") == SECRET_FILES[".mcp.json"]


def test_outside_git_only_client_files_and_contentless_bookkeeping_are_written(
    tmp_path: Path,
) -> None:
    root = plain_folder(tmp_path)
    for rel, text in SECRET_FILES.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text, encoding="utf-8")
    before = snapshot(root)
    result = enable(root, clients=["claude-code", "codex"], hooks=True, tool_server=True)
    allowed = set(context_enable._allowed_files(root, False))
    written = {rel for rel, data in snapshot(root).items() if before.get(rel) != data}
    assert written - allowed == {".ananke/enable.json"}
    state = json.loads((root / ".ananke" / "enable.json").read_text(encoding="utf-8"))
    kinds = {r["restore"]["kind"] for r in state["files"].values()}
    assert "copy" not in kinds and "structural" in kinds
    assert all("text" not in r["restore"] for r in state["files"].values())
    assert SECRET not in (root / ".ananke" / "enable.json").read_text(encoding="utf-8")
    assert context_enable.STRUCTURAL_NOTE in result["notes"]
    out = disable(root)
    assert context_enable.STRUCTURAL_NOTE in out["notes"]
    for rel in SECRET_FILES:
        text = (root / rel).read_text(encoding="utf-8")
        assert SECRET in text and "ananke-guard" not in text and "mcp_servers.ananke" not in text


def test_an_inserted_block_is_undone_without_keeping_any_earlier_text(tmp_path: Path) -> None:
    root = plain_folder(tmp_path)
    (root / "CLAUDE.md").write_text("# Project\n\nOwn words " + SECRET + "\n", encoding="utf-8")
    (root / ".codex").mkdir()
    (root / ".codex" / "config.toml").write_text('model = "x"\n', encoding="utf-8")
    before = snapshot(root)
    enable(root, clients=["claude-code", "codex"], tool_server=True)
    state = (root / ".ananke" / "enable.json").read_text(encoding="utf-8")
    assert SECRET not in state and "Own words" not in state and "model" not in state
    disable(root)
    assert {k: v for k, v in snapshot(root).items() if not k.startswith(".ananke/")} == before


def test_the_state_is_never_written_through_a_link(tmp_path: Path) -> None:
    root = repo(tmp_path / "r")
    elsewhere = tmp_path / "elsewhere.json"
    elsewhere.write_text("theirs\n", encoding="utf-8")
    state = context_enable._state_path(root)
    state.parent.mkdir(mode=0o700)
    state.symlink_to(elsewhere)
    enable(root, clients=["claude-code"], hooks=True)
    assert elsewhere.read_text(encoding="utf-8") == "theirs\n"
    assert state.is_symlink()


# ── F2: disable touches only the closed list of files enable writes ───────────────────────────────────────────


def _plant(
    root: Path, files: dict[str, object], dirs: list[str] | None = None, *, user: bool = False
) -> None:
    (root / ".ananke").mkdir(exist_ok=True)
    (root / ".ananke" / "enable.json").write_text(
        json.dumps({"version": 2, "user": user, "files": files, "dirs": dirs or []}),
        encoding="utf-8",
    )


def _remove_record(data: bytes) -> dict[str, object]:
    import hashlib

    return {
        "written": hashlib.sha256(data).hexdigest(),
        "before": None,
        "restore": {"kind": "remove"},
    }


def test_a_planted_state_naming_other_files_changes_nothing_and_is_reported(tmp_path: Path) -> None:
    import hashlib

    base = tmp_path / "b"
    base.mkdir()
    root = plain_folder(base)
    outside = base / "outside.txt"
    victim_text = b"keep me\nananke context map\n"  # carries a mark, so only the list protects it
    outside.write_bytes(victim_text)
    (root / "src").mkdir()
    (root / "src" / "keep.py").write_bytes(victim_text)
    linked = (
        root / "linked"
    )  # inside the project: a link out of it raises PATH_ESCAPE, as disable always has
    linked.mkdir()
    (linked / "settings.json").write_text(
        json.dumps(
            {
                "hooks": {
                    "PreToolUse": [{"matcher": "Bash", "hooks": [{"command": "ananke-guard x"}]}]
                }
            }
        ),
        encoding="utf-8",
    )
    (root / ".kiro").symlink_to(linked)
    (linked / "hooks").mkdir()
    (linked / "hooks" / "ananke-guard.json").write_bytes((linked / "settings.json").read_bytes())
    (root / "empty").mkdir()
    planted = {
        "src/keep.py": _remove_record(victim_text),
        "../outside.txt": _remove_record(victim_text),
        str(outside): _remove_record(victim_text),
        ".kiro/hooks/ananke-guard.json": _remove_record((linked / "settings.json").read_bytes()),
        "~/.codex/config.toml": _remove_record(
            b""
        ),  # a user file, but the state does not say --user
        "CLAUDE.md": {
            "written": hashlib.sha256(b"x").hexdigest(),
            "before": hashlib.sha256(b"").hexdigest(),
            "restore": {
                "kind": "copy",
                "text": "planted",
            },  # a copy is never honoured outside the common dir
        },
    }
    _plant(root, planted, ["empty", "..", str(base), "linked"])
    before_root, before_base = snapshot(root), snapshot(base)
    out = disable(root)
    before_base.pop("plain/.ananke/enable.json")
    before_root.pop(".ananke/enable.json")
    assert snapshot(base) == before_base and snapshot(root) == before_root
    assert (root / "empty").is_dir() and linked.is_dir()
    ignored = "\n".join(out["ignored"])
    for label in (
        "src/keep.py",
        "../outside.txt",
        str(outside),
        ".kiro/hooks/ananke-guard.json",  # on the list, but reached through a link
        "~/.codex/config.toml",
    ):
        assert f"{label}: {context_enable.IGNORED_NOTE}" in ignored, label
    for label in ("empty", "..", str(base), "linked"):
        assert f"{label}: {context_enable.IGNORED_NOTE}" in ignored, label


ODD_STATES: list[bytes] = [
    b"[]",
    b'{"version": 2, "files": [1, 2], "dirs": {"a": 1}}',
    b'{"version": 2, "files": {"CLAUDE.md": [[[{"restore": {"kind": "remove"}}]]]}, "dirs": [[["x"]]]}',
    b'{"version": 2, "files": {"CLAUDE.md": {"written": 5, "restore": {"kind": "splice", "head": -1}}}}',
    b'{"version": 2, "files": {"CLAUDE.md": {"written": "' + b"0" * 64 + b'", "before": null, '
    b'"restore": {"kind": "splice", "head": true, "tail": 0, "gap": "x"}}}}',
    b"[" * 200_000 + b"]" * 200_000,
    b'{"version": 2, "files": {' + b",".join(b'"f%d": {}' % i for i in range(60_000)) + b"}}",
    b"\xff\xfe not utf-8",
    b'{"version": 1, "files": {"CLAUDE.md": {"original": null, "written": "x"}}}',
]


@pytest.mark.parametrize("odd", range(len(ODD_STATES)))
def test_a_state_of_the_wrong_shape_never_raises_and_changes_nothing(
    tmp_path: Path, odd: int
) -> None:
    root = plain_folder(tmp_path)
    (root / "CLAUDE.md").write_text("# Mine\n\nananke context map\n", encoding="utf-8")
    (root / "x").mkdir()
    (root / ".ananke").mkdir()
    (root / ".ananke" / "enable.json").write_bytes(ODD_STATES[odd])
    before = snapshot(root)
    disable(root)
    after = snapshot(root)
    after.pop(".ananke/enable.json", None)
    before.pop(".ananke/enable.json", None)
    assert after == before
    assert (root / "x").is_dir()


def test_disable_writes_only_through_the_gate() -> None:
    """A write, unlink or rmdir added anywhere on the disable path without the gate fails this test."""
    import ast
    import inspect

    module = ast.parse(inspect.getsource(context_enable))
    functions = {n.name: n for n in module.body if isinstance(n, ast.FunctionDef)}
    forbidden_methods = {"write_text", "write_bytes", "unlink", "rmdir", "rename", "touch", "mkdir", "symlink_to",
                         "chmod", "hardlink_to"}  # fmt: skip
    forbidden_modules = {"os", "shutil"}

    def called(node: ast.AST) -> set[str]:
        names = set()
        for sub in ast.walk(node):
            if isinstance(sub, ast.Name) and sub.id in functions:
                names.add(sub.id)
            if isinstance(sub, ast.Attribute) and sub.attr in functions:
                names.add(sub.attr)
        return names

    seen, todo = set(), ["disable"]
    while todo:
        name = todo.pop()
        if name in seen:
            continue
        seen.add(name)
        todo += sorted(called(functions[name]) - seen)
    assert {"_undo_graph_first", "_finish_undo", "_remove_hook", "_load_state"} <= seen
    found = []
    for name in sorted(seen):
        for sub in ast.walk(functions[name]):
            if not isinstance(sub, ast.Call):
                continue
            func = sub.func
            if isinstance(func, ast.Name) and func.id == "open":
                found.append(f"{name}: open()")
            if isinstance(func, ast.Attribute):
                owner = func.value.id if isinstance(func.value, ast.Name) else ""
                if owner in forbidden_modules and func.attr not in (
                    "fstat",
                    "read",
                    "close",
                    "getuid",
                    "geteuid",
                ):
                    if not (
                        name == "_load_state" and func.attr == "open"
                    ):  # the read-only, no-follow open
                        found.append(f"{name}: {owner}.{func.attr}()")
                elif (
                    func.attr in forbidden_methods
                    and owner not in ("gate",)
                    and not (
                        func.attr == "replace" and not owner  # str.replace on an expression
                    )
                ):
                    found.append(f"{name}: .{func.attr}()")
    assert found == [], found


def test_enable_names_each_client_whose_hook_format_is_not_verified(tmp_path: Path) -> None:
    root = repo(tmp_path / "r")
    notes = enable(root, clients=["all"], hooks=True)["notes"]
    unverified = {
        n.split(":", 1)[0]
        for n in notes
        if "hook format not verified against a running client" in n
    }
    assert unverified == {"codex", "copilot", "kiro", "cursor"}  # claude-code's is established
    assert not any(
        "not verified" in n for n in enable(root, clients=["codex"], tool_server=True)["notes"]
    )


# ── home-folder files: only from a trusted state, or with disable --user ─────────────────────────────────────


def _user_enable(root: Path, home: Path) -> Path:
    cursor = home / ".cursor" / "mcp.json"
    cursor.parent.mkdir(parents=True)
    cursor.write_text('{"mcpServers": {"theirs": {"command": "t"}}}\n', encoding="utf-8")
    enable(root, clients=["cursor"], tool_server=True, user=True)
    assert '"ananke"' in cursor.read_text(encoding="utf-8")
    return cursor


def test_an_untrusted_state_saying_user_leaves_home_files_and_says_so(
    tmp_path: Path, home: Path
) -> None:
    root = plain_folder(tmp_path)
    cursor = _user_enable(root, home)
    state = json.loads((root / ".ananke" / "enable.json").read_text(encoding="utf-8"))
    assert state["user"] is True
    before = cursor.read_bytes()
    out = disable(root)
    assert cursor.read_bytes() == before
    assert context_enable.USER_LEFT_NOTE in out["notes"]
    assert any(i.startswith("~/.cursor/mcp.json: ") for i in out.get("ignored", []))


def test_a_planted_state_saying_user_never_reaches_home_files(tmp_path: Path, home: Path) -> None:
    root = plain_folder(tmp_path)
    cursor = home / ".cursor" / "mcp.json"
    cursor.parent.mkdir(parents=True)
    ours = (
        '{\n  "mcpServers": {\n    "ananke": {"command": "ananke", "args": ["serve-mcp"]}\n  }\n}\n'
    )
    cursor.write_text(ours, encoding="utf-8")
    _plant(root, {"~/.cursor/mcp.json": _remove_record(ours.encode())}, ["~/.cursor"], user=True)
    out = disable(root)
    assert cursor.read_text(encoding="utf-8") == ours
    assert context_enable.USER_LEFT_NOTE in out["notes"]
    assert "~/.cursor/mcp.json: " + context_enable.IGNORED_NOTE in out["ignored"]


def test_a_trusted_state_saying_user_removes_home_entries(tmp_path: Path, home: Path) -> None:
    root = repo(tmp_path / "r")
    cursor = _user_enable(root, home)
    out = disable(root)
    assert cursor.read_text(encoding="utf-8") == '{"mcpServers": {"theirs": {"command": "t"}}}\n'
    assert context_enable.USER_LEFT_NOTE not in out.get("notes", [])


def test_outside_git_disable_user_removes_home_entries(tmp_path: Path, home: Path) -> None:
    root = plain_folder(tmp_path)
    cursor = _user_enable(root, home)
    out = disable(root, user=True)
    text = cursor.read_text(encoding="utf-8")
    assert '"ananke"' not in text and "theirs" in text
    assert context_enable.USER_LEFT_NOTE not in out.get("notes", [])
