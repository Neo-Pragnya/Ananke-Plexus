"""Regenerate the derived guide fixtures and DIGESTS.json. Synthetic data only.

    uv run --frozen python tests/fixtures/tensegrity/guide/regenerate.py            # derived files + digests
    uv run --frozen python tests/fixtures/tensegrity/guide/regenerate.py --expected # also expected.json (needs
                                                                                    # samya and dhrithi installed)

Vendored files (``lab/cases``, ``wire``, ``conformance``, ``dhrithi/requirements.json``) are copied byte for byte and
never written here. ``lab/regress`` holds Plexus's own synthetic cases for the degraded-outcome and full-answer-control
oracles; they are written by hand, not here. Derived files:

- ``lab/perturbations/``: the recovered case with the mirror's revision changed to r6, and marked incomplete.
- ``samya/``: the guide capacity model (mirror 50 capacity, 35 used; optionally a shared index with headroom 6) and
  the outage scenario (30 displaced reads/min) with the route mask open (r7 mirror) and closed (r6 mirror).
- ``traces/``: one canonical Plexus ``AgentTrace`` per case and perturbation, built with the guide mapping (a
  timeout span carries ``error``, a mirror span carries ``recovery``; start time = the event's second).
- ``expected.json``: what the real packages and Plexus's native evaluator return on these inputs.
"""

from __future__ import annotations

import argparse
import copy
import hashlib
import importlib.metadata
import json
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
CASES = ("recovered", "late", "stale", "unrecovered")
RELEASE_ID = "guide-r7"
DEPLOYMENT_ID = "guide-canary-01"
UNIT = "reads/min"


