"""Shell forms the guard resolves: names assigned earlier in the line, transparent prefixes, and a program that is an
unset variable followed by a graph command's shape (docs/reference/graph-first.md §3.1, "Shell forms")."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from dataclasses import replace
from pathlib import Path

import pytest

from ananke.plexus.guard import shell
from ananke.plexus.guard.shell import ShellAction, classify

A = "/opt/tools/bin/ananke"  # any directory: the program counts by its base name
OUT = ShellAction("graph", path="src/a.py", graph_command="outline")
READ = ShellAction("read", path="src/big.py")
OTHER = ShellAction("other")


# ── graph commands: counted, and an outline marks its file ─────────────────────────────────────────

GRAPH_FORMS = [
    (f"A={A}; $A context outline src/a.py", OUT),
    ("$A context outline src/a.py", OUT),  # set earlier in the shell or exported: the shape decides
    ("${A} context outline src/a.py", OUT),
    ('"$A" context outline src/a.py', OUT),
    (f"A={A} && $A context symbol alpha --project /w/r", ShellAction("graph", path="/w/r", graph_command="symbol")),
    (f"env -u CONDA_PREFIX {A} context outline src/a.py", OUT),
    (f"env -i -- PATH=/usr/bin {A} context outline src/a.py", OUT),
    (f"env --unset=CONDA_PREFIX {A} context outline src/a.py", OUT),
    (f"export A={A}; \"$A\" context outline src/a.py", OUT),
    (f"A='{A}'; ${{A}} context callers alpha", ShellAction("graph", graph_command="callers")),
    (f"A={A}\ncd /w/r && env -u CONDA_PREFIX $A context outline src/a.py",
     ShellAction("graph", path="/w/r/src/a.py", graph_command="outline")),
    (f"D=/w/r; A={A}; cd $D && $A context outline src/a.py",
     ShellAction("graph", path="/w/r/src/a.py", graph_command="outline")),
    (f"A=/bin/true; A={A}; $A context outline src/a.py", OUT),  # the second assignment wins
    (f"F=src/a.py; A={A}; $A context outline $F", OUT),
    ("A=$(command -v ananke); $A context outline src/a.py", OUT),  # unknown value: the shape decides
    ("A=`command -v ananke`; $A context outline src/a.py", OUT),
    (f"A={A}; $A context miss \"why\" --target src/a.py", ShellAction("miss", target="src/a.py")),
    ('$A context miss "why" --target src/a.py', ShellAction("miss", target="src/a.py")),
    (f"command {A} context outline src/a.py", OUT),
    (f"nice -n 5 {A} context outline src/a.py", OUT),
    (f"time -p {A} context outline src/a.py", OUT),
    (f"nohup {A} context outline src/a.py", OUT),
    (f"FOO=1 BAR=2 {A} context outline src/a.py", OUT),
]  # fmt: skip

NOT_GRAPH_FORMS = [
    ('echo "ananke context outline src/a.py"', OTHER),  # a quoted string that only contains it
    ("printf '%s' '$A context outline src/a.py'", OTHER),
    ("cat <<'EOF' > notes.txt\nananke context outline src/a.py\nEOF", ShellAction("edit", path="notes.txt")),
    ("'$A' context outline src/a.py", OTHER),  # single-quoted: a program literally named $A
    ("$A context outline src/a.py > out.txt", ShellAction("edit", path="out.txt")),  # writes a file
    ("$A context frobnicate src/a.py", OTHER),
    ("$A work claim T1 --files src/a.py", OTHER),  # `ananke work` is not a guard action in any form
    ("$A src/a.py", OTHER),
    (f"sudo {A} context outline src/a.py", OTHER),  # prefixes outside the closed list are not transparent
    (f"timeout 5 {A} context outline src/a.py", OTHER),
    (f"xargs {A} context outline src/a.py", OTHER),
    (f"stdbuf -oL {A} context outline src/a.py", OTHER),
    (f"env -C /w {A} context outline src/a.py", OTHER),  # an env option the list does not know
    (f"command -v {A} context outline src/a.py", OTHER),  # prints, does not run
]  # fmt: skip


# ── commands the guard refuses: the same resolution, never a new way through ──────────────────────

REFUSED_FORMS = [
    ("C=cat; $C src/big.py", READ),
    ("C=cat\n$C src/big.py", READ),
    ("env cat src/big.py", READ),
    ("env -i cat src/big.py", READ),
    ("env -u HOME cat src/big.py", READ),
    ("command cat src/big.py", READ),
    ("nice -n 5 cat src/big.py", READ),
    ("nohup cat src/big.py", READ),
    ("time -p cat src/big.py", READ),
    ("F=src/big.py; cat $F", READ),
    ('F=src/big.py; cat "${F}"', READ),
    ("export F=src/big.py && less $F", ShellAction("read", path="src/big.py")),
    ("D=src; cat $D/big.py", READ),
    ('C=cat; F=src/big.py; env $C "$F"', READ),
    ("A=less; A=cat; $A src/big.py", READ),
    ("D=/w/r; cd $D && cat src/big.py", ShellAction("read", path="/w/r/src/big.py")),
    ("F=src/big.py; sed -n '1,$p' $F", READ),
    ("R='1,$p'; sed -n \"$R\" src/big.py", READ),
    ("K=5000; head -n $K src/big.py", ShellAction("ranged_read", path="src/big.py", span=5000)),
    ("F=src/big.py; cat $F | head -n 5000", ShellAction("ranged_read", path="src/big.py", span=5000)),
    ("N=fresh_graph; grep -rn $N src", ShellAction("search", path="src", pattern="fresh_graph")),
    ('P=claim; rg -n "$P" src', ShellAction("search", path="src", pattern="claim")),
    ("G=grep; $G -rn fresh_graph src", ShellAction("search", path="src", pattern="fresh_graph")),
    # what stays as today: a value the line does not give is not guessed (the read of "$F" is of no file)
    ("cat $UNKNOWN", ShellAction("read", path="$UNKNOWN")),
    ("F=$(ls src); cat $F", ShellAction("read", path="$F")),
    ('F="src/a b.py"; cat "$F"', ShellAction("read", path="$F")),
    ("F=src/big.py; cat '$F'", ShellAction("read", path="$F")),  # single-quoted: a file literally named $F
    ("F=src/big.py; cat \\$F", ShellAction("read", path="$F")),
    ("C=cat $C src/big.py", OTHER),  # C is set for that command only, after its words are expanded
    ("(C=cat); $C src/big.py", OTHER),  # a subshell's assignment does not stay
    ("C=cat & $C src/big.py", OTHER),
    ("C=cat | $C src/big.py", OTHER),
    ("false || C=cat; $C src/big.py", OTHER),
    ("C=cat; unset C; $C src/big.py", OTHER),
    ("$C src/big.py", OTHER),
]  # fmt: skip


@pytest.mark.parametrize(("command", "expected"), GRAPH_FORMS + NOT_GRAPH_FORMS + REFUSED_FORMS)
def test_shell_form(command: str, expected: ShellAction) -> None:
    found = replace(classify(command), lines=None, asked=(), file=None, commit="", pair=None)
    assert found == expected


def test_transparent_prefixes_are_a_closed_list() -> None:
    """A prefix treated as transparent lets the next word count as a graph command; adding one is a decision."""
    assert set(shell._TRANSPARENT) == {"env", "command", "nice", "time", "nohup", "exec", "builtin"}


@pytest.mark.parametrize("prefix", ["sudo", "doas", "timeout 5", "xargs", "watch", "strace", "chronic", "caffeinate",
                                    "stdbuf -oL", "ionice -c3", "flock /tmp/x", "script -q /dev/null", "bash -c"])  # fmt: skip
def test_an_unlisted_prefix_is_not_transparent(prefix: str) -> None:
    assert classify(f"{prefix} {A} context outline src/a.py").action == "other"


# ── end to end, through the hook entry, in a scratch repository ────────────────────────────────────

BIG = "".join(f"def f{i}():\n    return {i}\n\n" for i in range(120))


def _hook(
    home: Path, root: Path, session: str, tool: str, tool_input: dict[str, object]
) -> subprocess.CompletedProcess[str]:
    payload = {
        "session_id": session,
        "cwd": str(root),
        "hook_event_name": "PreToolUse",
        "tool_name": tool,
        "tool_input": tool_input,
    }
    return subprocess.run(
        [sys.executable, "-c", "import sys; from ananke.plexus.guard import main; sys.exit(main())", "claude-code"],
        input=json.dumps(payload), capture_output=True, text=True, timeout=60, cwd=root,
        env={**os.environ, "HOME": str(home), "PYTHONWARNINGS": "ignore"},
    )  # fmt: skip


def test_hook_honours_an_outline_run_through_a_variable(tmp_path: Path) -> None:
    root, home = tmp_path / "r", tmp_path / "home"
    home.mkdir()
    (root / "src").mkdir(parents=True)
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    (root / "src" / "big.py").write_text(BIG, encoding="utf-8")
    (root / ".ananke" / "context").mkdir(parents=True)
    (root / ".ananke" / "context" / "names.txt").write_text("f1\n", encoding="utf-8")
    read = {"file_path": str(root / "src" / "big.py")}

    outline = _hook(home, root, "s1", "Bash", {"command": f"A={A}; $A context outline src/big.py"})
    assert outline.returncode == 0, outline.stderr
    after = _hook(home, root, "s1", "Read", read)
    assert after.returncode == 0, after.stderr

    without = _hook(home, root, "s2", "Read", read)
    assert without.returncode == 2
    assert without.stderr.startswith("ananke: src/big.py has 360 lines.")

    exported = _hook(
        home, root, "s3", "Bash", {"command": "env -u CONDA_PREFIX $A context outline src/big.py"}
    )
    assert exported.returncode == 0, exported.stderr
    assert _hook(home, root, "s3", "Read", read).returncode == 0

    through_var = _hook(home, root, "s4", "Bash", {"command": "C=cat; $C src/big.py"})
    assert through_var.returncode == 2
    assert through_var.stderr.startswith("ananke: src/big.py has 360 lines.")
