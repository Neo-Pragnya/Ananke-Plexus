"""Tests for the git hooks engine (Epic G)."""

from pathlib import Path

from ananke.plexus.hooks.manager import (
    all_hook_statuses,
    hook_status,
    install_hook,
    install_pre_commit_framework,
    uninstall_hook,
)
from ananke.plexus.hooks.models import HookRunResult
from ananke.plexus.hooks.stages import run_stage


def _fake_git_repo(tmp_path: Path) -> Path:
    git_dir = tmp_path / ".git" / "hooks"
    git_dir.mkdir(parents=True)
    return tmp_path


def test_hook_status_no_git(tmp_path):
    status = hook_status(tmp_path, "pre-commit")
    assert status.installed is False
    assert status.managed is False


def test_install_hook_native(tmp_path):
    repo = _fake_git_repo(tmp_path)
    result = install_hook(repo, "pre-commit")
    assert result.installed is True
    assert result.managed is True
    hook_file = repo / ".git" / "hooks" / "pre-commit"
    assert hook_file.exists()
    content = hook_file.read_text(encoding="utf-8")
    assert "ananke-managed-hook" in content
    assert "ananke hooks run pre-commit" in content


def test_install_hook_refuses_unmanaged(tmp_path):
    repo = _fake_git_repo(tmp_path)
    existing = repo / ".git" / "hooks" / "pre-commit"
    existing.write_text("#!/bin/sh\necho custom hook\n")

    result = install_hook(repo, "pre-commit")
    assert result.installed is False

    # chain=True should preserve backup
    result2 = install_hook(repo, "pre-commit", chain=True)
    assert result2.installed is True
    backup = repo / ".git" / "hooks" / "pre-commit.ananke-backup"
    assert backup.exists()


def test_uninstall_managed_hook(tmp_path):
    repo = _fake_git_repo(tmp_path)
    install_hook(repo, "pre-commit")
    result = uninstall_hook(repo, "pre-commit")
    assert result.installed is False
    hook_file = repo / ".git" / "hooks" / "pre-commit"
    assert not hook_file.exists()


def test_uninstall_restores_backup(tmp_path):
    repo = _fake_git_repo(tmp_path)
    existing = repo / ".git" / "hooks" / "pre-commit"
    existing.write_text("#!/bin/sh\necho original\n")
    install_hook(repo, "pre-commit", chain=True)
    uninstall_hook(repo, "pre-commit")

    restored = repo / ".git" / "hooks" / "pre-commit"
    assert restored.exists()
    assert "original" in restored.read_text(encoding="utf-8")


def test_all_hook_statuses(tmp_path):
    repo = _fake_git_repo(tmp_path)
    statuses = all_hook_statuses(repo)
    assert len(statuses) == 3
    stages = {s.stage for s in statuses}
    assert stages == {"pre-commit", "post-commit", "pre-push"}


def test_run_stage_pre_commit_returns_result(tmp_path):
    result = run_stage(tmp_path, "pre-commit")
    assert isinstance(result, HookRunResult)
    assert result.stage == "pre-commit"


def test_run_stage_post_commit_no_checks(tmp_path):
    result = run_stage(tmp_path, "post-commit")
    assert result.ok is True
    assert result.checks == []


def test_install_pre_commit_framework_creates_file(tmp_path):
    install_pre_commit_framework(tmp_path)
    cfg = tmp_path / ".pre-commit-config.yaml"
    assert cfg.exists()
    assert "ananke-pre-commit" in cfg.read_text(encoding="utf-8")


def test_install_pre_commit_framework_idempotent(tmp_path):
    install_pre_commit_framework(tmp_path)
    result = install_pre_commit_framework(tmp_path)
    assert result["installed"] is False
    assert "already present" in str(result.get("reason", ""))


# ── graph-first additions (docs/reference/graph-first.md §3.3): shebang first, no paths in scripts ──


def test_native_hook_starts_with_the_shebang(tmp_path):
    repo = _fake_git_repo(tmp_path)
    install_hook(repo, "pre-commit")
    lines = (repo / ".git" / "hooks" / "pre-commit").read_text(encoding="utf-8").splitlines()
    assert lines[0].startswith("#!")
    assert lines[1] == "# ananke-managed-hook"


def test_chained_hook_names_its_backup_relative_to_itself(tmp_path):
    repo = _fake_git_repo(tmp_path)
    (repo / ".git" / "hooks" / "pre-commit").write_text("#!/bin/sh\necho original\n")
    install_hook(repo, "pre-commit", chain=True)
    text = (repo / ".git" / "hooks" / "pre-commit").read_text(encoding="utf-8")
    assert text.startswith("#!")
    assert str(tmp_path) not in text
    assert '"$0"' in text


def test_uninstall_restores_the_original_byte_for_byte(tmp_path):
    repo = _fake_git_repo(tmp_path)
    original = repo / ".git" / "hooks" / "pre-commit"
    data = b"#!/bin/sh\r\n# no trailing newline \xe2\x9c\x93"
    original.write_bytes(data)
    original.chmod(0o700)
    install_hook(repo, "pre-commit", chain=True)
    uninstall_hook(repo, "pre-commit")
    assert original.read_bytes() == data
    assert original.stat().st_mode & 0o777 == 0o700


def test_status_reads_an_old_format_managed_hook_as_managed(tmp_path):
    repo = _fake_git_repo(tmp_path)
    (repo / ".git" / "hooks" / "pre-push").write_text(
        "# ananke-managed-hook\n#!/usr/bin/env sh\nexec ananke hooks run pre-push\n"
    )
    assert hook_status(repo, "pre-push").managed is True


def test_run_stage_lists_no_claim_check_without_the_flag(tmp_path):
    for stage in ("pre-commit", "pre-push"):
        names = [c["check"] for c in run_stage(tmp_path, stage).checks]
        assert "claim-check" not in names
