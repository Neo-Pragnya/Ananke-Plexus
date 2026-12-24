"""P17 step 2: ``context fileops [PATH]``, every call of the closed table of file-system callables, grouped by kind
(graph-first.md §2.1). Synthetic project in a scratch repository and HOME; neutral names.
"""

from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

import pytest
from typer.testing import CliRunner

from ananke.plexus import fileops
from ananke.plexus.cli.app import app
from ananke.plexus.context import ContextError

_ENV = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid", "GIT_COMMITTER_NAME": "t",
        "GIT_COMMITTER_EMAIL": "t@example.invalid", "PATH": "/usr/bin:/bin:/usr/local/bin:/opt/homebrew/bin"}  # fmt: skip
DISK = "src/yard/disk.py"
FILES = {
    "src/yard/__init__.py": "",
    DISK: """import os
import shutil
import tempfile
from os import unlink as drop
from pathlib import Path


def read_all(p):
    with open(p) as fh:  # m:read_default
        return fh.read()


def read_bin(p):
    return open(p, "rb").read()  # m:read_rb


def write(p, mode):
    open(p, "w").close()  # m:write
    open(p, mode).close()  # m:nonliteral


def tidy(p, folder):
    os.unlink(p)  # m:unlink
    drop(p)  # m:drop
    shutil.rmtree(folder)  # m:rmtree
    Path(p).unlink()  # m:path_unlink


def move(a, b):
    os.replace(a, b)  # m:replace
    Path(a).replace(b)  # m:path_replace
    "x".replace("a", "b")
    shutil.copy2(a, b)  # m:copy2


def perms(p):
    os.chmod(p, 0o600)  # m:chmod
    Path(p).chmod(0o644)  # m:path_chmod


def low(p):
    fd = os.open(p, os.O_RDONLY)  # m:os_ro
    fd2 = os.open(p, os.O_WRONLY | os.O_CREAT)  # m:os_w
    os.ftruncate(fd2, 0)  # m:ftruncate
    return fd


def scratch():
    tempfile.mkstemp()  # m:mkstemp
    Path("d").mkdir(parents=True)  # m:mkdir
    Path("f").write_text("x")  # m:write_text
    os.path.exists("f")


def shadowed(open):
    return open("x")
""",
    "src/yard/starry.py": """from os import *


def go(p):
    unlink(p)  # m:star
""",
    "src/yard/web.py": """import webbrowser


def show(u):
    webbrowser.open(u)
""",
    "src/yard/cfg.py": """def read(p):
    with open(p, encoding="utf-8") as fh:  # m:cfg
        return fh.read()
""",
    "src/yard/quiet.py": "def nothing():\n    return 1\n",
    "docs/notes.md": "remove the old files\n",
}


def _line(rel: str, marker: str) -> int:
    return next(i for i, t in enumerate(FILES[rel].splitlines(), 1) if t.endswith(f"# m:{marker}"))


def _at(marker: str, rel: str = DISK) -> str:
    return f"{rel}:{_line(rel, marker)} "


def _git(root: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True,
                   env={**_ENV, "HOME": str(root)})  # fmt: skip


@pytest.fixture(autouse=True)
def scratch_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / "home").mkdir()
    monkeypatch.setenv("HOME", str(tmp_path / "home"))


def _make(root: Path) -> Path:
    for rel, text in FILES.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text, encoding="utf-8")
    _git(root, "init", "-q", "-b", "main")
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "init")
    return root


