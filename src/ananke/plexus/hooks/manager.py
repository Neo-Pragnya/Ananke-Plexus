"""Git hook installation, uninstallation, and chain management.

Rules enforced (Section 18):
- Never silently overwrite an existing unmanaged hook.
- Installation is reversible.
- Hooks never create a second commit.
- Post-commit may refresh ignored caches but must not mutate tracked files.

Where hooks go (docs/reference/graph-first.md §3.3): the folder git itself reads, as ``git rev-parse --git-path
hooks`` names it. That is the **common** git dir's ``hooks`` folder, also when the install runs from a linked worktree
(git never reads hooks from a worktree's private git dir), or ``core.hooksPath`` when the repository sets it. A
``core.hooksPath`` that comes from the user's or the system's configuration is shared by every repository on the
machine, so nothing is written there and the install says so.

Safety: a hooks folder, hook file or backup that is a symbolic link is never written through; an existing hook that
is not ours is never overwritten (it is chained: kept byte for byte as ``<stage>.ananke-backup`` and run first, or
the install refuses and says why); uninstall puts the original back by renaming it, so its bytes and mode are what
they were. The scripts are fixed text: the shebang is the first line, no path or caller text is written into them,
and every variable is quoted. git is run with a fixed argument list, never through a shell.
"""

from __future__ import annotations

import json
import os
import subprocess
from contextlib import suppress
from pathlib import Path
from typing import Any

from ananke.plexus.hooks.models import HookMode, HookStage, HookStatus

_MANAGED_HEADER = "# ananke-managed-hook"
_CLAIM_MARK = "# ananke-claim-check"
_BACKUP_SUFFIX = ".ananke-backup"
CLAIM_STAGES: tuple[HookStage, ...] = ("pre-commit", "pre-push")
FLAG_FILE = (
    "hooks.json"  # in <common git dir>/ananke/: the stages whose `hooks run` adds the claim check
)

# The script finds its backup from its own path ("$0"): nothing machine-specific is written into it.
_CHAIN_PRELUDE = """\
hook_dir=$(dirname -- "$0")
if [ -x "$hook_dir/{stage}.ananke-backup" ]; then
  "$hook_dir/{stage}.ananke-backup" "$@" || exit $?
fi
"""

_WRAPPER_TEMPLATE = """\
#!/usr/bin/env sh
# ananke-managed-hook
exec ananke hooks run {stage} -- "$@"
"""

_CHAIN_TEMPLATE = (
    """\
#!/usr/bin/env sh
# ananke-managed-hook
# The hook that was here is kept beside this one as {stage}.ananke-backup and runs first.
"""
    + _CHAIN_PRELUDE
    + """\
exec ananke hooks run {stage} -- "$@"
"""
)

_CLAIM_TEMPLATE = (
    """\
#!/usr/bin/env sh
# ananke-managed-hook
# ananke-claim-check {stage}: refuses files outside this worktree's claim (ananke work check).
# A hook that was here before is kept beside this one as {stage}.ananke-backup and runs first.
"""
    + _CHAIN_PRELUDE
    + """\
if ! command -v ananke >/dev/null 2>&1; then
  echo "ananke: could not check the claim (ananke is not on PATH); going ahead" >&2
  exit 0
fi
exec ananke work check --hook {stage}
"""
)


def _hook_path(git_dir: Path, stage: HookStage) -> Path:
    return git_dir / "hooks" / stage


def _backup_path(git_dir: Path, stage: HookStage) -> Path:
    return git_dir / "hooks" / f"{stage}{_BACKUP_SUFFIX}"