def _write(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def _read(rel: str) -> Any:
    return json.loads((HERE / rel).read_text(encoding="utf-8"))


def perturbations() -> dict[str, dict[str, Any]]:
    base = _read("lab/cases/recovered.json")
    r6 = copy.deepcopy(base)
    r6["id"] = "recovered-trace-r6"
    r6["events"][1]["revision"] = "r6"
    incomplete = copy.deepcopy(base)
    incomplete["id"] = "recovered-incomplete"
    incomplete["complete"] = False
    return {"recovered-trace-r6": r6, "recovered-incomplete": incomplete}


def samya_documents() -> dict[str, dict[str, Any]]:
    route = {"id": "mirror", "capacity": 50, "used": 35}
    model = {
        "schema": "samya.capacity-model/1",
        "model_id": "guide-mirror",
        "unit": UNIT,
        "routes": [route],
    }
    headroom6 = copy.deepcopy(model)
    headroom6["routes"][0]["resources"] = ["shared-index"]
    headroom6["resources"] = [{"id": "shared-index", "headroom": 6}]

    def scenario(open_mask: bool) -> dict[str, Any]:
        return {
            "schema": "samya.outage-scenario/1",
            "scenario_id": "primary-timeout",
            "demand": 30,
            "unit": UNIT,
            "fallback_routes": ["mirror"],
            "eligibility": {"mirror": open_mask},
        }

    return {
        "model": model,
        "model-headroom6": headroom6,
        "scenario-r7": scenario(True),
        "scenario-r6": scenario(False),
    }


def trace_for(case: dict[str, Any]) -> dict[str, Any]:
    """The guide mapping (application code, kept in fixtures): one tool span per event."""
    from ananke.plexus.evals.models.trace import AgentTrace

    spans = []
    for event in case["events"]:
        attributes: dict[str, Any] = {}
        if event["result"] == "timeout":
            attributes["error"] = "timeout"
        if event["tool"] == "mirror":
            attributes["recovery"] = True
        spans.append(
            {
                "span_id": event["id"],
                "kind": "tool",
                "name": event["tool"],
                "started_at": f"2026-01-01T00:00:{event['second']:02d}Z",
                "attributes": attributes,
            }
        )
    trace = AgentTrace(trace_id=case["id"], run_id=case["id"], runtime="synthetic", spans=spans)  # type: ignore[arg-type]
    data = trace.model_dump(mode="json")
    data["complete"] = case.get("complete", True)
    return data


def all_cases() -> dict[str, dict[str, Any]]:
    out = {name: _read(f"lab/cases/{name}.json") for name in CASES}
    out.update(perturbations())
    return out


def expected() -> dict[str, Any]:
    """Run the real packages (and Plexus's native evaluator) on the fixtures."""
    import dhrithi
    import samya

    from ananke.plexus.evals.context import EvaluationContext
    from ananke.plexus.evals.evaluators.resilience.recovery import FailureRecognitionEvaluator
    from ananke.plexus.evals.models.case import EvalCase
    from ananke.plexus.evals.models.trace import AgentTrace

    bundle = dhrithi.compile_contract(_read("dhrithi/requirements.json"), RELEASE_ID)
    receipt, decision = _read("wire/receipt.json"), _read("wire/decision.json")
    report = dhrithi.assess_coverage(bundle, receipt, DEPLOYMENT_ID, events=[decision])
    assert report.preventive is not None
    cases: dict[str, Any] = {}
    for name, raw in all_cases().items():
        candidate = {
            "schema": "dhrithi.regression-candidate/1",
            "candidate_id": name,
            "synthetic_request": "Find guide section G-17",
            "incident": {
                "incident_ids": [f"synthetic-{name}"],
                "run_id": f"run-{name}",
                "release_id": RELEASE_ID,
                "bundle_sha256": bundle.bundle_sha256,
            },
            "raw": raw,
        }
        case = dhrithi.sanitize_candidate(candidate)
        domain = dhrithi.evaluate_case(case, {"kind": "full_recovery"})
        loose = dhrithi.evaluate_case(case, {"kind": "recovery_attempted"})
        trace = AgentTrace.model_validate(_read(f"traces/{name}.json"))
        (score,) = FailureRecognitionEvaluator().evaluate(
            case=EvalCase(id=name, input="Find guide section G-17"),
            trace=trace,
            context=EvaluationContext(project_root=HERE),
        )
        cases[name] = {
            "case_input_sha256": case.input_sha256,
            "domain_oracle": {
                "verdict": str(domain.verdict),
                "reasons": list(domain.reasons),
                "missing": list(domain.missing),
                "checks": dict(domain.checks),
            },
            "recovery_attempted": str(loose.verdict),
            "native_failure_recognition": score.status.value,
        }
    docs = samya_documents()
    forecasts: dict[str, Any] = {}
    for label, (m, s) in {
        "r7": ("model", "scenario-r7"),
        "r6": ("model", "scenario-r6"),
        "headroom6": ("model-headroom6", "scenario-r7"),
    }.items():
        r = samya.allocate_capacity(
            samya.CapacityModel.from_dict(docs[m]), samya.OutageScenario.from_dict(docs[s])
        )
        forecasts[label] = {
            "status": str(r.status),
            "decided_by": r.decided_by,
            "recovered": r.recovered,
            "unmet": r.unmet,
            "limiting": [
                {"kind": c.kind, "id": c.id, "available": c.available} for c in r.limiting
            ],
            "model_sha256": r.model_sha256,
            "scenario_sha256": r.scenario_sha256,
            "input_sha256": r.input_sha256,
        }
    return {
        "label": "synthetic executed fixture",
        "note": (
            "result_sha256 is not listed: the solver version is inside SAMYA's seal, so it differs by release. "
            "Every value here was produced by the packages named below."
        ),
        "packages": {p: importlib.metadata.version(p) for p in ("samya", "dhrithi")},
        "authority": {
            "bundle_sha256": bundle.bundle_sha256,
            "receipt_sha256": dhrithi.content_digest(receipt),
            "decision_sha256": dhrithi.content_digest(decision),
            "status": str(report.status),
            "preventive": {"covered": report.preventive.covered, "total": report.preventive.total},
            "exercised": [r.exercised for r in report.rules],
            "evidence": dict(report.evidence),
        },
        "forecasts": forecasts,
        "cases": cases,
    }


def digests() -> dict[str, Any]:
    files = {
        p.relative_to(HERE).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in sorted(HERE.rglob("*.json"))
        if p.name != "DIGESTS.json"
    }

    def digest_of(prefix: str) -> str:
        lines = "".join(f"{k}  {v}\n" for k, v in files.items() if k.startswith(prefix))
        return hashlib.sha256(lines.encode("ascii")).hexdigest()

    return {
        "algorithm": "sha256 of the file bytes",
        "files": files,
        "sets": {"lab-cases": digest_of("lab/cases/"), "lab-regress": digest_of("lab/regress/")},
        "set_rule": "sha256 over '<path>  <sha256>\\n' lines of the set's files, sorted by path",
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--expected", action="store_true", help="also write expected.json (needs both packages)"
    )
    args = parser.parse_args()
    for name, data in perturbations().items():
        _write(HERE / "lab" / "perturbations" / f"{name}.json", data)
    for name, data in samya_documents().items():
        _write(HERE / "samya" / f"{name}.json", data)
    for name, case in all_cases().items():
        _write(HERE / "traces" / f"{name}.json", trace_for(case))
    if args.expected:
        _write(HERE / "expected.json", expected())
    _write(HERE / "DIGESTS.json", digests())


if __name__ == "__main__":
    main()
