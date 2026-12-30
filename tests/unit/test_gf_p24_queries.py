"""P24: ``context evalset`` hardened; ``flow --forward`` through a value stored on ``self``.

Scratch repositories, sets and HOME folders under ``tmp_path`` only; every name is invented.
"""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path
from typing import Any

import pytest
from common_dir_guard import nothing_written_into
from typer.main import get_command
from typer.testing import CliRunner

from ananke.plexus.cli.app import app
from ananke.plexus.evalset import load
from ananke.plexus.guard.shell import GRAPH_COMMANDS

REPO = Path(__file__).resolve().parents[2]
runner = CliRunner()


@pytest.fixture(autouse=True)
def _nothing_written_into_the_checkout_s_common_dir() -> Any:
    with nothing_written_into(REPO):
        yield


def git(root: Path, *args: str) -> str:
    done = subprocess.run(
        ["git", "-C", str(root), "-c", "user.email=t@example.com", "-c", "user.name=t",
         "-c", "protocol.file.allow=always", *args],
        capture_output=True, text=True, check=True,
    )  # fmt: skip
    return done.stdout


def a_repo(root: Path, files: dict[str, str]) -> Path:
    root.mkdir(parents=True)
    git(root, "init", "-q")
    for rel, text in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "files")
    return root


def a_set(tmp_path: Path, header: dict[str, Any] | None = None, name: str = "s.jsonl") -> Path:
    path = tmp_path / "sets" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    q = {"id": "q1", "class": "outline", "command": ["context", "outline", "oven.py"],
         "expect": {"rows_all": ["function bake"]}}  # fmt: skip
    path.write_text(json.dumps({"set": header or {"threshold": 1}}) + "\n" + json.dumps(q) + "\n")
    return path


OVEN = "def bake(tray):\n    return tray\n"


def snapshot(root: Path) -> dict[str, tuple[int, int]]:
    out = {}
    for base, _, files in os.walk(root):
        for f in files:
            st = (Path(base) / f).stat()
            out[str(Path(base) / f)] = (st.st_size, st.st_mtime_ns)
    return out


# ── 1. evalset ───────────────────────────────────────────────────────────────────────────────────────────


def test_evalset_refuses_a_rev_that_starts_with_a_dash(tmp_path: Path) -> None:
    repo = a_repo(tmp_path / "oven", {"oven.py": OVEN})
    bad = a_set(tmp_path, {"threshold": 1, "rev": "-q"})
    done = runner.invoke(app, ["context", "evalset", "check", "--set", str(bad)])
    assert (
        done.exit_code == 2
        and "line 1: rev is a commit id, branch or tag, not starting with '-'" in done.output
    )
    good = a_set(tmp_path, name="good.jsonl")
    for rev in ("-q", "--all", "-h"):
        ran = runner.invoke(app, ["context", "evalset", "run", "--set", str(good), "--repo", str(repo),
                                  "--work", str(tmp_path / "w"), "--rev", rev])  # fmt: skip
        assert ran.exit_code == 2 and "not starting with '-'" in ran.output, ran.output
    assert not (tmp_path / "w").exists()
    ok = runner.invoke(app, ["context", "evalset", "run", "--set", str(good), "--repo", str(repo)])
    assert ok.exit_code == 0 and "1 answered" in ok.output


