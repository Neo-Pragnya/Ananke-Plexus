"""Verify a stored release record offline, then change it and verify again.

verify_record checks the record's own seal, Dhrithi's manifest of every pinned file, and SAMYA's seal on the stored
forecast. It recomputes nothing: it compares what was written with what is there now.

    pip install "ananke-plexus[tensegrity]"
    python verify_tampered.py

Every input in data/ is synthetic.
"""

import json
import shutil
import tempfile
from pathlib import Path

from ananke.plexus.tensegrity import RecordRequest, record_release, verify_record

DATA = Path(__file__).resolve().parent / "data"


def show(label: str, v) -> None:
    print(f"{label}: {v.status}")
    print(f"  record seal {v.record_seal}, dhrithi {v.dhrithi_status}, samya {v.samya_status}")
    for f in v.findings:
        print(f"  finding {f.code} ({f.source}, {f.artifact})")


with tempfile.TemporaryDirectory() as tmp:
    project = Path(tmp)
    written = record_release(
        RecordRequest(
            release_id="guide-r7",
            deployment_id="guide-canary-01",
            requirement_id="GUIDE-17",
            run_id="run-recovered",
            requirements=str(DATA / "requirements.json"),
            receipt=str(DATA / "receipt.json"),
            decisions=[str(DATA / "decision.json")],
            model=str(DATA / "model.json"),
            scenario=str(DATA / "scenario-r7.json"),
            trace=str(DATA / "traces" / "recovered.json"),
            case=str(DATA / "candidates" / "recovered.json"),
        ),
        project=project,
    )
    record_dir = project / written.record_dir
    show("as written", verify_record(record_dir))

    # A copy with the contract's limit raised from 3 to 4; the manifest still lists the old digest.
    changed = project / "changed"
    shutil.copytree(record_dir, changed)
    bundle_file = changed / "bundle.json"
    bundle = json.loads(bundle_file.read_text(encoding="utf-8"))
    bundle["rules"][0]["limit_inclusive"] = 4
    bundle_file.write_text(json.dumps(bundle, indent=2), encoding="utf-8")
    show("limit changed from 3 to 4", verify_record(changed))

    # A copy with the trace deleted.
    missing = project / "missing"
    shutil.copytree(record_dir, missing)
    (missing / "trace.json").unlink()
    show("trace.json deleted", verify_record(missing))
