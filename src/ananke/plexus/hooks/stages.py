"""Stage-specific check definitions for each hook stage.

pre-commit:  fast, low-noise checks against staged changes.
post-commit: cache refresh only; no tracked-file mutation.
pre-push:    full verification suite.

Claim check (docs/reference/graph-first.md §3.3): only when ``context enable --git-hooks`` turned it on for this
repository (the flag in ``<common git dir>/ananke/hooks.json``), pre-commit and pre-push also run ``claim-check``,
which compares the change with this worktree's claim. It blocks only on a real finding (a changed file outside the
claim); its own failure is reported as ``UNAVAILABLE`` with "could not check" and never blocks. Without the flag
the stages run exactly what they ran before.
"""

from __future__ import annotations

import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

from ananke.plexus.hooks.models import HookRunResult, HookStage


@dataclass
class StageCheck:
    name: str
    command: list[str]
    required_binary: str = ""
    targets: list[str] = field(default_factory=list)

    def run(self, repository_root: Path) -> dict[str, object]:
        binary = self.required_binary or self.command[0]
        if not shutil.which(binary):
            return {"check": self.name, "status": "UNAVAILABLE", "summary": f"{binary} not found"}

        if self.targets and not any((repository_root / t).exists() for t in self.targets):
            return {"check": self.name, "status": "SKIPPED", "summary": "no matching targets"}

        result = subprocess.run(  # noqa: S603
            [shutil.which(binary), *self.command[1:]],  # type: ignore[list-item]
            cwd=str(repository_root),
            capture_output=True,
            text=True,
            check=False,
        )
        ok = result.returncode == 0
        tail = result.stderr.strip() or result.stdout.strip() or ""
        summary = tail.splitlines()[-1][:160] if tail else "ok"
        return {
            "check": self.name,
            "status": "PASS" if ok else "BLOCKED",
            "summary": summary,
            "exit_code": result.returncode,
        }


class ClaimCheck(StageCheck):
    """``ananke work check`` in-process: staged files (pre-commit) or the branch against its upstream (pre-push)."""

    def __init__(self, stage: HookStage) -> None:
        super().__init__("claim-check", ["ananke", "work", "check", "--hook", stage])
        self.stage = stage

    def run(self, repository_root: Path) -> dict[str, object]:
        try:
            from ananke.plexus.cli.work_cli import hook_result

            ok, text = hook_result(repository_root, self.stage)
        except Exception as exc:  # fails open: a broken board must not stop every commit
            return {
                "check": self.name,
                "status": "UNAVAILABLE",
                "summary": f"ananke: could not check the claim ({type(exc).__name__}); going ahead",
            }
        if ok is None:
            return {"check": self.name, "status": "UNAVAILABLE", "summary": text[:300]}
        return {
            "check": self.name,
            "status": "PASS" if ok else "BLOCKED",
            "summary": (text or "ok")[:300],
            "exit_code": 0 if ok else 1,
        }


_PRE_COMMIT_CHECKS = [
    StageCheck("ruff-check", ["ruff", "check", "src", "tests"], targets=["src"]),
    StageCheck("ruff-format", ["ruff", "format", "--check", "src", "tests"], targets=["src"]),
    StageCheck(
        "secret-scan",
        ["gitleaks", "protect", "--staged", "--no-banner"],
        targets=[".git"],
    ),
    StageCheck("schema-validate", ["ananke", "spec", "validate"], required_binary="ananke"),
]

_POST_COMMIT_CHECKS: list[StageCheck] = []

_PRE_PUSH_CHECKS = [
    StageCheck("pytest", ["pytest", "--tb=short", "-q"], targets=["tests"]),
    StageCheck("mypy", ["mypy", "src"], targets=["src"]),
    StageCheck("semgrep", ["semgrep", "scan", "--config", "auto", "src"], targets=["src"]),
    StageCheck("pip-audit", ["pip-audit"], targets=["pyproject.toml"]),
    StageCheck("trivy", ["trivy", "fs", "."], targets=["pyproject.toml"]),
    StageCheck(
        "architecture",
        ["ananke", "arch", "validate"],
        required_binary="ananke",
    ),
]

_STAGE_MAP: dict[HookStage, list[StageCheck]] = {
    "pre-commit": _PRE_COMMIT_CHECKS,
    "post-commit": _POST_COMMIT_CHECKS,
    "pre-push": _PRE_PUSH_CHECKS,
}


def run_stage(repository_root: Path, stage: HookStage) -> HookRunResult:
    checks = list(_STAGE_MAP.get(stage, []))
    if stage in ("pre-commit", "pre-push"):
        from ananke.plexus.hooks.manager import claim_check_enabled

        if claim_check_enabled(repository_root, stage):
            checks.append(ClaimCheck(stage))
    results = [c.run(repository_root) for c in checks]
    blocked = [r for r in results if r.get("status") == "BLOCKED"]
    ok = len(blocked) == 0
    summary = (
        f"{stage}: {len(results)} checks, {len(blocked)} blocked"
        if results
        else f"{stage}: no checks configured"
    )
    return HookRunResult(stage=stage, ok=ok, summary=summary, checks=results)
