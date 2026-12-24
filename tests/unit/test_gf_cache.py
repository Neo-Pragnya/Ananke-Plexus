"""The shared, content-keyed graph cache (docs/reference/graph-first.md §1.1).

Per-file fragments live once per repository in ``<common git dir>/ananke/cache/v1/`` and every worktree joins them
into the graph ``build_graph`` gives. These tests use scratch repositories under ``tmp_path`` only.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import textwrap
from pathlib import Path
from typing import Any

import pytest
from common_dir_guard import nothing_written_into
from typer.testing import CliRunner

from ananke.plexus.cli.app import app
from ananke.plexus.graph import fragments
from ananke.plexus.graph.models import GraphSnapshot
from ananke.plexus.graph.service import build_graph

REPO = Path(__file__).resolve().parents[2]
runner = CliRunner()

NOTEBOOK = {
    "nbformat": 4,
    "metadata": {"kernelspec": {"language": "python"}},
    "cells": [
        {"cell_type": "markdown", "source": ["# notes"]},
        {
            "cell_type": "code",
            "source": [
                "import pandas as pd\n",
                "from shop.cart import total\n",
                "df = pd.read_csv('data/in.csv')\n",
            ],
        },
        {
            "cell_type": "code",
            "source": ["def helper():\n", "    return total([])\n", "%time helper()\n"],
        },
        {
            "cell_type": "code",
            "source": ["%%writefile gen/made.py\n", "def made():\n", "    return 1\n"],
        },
        {"cell_type": "code", "source": ["helper()\n", "df.to_parquet('data/out.parquet')\n"]},
    ],
}

FILES: dict[str, str] = {
    "pyproject.toml": "[project]\nname = 'shop'\n",
    "shop/__init__.py": "from .cart import total as total\nfrom .util import *\n",
    "shop/cart.py": textwrap.dedent(
        '''
        """Cart maths."""
        import json
        import shop.util
        from shop import util as u
        from .base import Base, Mixin

        class Cart(Base, Mixin):
            """A cart."""

            def add(self, item):
                self.check(item)
                shop.util.clean(item)
                u.clean(item)
                return self.add(item)

            def check(self, item):
                return json.dumps(item)

        class Cart(Base):
            def only_second(self):
                return self.only_second()

        def total(items):
            open("data/prices.csv").read()
            return sum(items) + helper()

        def total(items):
            return len(items)

        def helper():
            try:
                from .util import clean
            except ImportError:
                clean = None
            return clean

        print(total([]))
        '''
    ),
    "shop/base.py": "class Base:\n    def check(self, x):\n        return x\n\nclass Mixin: ...\n",
    "shop/util.py": "def clean(x):\n    return x\n\ndef _hidden(): ...\n",
    "shop/sub/__init__.py": "",
    "shop/sub/deep.py": "from ..cart import Cart\nfrom ... import nothing\n\ndef go():\n    return Cart().add(1)\n",
    "backend/app/__init__.py": "",
    "backend/app/db.py": "def get(): ...\n",
    "backend/app/main.py": "from app.db import get\nimport app.db as database\n\ndef run():\n    get()\n    return database.get()\n",
    "scripts/run.py": "import shop.cart\nfrom shop.cart import Cart\n\ndef main():\n    shop.cart.total([])\n    Cart.add(None, 1)\n",
    "scripts/logging.py": "import logging\n\ndef log():\n    logging.info('x')\n",
    "broken.py": "def oops(:\n",
    "deep.py": "x = " + "(" * 300 + "1" + ")" * 300 + "\n",
    "crlf.py": "def a():\r\n    return b()\r\n\r\ndef b():\r\n    return 1\r\n",
    "data/in.csv": "a,b\n1,2\n",
    "data/prices.csv": "p\n1\n",
    "notes/analysis.ipynb": json.dumps(NOTEBOOK),
    "notes/broken.ipynb": "{not json",
    "web/tsconfig.json": '{"compilerOptions": {"baseUrl": ".", "paths": {"@lib/*": ["lib/*"]}}}',
    "web/lib/api.ts": "export class Api {\n  send(x: number) { return x }\n}\nexport function make() { return new Api() }\n",
    "web/lib/index.ts": "export * from './api'\nexport { make as build } from './api'\n",
    "web/app.tsx": "import { build, Api } from '@lib/index'\nimport React from 'react'\n\n"
    "class Page extends Api {\n  api: Api\n  run() { this.send(1); this.api.send(2); return build() }\n}\n"
    "export default function main() { return new Page().run() }\n",
    "web/old.js": "const { make } = require('./lib/api')\nfunction start() { make() }\nmodule.exports = { start }\n",
    "web/types.d.ts": "declare const x: number\n",
    "web/bundle.min.js": "function a(){}\n",
    "Cargo.toml": '[package]\nname = "core-lib"\n',
    "src/lib.rs": "mod parse;\nuse crate::parse::read;\n\n/// Entry.\npub fn run() { read(); helper(); }\nfn helper() {}\n"
    "pub struct Engine;\nimpl Engine {\n    pub fn start(&self) { self.stop(); }\n    pub fn stop(&self) {}\n}\n"
    "#[cfg(test)]\nmod tests {\n    #[test]\n    fn parses() { super::run(); }\n}\n",
    "src/parse.rs": "pub fn read() { crate::run(); }\npub trait Reader {}\nimpl Reader for crate::Engine {}\n",
}


@pytest.fixture(autouse=True)
def _nothing_written_into_the_checkout_s_common_dir() -> Any:
    """Every test here works in tmp_path: none may add anything under the real repository's shared folder."""
    with nothing_written_into(REPO):
        yield


