"""Shell command classification for the guard (docs/reference/graph-first.md §3.1, steps 3-6)."""

from __future__ import annotations

from dataclasses import replace

import pytest

from ananke.plexus.guard.shell import ShellAction, classify, patch_paths


def kind(command: str) -> ShellAction:
    """The line's class without the details P28 added (the lines of a range, what a graph command asks): those have
    their own tests in test_gf_p28_guard.py."""
    return replace(classify(command), lines=None, asked=(), file=None, commit="", pair=None)


@pytest.mark.parametrize(
    ("command", "expected"),
    [
        ("cat src/app.py", ShellAction("read", path="src/app.py")),
        ("cat -n src/app.py", ShellAction("read", path="src/app.py")),
        ("less src/app.py", ShellAction("read", path="src/app.py")),
        ("bat src/app.py", ShellAction("read", path="src/app.py")),
        ("more src/app.py", ShellAction("read", path="src/app.py")),
        ("head -50 src/app.py", ShellAction("ranged_read", path="src/app.py", span=50)),
        ("head -n 50 src/app.py", ShellAction("ranged_read", path="src/app.py", span=50)),
        ("tail -n 20 src/app.py", ShellAction("ranged_read", path="src/app.py", span=20)),
        ("sed -n 1,80p src/app.py", ShellAction("ranged_read", path="src/app.py", span=80)),
        ("sed -n '120,200p' src/app.py", ShellAction("ranged_read", path="src/app.py", span=81)),
        ("sed -n 42p src/app.py", ShellAction("ranged_read", path="src/app.py", span=1)),
        ("awk 'NR>=10 && NR<=40' src/app.py", ShellAction("ranged_read", path="src/app.py")),
        ("bat -r 10:40 src/app.py", ShellAction("ranged_read", path="src/app.py")),
        ("cat src/app.py | head -40", ShellAction("ranged_read", path="src/app.py", span=40)),
        ("cat -n src/app.py | sed -n 10,20p", ShellAction("ranged_read", path="src/app.py")),
        ("cat src/app.py 2>&1 | tail -5", ShellAction("ranged_read", path="src/app.py", span=5)),
        (
            "cat src/app.py | grep -n Board",
            ShellAction("search", path="src/app.py", pattern="Board", piped_read=True),
        ),
    ],
)
def test_reads(command: str, expected: ShellAction) -> None:
    assert kind(command) == expected


@pytest.mark.parametrize(
    ("command", "pattern", "path"),
    [
        ("grep -rn Board src", "Board", "src"),
        ("grep -rnw Board src/ --include=*.py", "Board", "src/"),
        ("grep -e Board src", "Board", "src"),
        ("grep -A3 -B 2 'def claim' src/board.py", "def claim", "src/board.py"),
        ("grep -rn 'reason=\"timeout\"' .", 'reason="timeout"', "."),
        ("rg Board", "Board", None),
        ("rg -n -t py Board src", "Board", "src"),
        ("rg -g '*.py' -C 2 'claim(' src", "claim(", "src"),
        ("rg -e Board -- src", "Board", "src"),
        ("git grep -n Board", "Board", None),
        ("git grep -n Board -- src/x", "Board", "src/x"),
        ("ag Board lib", "Board", "lib"),
        ("egrep -n 'a|b' f.py", "a|b", "f.py"),
    ],
)
def test_searches(command: str, pattern: str, path: str | None) -> None:
    # include filters (--include, -t, -g) are pinned in test_gf_guard_search_names.py
    assert replace(classify(command), filters=()) == ShellAction(
        "search", path=path, pattern=pattern
    )


def test_search_with_two_patterns_keeps_both_one_per_line() -> None:
    found = classify("grep -e Board -e claim src")
    assert found.action == "search" and found.pattern == "Board\nclaim"


def test_search_pattern_from_file_is_not_known() -> None:
    assert classify("grep -f patterns.txt src").pattern is None


@pytest.mark.parametrize(
    ("command", "expected"),
    [
        ("cd /repo/b && cat src/app.py", ShellAction("read", path="/repo/b/src/app.py")),
        (
            "cd /repo/b; grep -rn Board src",
            ShellAction("search", path="/repo/b/src", pattern="Board"),
        ),
        ("cd /repo/b && rg Board", ShellAction("search", path="/repo/b", pattern="Board")),
        ("cd ../b && head -5 x.py", ShellAction("ranged_read", path="../b/x.py", span=5)),
        ("cd /repo/b && cd sub && cat x.py", ShellAction("read", path="/repo/b/sub/x.py")),
        ("cd /repo/b && cat /abs/x.py", ShellAction("read", path="/abs/x.py")),
        ("git -C /repo/b grep -n Board", ShellAction("search", path="/repo/b", pattern="Board")),
        (
            "git -C /repo/b grep -n Board -- src",
            ShellAction("search", path="/repo/b/src", pattern="Board"),
        ),
        ("FOO=1 cat src/app.py", ShellAction("read", path="src/app.py")),
    ],
)
def test_leading_cd_and_git_dash_c(command: str, expected: ShellAction) -> None:
    assert kind(command) == expected


