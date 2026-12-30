"""``ananke context export``: the clean tree of one commit in a folder, with a marker that names where it came from.

docs/reference/graph-first.md §2.6. The tree is what ``git archive`` writes. The marker (``.ananke-export.json``)
names the repository and the commit, so the guard maps a file inside the export back to the repository and names the
graph command with ``--rev``. The repository is only read: nothing is checked out, no ref, index or work tree file
changes.
"""

from __future__ import annotations

import json
import os
import subprocess
import tarfile
from pathlib import Path
from typing import Any

from ananke.plexus.guard.reads import MARKER

_SPEC = "docs/reference/graph-first.md"


def _error(message: str) -> Exception:
    from ananke.plexus.context import ContextError

    return ContextError("INVALID_REQUEST", message)


def _check_folder(top: Path, common: Path, to: Path) -> None:
    from ananke.plexus.board.store import common_dir
    from ananke.plexus.guard.core import find_root

    if to.is_symlink() or (to.exists() and not to.is_dir()):
        raise _error(f"{to} is not a folder")
    if to.exists() and any(to.iterdir()):
        raise _error(f"{to} is not empty; name a new or empty folder")
    if to == common or common in to.parents:
        raise _error(f"{to} lies in the repository's git folder")
    around = find_root(to)
    if around is None or common_dir(around) != common:
        return
    ignored = subprocess.run(  # noqa: S603 - fixed argv
        ["git", "-C", str(around), "check-ignore", "-q", "--", str(to)],  # noqa: S607 - git from PATH
        capture_output=True,
        check=False,
    )
    if ignored.returncode != 0:
        raise _error(
            f"{to} lies in a work tree of the repository; name a folder outside it, or one git ignores"
        )


def export(root: Path, rev: str, to: Path) -> dict[str, Any]:
    """Write the tree of ``rev`` and the marker to ``to`` (a new or empty folder). Raises ``ContextError``."""
    from ananke.plexus.board.store import common_dir
    from ananke.plexus.guard.core import find_root
    from ananke.plexus.sides import commit_of

    top = find_root(root)
    common = common_dir(top) if top is not None else None
    if top is None or common is None:
        raise _error(f"{root} is not in a git repository")
    top, common = top.resolve(), common.resolve()
    sha = commit_of(top, rev)
    to = to.expanduser().absolute()
    to = to.parent.resolve() / to.name
    _check_folder(top, common, to)
    to.mkdir(parents=True, exist_ok=True)
    # the ``tar`` filter: no absolute name, nothing outside the folder; links are kept as git holds them
    safe: dict[str, Any] = {"filter": "tar"} if hasattr(tarfile, "tar_filter") else {}
    files = 0
    with subprocess.Popen(  # noqa: S603 - fixed argv; ``sha`` is a full commit id
        ["git", "-C", str(top), "archive", "--format=tar", sha],  # noqa: S607 - git from PATH
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
    ) as git:
        try:
            with tarfile.open(fileobj=git.stdout, mode="r|") as tree:
                for member in tree:
                    tree.extract(member, to, **safe)
                    files += not member.isdir()
        except (tarfile.TarError, OSError) as exc:
            git.kill()
            raise _error(
                f"the tree could not be written: {exc}; {to} is incomplete and has no marker"
            ) from exc
    if git.returncode != 0:
        raise _error(f"git archive failed; {to} is incomplete and has no marker")
    marker = to / MARKER
    if os.path.lexists(marker):
        raise _error(
            f"the commit holds a {MARKER} of its own; the export has no marker of this command"
        )
    named = {
        "about": "written by `ananke context export`: this folder is a copy of one commit",
        "commit": sha,
        "main": str(common.parent if common.name == ".git" else top),
        "repository": str(top),
    }
    marker.write_text(json.dumps(named, indent=1) + "\n", encoding="utf-8")
    text = (
        f"{files} files of {sha[:12]} in {to}\n"
        f"ask the graph about them: ananke context symbol NAME --rev {sha[:12]} --project {top}\n"
    )
    return {"commit": sha, "folder": str(to), "files": files, "marker": str(marker), "text": text}
