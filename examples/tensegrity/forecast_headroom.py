"""Ask SAMYA, through Plexus, where 30 reads/min of displaced demand can go.

Three forecasts: the mirror open (scenario r7), the mirror closed (scenario r6), and the mirror behind a shared
index with headroom 6. Forecasts are simulated evidence: they never gate a release. Each one says how much is
recovered, what stopped it (limiting) and which rule decided (decided_by).

    pip install "ananke-plexus[tensegrity]"
    python forecast_headroom.py

The result's own digest (result_sha256) is not printed: it includes the solver version, so it changes between
SAMYA releases. model_sha256 and input_sha256 do not.
"""

import json
from pathlib import Path

from ananke.plexus.tensegrity import forecast

DATA = Path(__file__).resolve().parent / "data"


def load(name: str) -> dict:
    return json.loads((DATA / name).read_text(encoding="utf-8"))


for title, model, scenario in [
    ("mirror open", "model.json", "scenario-r7.json"),
    ("mirror closed", "model.json", "scenario-r6.json"),
    ("shared index, headroom 6", "model-headroom6.json", "scenario-r7.json"),
]:
    v = forecast(load(model), load(scenario))
    limits = ", ".join(f"{c.kind}:{c.id} (available {c.available})" for c in v.limiting)
    print(f"{title}: {v.status}, recovered {v.recovered}, unmet {v.unmet} {v.unit}")
    print(f"  decided_by {v.decided_by}; limiting {limits}")
    print(
        f"  model_sha256 {v.model_sha256[:12]}…  input_sha256 {v.input_sha256[:12]}…  evidence {v.evidence_class}"
    )
