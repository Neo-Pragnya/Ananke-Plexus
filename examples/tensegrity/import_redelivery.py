"""Import one Dhrithi decision event three times: as sent, sent again, and sent again with one field changed.

Plexus passes each delivery to Dhrithi's evidence store and reports Dhrithi's answer as it is: accepted (a new
policy span is added to the trace), duplicate (the same bytes again: it points at that span), conflict (same event
id, different bytes: no span, and a recorded loss).

    pip install "ananke-plexus[tensegrity]"
    python import_redelivery.py

Every input in data/ is synthetic.
"""

import json
import tempfile
from pathlib import Path

from ananke.plexus.tensegrity import TensegrityStore, import_decisions

DATA = Path(__file__).resolve().parent / "data"
event = json.loads((DATA / "decision.json").read_text(encoding="utf-8"))
changed = dict(event, action_id="action-004-changed")

with tempfile.TemporaryDirectory() as project:
    result = import_decisions(
        [event, event, changed],
        bundle=None,
        store=TensegrityStore.for_project(Path(project)),
        run_id="guide-run-1",
    )

for n, d in enumerate(result.decisions, start=1):
    print(f"delivery {n}: {d.status:<9} delivered {d.delivered_sha256[:12]}…  span {d.span_id}")
for loss in result.losses:
    print(f"loss: {loss.code} ({loss.event_id})")
print(f"trace written to {result.trace_path}")
print(f"spans in the trace: {len(result.trace.spans)}")
span = result.trace.spans[0]
print(f"  {span.kind} span {span.name}")
for key in ("dhrithi.event_id", "dhrithi.release_id", "dhrithi.action", "dhrithi.import_status"):
    print(f"  {key} = {span.attributes[key]}")
print(f"  dhrithi.payload_sha256 = {span.attributes['dhrithi.payload_sha256'][:12]}…")