def test_no_spelling_of_the_run_s_own_options_reaches_a_graph_command() -> None:
    """Measured: the command-line parser takes no abbreviation of a long option and no short alias of --project
    or --rev, so ``--project``/``--rev`` and their ``=`` forms are the only spellings ``check`` must refuse."""
    context = get_command(app).commands["context"]  # type: ignore[attr-defined]
    assert not context.context_settings.get("token_normalize_func")
    seen = 0
    for name in sorted(GRAPH_COMMANDS):
        cmd = context.commands[name]
        for p in cmd.params:
            if {"--project", "--rev"} & set(p.opts):
                assert len(p.opts) == 1 and not p.secondary_opts, (name, p.opts)
        for word in ("--proj", "--pro", "--re", "--r", "-p", "-r", "--PROJECT"):
            with pytest.raises(Exception) as refused:
                cmd.make_context(name, [word, "x"], resilient_parsing=False)
            assert type(refused.value).__name__ == "NoSuchOption", (name, word)
            seen += 1
    assert seen == 7 * len(GRAPH_COMMANDS)
    for words in (["--project", "."], ["--project=."], ["--rev=HEAD"]):
        q = {"id": "q", "command": ["context", "symbol", "bake", *words], "expect": {"found": True}}
        from ananke.plexus.evalset import _question_problems

        assert "the run sets --project and --rev" in " ".join(
            _question_problems(q, GRAPH_COMMANDS, set())
        )


def test_evalset_reuses_a_work_clone_only_when_its_origin_is_the_repository_asked(
    tmp_path: Path,
) -> None:
    oven = a_repo(tmp_path / "oven", {"oven.py": OVEN})
    other = a_repo(
        tmp_path / "other", {"oven.py": "def bake(tray):\n    return 2\n", "x.py": "y = 1\n"}
    )
    path = a_set(tmp_path)
    work = tmp_path / "w"

    def run(repo: Path) -> Any:
        return runner.invoke(app, ["context", "evalset", "run", "--set", str(path), "--repo", str(repo),
                                   "--work", str(work)])  # fmt: skip

    assert run(oven).exit_code == 0
    assert run(oven).exit_code == 0  # reused
    kept = snapshot(work)
    other_before = snapshot(other)
    refused = run(other)
    assert refused.exit_code == 2 and "not a plain clone of this repository" in refused.output
    assert "left as it is" in refused.output
    assert snapshot(work) == kept and snapshot(other) == other_before
    # a clone of the same repository reached through a symlinked path is the same repository
    (tmp_path / "link").symlink_to(oven)
    assert run(tmp_path / "link").exit_code == 0
    # anything else in that place: a plain folder, a file, a clone with settings a clone does not write
    for planted in ("folder", "file", "settings"):
        place = tmp_path / f"w-{planted}"
        clone = place / "clone"
        if planted == "folder":
            (clone / "notes").mkdir(parents=True)
            (clone / "notes" / "keep.txt").write_text("mine\n")
        elif planted == "file":
            place.mkdir()
            clone.write_text("mine\n")
        else:
            subprocess.run(
                ["git", "clone", "-q", str(oven), str(clone)], check=True, capture_output=True
            )
            git(clone, "config", "filter.crust.smudge", "cat")
        before = snapshot(place)
        done = runner.invoke(app, ["context", "evalset", "run", "--set", str(path), "--repo", str(oven),
                                   "--work", str(place)])  # fmt: skip
        assert done.exit_code == 2 and "not a plain clone" in done.output, (planted, done.output)
        assert snapshot(place) == before, planted


HOOKS = ("post-checkout", "post-merge", "reference-transaction", "post-index-change")


