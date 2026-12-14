"""Replay one case input against a baseline build and a fixed build, and keep both results side by side.

The stale case (the agent answered from the mirror's revision r6) is the baseline; the recovered trace is the fixed
build. Both are graded on the same sanitized case, so both sides carry the same case_input_sha256. Each side also
gets a SAMYA forecast from the same capacity model: the baseline still lets the stale mirror answer (scenario r7,
mask open), the fix closes its mask (scenario r6). Same model, different eligibility: the forecasts differ while the
mirror's capacity does not.

    pip install "ananke-plexus[tensegrity]"
    python paired_replay.py

Every input in data/ is synthetic.
"""

import json
import tempfile
from pathlib import Path

from ananke.plexus.evals.models.trace import AgentTrace
from ananke.plexus.tensegrity import TensegrityStore, paired_replay

DATA = Path(__file__).resolve().parent / "data"


def load(name: str) -> dict:
    return json.loads((DATA / name).read_text(encoding="utf-8"))


case = load("candidates/stale.json")
with tempfile.TemporaryDirectory() as project:
    replay = paired_replay(
        case,
        AgentTrace.model_validate(load("traces/stale.json")),
        AgentTrace.model_validate(load("traces/recovered.json")),
        baseline_events=case["raw"]["events"],
        fixed_events=load("candidates/recovered.json")["raw"]["events"],
        model=load("model.json"),
        baseline_scenario=load("scenario-r7.json"),
        fixed_scenario=load("scenario-r6.json"),
        store=TensegrityStore.for_project(Path(project)),
    )

print(f"case {replay.case_id}, case_input_sha256 {replay.case_input_sha256[:12]}…")
for name, side in (("baseline", replay.baseline), ("fixed", replay.fixed)):
    f = side.forecast
    print(
        f"{name:<8} outcome {side.outcome.status:<5} (case input {side.outcome.case_input_sha256[:12]}…)"
        f"  forecast recovered {f.recovered} of {f.demand}, decided_by {f.decided_by}"
    )
c = replay.forecast_comparison
print(
    f"forecasts: same model {c.same_model}, same scenario {c.same_scenario}, changed {', '.join(c.changed)}"
)
print(f"deltas: {json.dumps(c.deltas, sort_keys=True)}")
