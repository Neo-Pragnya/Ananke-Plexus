"""``symbol`` for a definition longer than one answer, and the guard's rule for reading its lines
(docs/reference/graph-first.md §2.1, §3.1 step 6a). Scratch repositories and made-up code only."""

from __future__ import annotations

import os
import re
import shlex
import subprocess
from pathlib import Path

import pytest
from typer.testing import CliRunner

from ananke.plexus.cli.app import app
from ananke.plexus.context import ContextError, symbol
from ananke.plexus.guard import reads
from ananke.plexus.guard.clients import parse
from ananke.plexus.guard.core import Decision, decide
from ananke.plexus.guard.shell import classify
from ananke.plexus.mcp.tools import call_tool
from ananke.plexus.slices import MAX_BODY_LINES


def _kettle() -> str:
    """bake: lines 5-904 (900 lines, its decorator on line 4); class Oven: from line 907, 100 methods of 5 lines."""
    long = "import functools\n\n\n@functools.cache\ndef bake():\n" + "".join(
        f"    step{i} = {i}\n" for i in range(899)
    )
    methods = "".join(
        f"    def tray{i}(self):\n        a = {i}\n        b = a\n        return b\n\n"
        for i in range(100)
    )
    return f"{long}\n\nclass Oven:\n{methods}"


def _git(cwd: Path, *args: str) -> str:
    env = {
        **os.environ,
        "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid",
        "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.invalid",
        "GIT_CONFIG_GLOBAL": "/dev/null",
    }  # fmt: skip
    return subprocess.run(
        ["git", "-C", str(cwd), *args], check=True, capture_output=True, text=True, env=env
    ).stdout


@pytest.fixture
def oven(tmp_path: Path) -> Path:
    root = tmp_path / "oven"
    root.mkdir()
    _git(root, "init", "-q", "-b", "main")
    (root / "oven.py").write_text(_kettle(), encoding="utf-8")
    (root / ".gitignore").write_text(".ananke/\n", encoding="utf-8")
    _git(root, "add", ".")
    _git(root, "commit", "-qm", "one")
    return root


def _next(text: str) -> list[str]:
    found = re.search(r"The next: `ananke (context symbol .*)`", text)
    assert found, text[-300:]
    return shlex.split(found.group(1))


def _steps(text: str) -> list[int]:
    return [int(n) for n in re.findall(r"^    step(\d+) = ", text, re.MULTILINE)]


# --- the answer ------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("extra", [[], ["--rev", "HEAD"]])
def test_the_printed_commands_give_the_whole_definition_once(oven: Path, extra: list[str]) -> None:
    run = CliRunner()
    args = ["context", "symbol", "bake", "--project", str(oven), *extra]
    seen: list[int] = []
    for left in (500, 100):
        text = run.invoke(app, args).output
        seen += _steps(text)
        assert f"{left} left" in text
        args = _next(text)
    last = run.invoke(app, args)
    assert last.exit_code == 0, last.output
    assert seen + _steps(last.output) == list(range(899))
    assert "(lines 801-900 of 900, 805-904 of the file)" in last.output
    assert last.output.rstrip().endswith("... nothing left: that is the end of bake")


def test_a_part_and_a_line_name_the_same_slice(oven: Path) -> None:
    by_part = symbol(oven, "bake", part=2)["text"]
    assert by_part == symbol(oven, "bake", start=405)["text"]
    assert "(lines 401-800 of 900, 405-804 of the file)" in by_part
    assert "--from 805" in by_part


@pytest.mark.parametrize(
    ("asked", "said"),
    [
        ({"part": 4}, "bake in oven.py has 3 parts (900 lines)"),
        ({"start": 4}, "bake in oven.py is lines 5-904"),
        ({"start": 905}, "bake in oven.py is lines 5-904"),
        ({"part": 0}, "from 1 on"),
        ({"start": 0}, "from 1 on"),
        ({"part": 1, "start": 9}, "not both"),
    ],
)
def test_a_slice_that_is_not_there_is_an_error(
    oven: Path, asked: dict[str, int], said: str
) -> None:
    with pytest.raises(ContextError, match=re.escape(said)):
        symbol(oven, "bake", **asked)
    assert "cut at 400 lines of 900" in symbol(oven, "bake")["text"]  # nothing stays asked for


def test_a_short_definition_is_neither_cut_nor_told_about(oven: Path) -> None:
    text = symbol(oven, "Oven.tray3")["text"]
    assert text.rstrip().endswith("return b")


def test_a_long_table_and_a_nested_function_are_sliced_too(oven: Path) -> None:
    rows = "".join(f"    {i},\n" for i in range(500))
    inner = "".join(f"        x{i} = {i}\n" for i in range(500))
    (oven / "more.py").write_text(
        f"RACKS = [\n{rows}]\n\n\ndef outer():\n    def warm():\n{inner}\n    return warm\n",
        encoding="utf-8",
    )
    table = CliRunner().invoke(app, _next(symbol(oven, "RACKS")["text"]))
    assert "    499," in table.output and "    398," not in table.output, table.output[:300]
    nested = CliRunner().invoke(app, _next(symbol(oven, "warm")["text"]))
    assert "x499 = 499" in nested.output and "x398 = " not in nested.output


