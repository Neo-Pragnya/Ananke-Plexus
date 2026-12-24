"""P11: plain searches for code names that the guard let through. The bare-name forms are a closed list
(``guard.core._BARE``, ``_alternatives``); include filters that keep a search to documents are a closed rule
(``guard.core.documents_only``). Synthetic names only, in a scratch repository with a scratch HOME."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

from ananke.plexus.guard.clients import parse
from ananke.plexus.guard.core import decide as _decide
from ananke.plexus.guard.core import documents_only, symbol_names
from ananke.plexus.guard.settings import DEFAULT_SUFFIXES
from ananke.plexus.guard.shell import classify

N = "load_ledger"
_ENV = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid", "GIT_COMMITTER_NAME": "t",
        "GIT_COMMITTER_EMAIL": "t@example.invalid"}  # fmt: skip


@pytest.fixture(autouse=True)
def scratch_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / "home").mkdir()
    monkeypatch.setenv("HOME", str(tmp_path / "home"))


def make_repo(root: Path, *, graph: bool = True) -> Path:
    (root / "src").mkdir(parents=True)
    (root / "docs").mkdir()
    (root / "src" / "ledger.py").write_text(
        "MAX_ROWS = 10\n\nclass LedgerStore:\n    def load_ledger(self):\n        return parse_row('x')\n\n"
        "def parse_row(text):\n    return text\n",
        encoding="utf-8",
    )
    (root / "docs" / "notes.md").write_text(
        "load_ledger is slow; parse_row too.\n", encoding="utf-8"
    )
    for args in (["init", "-q", "-b", "main"], ["add", "-A"], ["commit", "-q", "-m", "i"]):
        subprocess.run(["git", "-C", str(root), *args], check=True, env={**os.environ, **_ENV})
    if graph:
        (root / ".ananke" / "context").mkdir(parents=True)
        (root / ".ananke" / "context" / "names.txt").write_text(
            "LedgerStore\nMAX_ROWS\nload_ledger\nparse_row\n", encoding="utf-8"
        )
    return root


def decide(root: Path, tool: str, arg: object, session: str = "s1") -> tuple[bool, str]:
    tool_input = {"command": arg} if tool == "Bash" else arg
    payload = {"tool_name": tool, "tool_input": tool_input, "session_id": session, "cwd": str(root)}
    got = _decide(parse("claude-code", payload))
    return got.allow, got.message


# Thirty realistic searches for a code name, across the Grep tool and shell forms (the table in reports/gf-p11).
FORMS: list[tuple[str, object]] = [
    ("Grep", {"pattern": N}),
    ("Grep", {"pattern": rf"\b{N}\b"}),
    ("Grep", {"pattern": f"def {N}", "glob": "*.py"}),
    ("Grep", {"pattern": f"{N}|parse_row"}),
    ("Grep", {"pattern": rf"{N}\(", "path": "src"}),
    ("Grep", {"pattern": rf"self\.{N}"}),
    ("Bash", f"grep -rn {N} src"),
    ("Bash", f"grep -rnw {N} ."),
    ("Bash", f'grep -rn "{N}(" src tests'),
    ("Bash", f"grep -rn -e {N} -e parse_row src"),
    ("Bash", f"grep -rn --include='*.py' {N} ."),
    ("Bash", f"grep -rn --include '*.py' {N} ."),
    ("Bash", f'grep -rnE "{N}|parse_row" src'),
    ("Bash", f'grep -rn "{N}\\|parse_row" src'),
    ("Bash", f"grep -rn {N} src | head -20"),
    ("Bash", f"grep -rn '{N}\\s*(' src"),
    ("Bash", f"grep -rnE '\\b({N}|parse_row)\\b' src"),
    ("Bash", f"rg {N}"),
    ("Bash", f"rg -n -w {N} src/"),
    ("Bash", f"rg -n 'fn {N}|def {N}'"),
    ("Bash", f"rg -e {N} -e LedgerStore"),
    ("Bash", f"rg -n {N} -g '*.py'"),
    ("Bash", 'rg -n "class LedgerStore"'),
    ("Bash", f"git grep -n {N}"),
    ("Bash", f"git grep -n -e {N} -- src"),
    ("Bash", f"git grep -nE '{N}|LedgerStore'"),
    ("Bash", f"cd src && grep -n {N} *.py"),
    ("Bash", f"find src -name '*.py' | xargs grep -n {N}"),
    ("Bash", f"find src -name '*.py' -exec grep -n {N} {{}} +"),
    ("Bash", f"grep -rn '^def {N}' src"),
]
# Never refused: prose, strings with spaces, documents only, names the graph does not know, wider regexes.
ALLOWED: list[tuple[str, object]] = [
    ("Bash", 'grep -rn "load the ledger" src'),
    ("Bash", f"grep -rn {N} docs/notes.md"),
    ("Bash", f"rg -n {N} -g '*.md'"),
    ("Bash", f"grep -rn --include='*.md' {N} ."),
    ("Bash", f"grep -rn --include '*.md' {N} ."),
    ("Grep", {"pattern": N, "glob": "*.md"}),
    ("Grep", {"pattern": N, "type": "md"}),
    ("Bash", "grep -rn TODO src"),
    ("Bash", f'grep -rn "{N} is slow" .'),
    ("Bash", "grep -rnE 'nothing_here|absent_name' src"),
    ("Bash", f"find docs -name '*.md' | xargs grep -n {N}"),
    ("Bash", f"git ls-files '*.md' | xargs grep -n {N}"),
    ("Bash", f"grep -rn '{N}.*parse' src"),
    (
        "Bash",
        f"ls src | xargs grep -n {N}",
    ),  # paths from an unknown producer: not taken as a search
    (
        "Bash",
        f"find src -name '*.py' | xargs --arg-file=x grep -n {N}",
    ),  # an xargs option not on the list
]


@pytest.mark.parametrize(("tool", "arg"), FORMS, ids=[str(i) for i in range(1, 31)])
def test_each_of_the_thirty_forms_is_refused_once_with_the_graph_command(
    tmp_path: Path, tool: str, arg: object
) -> None:
    root = make_repo(tmp_path / "r")
    allowed, message = decide(root, tool, arg)
    assert not allowed
    assert message.startswith(
        ("ananke: load_ledger is a symbol here.", "ananke: LedgerStore is a symbol here.")
    )
    assert "ananke context callers" in message and "ananke context miss" in message


@pytest.mark.parametrize(("tool", "arg"), ALLOWED)
def test_prose_documents_and_unknown_names_stay_allowed(
    tmp_path: Path, tool: str, arg: object
) -> None:
    root = make_repo(tmp_path / "r")
    assert decide(root, tool, arg)[0]


def test_a_miss_for_any_listed_name_unlocks_the_alternation(tmp_path: Path) -> None:
    root = make_repo(tmp_path / "r")
    assert not decide(root, "Bash", f"grep -rnE '{N}|parse_row' src")[0]
    assert decide(root, "Bash", 'ananke context miss "who parses rows" --target parse_row')[0]
    assert decide(root, "Bash", f"grep -rnE '{N}|parse_row' src")[0]
    assert not decide(root, "Bash", f"grep -rnE '{N}|parse_row' src", session="s2")[0]


def test_without_a_graph_an_alternation_is_asked_once(tmp_path: Path) -> None:
    from ananke.plexus.context_enable import enable

    root = make_repo(tmp_path / "r", graph=False)
    enable(root, clients=["claude-code"])  # switched on by the enable state alone
    allowed, message = decide(root, "Bash", f"rg -e {N} -e parse_row")
    assert not allowed and message.startswith(
        f"ananke: this worktree has no code graph yet, so {N} may be"
    )
    assert decide(root, "Bash", f"rg -e {N} -e parse_row")[0]


# ── the closed list, and forms it does not enumerate ────────────────────────────────────────────


@pytest.mark.parametrize(
    ("pattern", "names"),
    [
        (N, (N,)),
        (rf"\<{N}\>", (N,)),
        (f"async def {N}", (N,)),
        (f"import {N}", (N,)),
        (rf"this\.{N}\(", (N,)),
        (f".{N}(", (N,)),
        (f"{N}|parse_row", (N, "parse_row")),
        (f"{N}\nparse_row", (N, "parse_row")),
        (rf"\(def\|class\) {N}", (N,)),
        # not enumerated anywhere, built from the listed parts: still judged by the rule
        (rf"^\s*async def {N}\s*\(", (N,)),
        (rf"\b(self|cls)\.{N}\b", (N,)),
        (rf"(?:fn|func) +{N}[[:space:]]*\(", (N,)),
        (f"^{N}$", (N,)),
    ],
)
def test_bare_name_forms(pattern: str, names: tuple[str, ...]) -> None:
    assert symbol_names(pattern) == names


@pytest.mark.parametrize(
    "pattern",
    [f"{N}.*parse", "load the ledger", f"{N} =", f"[lL]{N[1:]}", rf"{N}\w*", "", " ", f"{N}|", "a|b c",
     f"{N} is slow", f"x.{N}", f"{N}(x)", '"quoted"'],
)  # fmt: skip
def test_other_patterns_are_plain_text(pattern: str) -> None:
    assert symbol_names(pattern) is None


@pytest.mark.parametrize(
    ("filters", "docs"),
    [
        (("*.md",), True),
        (("docs/*.txt",), True),
        (("README.rst",), True),
        (("type:md",), True),
        (("type:markdown", "*.txt"), True),
        (("*.py",), False),
        (("*.{md,py}",), False),
        (("type:py",), False),
        (("type:rust",), False),  # a type not on the closed list of document types
        (("*.md", "*.py"), False),
        (("*",), False),
        ((), False),
    ],
)
def test_documents_only_filters(filters: tuple[str, ...], docs: bool) -> None:
    assert documents_only(filters, DEFAULT_SUFFIXES) is docs
    assert documents_only(filters, (*DEFAULT_SUFFIXES, ".md", ".txt", ".rst")) is False


def test_shell_filters_and_patterns_are_read() -> None:
    assert classify(f"grep -rn --include '*.py' --exclude-dir .git {N} .").filters == ("*.py",)
    assert classify(f"rg -tpy -g '!*.md' {N}").filters == ("type:py",)
    found = classify(f"find src docs -name '*.md' -exec grep -n -e {N} -e x {{}} \\;")
    assert (found.path, found.more_paths, found.filters, found.pattern) == (
        "src",
        ("docs",),
        ("*.md",),
        f"{N}\nx",
    )
    assert (
        classify(f"find src ! -name '*.md' | xargs grep -n {N}").filters == ()
    )  # negated: no filter
