"""P15 A: the reading commands at another revision (``--rev REV``, ``--against B``; graph-first.md §2.1).

A scratch repository with three commits and a branch: the answer comes from the revision's tree, read from git's
object store, says which commit it was answered from on its first line, reuses the shared fragment cache for blobs
the working tree has too, and writes nothing into the work tree or the index. Neutral names only.
"""

from __future__ import annotations

import hashlib
import os
import subprocess
from pathlib import Path

import pytest
from typer.testing import CliRunner

from ananke.plexus import context, revs
from ananke.plexus.cli.app import app
from ananke.plexus.context import ContextError
from ananke.plexus.guard.shell import classify

_ENV = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid", "GIT_COMMITTER_NAME": "t",
        "GIT_COMMITTER_EMAIL": "t@example.invalid", "PATH": "/usr/bin:/bin:/usr/local/bin:/opt/homebrew/bin"}  # fmt: skip

PUMP = """LEVELS = ("low", "high")


class PumpError(Exception):
    pass


class Pump:
    def __init__(self, rate):
        self.rate = rate

    def start(self):
        if self.rate < 0:
            raise PumpError("pump_offline")
        return prime(self.rate)


def prime(rate):
    return rate * 2
"""
RUN = """from pkg.pump import Pump, PumpError, prime


def go():
    return prime(1)


def again():
    try:
        return Pump(2).start()
    except PumpError:
        return None
"""
STORE = """def save(db):
    db.execute("INSERT INTO plots (name) VALUES (?)", ("a",))
"""
TEST = """from pkg.pump import prime


def test_prime():
    assert prime(1) == 2
"""
EXTRA = """from pkg.pump import prime


def twice():
    if prime(1) == "pump_dry":
        return None
    return prime(prime(1))
"""


def _git(root: Path, *args: str) -> str:
    done = subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True, text=True,
                          env={**_ENV, "HOME": str(root)})  # fmt: skip
    return done.stdout


def _write(root: Path, files: dict[str, str]) -> None:
    for rel, text in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text, encoding="utf-8")


def make(root: Path) -> Path:
    """v1 (tag) → side (branch: adds pkg/extra.py) ; main renames prime to ready, then an uncommitted edit."""
    _write(root, {"pkg/__init__.py": "", "pkg/pump.py": PUMP, "pkg/run.py": RUN, "pkg/store.py": STORE,
                  "tests/test_pump.py": TEST})  # fmt: skip
    _git(root, "init", "-q", "-b", "main")
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "one")
    _git(root, "tag", "v1")
    _git(root, "checkout", "-q", "-b", "side")
    _write(root, {"pkg/extra.py": EXTRA})
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "two")
    _git(root, "checkout", "-q", "main")
    renamed = {rel: (root / rel).read_text().replace("prime", "ready") for rel in
               ("pkg/pump.py", "pkg/run.py", "tests/test_pump.py")}  # fmt: skip
    renamed["pkg/pump.py"] = (
        renamed["pkg/pump.py"].replace('"high"', '"top"').replace("self.rate", "self.speed")
    )
    renamed["pkg/run.py"] = renamed["pkg/run.py"].replace("except PumpError", "except KeyError")
    renamed["pkg/store.py"] = STORE.replace("plots", "beds")
    _write(root, renamed)
    _git(root, "commit", "-q", "-am", "three")
    (root / "pkg/run.py").write_text(
        renamed["pkg/run.py"] + "\n# an edit not committed\n", encoding="utf-8"
    )
    return root


@pytest.fixture(autouse=True)
def scratch_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / "home").mkdir()
    monkeypatch.setenv("HOME", str(tmp_path / "home"))