def test_the_checkout_s_common_dir_guard_sees_a_new_entry(tmp_path: Path) -> None:
    """The guard above is live: a build without ``cache_dir`` in this process is caught (shown on a scratch repo)."""
    repo = make_repo(tmp_path / "repo", {"a.py": "X = 1\n"})
    with (
        pytest.raises(AssertionError, match="wrote into the checkout's common git dir"),
        nothing_written_into(repo),
    ):
        fragments.build(repo)
    assert (repo / ".git" / "ananke" / "cache").is_dir()


def test_the_guard_does_not_blame_another_process(tmp_path: Path) -> None:
    """Fragments another worktree's ``ananke`` adds to the shared folder while a test runs are not the test's."""
    repo = make_repo(tmp_path / "repo", {"a.py": "X = 1\n"})
    other = repo / ".git" / "ananke" / "cache" / "v1" / "files" / "aa" / "other.json"
    code = f"import pathlib; p = pathlib.Path({str(other)!r}); p.parent.mkdir(parents=True); p.write_text('{{}}')"
    with nothing_written_into(repo):
        subprocess.run([sys.executable, "-c", code], check=True)
    assert other.is_file()


def git(root: Path, *args: str) -> str:
    done = subprocess.run(
        ["git", "-C", str(root), *args], capture_output=True, text=True, check=True
    )
    return done.stdout


def write(root: Path, files: dict[str, str]) -> None:
    for rel, text in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text.encode("utf-8"))


def make_repo(root: Path, files: dict[str, str] | None = None) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    write(root, FILES if files is None else files)
    git(root, "init", "-q", "-b", "main")
    git(root, "config", "user.email", "t@example.com")
    git(root, "config", "user.name", "t")
    git(root, "config", "core.autocrlf", "false")
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "init")
    return root


def dump(snapshot: GraphSnapshot) -> dict[str, Any]:
    data = snapshot.model_dump(mode="json")
    data.pop("snapshot_id")
    return data


def assert_same_graph(expected: GraphSnapshot, got: GraphSnapshot) -> None:
    """Same nodes and edges, in the same order, field for field (only the build time may differ)."""
    want, have = dump(expected), dump(got)
    assert len(have["nodes"]) == len(want["nodes"])
    assert len(have["edges"]) == len(want["edges"])
    for a, b in zip(want["nodes"], have["nodes"], strict=True):
        assert a == b
    for a, b in zip(want["edges"], have["edges"], strict=True):
        assert a == b
    assert want == have


def cache_root(repo: Path) -> Path:
    return repo / ".git" / "ananke" / "cache" / "v1"


def fragment_files(repo: Path) -> list[Path]:
    return sorted((cache_root(repo) / "files").glob("*/*.json"))


def drop_packs(repo: Path) -> None:
    """Packs serve fragments before their files are opened; tests of the files themselves remove them."""
    shutil.rmtree(cache_root(repo) / "packs", ignore_errors=True)


# ── golden equality ─────────────────────────────────────────────────────────────────────────────


def test_the_graph_through_fragments_equals_build_graph(tmp_path: Path) -> None:
    repo = make_repo(tmp_path / "repo")
    expected = build_graph(repo)
    got, stats = fragments.build(repo)
    assert stats.mode == "shared", stats.reason
    assert stats.parsed > 20 and stats.loaded == 0
    assert_same_graph(expected, got)
    again, stats2 = fragments.build(repo)  # every fragment now comes from the cache
    assert stats2.parsed == 0 and stats2.loaded == stats.parsed
    assert_same_graph(expected, again)


