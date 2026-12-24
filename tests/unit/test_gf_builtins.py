"""P17 step 1: ``callers NAME`` for a Python builtin (graph-first.md §2.1). Bare calls count where Python's scope
rules give the builtin; ``builtins.open`` and ``io.open`` count too; project definitions of the same name keep their
own answer. Synthetic project in a scratch repository and HOME; neutral names.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest
from typer.testing import CliRunner

from ananke.plexus import context, fileops
from ananke.plexus.cli.app import app

_ENV = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid", "GIT_COMMITTER_NAME": "t",
        "GIT_COMMITTER_EMAIL": "t@example.invalid", "PATH": "/usr/bin:/bin:/usr/local/bin:/opt/homebrew/bin"}  # fmt: skip
GLAZE = "src/kiln/glaze.py"
FILES = {
    "src/kiln/__init__.py": "",
    GLAZE: """import builtins
import io
from builtins import open as bopen  # m:import


def read_glaze(path):
    with open(path) as fh:  # m:read
        return fh.read()


def write_glaze(path, text):
    io.open(path, "w").write(text)  # m:io
    builtins.open(path, "a").close()  # m:builtins
    bopen(path)  # m:alias


def shadow_param(open):
    return open("x")  # m:param


def shadow_local():
    open = make_opener()
    return open("y")  # m:local


def uses_value(paths):
    return list(map(open, paths))  # m:value


def many(paths):
    return [open(p) for p in paths]  # m:comp


class Shelf:
    open = staticmethod(len)
    held = open  # m:classbody

    def take(self):
        return open("z")  # m:method


def outer():
    def open(p):
        return p

    def inner():
        return open("w")  # m:enclosing

    return inner


def with_global():
    global open
    return open("g")  # m:global


def run(code):
    exec(code)  # m:exec
    return __import__("json")  # m:dunder
""",
    "src/kiln/fire.py": """open = None


def light():
    return open("m")  # m:module
""",
    "src/kiln/starry.py": """from os.path import *


def peek(p):
    return open(p)  # m:star
""",
    "src/kiln/store.py": """class Store:
    def open(self):
        return self


def use(store):
    return store.open()
