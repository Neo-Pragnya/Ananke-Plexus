"""P13: a search program with no file operand and no recursive flag, on the reading side of a pipe, reads the pipe;
it is judged by what feeds the pipe (``guard.shell._fed``), not as a search of the project. Producers that pass
source text through are a closed list and keep their judgement. Synthetic names, scratch repository and HOME."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

from ananke.plexus.guard.clients import parse
from ananke.plexus.guard.core import decide as _decide

N = "load_ledger"
_ENV = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid", "GIT_COMMITTER_NAME": "t",
        "GIT_COMMITTER_EMAIL": "t@example.invalid"}  # fmt: skip

# Each is first run against the base commit (reports/gf-p13: forms-before.txt / forms-after.txt).
ALLOWED = [  # the search reads the output of a command that does not pass source text through
    f"pytest -q 2>&1 | grep -E 'FAILED|{N}'",
    f"git log --oneline | grep {N}",
    f"ps aux | grep -E '{N}|pytest'",
    f"cat build.log | grep -c {N}",  # a document cat (no such file in the scratch repository)
    f"git status --short | grep {N}",
    f"git diff --stat | grep {N}",
    f"ls src | grep {N}",
    f"make test 2>&1 | grep {N}",
    f"pytest -q | sort | uniq -c | grep {N}",
    f"python -m pytest -x 2>&1 | rg {N}",
    f"cargo build 2>&1 | ag {N}",
    f"docker ps | ack {N}",
    f"env -u X pytest -q | env grep {N}",
    f"G=grep; pytest -q | $G -n {N}",
    f"time pytest -q |& grep {N}",
    f"git show HEAD --stat | grep {N}",
    f"git show HEAD:docs/notes.md | grep {N}",
    "cat src/small.py | grep parse_row",
    f"git log -5 --format=%s | fgrep {N}",
    f"pytest -q 2>&1 | tail -30 | egrep '{N}|parse_row'",
    f"pytest -q | grep {N} -",
    f"nice -n 5 pytest | command grep -n {N}",
    # P14: an inverted match prints everything else, so it shows no more than the producer alone
    f"git diff HEAD | grep -v {N}",
    "git diff | grep -v '^diff\\|^index'",
    f"git show HEAD | grep --invert-match {N}",
    f"git log -p | grep -vn {N}",
    f"git diff --cached | rg -v {N}",
]
REFUSED = [  # a search of the project or of source text, as before
    f"grep -rn {N} src",
    f"pytest -q | grep -rn {N} src",
    f"find src -name '*.py' | xargs grep -n {N}",
    f"rg {N}",
    f"ag {N}",
    f"ack {N}",
    f"grep {N} < src/ledger.py",
    f'grep {N} <<< "$(cat src/ledger.py)"',
    f"pytest -q | grep -r {N}",
    f"cat src/ledger.py | grep {N}",
    f"git diff | grep {N}",
    f"git log -p | grep {N}",
    f"git show HEAD | grep {N}",
    f"git show HEAD:src/ledger.py | grep {N}",
    f"git cat-file -p HEAD:src/ledger.py | grep {N}",
    f"git blame src/ledger.py | grep {N}",
    f"git grep -n {N} | grep -v test",
    f"find src -name '*.py' -exec cat {{}} + | grep {N}",
    f"find src -name '*.py' | xargs cat | grep {N}",
    f"nl src/ledger.py | grep {N}",
    f"sed 's/x/y/' src/ledger.py | grep {N}",
    f"awk '{{print}}' src/ledger.py | grep {N}",
    f"sed 's/a/b/' src/ledger.py | sort | grep {N}",
    f"env -u X cat src/ledger.py | env grep {N}",
    f"C=cat; F=src/ledger.py; $C $F | grep {N}",
    f"git -C . diff HEAD | rg {N}",
    # P14: inverted, judged as the producer alone (the read rule of a big source file), or recursive: as before
    f"cat src/ledger.py | grep -v {N}",
    f"grep -rv {N} src",
    f"pytest -q | grep -v {N} src/ledger.py",
    f"git diff | grep -v test | grep {N}",
]


@pytest.fixture(autouse=True)
def scratch_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / "home").mkdir()
    monkeypatch.setenv("HOME", str(tmp_path / "home"))


def make_repo(root: Path) -> Path:
    (root / "src").mkdir(parents=True)
    (root / "docs").mkdir()
    body = "".join(f"def helper_{i}(x):\n    return x + {i}\n\n" for i in range(90))
    (root / "src" / "ledger.py").write_text(
        f"class LedgerStore:\n    def {N}(self):\n        return parse_row('x')\n\n{body}",
        encoding="utf-8",
    )
    (root / "src" / "small.py").write_text(
        "def parse_row(text):\n    return text\n", encoding="utf-8"
    )
    (root / "docs" / "notes.md").write_text(f"{N} is slow.\n", encoding="utf-8")
    for args in (["init", "-q", "-b", "main"], ["add", "-A"], ["commit", "-q", "-m", "i"]):
        subprocess.run(["git", "-C", str(root), *args], check=True, env={**os.environ, **_ENV})
    (root / ".ananke" / "context").mkdir(parents=True)
    (root / ".ananke" / "context" / "names.txt").write_text(
        f"LedgerStore\n{N}\nparse_row\n", encoding="utf-8"
    )
    return root


def decide(root: Path, command: str, session: str = "s1") -> bool:
    payload = {
        "tool_name": "Bash",
        "tool_input": {"command": command},
        "session_id": session,
        "cwd": str(root),
    }
    return _decide(parse("claude-code", payload)).allow


@pytest.fixture(scope="module")
def repo(tmp_path_factory: pytest.TempPathFactory) -> Path:
    home = tmp_path_factory.mktemp("home")
    old = os.environ.get("HOME")
    os.environ["HOME"] = str(home)
    try:
        return make_repo(tmp_path_factory.mktemp("pipes") / "repo")
    finally:
        if old is not None:
            os.environ["HOME"] = old


def test_table_size() -> None:
    assert len(ALLOWED) >= 20 and len(REFUSED) >= 20


@pytest.mark.parametrize("command", ALLOWED)
def test_pipe_reader_is_judged_by_its_feed(repo: Path, command: str) -> None:
    assert decide(repo, command, session=f"a{ALLOWED.index(command)}") is True


@pytest.mark.parametrize("command", REFUSED)
def test_source_text_and_project_searches_stay_refused(repo: Path, command: str) -> None:
    assert decide(repo, command, session=f"r{REFUSED.index(command)}") is False


def test_unlisted_producer_is_allowed(repo: Path) -> None:
    assert decide(repo, f"frobnicate --all src/ledger.py | grep -n {N}", session="u1") is True


def test_unlisted_search_program_keeps_the_general_rule(repo: Path) -> None:
    # not a search program the guard knows: the cat before it is a whole read of a big source file, as before
    assert decide(repo, f"cat src/ledger.py | ugrep {N}", session="u2") is False
    assert decide(repo, f"pytest -q | ugrep {N}", session="u3") is True


def test_whole_read_through_a_pipe_follows_the_read_rule_after_an_outline(repo: Path) -> None:
    assert decide(repo, f"cat src/ledger.py | grep {N}", session="o1") is False
    assert decide(repo, "ananke context outline src/ledger.py", session="o1") is True
    assert decide(repo, f"cat src/ledger.py | grep {N}", session="o1") is True


def test_inverted_match_after_an_outline_follows_the_read_rule(repo: Path) -> None:
    assert decide(repo, f"cat src/ledger.py | grep -v {N}", session="v1") is False
    assert decide(repo, "ananke context outline src/ledger.py", session="v1") is True
    assert decide(repo, f"cat src/ledger.py | grep -v {N}", session="v1") is True


def test_prose_through_a_source_cat_stays_a_text_search(repo: Path) -> None:
    assert decide(repo, "cat src/ledger.py | grep -n 'return x'", session="p1") is True


# P16: more commands that print a file into a pipe, each judged as a read of that file (the read rule decides)
PRODUCERS = [
    f"sort src/ledger.py | grep {N}",
    f"sort -t : -k 2 src/ledger.py | grep {N}",
    f"tac src/ledger.py | grep {N}",
    f"uniq src/ledger.py out.txt | grep {N}",
    f"cut -d ' ' -f 2 src/ledger.py | grep {N}",
    f"cut -c1-40 src/ledger.py | grep {N}",
    f"tr -d '\\r' < src/ledger.py | grep {N}",
    f"strings src/ledger.py | grep {N}",
    f"strings -n 8 src/ledger.py | grep {N}",
    f"xxd src/ledger.py | grep {N}",
    f"od -c src/ledger.py | grep {N}",
    f"sort < src/ledger.py | grep {N}",
]
PRODUCERS_ALLOWED = [
    "sort src/small.py | grep parse_row",  # a small file: the read rule allows it
    f"sort docs/notes.md | grep {N}",  # not source
    f"pytest -q | sort | uniq -c | grep {N}",  # no file: the pipe's text
    f"xxd -l 64 src/ledger.py | grep {N}",  # a counted number of bytes: a bounded read
    f"od -N 32 -c src/ledger.py | grep {N}",
    f"tr a-z A-Z | grep {N}",  # reads only its input
    "sort src/ledger.py | grep -n 'return x'",  # plain text stays a text search
]


@pytest.mark.parametrize("command", PRODUCERS)
def test_more_producers_are_judged_as_a_read_of_their_file(repo: Path, command: str) -> None:
    assert decide(repo, command, session=f"p{PRODUCERS.index(command)}") is False


@pytest.mark.parametrize("command", PRODUCERS_ALLOWED)
def test_more_producers_allow_what_the_read_rule_allows(repo: Path, command: str) -> None:
    assert decide(repo, command, session=f"q{PRODUCERS_ALLOWED.index(command)}") is True


def test_a_producer_after_an_outline_follows_the_read_rule(repo: Path) -> None:
    assert decide(repo, f"strings src/ledger.py | grep {N}", session="po") is False
    assert decide(repo, "ananke context outline src/ledger.py", session="po") is True
    assert decide(repo, f"strings src/ledger.py | grep {N}", session="po") is True
