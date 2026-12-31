"""The guard's rules for ranged reads, text diffs and exports, the export command, and what usage says of them
(docs/reference/graph-first.md §2.2, §2.6, §3.1). Scratch repositories and made-up code only."""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import pytest
from typer.testing import CliRunner

from ananke.plexus import usage
from ananke.plexus.calls import append
from ananke.plexus.cli.app import app
from ananke.plexus.context import ContextError
from ananke.plexus.exports import export
from ananke.plexus.guard.clients import parse
from ananke.plexus.guard.core import Decision, decide
from ananke.plexus.guard.reads import MARKER, find_export, inside
from ananke.plexus.guard.settings import load
from ananke.plexus.guard.shell import classify

KILN = '''"""Kilns."""
import os

LIMIT = 3


@cached
def heat(
    kiln,
    degrees,
):
    """Heat it.

    Slowly."""
    for _ in range(degrees):
        def tick():
            return kiln

        tick()
    return kiln


class Kiln:
    size = 1

    def open(self):
        return os.path

    async def close(self):
        x = 1

        return x


class Glaze:
    red = 1
    blue = 2
'''


def _git(cwd: Path, *args: str) -> str:
    env = {
        **os.environ,
        "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid",
        "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.invalid",
        "GIT_CONFIG_GLOBAL": "/dev/null",
    }  # fmt: skip
    done = subprocess.run(
        ["git", "-C", str(cwd), *args], check=True, capture_output=True, text=True, env=env
    )
    return done.stdout.strip()


def _body(n: int, word: str) -> str:
    return "".join(f"def part{i}():\n    return '{word}{i}'\n\n\n" for i in range(n))


@pytest.fixture
def shop(tmp_path: Path) -> Path:
    root = tmp_path / "shop"
    root.mkdir()
    _git(root, "init", "-q", "-b", "main")
    (root / "kiln.py").write_text(KILN, encoding="utf-8")
    (root / "big.py").write_text(_body(120, "a"), encoding="utf-8")
    (root / "other.py").write_text("x = 1\n", encoding="utf-8")
    (root / "notes.md").write_text("one\n", encoding="utf-8")
    (root / ".gitignore").write_text(".ananke/\n.scratch/\n", encoding="utf-8")
    _git(root, "add", ".")
    _git(root, "commit", "-qm", "one")
    (root / "big.py").write_text(_body(120, "b"), encoding="utf-8")
    (root / "other.py").write_text("x = 2\n", encoding="utf-8")
    (root / "notes.md").write_text("line\n" * 400, encoding="utf-8")
    _git(root, "commit", "-qam", "two")
    (root / ".ananke" / "context").mkdir(parents=True)
    (root / ".ananke" / "context" / "names.txt").write_text(
        "heat\nKiln\nopen\nclose\nGlaze\nLIMIT\npart1\n", encoding="utf-8"
    )
    return root


def bash(cwd: Path, command: str, session: str = "s", agent: str = "a1") -> Decision:
    return decide(parse("claude-code", {"session_id": session, "agent_id": agent, "cwd": str(cwd),
                                        "tool_name": "Bash", "tool_input": {"command": command}}))  # fmt: skip


def read(cwd: Path, name: str, first: int = 0, count: int = 0, agent: str = "a1") -> Decision:
    given: dict[str, object] = {"file_path": str(cwd / name)}
    if count:
        given |= {"offset": first, "limit": count}
    return decide(parse("claude-code", {"session_id": "s", "agent_id": agent, "cwd": str(cwd),
                                        "tool_name": "Read", "tool_input": given}))  # fmt: skip


def line(text: str) -> int:
    return KILN.split("\n").index(text) + 1


# --- one definition --------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("first", "last", "name"),
    [
        (line("    degrees,"), line("    return kiln"), "heat"),
        (line("@cached"), line("def heat("), "heat"),
        (
            line("            return kiln"),
            line("            return kiln"),
            "heat",
        ),  # the outer function
        (line("    def open(self):"), line("        return os.path") + 1, "Kiln.open"),
        (line("        x = 1"), line("        return x"), "Kiln.close"),
        (line("    red = 1"), line("    blue = 2"), "Glaze"),
        (line("class Glaze:"), None, "Glaze"),
        (
            line("    size = 1"),
            line("    size = 1"),
            None,
        ),  # a class with methods: its body is not one thing
        (line("        return os.path"), line("        x = 1"), None),  # two methods
        (1, 4, None),
        (line("LIMIT = 3"), line("def heat("), None),
        (line("class Kiln:"), line("        return x"), None),
        (5000, 5010, None),
        (5, 6, None),  # blank lines
    ],
)
def test_inside_one_definition(first: int, last: int | None, name: str | None) -> None:
    found = inside(KILN, first, last)
    assert (found.name if found else None) == name