def test_a_side_of_a_conflict_is_sliced_by_part(oven: Path) -> None:
    text = _kettle().replace(
        "    step3 = 3\n", "<<<<<<< a\n    step3 = 3\n=======\n    step3 = 33\n>>>>>>> b\n"
    )
    (oven / "oven.py").write_text(text, encoding="utf-8")
    first = symbol(oven, "bake")["text"]
    assert first.count("--part 2") == 2
    second = symbol(oven, "bake", part=2)["text"]
    assert second.count("step399 = 399") == 2 and "step398 = " not in second
    with pytest.raises(ContextError, match="use --part N"):
        symbol(oven, "bake", start=500)


def test_the_tool_takes_part_and_from(oven: Path) -> None:
    def ask(**more: object) -> str:
        got = call_tool(oven, "ananke.context.symbol", {"name": "bake", **more})
        details = got["details"]
        assert isinstance(details, dict)
        return str(details["text"])

    assert ask(part=3) == ask(**{"from": 805})
    assert _steps(ask(part=3)) == list(range(799, 899))
    assert _steps(ask(part=3, rev="HEAD")) == list(range(799, 899))


# --- the guard -------------------------------------------------------------------------------------------------


@pytest.fixture
def known(oven: Path) -> Path:
    (oven / ".ananke" / "context").mkdir(parents=True)
    (oven / ".ananke" / "context" / "names.txt").write_text(
        "bake\nOven\n" + "".join(f"tray{i}\n" for i in range(100)), encoding="utf-8"
    )
    return oven


def bash(cwd: Path, command: str) -> Decision:
    return decide(parse("claude-code", {"session_id": "s", "agent_id": "a", "cwd": str(cwd),
                                        "tool_name": "Bash", "tool_input": {"command": command}}))  # fmt: skip


def tool(cwd: Path, **given: object) -> Decision:
    return decide(parse("claude-code", {"session_id": "s", "agent_id": "a", "cwd": str(cwd),
                                        "tool_name": "mcp__ananke__ananke_context_symbol",
                                        "tool_input": given}))  # fmt: skip


def lines(cwd: Path, first: int, last: int) -> Decision:
    given = {"file_path": str(cwd / "oven.py"), "offset": first, "limit": last - first + 1}
    return decide(parse("claude-code", {"session_id": "s", "agent_id": "a", "cwd": str(cwd),
                                        "tool_name": "Read", "tool_input": given}))  # fmt: skip


def test_the_two_limits_are_one() -> None:
    assert reads.MAX_BODY_LINES == MAX_BODY_LINES


def test_lines_the_answer_cut_need_their_slice(known: Path) -> None:
    assert not lines(known, 10, 20).allow
    bash(known, "ananke context symbol bake")
    assert lines(known, 4, 404).allow
    refused = lines(known, 500, 520)
    assert not refused.allow
    assert "ananke context symbol bake --path oven.py --from 500`" in refused.message
    assert "(at most 400 lines, always current)" in refused.message
    bash(known, "ananke context symbol bake --path oven.py --part 2")
    assert lines(known, 500, 520).allow
    assert lines(known, 390, 804).allow  # two answers side by side
    assert "--from 805`" in lines(known, 800, 810).message
    bash(known, "ananke context symbol bake --from=805")
    assert lines(known, 800, 904).allow


def test_a_slice_alone_opens_its_own_lines_only(known: Path) -> None:
    bash(known, "ananke context symbol bake --part 3")
    assert lines(known, 810, 820).allow
    assert not lines(known, 10, 20).allow
    assert not lines(known, 500, 520).allow


def test_the_tool_servers_slices_count(known: Path) -> None:
    tool(known, name="bake", **{"from": 500})
    assert lines(known, 500, 899).allow
    assert not lines(known, 499, 510).allow
    tool(known, name="bake", part=2)
    assert lines(known, 405, 510).allow


def test_a_refused_late_range_names_its_slice_at_once_and_a_miss_opens_it(known: Path) -> None:
    assert "--from 700`" in lines(known, 700, 720).message
    bash(known, "ananke context miss 'where the steps end'")
    assert lines(known, 700, 720).allow
    assert lines(known, 100, 120).allow


def test_a_method_past_the_cut_of_its_class(known: Path) -> None:
    """The class's answer showed its first 400 lines; a method after them has an answer of its own."""
    text = (known / "oven.py").read_text(encoding="utf-8").split("\n")
    early, late = (
        text.index("    def tray2(self):") + 1,
        text.index("    def tray95(self):") + 1,
    )
    bash(known, "ananke context symbol Oven")
    assert lines(known, early, early + 2).allow
    refused = lines(known, late, late + 2)
    assert "ananke context symbol Oven.tray95 --path oven.py` (its whole source" in refused.message
    bash(known, "ananke context symbol Oven --part 2")
    assert lines(known, late, late + 2).allow


@pytest.mark.parametrize(
    ("command", "want"),
    [
        ("ananke context symbol bake --part 2", "--part 2"),
        ("ananke context symbol bake --part=02", "--part 2"),
        ("ananke context symbol --from 805 bake", "--from 805"),
        ("ananke context symbol bake --part 0", ""),
        ("ananke context symbol bake --from x", ""),
        ("ananke context constant RACKS --full --from 9", ""),
        ("ananke context symbol bake", ""),
    ],
)
def test_the_slice_a_command_line_asks_for(command: str, want: str) -> None:
    found = classify(command)
    assert (found.slice, found.asked[:1]) == (want, ("RACKS" if "RACKS" in command else "bake",))