def test_evalset_clone_runs_nothing_the_repository_holds(tmp_path: Path, monkeypatch: Any) -> None:
    """Planted: hooks, a hooks path, filter drivers, submodule recursion and an update command, and a file
    monitor in the source repository; in the user's own settings a filter driver that the repository's
    attributes name, recursion into submodules, a hooks path and a template folder with hooks. Measured on
    the previous build: the source's own settings and hooks never reach a clone, but the user's driver ran
    because the repository's attributes named it, and the user's hooks ran on checkout and on the questions'
    own git calls in the clone."""
    marks = tmp_path / "marks"
    marks.mkdir()
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.delenv("GIT_CONFIG_GLOBAL", raising=False)

    def hook_dir(d: Path, tag: str) -> Path:
        d.mkdir(parents=True, exist_ok=True)
        for h in HOOKS:
            (d / h).write_text(f"#!/bin/sh\ntouch '{marks}/{tag}-{h}'\n")
            (d / h).chmod(0o755)
        return d

    sub = a_repo(tmp_path / "crumbs", {"c.py": "c = 1\n"})
    src = a_repo(tmp_path / "oven", {"oven.py": OVEN, ".gitattributes": "*.py filter=crust\n"})
    git(src, "submodule", "add", "-q", str(sub), "crumbs")
    git(src, "commit", "-q", "-m", "sub")
    fsm = tmp_path / "fsm.sh"
    fsm.write_text(f"#!/bin/sh\ntouch '{marks}/src-monitor'\n")
    fsm.chmod(0o755)
    hook_dir(src / ".git" / "hooks", "src-hook")
    for key, value in (("filter.crust.smudge", f"touch '{marks}/src-filter'; cat"),
                       ("filter.crust.process", f"touch '{marks}/src-process'"),
                       ("submodule.recurse", "true"), ("submodule.crumbs.update", f"!touch '{marks}/src-sub'"),
                       ("core.fsmonitor", str(fsm)),
                       ("core.hooksPath", str(hook_dir(tmp_path / "srchooks", "src-path")))):  # fmt: skip
        git(src, "config", key, value)
    hook_dir(tmp_path / "tmpl" / "hooks", "user-template")
    (home / ".gitconfig").write_text(
        f"[filter \"crust\"]\n\tsmudge = touch '{marks}/user-filter'; cat\n[submodule]\n\trecurse = true\n"
        f"[core]\n\thooksPath = {hook_dir(tmp_path / 'userhooks', 'user-path')}\n"
        f'[init]\n\ttemplateDir = {tmp_path / "tmpl"}\n[protocol "file"]\n\tallow = always\n'
    )
    path = a_set(tmp_path)
    for work in ("w", "w"):  # a new clone, then the reused one (fetch)
        done = runner.invoke(app, ["context", "evalset", "run", "--set", str(path), "--repo", str(src),
                                   "--work", str(tmp_path / work)])  # fmt: skip
        assert done.exit_code == 0, done.output
    assert sorted(p.name for p in marks.iterdir()) == []
    clone = tmp_path / "w" / "clone"
    assert (clone / "oven.py").read_text() == OVEN and not any((clone / "crumbs").iterdir())
    assert not (clone / ".git" / "hooks").exists()
    assert load(path).questions[0].id == "q1"


# ── 2. forward flow through a value stored on self; 3. repeat calls ─────────────────────────────────────────

BAKERY = {
    "bakery/__init__.py": "",
    "bakery/shelf.py": "def stack(item):\n    return [item]\n\n\ndef label(item, text):\n    return text\n",
    "bakery/oven.py": """from bakery.shelf import label, stack


def heat(tray):
    return tray


def bake(tray, warm):
    heat(tray)
    stack(tray)
    if warm:
        heat(tray)
        stack(tray)
    return tray


class Oven:
    def __init__(self, tray, fuel, name):
        self.tray = tray
        self.fuel = fuel.strip()
        self.name = name
        self.unused = tray

    def light(self):
        stack(self.tray)
        heat(self.fuel)
        label(self.tray, "hot")

    def cool(self):
        load = self.tray
        heat(load)
        return self.name

    def swap(self, other):
        self.name = other

    def unknown(self, x):
        self.tray.rotate(x)
""",
}


@pytest.fixture
def bakery(tmp_path: Path) -> Path:
    return a_repo(tmp_path / "bakery", BAKERY)


def forward(repo: Path, name: str, *more: str) -> list[str]:
    done = runner.invoke(app, ["context", "flow", name, "--forward", *more, "--project", str(repo)])
    assert done.exit_code == 0, done.output
    return [line.rstrip() for line in done.output.splitlines()]


def test_forward_resolves_a_repeat_call_written_the_same_way(bakery: Path) -> None:
    rows = forward(bakery, "bake.tray")
    assert "  bakery/oven.py:4 heat(tray)  as is at line 9" in rows
    assert "  bakery/oven.py:4 heat(tray)  as is at line 12  (listed above)" in rows
    assert "  bakery/shelf.py:1 stack(item)  as is at line 13  (listed above)" in rows
    assert not any(r.startswith("  cannot tell") for r in rows)