def test_a_range_inside_one_definition_is_refused_until_its_symbol_was_fetched(shop: Path) -> None:
    at = line("        x = 1")
    got = read(shop, "kiln.py", at, 3)
    assert not got.allow and got.count == "range_refused"
    assert "`ananke context symbol Kiln.close --path kiln.py`" in got.message
    assert "--target Kiln.close" in got.message
    assert not bash(shop, f"sed -n {at},{at + 2}p kiln.py").allow
    assert bash(shop, "ananke context symbol Kiln.close --path kiln.py").allow
    assert read(shop, "kiln.py", at, 3).allow
    assert not read(shop, "kiln.py", at, 3, agent="a2").allow  # another agent has not seen it
    assert read(shop, "kiln.py", 1, 40).allow  # several definitions
    assert read(shop, "kiln.py", 1, 4).allow  # module level


def test_a_miss_or_the_setting_opens_a_range(shop: Path) -> None:
    at = line("    red = 1")
    assert not read(shop, "kiln.py", at, 1).allow
    assert bash(shop, "ananke context miss 'the colour order'").allow
    assert read(shop, "kiln.py", at, 1).allow
    (shop / ".ananke" / "config.toml").write_text('[context]\nrange_reads = "advise"\n')
    nudge = read(shop, "kiln.py", at, 1, agent="a3")
    assert nudge.allow and "symbol Glaze" in nudge.message and nudge.count == "range_advised"
    (shop / ".ananke" / "config.toml").write_text('[context]\nrange_reads = "off"\n')
    assert read(shop, "kiln.py", at, 1, agent="a4") == Decision(True, "", "ranged_read", "Read")


def test_a_name_the_graph_does_not_know_is_not_refused(shop: Path) -> None:
    (shop / ".ananke" / "context" / "names.txt").write_text("heat\n")
    assert read(shop, "kiln.py", line("        x = 1"), 3).allow
    (shop / ".ananke" / "context" / "names.txt").unlink()  # no graph, not switched on
    assert read(shop, "kiln.py", line("    degrees,"), 1).allow


# --- a text diff ----------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "command",
    [
        "git diff HEAD~1 HEAD",
        "git diff HEAD~1..HEAD",
        "git diff HEAD~1...HEAD -- big.py",
        "git show",
        "git show HEAD | cat",
        "git diff HEAD~1 | head -n 500",
        "git log --oneline -3; git diff -U0 HEAD~1 HEAD",
        "cat other.py && git show HEAD",
        "git diff --stat -p HEAD~1",
    ],
)
def test_a_large_text_diff_needs_a_changed_answer(shop: Path, command: str) -> None:
    got = bash(shop, command)
    assert not got.allow and got.count == "diff_refused", command
    assert "ananke context changed --base " in got.message and "--target " in got.message


@pytest.mark.parametrize(
    "command",
    [
        "git diff --stat HEAD~1 HEAD",
        "git diff --name-only HEAD~1 HEAD",
        "git show --name-status HEAD",
        "git diff HEAD~1 HEAD -- other.py",
        "git diff HEAD~1 HEAD -- notes.md",
        "git diff HEAD~1 HEAD other.py",
        "git diff",
        "git diff HEAD~1 HEAD | head -50",
        "git diff HEAD~1 HEAD | wc -l",
        "git diff HEAD~1 HEAD > ../a.patch",
        "git diff no-such-commit HEAD",
        "git diff $A $B",
        "git log -3",
        "git status",
    ],
)
def test_small_counted_and_document_diffs_are_not_touched(shop: Path, command: str) -> None:
    assert bash(shop, command).allow


def test_changed_for_the_same_pair_opens_the_diff_in_any_spelling(shop: Path) -> None:
    assert not bash(shop, "git diff HEAD~1 HEAD").allow
    assert bash(
        shop, "ananke context changed --base HEAD~1"
    ).allow  # another pair: the working tree
    assert not bash(shop, "git diff HEAD~1 HEAD").allow
    one = _git(shop, "rev-parse", "HEAD~1")
    assert bash(shop, f"ananke context changed --base {one[:9]} --head main").allow
    assert bash(shop, "git diff HEAD~1 HEAD").count == "diff_after_changed"
    assert bash(shop, "git show HEAD").allow
    assert not bash(shop, "git show HEAD", agent="a2").allow