def _find_git_dir(repository_root: Path) -> Path | None:
    """The common git dir: ``.git`` itself, or for a linked worktree the main repository's git dir (named by the
    private git dir's ``commondir``). :func:`hooks_dir` is the full answer (it also honours ``core.hooksPath``)."""
    candidate = repository_root / ".git"
    if candidate.is_dir():
        return candidate
    if candidate.is_file():
        try:
            ref = candidate.read_text(encoding="utf-8").strip()
        except (OSError, UnicodeDecodeError):
            return None
        if ref.startswith("gitdir:"):
            private = Path(ref[len("gitdir:") :].strip())
            if not private.is_absolute():
                private = repository_root / private
            pointer = private / "commondir"
            if pointer.is_file():
                with suppress(OSError, UnicodeDecodeError):
                    shared = Path(pointer.read_text(encoding="utf-8").strip())
                    return shared if shared.is_absolute() else private / shared
            return private
    return None


def _git(root: Path, *args: str) -> subprocess.CompletedProcess[str] | None:
    env = dict(os.environ)
    # never let git walk up past the given root into an enclosing repository
    env["GIT_CEILING_DIRECTORIES"] = str(Path(os.path.abspath(root)).parent)
    try:
        return subprocess.run(  # noqa: S603 - fixed argv
            ["git", "-C", str(root), *args],  # noqa: S607
            capture_output=True,
            text=True,
            timeout=20,
            check=False,
            env=env,
        )
    except (OSError, subprocess.SubprocessError):
        return None


def hooks_dir(repository_root: Path) -> tuple[Path | None, str]:
    """The hooks folder git reads for this repository and ``""``, or ``None`` and why nothing may be written.

    Asks git (``rev-parse --git-path hooks``, which honours ``core.hooksPath``) when git recognises the repository;
    otherwise uses the common git dir found from the ``.git`` entry. A ``core.hooksPath`` from the global or system
    configuration is refused: hooks written there would run for every repository of the user.
    """
    git_dir = _find_git_dir(repository_root)
    if git_dir is None:
        return None, "not a git repository"
    done = _git(repository_root, "rev-parse", "--path-format=absolute", "--git-path", "hooks")
    if done is None or done.returncode != 0 or not done.stdout.strip():
        return (
            git_dir / "hooks",
            "",
        )  # git does not recognise it (a bare `.git/hooks` folder): the plain layout
    scope = _git(repository_root, "config", "--show-scope", "--get", "core.hooksPath")
    if scope is None or scope.returncode != 0 or not scope.stdout.strip():
        # git's own answer is resolved through links; the unresolved path lets a linked folder be refused
        return Path(os.path.normpath(git_dir / "hooks")), ""
    origin, _, value = scope.stdout.strip().partition("\t")
    if origin not in {"local", "worktree"}:
        return None, (
            f"core.hooksPath ({value}) comes from the {origin} git configuration, so hooks there run for every "
            "repository; set it in this repository (git config core.hooksPath PATH) or unset it, then install "
            "again"
        )
    top = _git(repository_root, "rev-parse", "--show-toplevel")
    configured = Path(os.path.expanduser(value))
    if not configured.is_absolute() and top is not None and top.returncode == 0:
        configured = (
            Path(top.stdout.strip()) / configured
        )  # git reads a relative hooksPath from the top folder
    return (
        Path(os.path.normpath(configured))
        if configured.is_absolute()
        else Path(done.stdout.strip())
    ), ""


def _link_problem(*paths: Path) -> str:
    for path in paths:
        if path.is_symlink():
            return f"{path.name} is a symbolic link; nothing is written through it"
    return ""


def _is_managed(hook_path: Path) -> bool:
    """Ours: the marker on the first line (the old layout) or right after the shebang."""
    if hook_path.is_symlink() or not hook_path.is_file():
        return False
    try:
        with hook_path.open(encoding="utf-8", errors="replace") as fh:
            head = [fh.readline().rstrip("\r\n") for _ in range(2)]
    except OSError:
        return False
    return head[0] == _MANAGED_HEADER or (head[0].startswith("#!") and head[1] == _MANAGED_HEADER)


def _is_claim_hook(hook_path: Path) -> bool:
    if not _is_managed(hook_path):
        return False
    try:
        return _CLAIM_MARK in hook_path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False