@pytest.mark.parametrize(
    "fixture", ["graph_first/project", "graph_first_misses/project", "repo-mapping/shop"]
)
def test_golden_on_the_repository_fixtures(tmp_path: Path, fixture: str) -> None:
    repo = tmp_path / "repo"
    shutil.copytree(REPO / "tests" / "fixtures" / fixture, repo)
    make_repo(repo, {})
    expected = build_graph(repo)
    got, stats = fragments.build(repo)
    assert stats.mode == "shared"
    assert_same_graph(expected, got)
    assert_same_graph(expected, fragments.build(repo)[0])


def test_golden_on_ananke_itself(tmp_path: Path) -> None:
    """Ananke's own tracked files, copied into a scratch repository (nothing is built inside the checkout)."""
    repo = tmp_path / "ananke"
    listed = subprocess.run(
        ["git", "-C", str(REPO), "ls-files", "-z"], capture_output=True, check=True
    ).stdout.split(b"\0")
    for raw in listed:
        rel = os.fsdecode(raw)
        source = REPO / rel
        if rel and source.is_file() and not source.is_symlink():
            (repo / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, repo / rel)
    make_repo(repo, {})
    expected = build_graph(repo)
    got, stats = fragments.build(repo)
    assert stats.mode == "shared", stats.reason
    assert stats.parsed > 500
    assert_same_graph(expected, got)
    again, stats2 = fragments.build(repo)
    assert stats2.parsed == 0 and stats2.packed == stats2.files
    assert_same_graph(expected, again)


def test_golden_with_uncommitted_untracked_and_ignored_files(tmp_path: Path) -> None:
    repo = make_repo(tmp_path / "repo")
    fragments.build(repo)
    write(repo, {".gitignore": "ignored/\n", "ignored/skip.py": "def hidden(): ...\n"})
    write(repo, {"shop/util.py": "def clean(x):\n    return _hidden()\n\ndef _hidden(): ...\n"})
    write(repo, {"shop/new.py": "from shop.util import clean\n\ndef fresh():\n    clean(1)\n"})
    git(repo, "add", "shop/new.py")
    write(repo, {"shop/new.py": "from shop.util import clean\n\ndef fresher():\n    clean(2)\n"})
    (repo / "web" / "old.js").unlink()
    got, stats = fragments.build(repo)
    assert stats.parsed == 3  # .gitignore isn't source; util, new (as it is now), ignored/skip
    assert_same_graph(build_graph(repo), got)


def test_golden_for_a_project_in_a_subfolder_of_the_repository(tmp_path: Path) -> None:
    repo = make_repo(tmp_path / "repo")
    project = repo / "shop"
    got, stats = fragments.build(project)
    assert stats.mode == "shared"
    assert_same_graph(build_graph(project), got)
    assert (repo / ".git" / "ananke" / "cache" / "v1").is_dir()


# ── sharing across worktrees ────────────────────────────────────────────────────────────────────


def test_a_second_worktree_parses_only_its_changed_files(tmp_path: Path) -> None:
    repo = make_repo(tmp_path / "repo")
    _, first = fragments.build(repo)
    other = tmp_path / "other"
    git(repo, "worktree", "add", "-q", str(other), "-b", "feature")
    write(other, {"shop/util.py": "def clean(x):\n    return x * 2\n"})  # one edit
    write(other, {"shop/extra.py": "def extra(): ...\n"})  # one new file
    got, stats = fragments.build(other)
    assert stats.mode == "shared"
    assert stats.parsed == 2
    assert stats.loaded == first.parsed - 1
    assert_same_graph(build_graph(other), got)
    # the shared folder is the main repository's, and the linked worktree holds no fragments of its own
    assert not (other / ".ananke" / "cache").exists()


def test_an_uncommitted_edit_changes_exactly_one_fragment_key(tmp_path: Path) -> None:
    repo = make_repo(tmp_path / "repo")
    before = fragments.worktree_keys(repo)
    assert before and all(key for key in before.values())
    path = repo / "shop" / "util.py"
    path.write_text(path.read_text() + "\n# edit\n")
    after = fragments.worktree_keys(repo)
    changed = {rel for rel in before if before[rel] != after.get(rel)}
    assert changed == {"shop/util.py"}
    assert set(after) == set(before)
    # the key of a tracked, unchanged file is its blob in the index: the same as hashing its bytes
    blob = git(repo, "rev-parse", "HEAD:shop/cart.py").strip()
    assert fragments.blob_hash((repo / "shop" / "cart.py").read_bytes()) == blob
    assert after["shop/cart.py"].startswith(blob + "-")
    path.write_text(path.read_text().replace("\n# edit\n", ""))
    assert fragments.worktree_keys(repo) == before  # reverting finds the old fragment again