def test_a_miss_or_the_limit_opens_a_diff(shop: Path) -> None:
    assert not bash(shop, "git diff HEAD~1 HEAD").allow
    bash(shop, "ananke context miss 'the wording of the strings'")
    assert bash(shop, "git diff HEAD~1 HEAD").count == "diff_unlocked"
    (shop / ".ananke" / "config.toml").write_text("[context]\ndiff_limit = 5000\n")
    assert bash(shop, "git diff HEAD~1 HEAD", agent="a2").count == "text_diff"


def test_a_diff_beside_another_command_does_not_hide_it(shop: Path) -> None:
    got = bash(shop, "git diff HEAD~1 HEAD -- other.py; grep -rn heat .")
    assert not got.allow and got.count == "search_refused"
    assert classify("git diff A B && cat x.py").action == "read"
    assert classify("git diff --stat && cat x.py").diff is None


def test_a_diff_is_refused_only_where_the_guard_is_on(shop: Path) -> None:
    (shop / ".ananke" / "context" / "names.txt").unlink()
    assert bash(shop, "git diff HEAD~1 HEAD").allow


def test_the_hook_never_runs_what_the_diff_options_name(shop: Path, tmp_path: Path) -> None:
    out = tmp_path / "written"
    bash(shop, f"git diff --output={out} HEAD~1 HEAD")
    bash(shop, f"git diff --ext-diff --textconv --output {out} HEAD~1 HEAD")
    assert not out.exists()


# --- exports ---------------------------------------------------------------------------------------------------


def test_export_writes_the_clean_tree_and_a_marker(shop: Path, tmp_path: Path) -> None:
    (shop / "other.py").write_text("x = 'not committed'\n")
    before = _git(shop, "status", "--porcelain")
    out = tmp_path / "out"
    done = CliRunner().invoke(
        app, ["context", "export", "--rev", "HEAD~1", "--to", str(out), "--project", str(shop)]
    )
    assert done.exit_code == 0, done.output
    names = sorted(p.name for p in out.iterdir())
    assert names == [MARKER, ".gitignore", "big.py", "kiln.py", "notes.md", "other.py"]
    assert (out / "other.py").read_text() == "x = 1\n"
    marker = json.loads((out / MARKER).read_text())
    assert marker["commit"] == _git(shop, "rev-parse", "HEAD~1")
    assert Path(marker["repository"]) == shop.resolve()
    assert _git(shop, "status", "--porcelain") == before
    found = find_export(out / "deep" / "er")
    assert found is not None and found.commit == marker["commit"]


def test_export_refuses_a_folder_it_should_not_write(shop: Path, tmp_path: Path) -> None:
    full = tmp_path / "full"
    full.mkdir()
    (full / "a").write_text("kept")
    for to in (full, shop / "copy", shop / ".git" / "copy", full / "a"):
        with pytest.raises(ContextError):
            export(shop, "HEAD", to)
    assert (full / "a").read_text() == "kept" and not (shop / "copy").exists()
    with pytest.raises(ContextError):
        export(shop, "--output=x", tmp_path / "x")
    assert export(shop, "HEAD", shop / ".scratch" / "out")["files"] == 5  # git ignores it


def test_reads_and_searches_in_an_export_name_the_command_with_rev(
    shop: Path, tmp_path: Path
) -> None:
    out = tmp_path / "out"
    sha = export(shop, "HEAD~1", out)["commit"][:12]
    end = f"--rev {sha} --project {shop.resolve()}`"
    whole = read(out, "big.py")
    assert not whole.allow and f"`ananke context outline big.py {end}" in whole.message
    at = line("        x = 1")
    part = read(out, "kiln.py", at, 2)
    assert not part.allow and f"symbol Kiln.close --path kiln.py {end}" in part.message
    found = bash(out, "grep -rn 'heat(' .")
    assert not found.allow and f"ananke context callers heat {end}" in found.message
    assert "--rev" not in found.message.splitlines()[-1]  # ``miss`` takes no commit
    for command in (
        "cat kiln.py",
        "grep -n one notes.md",
        "cat notes.md",
        "grep -rn 'plain words' .",
    ):
        assert bash(out, command).allow, command
    # the commands named answer it, also from inside the export
    assert bash(out, f"ananke context outline big.py --rev {sha} --project {shop}").allow
    assert read(out, "big.py").allow
    assert not read(shop, "big.py").allow  # the file on disk is another text
    assert bash(out, f"ananke context symbol Kiln.close --rev {sha} --project {shop}").allow
    assert read(out, "kiln.py", at, 2).allow
    group = usage.report(shop, by="agent")["groups"][0]
    assert group["export_reads"] == {"total": 6, "refused": 2}
    assert group["export_searches"] == {"total": 3, "refused": 1, "text": 2}
    assert group["whole_reads"]["total"] == 1  # the repository's own


