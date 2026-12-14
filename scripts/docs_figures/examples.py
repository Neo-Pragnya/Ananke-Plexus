# Ported from the Dhrithi docs figure kit (Dhrithi/scripts/docs_figures/examples.py, MIT, Neo Pragnya).
# Local changes for Ananke Plexus: the checked examples are those in examples/tensegrity/ (data/ and expected/
# aside); `check` takes example names to run a subset (the two that need neither package run everywhere); console
# blocks name their data folder relative to examples/; temporary paths are replaced in their resolved form too.
"""Checked examples, and the code blocks in docs/ that quote them or show console output.

Examples: every ``examples/tensegrity/*.py`` runs with the Python under test (``python -I``), from the folder it
lives in, and must print exactly ``examples/tensegrity/expected/<name>.txt`` (stdout and stderr together; a
non-zero exit adds a last line ``[exit status N]``).

Docs: in any ``docs/**/*.md`` and in ``README.md``, an HTML comment right before a fenced block ties the block to
something real (paths are relative to ``examples/``):

    <!-- example: tensegrity/first_record.py -->     the next fenced block is that file, byte for byte
    <!-- expected: tensegrity/first_record.py -->    the next fenced block is that example's expected output
    <!-- console: tensegrity/data -->                the next ```console block runs: each "$ cmd" line runs in a
                                                    fresh copy of that folder (in order, one folder per block),
                                                    and the lines after it must be exactly what it printed.
                                                    "$ echo $?" prints the previous command's exit status.

GitHub hides the comments; the site's sanitizer drops them. ``update`` rewrites quoted blocks and expected files
from the real runs; ``check`` fails on any difference.
"""

from __future__ import annotations

import re
import subprocess
import sys
import tempfile
from pathlib import Path

from flows import run_env, scrub

REPO = Path(__file__).resolve().parents[2]
EXAMPLES = REPO / "examples"
CHECKED = EXAMPLES / "tensegrity"
DOCS = REPO / "docs"

# Examples that need neither samya nor dhrithi (they run in every test environment).
CORE_ONLY = ("observed_join", "reconcile_lost_ack")

MARK = re.compile(r"^<!--\s*(example|expected|console):\s*(\S+)\s*-->\s*$")
FENCE = re.compile(r"^(```+|~~~+)(.*)$")


def example_files(names: list[str] | None = None) -> list[Path]:
    files = sorted(CHECKED.glob("*.py"))
    if names:
        unknown = sorted(set(names) - {p.stem for p in files})
        if unknown:
            raise SystemExit(
                f"no example named {', '.join(unknown)} in {CHECKED.relative_to(REPO)}"
            )
        files = [p for p in files if p.stem in names]
    return files


def expected_path(example: Path) -> Path:
    return example.parent / "expected" / f"{example.stem}.txt"


def run_example(example: Path) -> str:
    proc = subprocess.run(  # noqa: S603 - our own example files, run with this Python
        [sys.executable, "-I", example.name],
        cwd=example.parent,
        env=run_env(),
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
        timeout=300,
    )
    out = proc.stdout + proc.stderr
    if proc.returncode != 0:
        out += f"[exit status {proc.returncode}]\n"
    return out


def run_console(block: list[str], data: str) -> list[str]:
    """Run the "$ " lines of a console block; return the block as it should read."""
    import shutil

    out: list[str] = []
    with tempfile.TemporaryDirectory(prefix="ananke-console-") as tmp:
        work = Path(tmp) / "work"
        shutil.copytree(EXAMPLES / data, work)
        last = 0
        for line in block:
            if not line.startswith("$ "):
                continue
            cmd = line[2:]
            out.append(line)
            if cmd.strip() == "echo $?":
                out.append(str(last))
                continue
            proc = subprocess.run(  # noqa: S603 - console blocks written in our own docs
                ["/bin/sh", "-c", cmd],
                cwd=work,
                env=run_env(),
                capture_output=True,
                text=True,
                encoding="utf-8",
                check=False,
                timeout=300,
            )
            last = proc.returncode
            out.extend(scrub(proc.stdout + proc.stderr, tmp).splitlines())
    return out


def _blocks(text: str) -> list[tuple[str, str, int, int]]:
    """(kind, arg, first content line, end line) for each marked fenced block; line numbers 0-based."""
    lines = text.split("\n")
    found = []
    i = 0
    while i < len(lines):
        m = MARK.match(lines[i])
        if m:
            j = i + 1
            while j < len(lines) and not lines[j].strip():
                j += 1
            f = FENCE.match(lines[j]) if j < len(lines) else None
            if not f:
                raise SystemExit(f"marker {lines[i]!r} is not followed by a fenced block")
            fence = f.group(1)
            k = j + 1
            while k < len(lines) and lines[k].rstrip() != fence:
                k += 1
            found.append((m.group(1), m.group(2), j + 1, k))
            i = k
        i += 1
    return found


def wanted(kind: str, arg: str, current: list[str]) -> list[str]:
    if kind == "example":
        return (EXAMPLES / arg).read_text(encoding="utf-8").rstrip("\n").split("\n")
    if kind == "expected":
        return expected_path(EXAMPLES / arg).read_text(encoding="utf-8").rstrip("\n").split("\n")
    return run_console(current, arg)


def docs_problems(update: bool) -> list[str]:
    problems = []
    for md in [*sorted(DOCS.rglob("*.md")), REPO / "README.md"]:
        text = md.read_text(encoding="utf-8")
        blocks = _blocks(text)
        if not blocks:
            continue
        lines = text.split("\n")
        changed = False
        for kind, arg, start, end in reversed(blocks):
            current = lines[start:end]
            want = wanted(kind, arg, current)
            if current != want:
                if update:
                    lines[start:end] = want
                    changed = True
                else:
                    problems.append(
                        f"{md.relative_to(REPO)}:{start}: {kind} block {arg!r} differs from the real run"
                    )
        if changed:
            md.write_text("\n".join(lines), encoding="utf-8", newline="\n")
    return problems


def check(update: bool = False, names: list[str] | None = None) -> list[str]:
    """Run the examples (all, or those named) and, when all run, the checked doc blocks."""
    problems = []
    for ex in example_files(names):
        exp = expected_path(ex)
        got = run_example(ex)
        if update:
            exp.parent.mkdir(exist_ok=True)
            exp.write_text(got, encoding="utf-8", newline="\n")
        elif not exp.exists():
            problems.append(f"{exp.relative_to(REPO)} is missing (run: make examples-update)")
        elif exp.read_text(encoding="utf-8") != got:
            problems.append(
                f"{ex.relative_to(REPO)} prints something other than {exp.relative_to(REPO)}"
            )
    if not names:
        problems.extend(docs_problems(update))
    return problems