@pytest.fixture(scope="module")
def repo(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return _make(tmp_path_factory.mktemp("fileops") / "repo")


def _section(text: str, label: str) -> str:
    return (
        text.split(f"\n{label} (", 1)[1].split("\n\n", 1)[0].split("):", 1)[1].split("\n(~", 1)[0]
    )


def test_every_kind_is_grouped_with_its_sites(repo: Path) -> None:
    result = fileops.fileops(repo)
    text = result["text"]
    first = text.splitlines()[0]
    assert first == (
        "file operations in the repository: 20 call sites in 2 files (open/create 10, remove 4, "
        "rename/link/copy 3, mode/owner/time 2, truncate 1)"
    )
    assert (
        "matched by name on any receiver that is not an imported name: receiver types are not checked"
        in text
    )
    opens = _section(text, "open/create")
    for marker in ("read_default", "read_rb", "write", "nonliteral", "os_ro", "os_w", "mkstemp", "mkdir",
                   "write_text"):  # fmt: skip
        assert _at(marker) in opens, marker
    assert (
        _at("cfg", "src/yard/cfg.py") + "read  open  (mode 'r'; the default mode; read-only)"
        in opens
    )
    assert _at("write") + "write  open  (mode 'w')" in opens
    assert _at("nonliteral") + "write  open  (mode not literal)" in opens
    assert _at("os_ro") + "low  os.open  (flags O_RDONLY; read-only)" in opens
    assert _at("os_w") + "low  os.open  (flags O_WRONLY|O_CREAT)" in opens
    assert _at("write_text") + "scratch  Path('f').write_text  (method, by name)" in opens
    removes = _section(text, "remove")
    assert _at("drop") + "tidy  drop" in removes  # from os import unlink as drop
    assert _at("path_unlink") + "tidy  Path(p).unlink  (method, by name)" in removes
    renames = _section(text, "rename/link/copy")
    assert _at("path_replace") in renames and _at("copy2") in renames
    assert "'x'.replace" not in text  # str.replace takes two arguments: not a path form
    assert "webbrowser" not in text and "os.path.exists" not in text
    assert _at("ftruncate") + "low  os.ftruncate" in _section(text, "truncate")
    # unknown is never none: the star import's call is counted and shown
    assert "1 sites not decided:" in text
    assert (
        _at("star", "src/yard/starry.py") + "go  unlink  (a star import in this module may bind it)"
        in text
    )
    assert "1 non-Python file mention a name from the table (not read)" in text
    assert result["undecided"] == 1 and result["counts"]["open"] == 10


def test_writes_leave_out_opens_proven_to_only_read(repo: Path) -> None:
    result = fileops.fileops(repo, writes=True)
    text = result["text"]
    assert "writes only: 4 read-only opens with a literal mode left out" in text.splitlines()[0]
    for marker in ("read_default", "read_rb", "os_ro"):
        assert _at(marker) not in text
    assert _at("cfg", "src/yard/cfg.py") not in text
    assert _at("nonliteral") + "write  open  (mode not literal)" in text
    assert result["read_opens_left_out"] == 4


def test_kind_and_path_narrow_the_answer(repo: Path) -> None:
    text = fileops.fileops(repo, "src/yard/disk.py", kinds=["remove", "truncate"])["text"]
    assert text.startswith(
        "file operations in src/yard/disk.py: 5 call sites in 1 file (remove 4, truncate 1)"
    )
    assert "open/create (" not in text and "starry" not in text
    folder = fileops.fileops(repo, "src/yard", kinds=["mode"])["text"]
    assert folder.startswith("file operations in src/yard: 2 call sites")
    with pytest.raises(ContextError, match="--kind takes open, remove, rename, mode, truncate"):
        fileops.fileops(repo, kinds=["delete"])
    quiet = fileops.fileops(repo, "src/yard/quiet.py")
    assert (
        quiet["found"] is False and "none of the table's callables is called here" in quiet["text"]
    )


def test_cli_json_exit_codes_and_rev(tmp_path: Path) -> None:
    root = _make(tmp_path / "repo")
    with (root / "src/yard/late.py").open("w", encoding="utf-8") as handle:
        handle.write("import os\n\n\ndef late(p):\n    os.remove(p)\n")
    out = CliRunner().invoke(
        app, ["context", "fileops", "--project", str(root), "--json", "--kind", "remove"]
    )
    assert out.exit_code == 0, out.output
    data = json.loads(out.output)
    assert (
        data["counts"] == {"remove": 5} and data["undecided"] == 1 and data["kinds"] == ["remove"]
    )
    site = next(s for s in data["sites"] if s["path"] == "src/yard/late.py")
    assert site == {"path": "src/yard/late.py", "line": 5, "symbol": "late", "kind": "remove",
                    "callable": "os.remove", "written": "os.remove", "write": True, "mode": "", "note": ""}  # fmt: skip
    assert data["not_decided"][0]["path"] == "src/yard/starry.py"
    at = CliRunner().invoke(app, ["context", "fileops", "src/yard", "--project", str(root), "--rev", "HEAD",
                                  "--kind", "remove"])  # fmt: skip
    assert at.exit_code == 0, at.output
    assert (
        at.output.startswith("at HEAD")
        and "late.py" not in at.output
        and "4 call sites" in at.output
    )
    none = CliRunner().invoke(
        app, ["context", "fileops", "src/yard/quiet.py", "--project", str(root)]
    )
    assert none.exit_code == 1 and "none of the table's callables" in none.output


def test_fileops_table_matches_the_docs() -> None:
    """The closed table lives in fileops.FILE_OPERATIONS; the reference page lists the same callables per kind."""
    page = Path(__file__).resolve().parents[2] / "docs" / "reference" / "commands.md"
    text = page.read_text(encoding="utf-8")
    block = text.split("<!-- fileops-table -->", 2)[1]
    documented: dict[str, set[str]] = {}
    for row in block.splitlines():
        cells = [c.strip() for c in row.strip().strip("|").split("|")]
        if len(cells) == 3 and cells[0].startswith("`"):
            documented[cells[0].strip("`")] = set(
                re.findall(r"`([^`]+)`", cells[1] + " " + cells[2])
            )
    assert set(documented) == set(fileops.FILE_OPERATIONS)
    for kind, (functions, methods) in fileops.FILE_OPERATIONS.items():
        assert documented[kind] == set(functions) | {f".{m}" for m in methods}, kind