def test_cd_to_a_variable_is_not_guessed() -> None:
    assert classify('cd "$WORK" && cat x.py').action == "other"


@pytest.mark.parametrize(
    ("command", "graph_command", "path"),
    [
        ("ananke context outline src/app.py", "outline", "src/app.py"),
        ("/opt/venv/bin/ananke context outline src/app.py", "outline", "src/app.py"),
        ("ananke context outline src/app.py --project /repo/b", "outline", "/repo/b/src/app.py"),
        ("ananke context outline --project=/repo/b src/app.py", "outline", "/repo/b/src/app.py"),
        ("cd /repo/b && ananke context outline src/app.py", "outline", "/repo/b/src/app.py"),
        ("uv run ananke context outline src/app.py", "outline", "src/app.py"),
        ("python -m ananke context outline src/app.py", "outline", "src/app.py"),
        ("ananke context symbol Board", "symbol", None),
        ("ananke context callers Board --project /repo/b", "callers", "/repo/b"),
        ("ananke context literal 'timeout'", "literal", None),
        ("ananke context map", "map", None),
    ],
)
def test_graph_commands(command: str, graph_command: str, path: str | None) -> None:
    assert kind(command) == ShellAction("graph", path=path, graph_command=graph_command)


def test_other_ananke_commands_are_not_graph_calls() -> None:
    assert classify("ananke context enable --hooks").action == "other"
    assert classify("ananke context usage").action == "other"


@pytest.mark.parametrize(
    ("command", "target", "path"),
    [
        ('ananke context miss "who sets the reason word" --target Board', "Board", None),
        ("ananke context miss 'q' --target=src/app.py", "src/app.py", None),
        ('ananke context miss "q" --target src/app.py --project /repo/b', "src/app.py", "/repo/b"),
        ('cd /repo/b && ananke context miss "q" --target x.py', "x.py", "/repo/b"),
        ('ananke context miss "q"', None, None),
    ],
)
def test_miss(command: str, target: str | None, path: str | None) -> None:
    assert classify(command) == ShellAction("miss", path=path, target=target)


def test_miss_without_a_valid_question_is_not_a_miss() -> None:
    assert classify("ananke context miss --target x.py").action == "other"
    assert classify("ananke context miss '" + "x" * 401 + "' --target x.py").action == "other"


@pytest.mark.parametrize(
    ("command", "path"),
    [
        ("sed -i 's/a/b/' src/app.py", "src/app.py"),
        ("echo hi > src/app.py", "src/app.py"),
        ("printf x >> notes/a.md", "notes/a.md"),
        ("tee src/app.py < /dev/null", "src/app.py"),
        ("cat > src/new.py <<'EOF'\nprint('it''s')\nEOF", "src/new.py"),
        ("cd /repo/b && echo x > y.py", "/repo/b/y.py"),
    ],
)
def test_edit_like(command: str, path: str) -> None:
    assert classify(command) == ShellAction("edit", path=path)


def test_apply_patch_names_every_file() -> None:
    command = (
        "apply_patch <<'EOF'\n*** Begin Patch\n*** Update File: src/a.py\n@@\n-x\n+y\n"
        "*** Add File: src/b.py\n+z\n*** End Patch\nEOF"
    )
    assert classify(command) == ShellAction("edit", path="src/a.py")
    assert patch_paths(command) == ["src/a.py", "src/b.py"]


@pytest.mark.parametrize(
    "command",
    [
        "ls -la",
        "pytest -q",
        "git status",
        "python -c \"open('x.py').read()\"",
        "echo hello 2>/dev/null",
        "",
        "cat <<EOF\nhello\nEOF",
        "grep",
        "cat 'unbalanced",
    ],
)
def test_other(command: str) -> None:
    assert classify(command).action == "other"


def test_heredoc_body_is_not_classified() -> None:
    assert classify("python - <<'EOF'\ncat src/app.py\nEOF").action == "other"


def test_first_command_that_matters_wins() -> None:
    assert classify("ls && cat src/app.py").action == "read"
    assert classify("ananke context outline a.py && cat a.py").action == "graph"
    assert classify('ananke context miss "q" --target a.py && cat a.py').action == "miss"
    assert classify("cat a.py\ngrep -n Board b.py").action == "read"
