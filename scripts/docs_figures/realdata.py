# Ported from the Dhrithi docs figure kit (Dhrithi/scripts/docs_figures/realdata.py, MIT, Neo Pragnya).
# Local changes for Ananke Plexus: the shared inputs are examples/tensegrity/data/, copied byte for byte from the
# guide fixtures (tests/fixtures/tensegrity/guide/) plus a few files derived from them here; `sync` writes or
# checks that folder.
"""The inputs figures, walkthroughs and the checked examples share: ``examples/tensegrity/data/``.

Figures read the same files the examples read, so a figure, an example and a walkthrough on one page show the same
release, digest and status. Every file is synthetic.

- Copied byte for byte from ``tests/fixtures/tensegrity/guide/``: the requirement set, the receipt and decision
  event (Dhrithi wire records), the SAMYA model and scenarios, and the six Plexus traces.
- Derived here (``build.py write`` writes them, ``build.py check`` fails when they differ):
  ``candidates/<case>.json`` (the regression candidate the guide builds from each Lab case, as the guide tests
  do), ``release-r8/`` (a second release: revision r8 with limit 2 at deployment guide-canary-02, the receipt
  naming the bundle dhrithi compiles from it) and ``late-a.json`` (a deployment-A decision event uploaded after
  release B, admissible only under A's limit 3).
- Written by hand: ``observed.yaml`` (the observed-topology input) and ``README.md``.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[2]
GUIDE = REPO / "tests" / "fixtures" / "tensegrity" / "guide"
DATA = REPO / "examples" / "tensegrity" / "data"

RELEASE_ID = "guide-r7"
DEPLOYMENT_ID = "guide-canary-01"
CASES = ("recovered", "late", "stale", "unrecovered", "recovered-incomplete", "recovered-trace-r6")

COPIED: dict[str, str] = {
    "requirements.json": "dhrithi/requirements.json",
    "receipt.json": "wire/receipt.json",
    "decision.json": "wire/decision.json",
    "model.json": "samya/model.json",
    "model-headroom6.json": "samya/model-headroom6.json",
    "scenario-r7.json": "samya/scenario-r7.json",
    "scenario-r6.json": "samya/scenario-r6.json",
    **{f"traces/{c}.json": f"traces/{c}.json" for c in CASES},
}
HAND_WRITTEN = ("observed.yaml", "README.md")


def _pretty(doc: Any) -> bytes:
    return (json.dumps(doc, indent=2, ensure_ascii=False) + "\n").encode("utf-8")


def guide(rel: str) -> Any:
    return json.loads((GUIDE / rel).read_text(encoding="utf-8"))


def candidate(name: str, bundle_sha256: str) -> dict[str, Any]:
    """The regression candidate the guide example builds for a Lab case or perturbation."""
    rel = f"lab/perturbations/{name}.json" if "-" in name else f"lab/cases/{name}.json"
    return {
        "schema": "dhrithi.regression-candidate/1",
        "candidate_id": name,
        "synthetic_request": "Find guide section G-17",
        "incident": {
            "incident_ids": [f"synthetic-{name}"],
            "run_id": f"run-{name}",
            "release_id": RELEASE_ID,
            "bundle_sha256": bundle_sha256,
        },
        "raw": guide(rel),
    }


def wanted() -> dict[str, bytes]:
    """Every generated file of ``examples/tensegrity/data/`` (relative path -> bytes)."""
    import dhrithi

    files = {dest: (GUIDE / src).read_bytes() for dest, src in COPIED.items()}
    req = guide("dhrithi/requirements.json")
    bundle_a = dhrithi.compile_contract(req, RELEASE_ID).bundle_sha256
    for name in CASES:
        files[f"candidates/{name}.json"] = _pretty(candidate(name, bundle_a))
    req_b = json.loads(json.dumps(req))
    req_b["sources"][0]["revision"] = "r8"
    req_b["obligations"][0]["bound"]["limit"] = 2
    bundle_b = dhrithi.compile_contract(req_b, "guide-r8").bundle_sha256
    receipt_b = guide("wire/receipt.json")
    receipt_b.update(bundle_sha256=bundle_b, release_id="guide-r8", deployment_id="guide-canary-02")
    files["release-r8/requirements.json"] = _pretty(req_b)
    files["release-r8/receipt.json"] = _pretty(receipt_b)
    late = guide("wire/decision.json")
    late.update(
        event_id="evt-late-a", current=2, requested_increment=1, action="admit_before_dispatch"
    )
    files["late-a.json"] = _pretty(late)
    return dict(sorted(files.items()))


def sync(update: bool) -> list[str]:
    """Write (``update``) or check the generated files of the data folder; return problems."""
    problems = []
    want = wanted()
    for rel, data in want.items():
        path = DATA / rel
        if update:
            path.parent.mkdir(parents=True, exist_ok=True)
            if not path.exists() or path.read_bytes() != data:
                path.write_bytes(data)
        elif not path.exists():
            problems.append(f"examples/tensegrity/data/{rel} is missing (run: make docs-figures)")
        elif path.read_bytes() != data:
            problems.append(
                f"examples/tensegrity/data/{rel} differs from its source (run: make docs-figures)"
            )
    present = {
        p.relative_to(DATA).as_posix()
        for p in DATA.rglob("*")
        if p.is_file() and "__pycache__" not in p.parts
    }
    for rel in sorted(present - set(want) - set(HAND_WRITTEN)):
        problems.append(
            f"examples/tensegrity/data/{rel} has no source (delete it, or add it to realdata.py)"
        )
    for rel in HAND_WRITTEN:
        if rel not in present:
            problems.append(f"examples/tensegrity/data/{rel} is missing")
    return problems


def load(rel: str) -> Any:
    """A fresh parsed copy of ``examples/tensegrity/data/<rel>``."""
    return json.loads((DATA / rel).read_text(encoding="utf-8"))
