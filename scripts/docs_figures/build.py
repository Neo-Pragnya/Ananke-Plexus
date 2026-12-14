#!/usr/bin/env python3
# Ported from the Dhrithi docs figure kit (Dhrithi/scripts/docs_figures/build.py, MIT, Neo Pragnya).
# Local changes for Ananke Plexus: figures, walkthroughs and the shared example data (no explainer data or
# generated page regions); only this kit's walkthroughs (tensegrity-*) are compared in docs/assets/flows/, whose
# other files are hand-written; `examples` takes example names.
"""Regenerate or check every docs figure and terminal walkthrough of the SAMYA and Dhrithi integration from real runs.

    python scripts/docs_figures/build.py write            # data, figures, walkthroughs (make docs-figures)
    python scripts/docs_figures/build.py check            # regenerate into a temp folder, fail on any difference
                                                          #   and re-run every walkthrough command (make docs-figures-check)
    python scripts/docs_figures/build.py check --no-rerun # the same without re-running walkthrough commands (any OS)
    python scripts/docs_figures/build.py capture [ID...]  # re-run walkthrough sessions and record their real output
    python scripts/docs_figures/build.py examples [--update] [NAME...]   # run examples/tensegrity/ and the checked doc blocks
    python scripts/docs_figures/build.py list             # what is registered

Run it with a Python that has ananke-plexus and its tensegrity extra installed (`uv run python ...` in this
repository). Standard library only, plus ananke-plexus, samya and dhrithi.
"""

from __future__ import annotations

import filecmp
import importlib
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import checker  # noqa: E402
import flows  # noqa: E402
import realdata  # noqa: E402
from palette import check_palette  # noqa: E402
from registry import FIGURES  # noqa: E402

import examples  # noqa: E402

REPO = HERE.parents[1]
FIG_DIR = Path("docs/assets/figures")
FLOW_DIR = Path("docs/assets/flows")
FLOW_GLOB = (
    "tensegrity-*.svg"  # the other walkthroughs in docs/assets/flows/ are hand-written (flows/src/)
)


def load_generators() -> None:
    for mod in sorted(HERE.glob("fig_*.py")):
        importlib.import_module(mod.stem)


def write_all(root: Path) -> list[str]:
    """Write every figure and walkthrough under ``root`` (the repository, or a temp folder for the check)."""
    problems: list[str] = []
    for name, fn in sorted(FIGURES.items()):
        svg = fn()
        problems.extend(checker.check_svg(svg, f"figure {name}", kind="figure"))
        out = root / FIG_DIR / f"{name}.svg"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(svg, encoding="utf-8", newline="\n")
    for _path, spec in flows.load_specs():
        if not Path(f"{spec['id']}.svg").match(FLOW_GLOB):
            problems.append(f"flow {spec['id']}: walkthrough ids must match {FLOW_GLOB}")
        svg = flows.render(spec)
        problems.extend(checker.check_svg(svg, f"flow {spec['id']}", kind="flow"))
        out = root / FLOW_DIR / f"{spec['id']}.svg"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(svg, encoding="utf-8", newline="\n")
    return problems


def _listing(root: Path) -> set[Path]:
    found: set[Path] = set()
    for d, pattern in ((FIG_DIR, "*.svg"), (FLOW_DIR, FLOW_GLOB)):
        found.update(p.relative_to(root) for p in (root / d).glob(pattern))
    return found


def check(*, with_flows: bool = True) -> list[str]:
    """Problems with the committed outputs. ``with_flows=False`` skips re-running the walkthrough commands (they
    need /bin/sh); the walkthrough SVGs are still re-rendered from their recorded specs and compared."""
    problems = check_palette() + realdata.sync(update=False)
    if with_flows:
        for _path, spec in flows.load_specs():
            problems.extend(flows.compare(spec))
    with tempfile.TemporaryDirectory(prefix="ananke-figures-") as tmp:
        root = Path(tmp)
        problems.extend(write_all(root))
        fresh, committed = _listing(root), _listing(REPO)
        for rel in sorted(fresh - committed):
            problems.append(f"{rel} is not committed (run: make docs-figures)")
        for rel in sorted(committed - fresh):
            problems.append(f"{rel} has no generator (delete it, or register its generator)")
        for rel in sorted(fresh & committed):
            if not filecmp.cmp(root / rel, REPO / rel, shallow=False):
                problems.append(f"{rel} differs from a fresh run (run: make docs-figures)")
    return problems


def main(argv: list[str]) -> int:
    cmd = argv[0] if argv else "check"
    if cmd in ("write", "check", "list"):
        load_generators()  # the generators import samya and dhrithi; `examples` and `capture` do not need them
    if cmd == "write":
        problems = check_palette() + realdata.sync(update=True) + write_all(REPO)
        print(f"figures: {len(FIGURES)}  walkthroughs: {len(flows.load_specs())}")
    elif cmd == "check":
        problems = check(with_flows="--no-rerun" not in argv)
        if not problems:
            print(
                f"docs figures: {len(FIGURES)} figures, {len(flows.load_specs())} walkthroughs and the example "
                "data match fresh runs"
            )
    elif cmd == "capture":
        wanted = set(argv[1:])
        for path, spec in flows.load_specs():
            if not wanted or spec["id"] in wanted:
                flows.capture(path, spec)
                print(f"captured {path.relative_to(REPO)}")
        problems = []
    elif cmd == "examples":
        names = [a for a in argv[1:] if not a.startswith("--")]
        problems = examples.check(update="--update" in argv, names=names or None)
        if not problems:
            n = len(examples.example_files(names or None))
            print(
                f"examples: {n} examples"
                + ("" if names else " and every checked doc block")
                + " match"
            )
    elif cmd == "list":
        print("figures:", *sorted(FIGURES), sep="\n  ")
        print("walkthroughs:", *(s["id"] for _p, s in flows.load_specs()), sep="\n  ")
        problems = []
    else:
        print(__doc__)
        return 2
    for p in problems:
        print(p)
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