@pytest.fixture(scope="module")
def repo(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return make(tmp_path_factory.mktemp("rev") / "repo")


def cli(repo: Path, *args: str) -> tuple[int, str]:
    result = CliRunner().invoke(app, ["context", *args, "--project", str(repo)])
    return result.exit_code, result.output


def short(repo: Path, rev: str) -> str:
    return _git(repo, "rev-parse", rev).strip()[:12]


# every reading command at a revision, first line naming the commit


@pytest.mark.parametrize(
    ("args", "wanted"),
    [
        (["callers", "prime"], "pkg/extra.py"),
        (["literal", "pump_dry"], "pkg/extra.py"),
        (["constant", "LEVELS"], "high"),
        (["table", "plots"], "pkg/store.py"),
        (["attribute", "rate", "--class", "Pump"], "default: Pump.rate = rate"),
        (["handlers", "PumpError"], "pkg/run.py"),
        (["tests", "prime"], "test_prime"),
    ],
)
def test_each_command_answers_from_the_revision(repo: Path, args: list[str], wanted: str) -> None:
    code, out = cli(repo, *args, "--rev", "side")
    assert code == 0, out
    first = out.splitlines()[0]
    assert first.startswith(f"at side ({short(repo, 'side')})"), first
    assert "not the working tree" in first
    assert wanted in out
    # the working tree has none of it: prime was renamed, the table and the member changed
    here_code, here = cli(repo, *args)
    assert wanted not in here or here_code != 0


def test_outline_and_symbol_say_the_commit_on_their_first_line(repo: Path) -> None:
    code, out = cli(repo, "outline", "pkg/pump.py", "--rev", "v1")
    assert code == 0 and out.splitlines()[0].startswith(f"pkg/pump.py at v1 ({short(repo, 'v1')})")
    code, out = cli(repo, "symbol", "prime", "--rev", "v1")
    assert code == 0 and f"(at v1, {short(repo, 'v1')})" in out.splitlines()[0]


def test_nothing_found_names_what_was_looked_at_and_the_revision(repo: Path) -> None:
    code, out = cli(repo, "literal", "no_such_reason", "--rev", "side")
    assert code == 1
    assert out.splitlines()[0].startswith("at side (")
    assert "looked at" in out or "no code" in out
    with pytest.raises(ContextError) as caught:
        revs.at(repo, "v1", lambda: context.callers(repo, "ready"))
    assert caught.value.code == "NOT_FOUND"
    assert f"at v1 ({short(repo, 'v1')})" in caught.value.message


def test_the_working_tree_is_answered_without_the_revision_line(repo: Path) -> None:
    code, out = cli(repo, "callers", "ready")
    assert code == 0 and not out.startswith("at ")


# refusals


@pytest.mark.parametrize(
    "rev", ["-p", "--output=x", "HEAD..main", "HEAD:pkg/pump.py", "a b", "", "~1", "x" * 500]
)
def test_a_rev_that_is_not_a_plain_commit_ish_is_refused_without_echo(repo: Path, rev: str) -> None:
    with pytest.raises(ContextError) as caught:
        revs.at(repo, rev, lambda: context.callers(repo, "ready"))
    assert caught.value.code == "INVALID_REQUEST"
    assert len(caught.value.message) < 200
    if len(rev) > 3:
        assert rev not in caught.value.message


def test_an_unknown_rev_is_refused_and_echoed_only_in_part(repo: Path) -> None:
    long_name = "no-such-branch-" + "y" * 100
    for rev in ("no-such-branch", "deadbeef", long_name):
        with pytest.raises(ContextError) as caught:
            revs.at(repo, rev, lambda: context.callers(repo, "ready"))
        assert caught.value.code == "NOT_FOUND"
        assert "unknown or ambiguous" in caught.value.message
        assert long_name not in caught.value.message
    code, out = cli(repo, "callers", "prime", "--rev", "-p")
    assert code == 2 and "plain commit-ish" in out


# nothing is written


def _snapshot(root: Path) -> tuple[str, bytes, str]:
    listing = []
    for folder, dirs, files in os.walk(root):
        dirs[:] = [d for d in dirs if d != ".git"]
        for name in sorted(files):
            path = Path(folder, name)
            data = path.read_bytes()
            listing.append(f"{path.relative_to(root)}:{hashlib.sha256(data).hexdigest()}")
    status = _git(root, "status", "--porcelain", "--ignored", "--untracked-files=all")
    return status, (root / ".git" / "index").read_bytes(), "\n".join(sorted(listing))


def test_rev_answers_write_nothing_into_the_work_tree_or_the_index(tmp_path: Path) -> None:
    root = make(tmp_path / "w")
    before = _snapshot(root)
    for args in (
        ["callers", "prime"], ["literal", "pump_dry"], ["constant", "LEVELS"], ["table", "plots"],
        ["attribute", "rate"], ["handlers", "PumpError"], ["tests", "prime"], ["outline", "pkg/pump.py"],
        ["symbol", "prime"],
    ):  # fmt: skip
        cli(root, *args, "--rev", "side")
    cli(root, "callers", "prime", "--rev", "side", "--against", "v1")
    assert _snapshot(root) == before


def test_blobs_the_working_tree_has_are_not_parsed_again(tmp_path: Path) -> None:
    root = make(tmp_path / "c")
    _git(root, "checkout", "-q", "--", "pkg/run.py")
    context.fresh_graph(root)  # the working tree's build fills the shared cache
    tree = revs.Tree(root, "HEAD")
    tree.graph()
    assert tree.parsed == 0
    other = revs.Tree(root, "side")
    other.graph()
    assert 0 < other.parsed < len(other.python_files())


# two revisions


def test_callers_against_another_revision_splits_the_rows(repo: Path) -> None:
    code, out = cli(repo, "callers", "prime", "--rev", "side", "--against", "v1")
    assert code == 0, out
    a, b = short(repo, "side"), short(repo, "v1")
    assert out.splitlines()[0].startswith(f"callers prime at side ({a}) against v1 ({b})")
    only_a = out.split("only at side")[1].split("only at v1")[0]
    assert "pkg/extra.py" in only_a and "twice" in only_a
    both = out.split("in both")[1]
    assert "pkg/run.py" in both and "go" in both


def test_symbol_and_outline_against_another_revision(repo: Path) -> None:
    code, out = cli(repo, "symbol", "Pump.start", "--rev", "v1", "--against", "main")
    assert code == 0, out
    assert "differs" in out and "+        return prime(self.rate)" in out
    code, out = cli(repo, "outline", "pkg/run.py", "--rev", "v1", "--against", "side")
    assert code == 0 and "only at v1 (0)" in out and "in both" in out
    code, out = cli(repo, "outline", "pkg/extra.py", "--rev", "side", "--against", "v1")
    assert code == 0 and "isn't a file at v1" in out and "function twice" in out


def test_against_without_rev_compares_the_working_tree(repo: Path) -> None:
    code, out = cli(repo, "callers", "ready", "--against", "v1")
    assert code == 0, out
    assert out.splitlines()[0].startswith("callers ready in the working tree against v1 (")
    assert "only in the working tree" in out


def test_against_is_refused_on_other_commands(repo: Path) -> None:
    code, _out = cli(repo, "literal", "pump_dry", "--rev", "side", "--against", "v1")
    assert code == 2


# the tool server and the guard


def test_tool_surface_takes_rev_and_against(repo: Path) -> None:
    from ananke.plexus.mcp.jsonrpc import TOOL_SPECS
    from ananke.plexus.mcp.tools import call_tool

    for tool in ("outline", "symbol", "callers", "literal", "constant", "table", "attribute", "handlers",
                 "tests"):  # fmt: skip
        props = TOOL_SPECS[f"ananke.context.{tool}"][1]["properties"]
        assert "rev" in props, tool
    for tool in ("outline", "symbol", "callers"):
        assert "against" in TOOL_SPECS[f"ananke.context.{tool}"][1]["properties"]
    assert "path" in TOOL_SPECS["ananke.context.tests"][1]["properties"]
    out = call_tool(repo, "ananke.context.callers", {"name": "prime", "rev": "side"})
    assert out["ok"] is True
    assert str(out["details"]["text"]).startswith("at side (")  # type: ignore[index]
    both = call_tool(
        repo, "ananke.context.callers", {"name": "prime", "rev": "side", "against": "v1"}
    )
    assert "only at side" in str(both["details"]["text"])  # type: ignore[index]
    bad = call_tool(repo, "ananke.context.literal", {"text": "pump_dry", "rev": "--output=x"})
    assert bad["ok"] is False and bad["details"]["code"] == "INVALID_REQUEST"  # type: ignore[index]
    narrowed = call_tool(repo, "ananke.context.tests", {"target": "ready", "path": "pkg/pump.py"})
    assert narrowed["ok"] is True


def test_the_guard_counts_rev_and_against_as_graph_calls_and_marks_nothing() -> None:
    for command in (
        "ananke context callers prime --rev main --against side",
        "ananke context literal pump_dry --rev=side",
        "ananke context outline src/big.py --against main",
        "ananke context outline src/big.py --rev main --against side",
    ):
        found = classify(command)
        assert found.action == "graph", command
        assert found.path != "src/big.py", command
