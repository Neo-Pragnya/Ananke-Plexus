"""Generate docs/reference/tensegrity-traceability.md from the tensegrity crosswalk.

    uv run python scripts/tensegrity_traceability.py            # write the page
    uv run python scripts/tensegrity_traceability.py --check    # exit 1 when the committed page is stale

The page is rendered by ``ananke.plexus.tensegrity.crosswalk.render_traceability`` from
``src/ananke/plexus/tensegrity/crosswalk.yaml``; ``tests/unit/test_tensegrity_traceability.py`` fails when it is
stale.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "src"))

from ananke.plexus.tensegrity.crosswalk import (  # noqa: E402
    TRACEABILITY_PAGE,
    load_crosswalk,
    render_traceability,
)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--check", action="store_true", help="exit 1 when the page is stale")
    parser.add_argument("--crosswalk", type=Path, default=None, help="a crosswalk file")
    parser.add_argument("--output", type=Path, default=REPO / TRACEABILITY_PAGE, help="the page")
    args = parser.parse_args(argv)
    page = render_traceability(load_crosswalk(args.crosswalk))
    current = args.output.read_text(encoding="utf-8") if args.output.exists() else None
    if args.check:
        if current != page:
            print(
                f"{args.output} is stale: run `uv run python scripts/tensegrity_traceability.py`",
                file=sys.stderr,
            )
            return 1
        return 0
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(page, encoding="utf-8")
    print(f"wrote {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
