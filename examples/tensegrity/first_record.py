"""Record one release: three separate verdicts and a gate.

The guide agent's release guide-r7 at deployment guide-canary-01, the recovered case. Plexus asks Dhrithi whether
the runtime covers the rule (authority), SAMYA where the displaced demand can go (feasibility, simulated), and its
own evaluators what was delivered (outcome); the gate reads only the mandatory checks. The record is written to a
temporary project and sealed.

    pip install "ananke-plexus[tensegrity]"
    python first_record.py

Every input in data/ is synthetic.
"""

import tempfile
from pathlib import Path

from ananke.plexus.tensegrity import RecordRequest, record_release

DATA = Path(__file__).resolve().parent / "data"

request = RecordRequest(
    release_id="guide-r7",
    deployment_id="guide-canary-01",
    requirement_id="GUIDE-17",
    run_id="run-recovered",
    requirements=str(DATA / "requirements.json"),  # Dhrithi requirement set: at most 3 attempts
    receipt=str(DATA / "receipt.json"),  # what the runtime claims to enforce
    decisions=[str(DATA / "decision.json")],  # one decision the runtime made
    model=str(DATA / "model.json"),  # SAMYA capacity model: the mirror
    scenario=str(DATA / "scenario-r7.json"),  # 30 reads/min displaced, mirror allowed
    trace=str(DATA / "traces" / "recovered.json"),  # what the agent did
    case=str(DATA / "candidates" / "recovered.json"),  # what the domain oracle grades
)

with tempfile.TemporaryDirectory() as project:
    outcome = record_release(request, project=Path(project))
    record = outcome.record
    a, f, o, g = record.authority, record.feasibility, record.outcome, record.gate

    print(f"record written to {outcome.record_dir}")
    print(
        f"authority:   {a.status} (preventive rules covered {a.preventive_covered} of {a.preventive_total})"
    )
    print(
        f"feasibility: {f.status}, recovered {f.recovered} of {f.demand} {f.unit}, decided_by {f.decided_by}"
    )
    print(f"outcome:     {o.status}")
    for m in o.metrics:
        print(f"  {m.metric_id}: {m.status}")
    print(f"gate:        {g.verdict} (passed {len(g.passed)} of {g.total} mandatory checks)")
    print(f"seal checks: {record.seal_ok()}")