def _write_executable(path: Path, content: str) -> None:
    """Write ``content`` to ``path`` atomically (a fresh temporary file beside it, then a rename), mode 0755; a
    symbolic link at the temporary name is never followed."""
    temp = path.with_name(f".{path.name}.ananke-tmp-{os.getpid()}")
    with suppress(FileNotFoundError):
        temp.unlink()
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(temp, flags, 0o755)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(content)
        os.chmod(temp, 0o755)  # noqa: S103 - a hook must be executable by git, as git's own samples are
        os.replace(temp, path)
    except BaseException:
        with suppress(OSError):
            temp.unlink()
        raise


def _status(stage: HookStage, mode: HookMode, path: Path | str = "", **kw: bool) -> HookStatus:
    return HookStatus(
        stage=stage,
        installed=kw.get("installed", False),
        managed=kw.get("managed", False),
        path=str(path),
        mode=mode,
        chained=kw.get("chained", False),
    )


def _place(hooks: Path, stage: HookStage, template: str, *, chain: bool) -> tuple[bool, str]:
    """Write our hook for ``stage`` into ``hooks``: (written, why not). Someone else's hook is moved aside to its
    backup only with ``chain``; a link, a stale backup or a folder that can't be made refuses."""
    if hooks.is_symlink():
        return False, "the hooks folder is a symbolic link; nothing is written through it"
    if not hooks.is_dir():
        try:
            hooks.mkdir(mode=0o755)
        except OSError as exc:
            return False, f"the hooks folder can't be made ({exc.strerror})"
    hook, backup = hooks / stage, hooks / f"{stage}{_BACKUP_SUFFIX}"
    problem = _link_problem(hook, backup)
    if problem:
        return False, problem
    if hook.exists() and not _is_managed(hook):
        if not chain:
            return False, "a hook that is not ours is there (chain it to keep it)"
        if backup.exists():
            return False, f"{backup.name} already exists; it is not overwritten, move it away first"
        hook.rename(backup)
    _write_executable(hook, template.format(stage=stage))
    return True, ""


def install_hook(
    repository_root: Path,
    stage: HookStage,
    *,
    mode: HookMode = "native",
    chain: bool = False,
) -> HookStatus:
    hooks, _problem = hooks_dir(repository_root)
    if hooks is None:
        return _status(stage, mode)
    hook_path, backup = hooks / stage, hooks / f"{stage}{_BACKUP_SUFFIX}"
    # a managed hook over a backup keeps running the backup
    keeps = backup.exists() and not backup.is_symlink()
    template = _CHAIN_TEMPLATE if chain or keeps else _WRAPPER_TEMPLATE
    written, _why = _place(hooks, stage, template, chain=chain)
    if not written:
        return _status(stage, mode, hook_path)
    return _status(stage, mode, hook_path, installed=True, managed=True, chained=backup.exists())


def _restore(hooks: Path, stage: HookStage) -> None:
    hook, backup = hooks / stage, hooks / f"{stage}{_BACKUP_SUFFIX}"
    hook.unlink(missing_ok=True)
    if backup.exists() and not backup.is_symlink():
        backup.rename(hook)


def uninstall_hook(repository_root: Path, stage: HookStage) -> HookStatus:
    hooks, _problem = hooks_dir(repository_root)
    if hooks is None:
        return _status(stage, "native")
    hook_path = hooks / stage
    if hooks.is_symlink() or not _is_managed(hook_path):
        return _status(stage, "native", hook_path, installed=hook_path.exists())
    _restore(hooks, stage)
    return _status(stage, "native", hook_path)


def hook_status(repository_root: Path, stage: HookStage) -> HookStatus:
    hooks, _problem = hooks_dir(repository_root)
    if hooks is None:
        return _status(stage, "native")
    hook_path, backup = hooks / stage, hooks / f"{stage}{_BACKUP_SUFFIX}"
    return _status(
        stage,
        "native",
        hook_path,
        installed=hook_path.exists(),
        managed=_is_managed(hook_path),
        chained=backup.exists(),
    )


def all_hook_statuses(repository_root: Path) -> list[HookStatus]:
    stages: list[HookStage] = ["pre-commit", "post-commit", "pre-push"]
    return [hook_status(repository_root, s) for s in stages]