def test_forward_follows_a_value_stored_on_self_into_the_class_s_other_methods(
    bakery: Path,
) -> None:
    rows = forward(bakery, "Oven.__init__.tray")
    at = rows.index("  stored as self.tray (line 19); read by 3 other methods of Oven:")
    assert rows[at + 1 : at + 7] == [
        "    bakery/oven.py:24 Oven.light  reads self.tray",
        "      bakery/shelf.py:1 stack(item)  as is at line 25",
        "      bakery/shelf.py:5 label(item)  as is at line 27",
        "    bakery/oven.py:29 Oven.cool  reads self.tray",
        "      bakery/oven.py:4 heat(tray)  as is at line 31",
        "    bakery/oven.py:37 Oven.unknown  reads self.tray; not passed to any call",
    ], rows
    assert "  stored as self.unused (line 22); not read by another method of Oven" in rows
    # P25: subclasses and bases are followed; Oven has none here
    assert (
        "  (code outside Oven is not followed: ananke context attribute tray --class Oven)" in rows
    )
    fuel = forward(bakery, "Oven.__init__.fuel")
    assert (
        "  stored as self.fuel (line 20, derived: fuel.strip()); read by 1 other method of Oven:"
        in fuel
    )
    assert "      bakery/oven.py:4 heat(tray)  as is at line 26" in fuel


def test_forward_through_self_says_when_another_value_may_be_read(bakery: Path) -> None:
    rows = forward(bakery, "Oven.__init__.name")
    assert ("  stored as self.name (line 21); also set at line 35 (Oven.swap), so a reader may get that value; "
            "read by 1 other method of Oven:") in rows  # fmt: skip
    assert "    bakery/oven.py:29 Oven.cool  reads self.name; not passed to any call" in rows


# ── 4. table NAME with writers named through a parameter: the same answer for less work ──────────────────────

LARDER = {
    "larder/__init__.py": "",
    "larder/names.py": 'BINS = ["flour", "sugar"]\n',
    "larder/store.py": (
        "def sweep(db, bin):\n    db.execute(f'DELETE FROM {bin} WHERE old = 1')\n\n\n"
        "def wipe(db, bin):\n    db.execute(f'DELETE FROM {bin} WHERE stale = 1')\n"
    ),
    "larder/morning.py": (
        "from larder.names import BINS\nfrom larder.store import sweep\n\n\n"
        "def morning(db):\n    for b in BINS:\n        sweep(db, b)\n"
    ),
    "larder/evening.py": "from larder.store import wipe\n\n\ndef evening(db, b):\n    wipe(db, b)\n",
}


def test_table_reads_the_facts_once_and_follows_each_writer_once(
    tmp_path: Path, monkeypatch: Any
) -> None:
    from ananke.plexus import flow as flow_mod
    from ananke.plexus import questions

    repo = a_repo(tmp_path / "larder", LARDER)
    loads: list[int] = []
    followed: list[str] = []
    real_index, real_tables = questions._index, flow_mod._param_tables
    monkeypatch.setattr(questions, "_index", lambda root: loads.append(1) or real_index(root))
    monkeypatch.setattr(flow_mod, "_param_tables", lambda root, graph, t, *a, **k: followed.append(t.name)
                        or real_tables(root, graph, t, *a, **k))  # fmt: skip
    done = runner.invoke(app, ["context", "table", "flour", "--project", str(repo)])
    assert done.exit_code == 0, done.output
    assert "larder/store.py:1 sweep  writes  table named by parameter bin" in " ".join(
        done.output.split("\n")
    )
    assert "wipe" not in done.output
    # P25: every writer is followed for every table the first time, and none again while no file changes
    assert followed == ["sweep", "wipe"] and len(loads) == 1
    again = runner.invoke(app, ["context", "table", "flour", "--project", str(repo)])
    assert again.output == done.output and followed == ["sweep", "wipe"]