def test_a_marker_that_is_not_one_changes_nothing(shop: Path, tmp_path: Path) -> None:
    out = tmp_path / "out"
    export(shop, "HEAD", out)
    good = json.loads((out / MARKER).read_text())
    for bad in ("", "[]", "{}", json.dumps(good | {"commit": "HEAD; rm"}), "x" * 5000,
                json.dumps(good | {"repository": "/no/such", "main": "relative"})):  # fmt: skip
        (out / MARKER).write_text(bad)
        assert read(out, "big.py").allow
    (out / MARKER).write_text(json.dumps(good | {"repository": "/no/such"}))
    assert not read(out, "big.py").allow  # the worktree it came from is gone; the main one answers
    _git(out, "init", "-q")
    assert not read(out, "big.py").allow
    (out / "sub").mkdir()
    _git(out / "sub", "init", "-q")
    (out / "sub" / "big.py").write_text(_body(120, "c"))
    assert read(out / "sub", "big.py").allow  # a repository of its own, not switched on


# --- usage and worked-around refusals ---------------------------------------------------------------------------


def _around(root: Path) -> list[tuple[str, str, str, bool]]:
    return [
        (r["refused"], r["target"], r["then"], r["after_graph"]) for r in usage.unrecorded(root)
    ]


def test_a_refusal_followed_by_a_plain_read_is_worked_around(shop: Path) -> None:
    read(shop, "big.py")
    assert _around(shop) == []
    read(shop, "big.py", 1, 40)  # no outline, no miss
    read(shop, "big.py", 1, 40)  # counted once
    assert _around(shop) == [("read", "big.py", "ranged_read", False)]
    bash(shop, "grep -rn 'heat(' .")
    bash(shop, "ananke context callers heat")
    bash(shop, "grep -rn 'heat.*kiln' notes.md")  # a document
    assert len(_around(shop)) == 1
    bash(shop, "grep -rn 'heat.*kiln' .")  # the graph answered, and it is searched all the same
    assert _around(shop)[1] == ("search", "heat", "text_search", True)
    assert usage.report(shop)["groups"][0]["worked_around"] == 2
    bash(shop, "ananke context miss 'who heats' --target heat")  # recorded late is recorded
    assert len(_around(shop)) == 1
    shown = CliRunner().invoke(app, ["context", "misses", "--unrecorded", "--project", str(shop)])
    assert "agent a1: read of big.py refused, then ranged read" in shown.output
    assert "1 refusals worked around" in shown.output


def test_following_the_refusal_is_not_a_work_around(shop: Path) -> None:
    read(shop, "big.py")
    bash(shop, "ananke context outline big.py")
    read(shop, "big.py", 1, 40)
    at = line("        x = 1")
    read(shop, "kiln.py", at, 3)
    read(shop, "kiln.py", line("LIMIT = 3"), 1)  # other lines of that file
    bash(shop, "ananke context symbol close")
    read(shop, "kiln.py", at, 3)
    bash(shop, "git diff HEAD~1 HEAD")
    bash(shop, "ananke context changed --base HEAD~1 --head HEAD")
    bash(shop, "git diff HEAD~1 HEAD -- other.py")
    bash(shop, "grep -rn 'heat(' .")
    bash(shop, "ananke context miss q")
    bash(shop, "grep -rn 'heat.*kiln' .")
    assert _around(shop) == []


def test_a_large_diff_read_file_by_file_is_worked_around(shop: Path) -> None:
    bash(shop, "git diff HEAD~1 HEAD")
    bash(shop, "git diff HEAD~1 HEAD -- other.py")
    assert [r[0] for r in _around(shop)] == ["diff"]