# ---------------------------------------------------------------------------
# Claim checks (docs/reference/graph-first.md §3.3), behind a flag
# ---------------------------------------------------------------------------


def _flag_path(repository_root: Path) -> Path | None:
    from ananke.plexus.board.store import common_dir

    common = common_dir(repository_root)
    return None if common is None else common / "ananke" / FLAG_FILE


def claim_check_enabled(repository_root: Path, stage: str) -> bool:
    """True when ``context enable --git-hooks`` turned the claim check on for ``stage`` in this repository."""
    flag = _flag_path(repository_root)
    if flag is None or flag.is_symlink() or not flag.is_file():
        return False
    try:
        data = json.loads(flag.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    stages = data.get("claim_check") if isinstance(data, dict) else None
    return isinstance(stages, list) and stage in stages


def _write_flag(repository_root: Path, stages: list[str]) -> str:
    """Record (or with no stages, remove) the flag; returns why it could not be written, or ``""``."""
    flag = _flag_path(repository_root)
    if flag is None:
        return "not a git repository"
    folder = flag.parent
    if folder.is_symlink() or flag.is_symlink():
        return f"{folder.name}/{flag.name} is a symbolic link; nothing is written through it"
    if not stages:
        flag.unlink(missing_ok=True)
        return ""
    if not folder.exists():
        with suppress(FileExistsError):
            folder.mkdir(mode=0o700)
    temp = folder / f".{FLAG_FILE}.tmp-{os.getpid()}"
    with suppress(FileNotFoundError):
        temp.unlink()
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(temp, flags, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump({"version": 1, "claim_check": stages}, fh)
    os.replace(temp, flag)
    return ""


def install_claim_hooks(repository_root: Path, *, dry_run: bool = False) -> dict[str, Any]:
    """``context enable --git-hooks``: the pre-commit and pre-push claim checks, where git reads hooks.

    Per stage: no hook → our claim hook; ``hooks install``'s hook → left as it is, and the flag adds the claim check
    to its stage; our claim hook → left; someone else's hook → chained (kept as the backup and run first), unless a
    backup is already there or a link is in the way, which refuses for that stage. Returns ``changes`` and
    ``skipped`` (one line each, starting with the stage) and ``hooks_dir``.
    """
    changes: list[str] = []
    skipped: list[str] = []
    hooks, problem = hooks_dir(repository_root)
    if hooks is None:
        return {
            "changes": [],
            "skipped": [f"--git-hooks: {problem}; nothing written"],
            "hooks_dir": "",
        }
    if hooks.is_symlink():
        reason = "--git-hooks: the hooks folder is a symbolic link; nothing is written through it"
        return {"changes": [], "skipped": [reason], "hooks_dir": str(hooks)}
    enabled: list[str] = []
    for stage in CLAIM_STAGES:
        hook, backup = hooks / stage, hooks / f"{stage}{_BACKUP_SUFFIX}"
        link = _link_problem(hook, backup)
        if link:
            skipped.append(f"{stage}: {link}")
            continue
        if _is_claim_hook(hook):
            line = f"{stage}: claim check already installed"
        elif _is_managed(hook):
            line = f"{stage}: already an ananke hook; the claim check joins its stage"
        else:
            foreign = hook.exists()
            if foreign and backup.exists():
                skipped.append(
                    f"{stage}: {backup.name} already exists; the hook there is not ours, left alone"
                )
                continue
            line = f"{stage}: claim check installed" + (
                f", the existing hook chained (kept as {backup.name}, runs first)"
                if foreign
                else ""
            )
            if not dry_run:
                written, why = _place(hooks, stage, _CLAIM_TEMPLATE, chain=foreign)
                if not written:
                    skipped.append(f"{stage}: {why}")
                    continue
        changes.append(line)
        enabled.append(stage)
    if enabled and not dry_run:
        why = _write_flag(repository_root, enabled)
        if why:
            skipped.append(f"--git-hooks flag: {why}")
    return {"changes": changes, "skipped": skipped, "hooks_dir": str(hooks)}


def uninstall_claim_hooks(repository_root: Path, *, dry_run: bool = False) -> dict[str, Any]:
    """Undo :func:`install_claim_hooks`: our claim hooks removed and any chained original renamed back (its bytes
    and mode as they were); ``hooks install``'s hooks are left; the flag removed."""
    changes: list[str] = []
    skipped: list[str] = []
    hooks, problem = hooks_dir(repository_root)
    if hooks is not None and not hooks.is_symlink():
        for stage in CLAIM_STAGES:
            hook, backup = hooks / stage, hooks / f"{stage}{_BACKUP_SUFFIX}"
            if not _is_claim_hook(hook):
                continue
            link = _link_problem(backup)
            if link:
                skipped.append(f"{stage}: {link}")
                continue
            restored = backup.exists()
            changes.append(
                f"{stage}: claim check removed"
                + (", the earlier hook put back" if restored else "")
            )
            if not dry_run:
                _restore(hooks, stage)
    elif hooks is None and problem != "not a git repository":
        skipped.append(f"--git-hooks: {problem}")
    flag = _flag_path(repository_root)
    if flag is not None and flag.is_file() and not flag.is_symlink():
        changes.append("claim check flag removed")
        if not dry_run:
            why = _write_flag(repository_root, [])
            if why:
                skipped.append(f"--git-hooks flag: {why}")
    return {"changes": changes, "skipped": skipped}


# ---------------------------------------------------------------------------
# G7 — pre-commit-framework and delegated modes
# ---------------------------------------------------------------------------

_PRE_COMMIT_HOOK_ENTRY = """\
- repo: local
  hooks:
    - id: ananke-pre-commit
      name: Ananke pre-commit checks
      language: system
      entry: ananke hooks run pre-commit
      pass_filenames: false
    - id: ananke-pre-push
      name: Ananke pre-push checks
      language: system
      entry: ananke hooks run pre-push
      pass_filenames: false
      stages: [push]
"""


def install_pre_commit_framework(repository_root: Path) -> dict[str, object]:
    """Add Ananke hooks to .pre-commit-config.yaml (G7 framework mode)."""
    config_path = repository_root / ".pre-commit-config.yaml"
    if config_path.exists():
        existing = config_path.read_text(encoding="utf-8")
        if "ananke-pre-commit" in existing:
            return {"installed": False, "reason": "already present", "path": str(config_path)}
        config_path.write_text(
            existing.rstrip() + "\n\n" + _PRE_COMMIT_HOOK_ENTRY, encoding="utf-8"
        )
    else:
        config_path.write_text(
            "repos:\n" + _PRE_COMMIT_HOOK_ENTRY,
            encoding="utf-8",
        )
    return {"installed": True, "path": str(config_path), "mode": "pre-commit-framework"}


def install_delegated(
    repository_root: Path,
    stage: HookStage,
    delegate_command: str,
) -> HookStatus:
    """Install a hook that delegates to an external command (G7 delegated mode).

    The command is the operator's own (``hooks install --mode delegated --delegate-cmd``) and is written as given,
    after the shebang. A link, or a hook that is not ours, is not written over.
    """
    hooks, _problem = hooks_dir(repository_root)
    if hooks is None:
        return _status(stage, "delegated")
    hook_path = hooks / stage
    if hooks.is_symlink() or hook_path.is_symlink():
        return _status(stage, "delegated", hook_path)
    if hook_path.exists() and not _is_managed(hook_path):
        return _status(stage, "delegated", hook_path)  # never over someone else's hook
    hooks.mkdir(parents=True, exist_ok=True)
    content = (
        f"#!/usr/bin/env sh\n"
        f"{_MANAGED_HEADER}\n"
        f"# delegated to: {delegate_command}\n"
        f'exec {delegate_command} "$@"\n'
    )
    _write_executable(hook_path, content)
    return _status(stage, "delegated", hook_path, installed=True, managed=True)