def test_blob_hash_is_gits() -> None:
    assert fragments.blob_hash(b"") == "e69de29bb2d1d6434b8b29ae775ad8c2e48c5391"
    assert fragments.blob_hash(b"hello\n") == "ce013625030ba8dba906f756967f9e9ca394464a"


def test_a_changed_extractor_stamp_serves_nothing_old(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = make_repo(tmp_path / "repo")
    _, first = fragments.build(repo)
    old = set(fragment_files(repo))
    monkeypatch.setattr(fragments, "extractor_stamp", lambda: "0123456789abcdef")
    got, stats = fragments.build(repo)
    assert stats.loaded == 0 and stats.parsed == first.parsed
    assert all("-0123456789abcdef-" in p.name for p in set(fragment_files(repo)) - old)
    assert_same_graph(build_graph(repo), got)


# ── safety: links, read-only folders, many writers ──────────────────────────────────────────────


def test_a_linked_cache_folder_is_refused_and_the_build_falls_back(tmp_path: Path) -> None:
    repo = make_repo(tmp_path / "repo")
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (repo / ".git" / "ananke").symlink_to(elsewhere, target_is_directory=True)
    got, stats = fragments.build(repo)
    assert stats.mode == "fallback" and "link" in stats.reason
    assert list(elsewhere.iterdir()) == []
    assert_same_graph(build_graph(repo), got)
    assert fragments.cache_status(repo)["mode"] == "fallback"


@pytest.mark.parametrize("level", ["cache", "v1", "files", "shard"])
def test_a_link_deeper_in_the_cache_is_refused(tmp_path: Path, level: str) -> None:
    repo = make_repo(tmp_path / "repo")
    fragments.build(repo)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    base = repo / ".git" / "ananke"
    target = {
        "cache": base / "cache",
        "v1": base / "cache" / "v1",
        "files": base / "cache" / "v1" / "files",
        "shard": fragment_files(repo)[0].parent,
    }[level]
    shutil.rmtree(target)
    target.symlink_to(elsewhere, target_is_directory=True)
    (repo / "shop" / "util.py").write_text("def clean(x):\n    return 3\n")
    got, stats = fragments.build(repo)
    assert list(elsewhere.iterdir()) == []
    assert_same_graph(build_graph(repo), got)
    assert stats.mode == ("shared" if level == "shard" else "fallback")


def test_a_linked_fragment_is_never_followed(tmp_path: Path) -> None:
    repo = make_repo(tmp_path / "repo")
    fragments.build(repo)
    victim = tmp_path / "victim.json"
    victim.write_text("keep me")
    keys = fragments.worktree_keys(repo)
    path = fragments.fragment_path(cache_root(repo), keys["shop/util.py"])
    path.unlink()
    path.symlink_to(victim)
    drop_packs(repo)
    got, stats = fragments.build(repo)
    assert victim.read_text() == "keep me"
    assert stats.damaged == 1 and stats.parsed == 1
    assert not path.is_symlink()  # replaced by a real fragment, the link's target untouched
    assert_same_graph(build_graph(repo), got)


@pytest.mark.skipif(sys.platform == "win32" or os.geteuid() == 0, reason="needs POSIX permissions")
def test_a_read_only_common_folder_falls_back(tmp_path: Path) -> None:
    repo = make_repo(tmp_path / "repo")
    common = repo / ".git"
    mode = common.stat().st_mode
    common.chmod(0o555)
    try:
        got, stats = fragments.build(repo)
        assert stats.mode == "fallback"
        assert not (common / "ananke").exists()
        assert_same_graph(build_graph(repo), got)
        assert fragments.cache_status(repo)["mode"] == "fallback"
    finally:
        common.chmod(mode)


@pytest.mark.skipif(sys.platform == "win32" or os.geteuid() == 0, reason="needs POSIX permissions")
def test_a_read_only_cache_falls_back(tmp_path: Path) -> None:
    repo = make_repo(tmp_path / "repo")
    fragments.build(repo)
    files = cache_root(repo) / "files"
    files.chmod(0o555)
    try:
        (repo / "shop" / "util.py").write_text("def clean(x):\n    return 4\n")
        got, stats = fragments.build(repo)
        assert stats.mode == "fallback"
        assert_same_graph(build_graph(repo), got)
    finally:
        files.chmod(0o755)


def test_outside_git_the_build_is_todays(tmp_path: Path) -> None:
    write(tmp_path, {"a.py": "def f():\n    return g()\n\ndef g(): ...\n"})
    got, stats = fragments.build(tmp_path)
    assert stats.mode == "fallback" and "git" in stats.reason
    assert_same_graph(build_graph(tmp_path), got)
    assert fragments.cache_status(tmp_path)["mode"] == "fallback"


def test_an_unresolvable_git_dir_falls_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = make_repo(tmp_path / "repo")
    monkeypatch.setenv("GIT_DIR", str(tmp_path / "missing.git"))
    got, stats = fragments.build(repo)
    assert stats.mode == "fallback"
    monkeypatch.delenv("GIT_DIR")
    assert_same_graph(build_graph(repo), got)


_WRITER = """
import sys, time
from pathlib import Path
from ananke.plexus.graph import fragments
root, start = Path(sys.argv[1]), float(sys.argv[2])
while time.time() < start:
    time.sleep(0.001)
keys = {rel: key for rel, key in fragments.worktree_keys(root).items() if (root / rel).is_file()}
for _ in range(3):
    for rel in sorted(keys):
        blob = keys[rel].split("-")[0]
        fragment = fragments.load_or_parse(root, rel, blob)
        assert fragment.path == rel and fragment.blob == blob
print("ok")
"""


def test_two_processes_writing_the_same_keys_is_harmless(tmp_path: Path) -> None:
    repo = make_repo(tmp_path / "repo")
    script = tmp_path / "writer.py"
    script.write_text(_WRITER)
    import time

    start = str(time.time() + 1.5)
    env = {**os.environ, "PYTHONPATH": str(REPO / "src")}
    procs = [
        subprocess.Popen(
            [sys.executable, str(script), str(repo), start],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=env,
        )
        for _ in range(2)
    ]
    for proc in procs:
        out, err = proc.communicate(timeout=120)
        assert proc.returncode == 0, err.decode()
        assert out.strip() == b"ok"
    names = [p.name for p in (cache_root(repo) / "files").rglob("*")]
    assert not [n for n in names if n.endswith(".tmp")]
    got, stats = fragments.build(repo)
    assert (
        stats.parsed == 1 and stats.damaged == 0
    )  # only the file a notebook writes, which no writer had
    assert_same_graph(build_graph(repo), got)


# ── a cache is never trusted over its key ───────────────────────────────────────────────────────


def _other_files_fragment(repo: Path) -> bytes:
    keys = fragments.worktree_keys(repo)
    return fragments.fragment_path(cache_root(repo), keys["shop/base.py"]).read_bytes()


def _relabelled(repo: Path) -> bytes:
    """Another file's fragment with its recorded path changed to this one: the blob no longer matches."""
    data = json.loads(_other_files_fragment(repo))
    data["path"] = "shop/util.py"
    return json.dumps(data).encode()


def _field(name: str, value: object) -> Any:
    def make(repo: Path) -> bytes:
        keys = fragments.worktree_keys(repo)
        data = json.loads(
            fragments.fragment_path(cache_root(repo), keys["shop/util.py"]).read_bytes()
        )
        data[name] = value
        return json.dumps(data).encode()

    return make


def _bad_reference(repo: Path) -> bytes:
    keys = fragments.worktree_keys(repo)
    data = json.loads(fragments.fragment_path(cache_root(repo), keys["shop/util.py"]).read_bytes())
    data["references"].append(
        {"k": "call", "src": "function:shop/util.py:clean", "chain": [1, 2], "at": "x"}
    )
    return json.dumps(data).encode()


DAMAGE = {
    "empty": lambda repo: b"",
    "truncated": lambda repo: _other_files_fragment(repo)[:40],
    "not utf-8": lambda repo: b"\xff\xfe\x00garbage",
    "a list": lambda repo: b"[]",
    "a string": lambda repo: b'"fragment"',
    "deep nesting": lambda repo: b"[" * 100_000 + b"]" * 100_000,
    "deep object": lambda repo: b'{"a":' * 50_000 + b"1" + b"}" * 50_000,
    "other file's content": _other_files_fragment,
    "relabelled path": _relabelled,
    "wrong stamp": _field("stamp", "ffffffffffffffff"),
    "wrong blob": _field("blob", "0" * 40),
    "nodes not a list": _field("nodes", {"a": 1}),
    "node of wrong shape": _field("nodes", [{"node_id": 3}]),
    "edges of wrong shape": _field("edges", [[1, 2, 3]]),
    "references not a list": _field("references", "x"),
    "reference of wrong type": _bad_reference,
    "facts of wrong shape": _field("facts", [1]),
    "unknown format": _field("format", 99),
}


@pytest.mark.parametrize("case", sorted(DAMAGE))
def test_a_damaged_fragment_is_rebuilt_and_counted(tmp_path: Path, case: str) -> None:
    repo = make_repo(tmp_path / "repo")
    fragments.build(repo)
    keys = fragments.worktree_keys(repo)
    path = fragments.fragment_path(cache_root(repo), keys["shop/util.py"])
    path.write_bytes(DAMAGE[case](repo))
    drop_packs(repo)
    got, stats = fragments.build(repo)
    assert stats.mode == "shared"
    assert stats.damaged == 1 and stats.parsed == 1
    assert_same_graph(build_graph(repo), got)
    fragment = fragments.load_or_parse(repo, "shop/util.py", keys["shop/util.py"].split("-")[0])
    assert fragment.path == "shop/util.py"
    assert fragments.cache_status(repo)["damaged"] >= 1
    assert fragments.build(repo)[1].damaged == 0  # rewritten whole


def test_a_huge_fragment_is_not_read(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = make_repo(tmp_path / "repo")
    fragments.build(repo)
    monkeypatch.setattr(fragments, "MAX_FRAGMENT_BYTES", 10)
    drop_packs(repo)
    got, stats = fragments.build(repo)
    assert stats.loaded == 0 and stats.damaged == stats.files
    assert_same_graph(build_graph(repo), got)


# ── load_or_parse, facts ────────────────────────────────────────────────────────────────────────


def test_a_pack_serves_a_build_and_a_damaged_pack_is_only_skipped(tmp_path: Path) -> None:
    repo = make_repo(tmp_path / "repo")
    _, first = fragments.build(repo)
    assert first.pack and (cache_root(repo) / "packs" / f"{first.pack}.json").is_file()
    head = git(repo, "rev-parse", "HEAD").strip()
    assert (cache_root(repo) / "packs" / "heads" / head).read_text() == first.pack
    _, again = fragments.build(repo)
    assert again.packed == again.loaded == first.parsed and again.pack == first.pack
    # a new worktree at the same commit finds the pack through the commit
    other = tmp_path / "other"
    git(repo, "worktree", "add", "-q", str(other), "-b", "feature")
    got, stats = fragments.build(other)
    assert stats.packed == stats.files and stats.parsed == 0
    assert_same_graph(build_graph(other), got)
    # one damaged entry: that file comes from its fragment file
    pack_file = cache_root(repo) / "packs" / f"{first.pack}.json"
    body = json.loads(pack_file.read_bytes())
    key = fragments.worktree_keys(repo)["shop/util.py"]
    body["fragments"][key]["nodes"] = "broken"
    pack_file.write_text(json.dumps(body))
    got, stats = fragments.build(repo)
    assert stats.damaged == 1 and stats.parsed == 0 and stats.packed == stats.files - 1
    assert_same_graph(build_graph(repo), got)
    # a pack that isn't JSON at all: skipped, every fragment from its file
    pack_file.write_bytes(b"{garbage")
    got, stats = fragments.build(repo)
    assert stats.packed == 0 and stats.parsed == 0 and stats.loaded == stats.files
    assert_same_graph(build_graph(repo), got)
    assert stats.pack and stats.pack != ""  # a fresh pack was written


def test_a_new_branch_starts_from_the_latest_pack_and_packs_stay_few(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = make_repo(tmp_path / "repo")
    fragments.build(repo)
    write(repo, {"shop/extra.py": "def extra(): ...\n"})
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "more")
    _, stats = fragments.build(
        repo
    )  # a new commit: its files mostly in the latest pack, so no new pack
    assert stats.parsed == 1 and stats.packed == stats.files - 1
    assert len(list((cache_root(repo) / "packs").glob("*.json"))) == 1
    monkeypatch.setattr(fragments, "MAX_PACKS", 2)
    for n in range(4):  # a new stamp each time: every build writes a pack
        monkeypatch.setattr(fragments, "extractor_stamp", lambda n=n: f"{n:016x}")
        fragments.build(repo)
    assert len(list((cache_root(repo) / "packs").glob("*.json"))) == 2


def test_load_or_parse_returns_the_file_s_fragment(tmp_path: Path) -> None:
    repo = make_repo(tmp_path / "repo")
    blob = fragments.blob_hash((repo / "shop" / "cart.py").read_bytes())
    first = fragments.load_or_parse(repo, "shop/cart.py", blob)
    assert (
        first.path == "shop/cart.py"
        and first.blob == blob
        and first.stamp == fragments.extractor_stamp()
    )
    ids = {n.node_id for n in first.nodes}
    assert "class:shop/cart.py:Cart" in ids and "function:shop/cart.py:total" in ids
    assert any(r.get("k") == "call" for r in first.references)
    assert len(fragment_files(repo)) == 1
    again = fragments.load_or_parse(repo, "shop/cart.py", blob)
    assert [n.node_id for n in again.nodes] == [n.node_id for n in first.nodes]
    assert again.references == first.references


def test_facts_are_carried_when_the_extractor_gives_them(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from ananke.plexus.graph import facts as facts_module
    from ananke.plexus.graph.facts import ConstantDef, FileFacts

    repo = make_repo(tmp_path / "repo", {"a.py": "LIMITS = ['a']\n\ndef f(): ...\n"})
    stub = fragments.load_or_parse(repo, "a.py", fragments.blob_hash((repo / "a.py").read_bytes()))
    assert stub.facts is None or isinstance(stub.facts, FileFacts)

    def fake(tree: object, rel: str) -> FileFacts:
        return FileFacts(path=rel, constants=(ConstantDef("LIMITS", 1, ("a",)),))

    monkeypatch.setattr(facts_module, "extract", fake)
    monkeypatch.setattr(fragments, "extractor_stamp", lambda: "facts000facts000")
    fragment = fragments.load_or_parse(
        repo, "a.py", fragments.blob_hash((repo / "a.py").read_bytes())
    )
    assert fragment.facts is not None and fragment.facts.constants[0].name == "LIMITS"
    again = fragments.load_or_parse(repo, "a.py", fragment.blob)
    assert again.facts == fragment.facts
    _, stats = fragments.build(repo)
    names = (repo / ".ananke" / "context" / "names.txt").read_text().split()
    assert names == ["LIMITS", "f"]
    assert stats.mode == "shared"


# ── names.txt and the context commands ──────────────────────────────────────────────────────────


def test_names_file_is_written_on_every_build(tmp_path: Path) -> None:
    from ananke.plexus import context

    repo = make_repo(tmp_path / "repo")
    context.fresh_graph(repo)
    names_file = repo / ".ananke" / "context" / "names.txt"
    names = names_file.read_text().splitlines()
    assert names == sorted(set(names))
    assert {"Cart", "add", "total", "clean", "Api", "send", "run", "parses", "Engine"} <= set(names)
    assert not any(":" in n or "." in n for n in names)
    (repo / "shop" / "util.py").write_text("def scrub(x):\n    return x\n")
    context.fresh_graph(repo)
    names = names_file.read_text().splitlines()
    assert "scrub" in names and "_hidden" not in names
    assert not [p for p in names_file.parent.iterdir() if p.name.startswith(".names")]


CONSTANTS = {
    "a.py": "LIMIT = 3\nNAMES: list[str] = ['x']\n_PRIVATE_CAP = 1\nlower = 2\nMixed_Case = 4\n"
    "if LIMIT == 3:\n    NESTED = 1\n\ndef f():\n    INSIDE = 1\n\nclass K:\n    ATTR = 1\n",
}


def test_names_file_holds_module_constants_without_facts(tmp_path: Path) -> None:
    repo = make_repo(tmp_path / "repo", CONSTANTS)
    _, stats = fragments.build(repo)
    assert stats.mode == "shared"
    names = (repo / ".ananke" / "context" / "names.txt").read_text().splitlines()
    assert {"LIMIT", "NAMES", "_PRIVATE_CAP", "f", "K"} <= set(names)
    assert not {"lower", "Mixed_Case", "NESTED", "INSIDE", "ATTR"} & set(names)
    fragments.build(repo)  # from the cache, the same
    assert (repo / ".ananke" / "context" / "names.txt").read_text().splitlines() == names


@pytest.mark.skipif(sys.platform == "win32" or os.geteuid() == 0, reason="needs POSIX permissions")
def test_names_file_is_written_on_the_fallback_road_too(tmp_path: Path) -> None:
    from ananke.plexus import context

    repo = make_repo(tmp_path / "repo", CONSTANTS)
    shared_names = None
    fragments.build(repo)
    shared_names = (repo / ".ananke" / "context" / "names.txt").read_text()
    shutil.rmtree(repo / ".ananke")
    shutil.rmtree(repo / ".git" / "ananke")
    common = repo / ".git"
    mode = common.stat().st_mode
    common.chmod(0o555)
    try:
        context.fresh_graph(repo)
        build = json.loads((repo / ".ananke" / "context" / "build.json").read_text())
        assert build["mode"] == "fallback"
        assert (repo / ".ananke" / "context" / "names.txt").read_text() == shared_names
        assert (repo / ".ananke" / "context" / "graph.json").is_file()
        assert not (common / "ananke").exists()
    finally:
        common.chmod(mode)


def test_fresh_graph_goes_through_the_shared_cache(tmp_path: Path) -> None:
    from ananke.plexus import context

    repo = make_repo(tmp_path / "repo")
    graph = context.fresh_graph(repo)
    assert_same_graph(build_graph(repo), graph)
    build = json.loads((repo / ".ananke" / "context" / "build.json").read_text())
    assert build["mode"] == "shared" and build["parsed"] > 0
    other = tmp_path / "other"
    git(repo, "worktree", "add", "-q", str(other), "-b", "feature")
    out = context.outline(other, "shop/cart.py")
    assert "Cart" in out["text"]
    build = json.loads((other / ".ananke" / "context" / "build.json").read_text())
    assert build["parsed"] == 0 and build["loaded"] > 0
    assert not list((other / ".ananke").rglob("files"))


def test_fresh_graph_without_save_writes_nothing(tmp_path: Path) -> None:
    from ananke.plexus import context

    repo = make_repo(tmp_path / "repo")
    context.fresh_graph(repo, save=False)
    assert not (repo / ".git" / "ananke").exists()
    assert not (repo / ".ananke").exists()


def test_a_broken_shared_cache_never_fails_a_context_command(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from ananke.plexus import context

    repo = make_repo(tmp_path / "repo")

    def boom(*args: object, **kwargs: object) -> None:
        raise RuntimeError("cache exploded")

    monkeypatch.setattr(fragments, "_build_shared", boom)
    graph = context.fresh_graph(repo)
    assert_same_graph(build_graph(repo), graph)
    build = json.loads((repo / ".ananke" / "context" / "build.json").read_text())
    assert build["mode"] == "fallback" and "RuntimeError" in build["reason"]


# ── context cache status | prune | clear ────────────────────────────────────────────────────────


def _cli(*args: str) -> Any:
    result = runner.invoke(app, ["context", "cache", *args])
    return result


def test_cache_status_reports_the_shared_folder(tmp_path: Path) -> None:
    repo = make_repo(tmp_path / "repo")
    from ananke.plexus import context

    context.fresh_graph(repo)
    result = _cli("status", "--project", str(repo))
    assert result.exit_code == 0, result.output
    status = json.loads(result.output)
    assert status["mode"] == "shared"
    assert status["path"] == str((repo / ".git" / "ananke" / "cache" / "v1").resolve())
    assert status["fragments"] == len(fragment_files(repo)) > 0
    assert status["bytes"] > 0 and status["writable"] is True
    assert status["worktree"]["graph_bytes"] > 0 and status["worktree"]["names"] > 0
    assert status["worktree"]["last_build"]["mode"] == "shared"


def test_cache_prune_keeps_what_the_worktree_uses(tmp_path: Path) -> None:
    repo = make_repo(tmp_path / "repo")
    fragments.build(repo)
    used = set(fragment_files(repo))
    (repo / "shop" / "util.py").write_text("def clean(x):\n    return 5\n")
    fragments.build(repo)
    stale = set(fragment_files(repo)) - used
    assert len(stale) == 1
    (repo / "shop" / "util.py").write_text(
        FILES["shop/util.py"]
    )  # back: the edited fragment is now unused
    result = _cli("prune", "--project", str(repo), "--older-than", "0d")
    assert result.exit_code == 0, result.output
    report = json.loads(result.output)
    assert report["removed"] == 1
    assert set(fragment_files(repo)) == used
    assert fragments.build(repo)[1].parsed == 0


def test_prune_survives_a_lost_or_damaged_index(tmp_path: Path) -> None:
    repo = make_repo(tmp_path / "repo")
    fragments.build(repo)
    index = cache_root(repo) / "index.json"
    assert index.is_file()
    index.write_text("{broken")
    assert fragments.build(repo)[1].parsed == 0
    report = fragments.cache_prune(repo, older_than_days=30)
    assert report["removed"] == 0
    index.unlink()
    report = fragments.cache_prune(repo, older_than_days=0)
    assert report["removed"] == 0  # everything left is used by this worktree
    assert fragments.build(repo)[1].parsed == 0


def test_cache_clear_removes_the_shared_cache(tmp_path: Path) -> None:
    repo = make_repo(tmp_path / "repo")
    fragments.build(repo)
    result = _cli("clear", "--project", str(repo))
    assert result.exit_code == 0, result.output
    assert json.loads(result.output)["removed"] > 0
    assert not (repo / ".git" / "ananke" / "cache").exists()
    assert (repo / ".git").is_dir()
    assert fragments.build(repo)[1].parsed > 0


def test_cache_commands_outside_git_and_usage(tmp_path: Path) -> None:
    for command in ("status", "prune", "clear"):
        result = _cli(command, "--project", str(tmp_path))
        assert result.exit_code == 0, result.output
        assert json.loads(result.output)["mode"] == "fallback"
    assert _cli("prune", "--project", str(tmp_path), "--older-than", "soon").exit_code == 2