def test_a_board_without_the_table_lists_nothing(shop: Path) -> None:
    bash(shop, "ananke context callers heat")
    assert usage.unrecorded(shop) == []


def test_usage_by_agent_is_one_line_per_agent(shop: Path) -> None:
    for agent in ("a1", "a2"):
        for command in ("callers heat", "callers heat", "changed --base HEAD~1"):
            bash(shop, f"ananke context {command}", agent=agent)
            args = ["context", *command.split(), "--project", str(shop)]
            append(args, answered=True, characters=0)  # as the process that line starts does
        bash(shop, "git diff HEAD~1 HEAD", agent=agent)
        bash(shop, "git diff HEAD~1 HEAD -- other.py", agent=agent)
        read(shop, "kiln.py", line("        x = 1"), 3, agent=agent)
    got = usage.report(shop, by="agent")
    lines = got["text"].splitlines()
    assert [text.split(" [")[0] for text in lines[:2]] == ["agent a1", "agent a2"]
    assert "[main; 20" in lines[0]
    for part in ("graph calls 3 (callers 2, changed 1)", "ranged reads 1 (1 refused)",
                 "text diffs 2 (1 refused)", "misses 0, worked around 1", "graph share 1.00",
                 "of all code reading 0.50"):  # fmt: skip
        assert part in lines[0], part
    assert lines[2].startswith("total: ")
    assert got["groups"][0]["text_diffs"]["allowed"] == 1


def test_the_ledger_holds_no_search_text(shop: Path) -> None:
    bash(shop, "grep -rn 'heat(' .")
    bash(shop, "grep -rn 'heat.*SECRET' .")
    board = shop / ".git" / "ananke"
    assert all(b"SECRET" not in p.read_bytes() for p in board.iterdir() if p.is_file())


# --- settings and forms -----------------------------------------------------------------------------------------


def test_settings_of_the_new_rules(tmp_path: Path) -> None:
    (tmp_path / ".ananke").mkdir()
    config = tmp_path / ".ananke" / "config.toml"
    assert (load(tmp_path).range_reads, load(tmp_path).diff_limit) == ("deny", 200)
    config.write_text('[context]\nrange_reads = "off"\ndiff_limit = 0\n')
    assert (load(tmp_path).range_reads, load(tmp_path).diff_limit) == ("off", 0)
    config.write_text('[context]\nrange_reads = "maybe"\ndiff_limit = true\n')
    assert (load(tmp_path).range_reads, load(tmp_path).diff_limit) == ("deny", 200)


@pytest.mark.parametrize(
    ("given", "lines"),
    [
        ({"offset": 5, "limit": 10}, (5, 14)),
        ({"limit": 10}, (1, 10)),
        ({"offset": "7"}, (7, None)),
        ({"view_range": [3, 9]}, (3, 9)),
        ({"view_range": [3, -1]}, (3, None)),
        ({"start_line": 2, "end_line": 4}, (2, 4)),
        ({"pages": "1-2"}, None),
    ],
)
def test_the_lines_of_a_ranged_read(given: dict[str, object], lines: object) -> None:
    event = parse(
        "claude-code", {"tool_name": "Read", "tool_input": {"file_path": "a.py", **given}}
    )
    assert event.action == "ranged_read" and event.lines == lines


@pytest.mark.parametrize(
    ("command", "lines"),
    [
        ("sed -n '3,9p;12p' a.py", (3, 12)),
        ("sed -n '3,$p' a.py", (3, None)),
        ("head -20 a.py", (1, 20)),
        ("tail -n +8 a.py", (8, None)),
        ("tail -n 8 a.py", None),
        ("cat a.py | sed -n 4,5p", (4, 5)),
    ],
)
def test_the_lines_of_a_shell_range(command: str, lines: object) -> None:
    assert classify(command).lines == lines


def test_what_a_graph_command_asks() -> None:
    found = classify("ananke context symbol Kiln.open --path kiln.py --rev HEAD~1")
    assert (found.asked, found.file, found.commit) == (("Kiln.open",), "kiln.py", "HEAD~1")
    assert classify("ananke context changed --base A --head=B --only x.py").pair == ("A", "B")
    tool = parse("claude-code", {"tool_name": "mcp__ananke__ananke_context_changed",
                                 "tool_input": {"base": "A"}})  # fmt: skip
    assert tool.graph_command == "changed" and tool.pair == ("A", "")