""",
    "docs/notes.md": "open the kiln\n",
}


def _line(rel: str, marker: str) -> int:
    return next(i for i, t in enumerate(FILES[rel].splitlines(), 1) if t.endswith(f"# m:{marker}"))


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
    return _make(tmp_path_factory.mktemp("builtins") / "repo")


def test_bare_calls_count_by_scope_and_shadowed_ones_are_shown(repo: Path) -> None:
    result = context.callers(repo, "open")
    text = result["text"]
    head, body = text.split("builtins.open is a builtin", 1)
    assert head.startswith("open is a Python builtin and also the name of 1 project definition")
    assert "src/kiln/store.py:2" in head and "neither hides the other" in head
    assert "open is a Python builtin;" in body and "decided per scope" in body
    called = body.split("called at (", 1)[1].split("used at", 1)[0]
    for marker in ("read", "io", "builtins", "comp", "method", "global"):
        assert f"{GLAZE}:{_line(GLAZE, marker)} " in called, marker
    assert called.startswith("6):")
    assert f"{GLAZE}:{_line(GLAZE, 'io')} write_glaze  io.open" in called
    assert f"{GLAZE}:{_line(GLAZE, 'method')} Shelf.take  open" in called
    used = body.split("used at (", 1)[1].split("imported at", 1)[0]
    assert f"{GLAZE}:{_line(GLAZE, 'value')} uses_value  open" in used
    assert (
        f"{GLAZE}:{_line(GLAZE, 'import')} (module level)  from builtins import open as bopen"
        in body
    )
    shadowed = body.split("bound to something else, not counted:", 1)[1]
    assert (
        f"{GLAZE}:{_line(GLAZE, 'param')} shadow_param  open  (a parameter in its function)"
        in shadowed
    )
    assert (
        f"{GLAZE}:{_line(GLAZE, 'local')} shadow_local  open  (an assignment in its function)"
        in shadowed
    )
    assert f"{GLAZE}:{_line(GLAZE, 'enclosing')} outer  open  (a def in its function)" in shadowed
    assert (
        f"{GLAZE}:{_line(GLAZE, 'classbody')} Shelf  open  (an assignment in its class)" in shadowed
    )
    assert (
        f"src/kiln/fire.py:{_line('src/kiln/fire.py', 'module')} light  open  (an assignment at module level)"
        in shadowed
    )
    # the alias is not followed: its call is not counted as the builtin
    assert f":{_line(GLAZE, 'alias')} " not in body.split("bound to something else", 1)[0]
    assert "1 sites not decided:" in body
    assert "src/kiln/starry.py:5 peek  open  (a star import in this module may bind it)" in body
    # the project's own definition keeps its answer after the builtin's
    project = text.split("project definitions named open:\n", 1)[1]
    assert "src/kiln/store.py:7" in project
    assert result["undecided"] == 1 and result["source_uses"] == 8 and result["shadowed"] == 5


def test_dotted_forms_and_other_builtins(repo: Path) -> None:
    for name in ("builtins.open", "io.open"):
        text = context.callers(repo, name)["text"]
        assert text.startswith("builtins.open is a builtin, defined outside this project")
        assert "project definitions named" not in text
    text = context.callers(repo, "exec")["text"]
    assert "1 call, 0 other uses" in text and f"{GLAZE}:{_line(GLAZE, 'exec')} run  exec" in text
    text = context.callers(repo, "__import__")["text"]
    assert f"{GLAZE}:{_line(GLAZE, 'dunder')} run  __import__" in text


def test_nothing_found_is_not_reported_as_zero_callers(repo: Path) -> None:
    result = context.callers(repo, "eval")
    assert "no use of the builtin eval found" in result["text"]
    assert "0 callers" not in result["text"] and result["found"] is False


def test_path_and_outside(repo: Path) -> None:
    text = context.callers(repo, "open", path="src/kiln/fire.py")["text"]
    assert (
        text.splitlines()[0].endswith("in src/kiln/fire.py")
        and "0 calls" in text
        and GLAZE not in text.split("project definitions")[0]
    )
    away = context.callers(repo, "open", outside=GLAZE)["text"]
    assert away.startswith(f"(rows in {GLAZE} left out: --outside)")
    assert f"{GLAZE}:" not in away


def test_names_that_are_no_builtin_are_unchanged() -> None:
    assert fileops.builtin_name("open") == "open"
    assert fileops.builtin_name("io.open") == "open"
    assert fileops.builtin_name("builtins.getattr") == "getattr"
    assert fileops.builtin_name("os.open") == ""
    assert fileops.builtin_name("True") == ""
    assert fileops.builtin_name("kiln") == ""


def test_cli_json_rev_and_tool(tmp_path: Path) -> None:
    from ananke.plexus.mcp.tools import call_tool

    root = _make(tmp_path / "repo")
    with (root / "src/kiln/late.py").open("w", encoding="utf-8") as handle:
        handle.write("def late(p):\n    return open(p)\n")
    out = CliRunner().invoke(app, ["context", "callers", "open", "--project", str(root), "--json"])
    assert out.exit_code == 0, out.output
    data = json.loads(out.output)
    assert (
        data["builtin"] == "builtins.open" and data["source_uses"] == 9 and data["undecided"] == 1
    )
    assert "src/kiln/late.py" in data["files"] and data["project"]["resolved"] >= 0
    at = CliRunner().invoke(
        app, ["context", "callers", "open", "--project", str(root), "--rev", "HEAD"]
    )
    assert at.exit_code == 0, at.output
    assert at.output.startswith("at HEAD") and "src/kiln/late.py" not in at.output
    assert "8 calls" not in at.output and "6 calls" in at.output
    both = CliRunner().invoke(
        app, ["context", "callers", "open", "--project", str(root), "--against", "HEAD"]
    )
    assert both.exit_code == 0, both.output
    assert (
        "only in the working tree (" in both.output
        and "src/kiln/late.py:2 late  open" in both.output
    )
    tool = call_tool(root, "ananke.context.callers", {"name": "open"})
    assert "open is a Python builtin" in str(tool["details"]["text"])  # type: ignore[index]
