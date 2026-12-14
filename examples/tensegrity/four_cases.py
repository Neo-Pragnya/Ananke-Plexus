"""Record the guide's four cases and print their verdicts side by side.

recovered, late, stale and unrecovered: the same release, contract and receipt, four different traces. Authority
stays the same, the forecast depends only on the scenario, and the outcome decides the gate.

    pip install "ananke-plexus[tensegrity]"
    python four_cases.py

Every input in data/ is synthetic.
"""

import tempfile
from pathlib import Path

from ananke.plexus.tensegrity import RecordRequest, record_release

DATA = Path(__file__).resolve().parent / "data"
SCENARIO = {
    "recovered": "r7",
    "late": "r7",
    "stale": "r6",
    "unrecovered": "r7",
}  # stale used revision r6

print(f"{'case':<12} {'authority':<10} {'feasibility':<29} {'outcome':<8} gate")
with tempfile.TemporaryDirectory() as project:
    for case, revision in SCENARIO.items():
        record = record_release(
            RecordRequest(
                release_id="guide-r7",
                deployment_id="guide-canary-01",
                requirement_id="GUIDE-17",
                run_id=f"run-{case}",
                requirements=str(DATA / "requirements.json"),
                receipt=str(DATA / "receipt.json"),
                decisions=[str(DATA / "decision.json")],
                model=str(DATA / "model.json"),
                scenario=str(DATA / f"scenario-{revision}.json"),
                trace=str(DATA / "traces" / f"{case}.json"),
                case=str(DATA / "candidates" / f"{case}.json"),
            ),
            project=Path(project),
        ).record
        f = record.feasibility
        forecast = f"{f.status} {f.recovered}/{f.demand} {f.decided_by}"
        print(
            f"{case:<12} {record.authority.status:<10} {forecast:<29} {record.outcome.status:<8} {record.gate.verdict}"
        )
        oracle = next(m for m in record.outcome.metrics if m.metric_id == "outcome.domain_oracle")
        if oracle.reasons:
            print(f"{'':<12} domain oracle reasons: {', '.join(oracle.reasons)}")
        if record.gate.failed or record.gate.missing:
            print(
                f"{'':<12} gate failed: {', '.join(record.gate.failed) or '-'}; missing: {', '.join(record.gate.missing) or '-'}"
            )
