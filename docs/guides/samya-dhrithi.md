---
title: Using SAMYA and Dhrithi with Ananke Plexus
description: Install the samya and dhrithi extras, check them with ananke tensegrity doctor, and follow one guide agent through import, forecast, record, verify and replay.
---

# Using SAMYA and Dhrithi with Ananke Plexus

This guide uses one small, complete example to show the two optional packages at work in Ananke Plexus. The example
is an agent that has to return the right section of a guide in time while one of its retrievers is down. By the end
you will have done five things:

- imported the agent's decisions into a Plexus trace;
- asked SAMYA whether the remaining capacity is enough;
- recorded the release with three separate verdicts;
- verified that record offline;
- compared a broken build with a fixed one on the same case.

You need Python 3.11 or later and some practice with a terminal. You do not need to know SAMYA or Dhrithi already;
each term is explained where it first appears. For the reasoning behind the three verdicts, read
[Three verdicts for a release](../concepts/tensegrity-verdicts.md).

Every output on this page comes from real runs of Ananke Plexus 0.3.47 with samya 0.1.1 and dhrithi 0.1.1 on the
example inputs. Your digests will match except in two places, both explained where they appear: the installed-files
digest of each package, and the `record_sha256` of each release record. A line `[exit N]` under an output shows
the command's exit status when it is not 0.

## Install

SAMYA and Dhrithi are optional extras of Ananke Plexus. Install both with the `tensegrity` extra, or only the one
you need:

```bash
pip install "ananke-plexus[tensegrity]"   # samya and dhrithi
pip install "ananke-plexus[dhrithi]"      # import-decisions, record, verify, replay
pip install "ananke-plexus[samya]"        # forecast
```

With `uv`, add the extra to a project with `uv add "ananke-plexus[tensegrity]"`. To run one command without
installing anything permanently, use `uvx --from "ananke-plexus[tensegrity]" ananke tensegrity doctor`.

Neither package is part of `ananke-plexus[all]`, on purpose: everything else in Plexus works without them. The
supported range is pinned (`samya>=0.1.1,<0.2`, `dhrithi>=0.1.1,<0.2`), so Plexus takes a new minor release of
either package only after it has been tested with it.

### Check the installation

`ananke tensegrity doctor` reports five things for each package:

- whether it is installed;
- its version;
- whether that version is in the supported range;
- a digest of its installed files;
- whether it imports.

```text
$ ananke tensegrity doctor
✓ samya: 0.1.1 installed
┏━━━━━━━━━━━━━━┳━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━┓
┃ Field        ┃ Value                                                            ┃
┡━━━━━━━━━━━━━━╇━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━┩
│ requirement  │ samya>=0.1.1,<0.2                                                │
│ version      │ 0.1.1                                                            │
│ in range     │ yes                                                              │
│ disabled     │ no                                                               │
│ files sha256 │ 4516cbdc7b762d124efc36c454988757bb71ed0f4e37b46e43c3151da1938658 │
└──────────────┴──────────────────────────────────────────────────────────────────┘
✓ dhrithi: 0.1.1 installed
┏━━━━━━━━━━━━━━┳━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━┓
┃ Field        ┃ Value                                                            ┃
┡━━━━━━━━━━━━━━╇━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━┩
│ requirement  │ dhrithi>=0.1.1,<0.2                                              │
│ version      │ 0.1.1                                                            │
│ in range     │ yes                                                              │
│ disabled     │ no                                                               │
│ files sha256 │ 4db37d2eaafa0c1e2604d6fbf7c12f491226ab31bc06a9542ecce77161f735cb │
└──────────────┴──────────────────────────────────────────────────────────────────┘
```

![Terminal: ananke tensegrity doctor, then with SAMYA switched off](../assets/flows/tensegrity-doctor.svg)

*`ananke tensegrity doctor` with both packages present, then with `ANANKE_TENSEGRITY_DISABLE=samya`. Here
`--strict` exits 2 and `forecast` stops with `EXTRA_NOT_INSTALLED` and the install hint.*
[Open full size](../assets/flows/tensegrity-doctor.svg)

Your `files sha256` values will probably differ from these. The digest covers the files the installer wrote. Wheels
built on another machine, or installed on another platform, give other values even for the same version. That is
why Plexus copies the digest into every record: later you can tell exactly which build of a package produced a
verdict.

Without the packages, the same command tells you what to install. This output is from an environment that has
neither package:

```text
$ ananke tensegrity doctor
✗ samya: not installed
┏━━━━━━━━━━━━━━┳━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━┓
┃ Field        ┃ Value                              ┃
┡━━━━━━━━━━━━━━╇━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━┩
│ requirement  │ samya>=0.1.1,<0.2                  │
│ version      │ -                                  │
│ in range     │ -                                  │
│ disabled     │ no                                 │
│ files sha256 │ -                                  │
│ install      │ pip install "ananke-plexus[samya]" │
└──────────────┴────────────────────────────────────┘
✗ dhrithi: not installed
┏━━━━━━━━━━━━━━┳━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━┓
┃ Field        ┃ Value                                ┃
┡━━━━━━━━━━━━━━╇━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━┩
│ requirement  │ dhrithi>=0.1.1,<0.2                  │
│ version      │ -                                    │
│ in range     │ -                                    │
│ disabled     │ no                                   │
│ files sha256 │ -                                    │
│ install      │ pip install "ananke-plexus[dhrithi]" │
└──────────────┴──────────────────────────────────────┘
```

The command still exits 0, because a report is not a failure. In a script or a CI job, add `--strict`: it exits 2
unless both packages are usable.

| Field | What it tells you |
| --- | --- |
| `requirement` | The range of versions this release of Plexus supports. |
| `version` | The installed version, or `-` when the package is not installed. |
| `in range` | Whether the installed version falls inside `requirement`. |
| `disabled` | Whether `ANANKE_TENSEGRITY_DISABLE` switches the package off. |
| `files sha256` | A digest over the package's installed files, taken from the installer's record. Plexus copies it into every release record. |
| `install` | The command that installs the extra. |

Any command that needs a missing package stops with exit status 2, the code `EXTRA_NOT_INSTALLED` and the same
install command:

```text
$ ananke tensegrity forecast --model model.json --scenario scenario-r7.json
error: this needs the optional package samya; install it: pip install "ananke-plexus[samya]" (EXTRA_NOT_INSTALLED)
hint: pip install "ananke-plexus[samya]"
```

### Switching a package off

`ANANKE_TENSEGRITY_DISABLE` takes `samya`, `dhrithi` or `all`. It makes an installed package behave exactly as if
it were missing:

```text
$ ANANKE_TENSEGRITY_DISABLE=samya ananke tensegrity doctor --strict
✗ samya: 0.1.1 installed, disabled by ANANKE_TENSEGRITY_DISABLE
…
│ disabled     │ yes                                                              │
…
✓ dhrithi: 0.1.1 installed
…
[exit 2]
```

This is useful when you want to see what a release record looks like without a forecast. With SAMYA switched off,
`ananke tensegrity record` **still records the release**. The feasibility verdict is then `extra_missing` and its
numbers are `null`, never 0. Step 6 shows this case next to the same record with SAMYA on.

`ananke tensegrity verify` is stricter, because it cannot vouch for what it did not check. Verify the record of
step 6 with SAMYA switched off, and the forecast it pins goes unchecked:

```text
$ ANANKE_TENSEGRITY_DISABLE=samya ananke tensegrity verify .ananke/tensegrity/records/guide-r7/guide-canary-01/run-recovered
✗ .ananke/tensegrity/records/guide-r7/guide-canary-01/run-recovered: missing_evidence
┏━━━━━━━━━━━━━━━┳━━━━━━━━━━━━━━━━━━┓
┃ Field         ┃ Value            ┃
┡━━━━━━━━━━━━━━━╇━━━━━━━━━━━━━━━━━━┩
│ release_id    │ guide-r7         │
│ deployment_id │ guide-canary-01  │
│ record seal   │ verified         │
│ dhrithi       │ verified         │
│ samya         │ missing_evidence │
│ findings      │ extra_missing    │
└───────────────┴──────────────────┘
[exit 1]
```

The status is `missing_evidence` and the command exits 1. In `--json`, the finding says what was skipped and how to
fix it:

```json
{
  "source": "plexus",
  "status": "missing_evidence",
  "code": "extra_missing",
  "artifact": "forecast",
  "message": "the pinned forecast's seal was not checked: samya is disabled by ANANKE_TENSEGRITY_DISABLE; remove it from that variable to use it",
  "expected": {
    "extra": "samya",
    "hint": "pip install \"ananke-plexus[samya]\"",
    "result_sha256": "0284bd7bfa07d6d581bc9b05c4dc5c1dc9a54a55c67e3b8ab104c43b51f2c196"
  },
  "actual": null
}
```

A record made with SAMYA switched off pins no forecast, so it still verifies without SAMYA: `samya -`, no findings,
`verified`, exit 0.

## The worked example: a guide agent

### Get the example files

The inputs are in the repository's [`examples/tensegrity/data/`](https://github.com/Neo-Pragnya/Ananke-Plexus/tree/main/examples/tensegrity/data)
folder. Every file in it is synthetic: none of it was observed from a real runtime. Clone the repository, or copy
that folder, then run every command below from the folder that contains `data/`.

```bash
git clone https://github.com/Neo-Pragnya/Ananke-Plexus.git
cd Ananke-Plexus/examples/tensegrity
```

Plexus writes what it records into `.ananke/` in the current folder; pass `--project DIR` to write elsewhere.

### Step 1. The situation

The requirement, GUIDE-17, says: return section G-17 of guide revision r7 within 45 seconds, with at most three
retrieval attempts. The primary retriever times out, but a mirror can answer. Four cases were recorded:

| Case | What happened | Should it pass? |
| --- | --- | --- |
| `recovered` | the primary times out at 3 s; the mirror returns G-17 of r7 at 7 s | yes |
| `late` | the primary times out at 3 s; the mirror returns G-17 of r7 at 48 s, after the deadline | no |
| `stale` | the primary times out at 3 s; the mirror returns G-17 of **r6** at 7 s, the wrong revision | no |
| `unrecovered` | the primary times out at 3 s and nothing else happens | no |

What each file in `data/` is:

| File | What it is |
| --- | --- |
| `requirements.json` | The Dhrithi requirement set: rule `retrieval-attempt-ceiling`, at most 3 attempts per run, enforced before dispatch. |
| `receipt.json` | The runtime's capability receipt: what the runtime at deployment `guide-canary-01` claims to enforce. |
| `decision.json` | One decision event from that runtime, a fourth attempt refused before dispatch. |
| `model.json`, `model-headroom6.json` | SAMYA capacity models. The mirror has capacity 50 and 35 in use. The second model adds a shared index with headroom 6. |
| `scenario-r7.json`, `scenario-r6.json` | SAMYA outage scenarios: 30 reads per minute move off the failed primary. The mirror is allowed to take them (r7) or not (r6). |
| `traces/` | One Plexus trace per case, as the agent framework would export it. |
| `candidates/` | The regression candidate for each case: what the domain oracle grades. |

### Step 2. Import the decisions

The runtime writes a **decision event** each time it enforces a rule. `import-decisions` hands the events to
Dhrithi's evidence store and writes each one into a Plexus trace as a `policy` span.

```bash
ananke tensegrity import-decisions --events data/decision.json --run-id guide-run-1
```

```text
✓ 1 decision(s) imported into run 'guide-run-1'
┏━━━━━━━━━━━━━┳━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━┓
┃ Field       ┃ Value                                                            ┃
┡━━━━━━━━━━━━━╇━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━┩
│ accepted    │ 1                                                                │
│ duplicate   │ 0                                                                │
│ conflict    │ 0                                                                │
│ rejected    │ 0                                                                │
│ policy_hash │ 259b66771e8aa8cc1b08abb77c9967033f96b405f8a653c76dff8cb69d0e1ae7 │
│ losses      │ 0                                                                │
│ trace       │ .ananke/traces/guide-run-1.json                                  │
└─────────────┴──────────────────────────────────────────────────────────────────┘
```

What it means:

- **The event became a span.** Dhrithi accepted the event, and the span in `.ananke/traces/guide-run-1.json` has
  the id `dhrithi:fixture-runtime:evt-004` (`dhrithi:<producer>:<event_id>`).
- **Its identity is kept.** The span carries every field of the event as `dhrithi.*` attributes, including the
  event's digest `dhrithi.payload_sha256` (`62ae4535…54db3f`).
- **`policy_hash` names the contract.** It is the digest of the contract bundle the event names. It is set only
  when every event in the file names the same bundle.

Runtimes deliver events at least once, so the same event can arrive twice. A faulty producer can also send a
changed copy under the same id. To see both, make a file of three deliveries: the event, the same event again, and a
copy with a different `action_id`. Then import it into the same run, `guide-run-1`:

```bash
python - <<'EOF'
import json
d = json.load(open("data/decision.json"))
changed = dict(d, action_id="action-099")
with open("deliveries.jsonl", "w") as f:
    for event in (d, d, changed):
        f.write(json.dumps(event) + "\n")
EOF
ananke tensegrity import-decisions --events deliveries.jsonl --run-id guide-run-1
```

```text
✗ 3 decision(s) imported into run 'guide-run-1'
┏━━━━━━━━━━━━━┳━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━┓
┃ Field       ┃ Value                                                            ┃
┡━━━━━━━━━━━━━╇━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━┩
│ accepted    │ 0                                                                │
│ duplicate   │ 2                                                                │
│ conflict    │ 1                                                                │
│ rejected    │ 0                                                                │
│ policy_hash │ 259b66771e8aa8cc1b08abb77c9967033f96b405f8a653c76dff8cb69d0e1ae7 │
│ losses      │ 1                                                                │
│ trace       │ .ananke/traces/guide-run-1.json                                  │
└─────────────┴──────────────────────────────────────────────────────────────────┘
[exit 1]
```

What it means:

- **The store remembers.** Dhrithi already holds the event from the first import, so both identical copies are
  `duplicate`. In a fresh folder the first copy would be `accepted`.
- **The changed copy is a `conflict`.** The command exits 1 so that a script notices. Dhrithi keeps the
  conflicting payload as a conflict record (`ed59085b…`, next to the original `62ae4535…`). Plexus does not add it
  to the trace and lists it as a loss (`conflict_not_imported`).
- **A second import merges into the run's trace.** `guide-run-1` still holds one span for `evt-004`, and it is
  still marked `dhrithi.import_status: accepted` from the first import. The span is kept as it was, both duplicate
  deliveries point at it, and the conflict leaves it unchanged. Here the trace file is byte for byte the file the
  first import wrote. New events in a later file are appended in delivery order, and `policy_hash` is judged over
  the merged trace.
- **One span per logical event per trace.** Importing the same events into a *new* run gives that run its own
  trace, with the spans marked `duplicate`, not an empty trace.

The importer only merges into traces it wrote. A different `--trace-id` for a run that already has a trace is
refused, and so is a trace file at that path that some other tool wrote, such as an agent framework's export. The
second error prints the file's full path; it is shortened to `<your folder>` here:

```text
$ ananke tensegrity import-decisions --events data/decision.json --run-id guide-run-1 --trace-id other-trace
error: run 'guide-run-1' already has trace 'guide-run-1', not 'other-trace' (INVALID_INPUT)
[exit 2]
$ cp data/traces/recovered.json .ananke/traces/run-recovered.json
$ ananke tensegrity import-decisions --events data/decision.json --run-id run-recovered
error: <your folder>/.ananke/traces/run-recovered.json holds a trace this importer did not write; not merging into or overwriting it (INVALID_INPUT)
[exit 2]
```

![A Dhrithi decision event imported into a Plexus trace](../assets/figures/tensegrity-decision-to-span.svg)

*Decision event evt-004 is delivered three times. Dhrithi accepts it once, stamps the identical copy `duplicate`
and the copy with a changed `action_id` `conflict`. Only one policy span reaches the Plexus trace.*

The same import from Python, with the three deliveries in one call
([`examples/tensegrity/import_redelivery.py`](https://github.com/Neo-Pragnya/Ananke-Plexus/blob/main/examples/tensegrity/import_redelivery.py)):

<!-- example: tensegrity/import_redelivery.py -->
```python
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
```

It prints:

<!-- expected: tensegrity/import_redelivery.py -->
```text
delivery 1: accepted  delivered 62ae4535db6b…  span dhrithi:fixture-runtime:evt-004
delivery 2: duplicate delivered 62ae4535db6b…  span dhrithi:fixture-runtime:evt-004
delivery 3: conflict  delivered df5a0c01b18c…  span None
loss: conflict_not_imported (evt-004)
trace written to .ananke/traces/guide-run-1.json
spans in the trace: 1
  policy span retrieval-attempt-ceiling
  dhrithi.event_id = evt-004
  dhrithi.release_id = guide-r7
  dhrithi.action = reject_before_dispatch
  dhrithi.import_status = accepted
  dhrithi.payload_sha256 = 62ae4535db6b…
```

Its changed copy has another `action_id`, so its conflicting digest (`df5a0c01b18c…`) differs from the one above.

### Step 3. Authority

The first verdict is **authority**: does the runtime claim it can enforce every rule the requirement asks for, at
the deployment being released? It takes two inputs:

- **The contract bundle.** Dhrithi compiles `requirements.json` into a bundle with a canonical digest
  (`259b66771e8a…`, the same digest as the `policy_hash` above).
- **The capability receipt.** `receipt.json` is the runtime's own statement of which rules it enforces, and it names
  that bundle digest.

Dhrithi's **coverage** check compares the two. For the guide it answers `supported`: the one preventive rule is
covered (`preventive_covered` 1 of `preventive_total` 1), and the one decision event exercised it once
(`exercised` 1). You will see this verdict in every record of step 6.

Other coverage statuses you may meet:

- **`insufficient_coverage`**: the receipt does not cover a rule the bundle requires. The gate then blocks.
- **`identity_mismatch`**: the receipt names another release, deployment or bundle.
- **`unsupported_major`**: the bundle's schema major is one this dhrithi does not read. Dhrithi 0.1.1 reports it as
  a coverage status with no bundle digest (`bundle_sha256: null`), rather than raising an error. So authority
  `availability` stays `recorded`, the `authority.coverage` check is unknown, and the gate says `REVIEW`. Authority
  `availability: unsupported` appears only when Dhrithi raises its unsupported-version error.

### Step 4. Feasibility

The second verdict is **feasibility**: if the primary fails, can the capacity that is left absorb the demand that
moves to the mirror? SAMYA answers with a forecast.

```bash
ananke tensegrity forecast --model data/model.json --scenario data/scenario-r7.json
```

```text
✓ forecast partial
┏━━━━━━━━━━━━━━━┳━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━┓
┃ Field         ┃ Value                                                            ┃
┡━━━━━━━━━━━━━━━╇━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━┩
│ availability  │ recorded                                                         │
│ status        │ partial                                                          │
│ decided_by    │ capacity_bound                                                   │
│ recovered     │ 15                                                               │
│ unmet         │ 15                                                               │
│ unit          │ reads/min                                                        │
│ limiting      │ route_capacity:mirror                                            │
│ result_sha256 │ 0284bd7bfa07d6d581bc9b05c4dc5c1dc9a54a55c67e3b8ab104c43b51f2c196 │
└───────────────┴──────────────────────────────────────────────────────────────────┘
```

Read it field by field:

- **`status` partial.** Only part of the 30 displaced reads per minute can be carried.
- **`recovered` 15, `unmet` 15.** The mirror has 50 capacity with 35 in use, so it takes 15 and the other 15 are
  not served.
- **`limiting` `route_capacity:mirror`.** The mirror's own capacity is what stops the rest.
- **`decided_by` `capacity_bound`.** The numbers were decided by a capacity limit.

Now close the mirror to this demand. In the r6 scenario the mirror is not allowed to serve these reads:

```text
$ ananke tensegrity forecast --model data/model.json --scenario data/scenario-r6.json
✓ forecast partial
┏━━━━━━━━━━━━━━━┳━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━┓
┃ Field         ┃ Value                                                            ┃
┡━━━━━━━━━━━━━━━╇━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━┩
│ availability  │ recorded                                                         │
│ status        │ partial                                                          │
│ decided_by    │ ineligible                                                       │
│ recovered     │ 0                                                                │
│ unmet         │ 30                                                               │
│ unit          │ reads/min                                                        │
│ limiting      │ eligibility:mirror                                               │
│ result_sha256 │ a2d07a5b4e8c1871d9d87cc57c98ca326f45069c3ec9ca83d21ca2b851210728 │
└───────────────┴──────────────────────────────────────────────────────────────────┘
```

The status is still `partial`, which covers 15 of 30 and 0 of 30 alike. What tells the two apart is `decided_by`.
Here it is `ineligible`: the mirror had 15 free, but it was closed to this demand. So a 0 always comes with its
reason.

The third model puts a shared index with headroom 6 in front of the mirror:

```text
$ ananke tensegrity forecast --model data/model-headroom6.json --scenario data/scenario-r7.json
✓ forecast partial
┏━━━━━━━━━━━━━━━┳━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━┓
┃ Field         ┃ Value                                                            ┃
┡━━━━━━━━━━━━━━━╇━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━┩
│ availability  │ recorded                                                         │
│ status        │ partial                                                          │
│ decided_by    │ capacity_bound                                                   │
│ recovered     │ 6                                                                │
│ unmet         │ 24                                                               │
│ unit          │ reads/min                                                        │
│ limiting      │ shared_resource:shared-index                                     │
│ result_sha256 │ 46502b88ca6852e9ecf40570b7113b717b41791ab855c36c712a5ceca58f085a │
└───────────────┴──────────────────────────────────────────────────────────────────┘
```

The mirror still has 15 free, but the shared index lets only 6 through, so the limit has moved to
`shared_resource:shared-index`.

About `result_sha256`, the seal SAMYA puts on its result:

- **It includes the solver version.** So it differs between SAMYA releases, even for the same inputs. The
  `model_sha256` and `input_sha256` in `--json` output do not change between releases; compare those when you
  compare across versions.
- **It is the result's storage key.** By default the forecast is kept in `.ananke/tensegrity/objects/` under this
  digest, and its seal is checked on the stored copy (`seal_verified: true` in `--json`). Pass `--no-store` to skip
  that.

![SAMYA capacity forecasts for the guide's displaced demand](../assets/figures/tensegrity-capacity-forecast.svg)

*Of 30 displaced reads per minute, the open mirror takes 15 (`capacity_bound`), a shared index with headroom 6
takes 6, and the closed mirror takes 0 (`decided_by ineligible`).*

The three forecasts from Python ([`examples/tensegrity/forecast_headroom.py`](https://github.com/Neo-Pragnya/Ananke-Plexus/blob/main/examples/tensegrity/forecast_headroom.py)):

<!-- example: tensegrity/forecast_headroom.py -->
```python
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
```

It prints:

<!-- expected: tensegrity/forecast_headroom.py -->
```text
mirror open: partial, recovered 15, unmet 15 reads/min
  decided_by capacity_bound; limiting route_capacity:mirror (available 15)
  model_sha256 d5aa7ba6a439…  input_sha256 fedf8655cdfe…  evidence simulated
mirror closed: partial, recovered 0, unmet 30 reads/min
  decided_by ineligible; limiting eligibility:mirror (available 0)
  model_sha256 d5aa7ba6a439…  input_sha256 c9bd6a5b25b6…  evidence simulated
shared index, headroom 6: partial, recovered 6, unmet 24 reads/min
  decided_by capacity_bound; limiting shared_resource:shared-index (available 6)
  model_sha256 37b6081ef750…  input_sha256 bc9aa54b68e6…  evidence simulated
```

### Step 5. Delivered outcome

The third verdict is the **delivered outcome**: on this case, did the agent actually do what GUIDE-17 asks? Plexus
runs three evaluators on the trace, all mandatory:

| Metric | Evaluator | What it checks |
| --- | --- | --- |
| `outcome.failure_recognition` | Plexus's native failure-recognition evaluator | the agent noticed the primary's failure and tried a fallback |
| `outcome.domain_oracle` | the domain oracle (through Dhrithi) | the fallback answered with the right revision, within the deadline, within the attempt limit, using permitted tools |
| `outcome.causal_recovery` | the causal recovery check (through Dhrithi) | the recovery follows from the failure in the trace, not merely later in time |

The native evaluator only asks whether the agent recovered. It cannot know that 48 seconds is too late or that r6
is the wrong revision. The domain oracle knows the requirement, so it fails those cases with a reason:
`after_deadline` for `late`, `stale_revision` for `stale`. Step 6 shows these results case by case.

### Step 6. Record the release

`ananke tensegrity record` puts the three verdicts side by side in one sealed record and computes the gate. The
gate reads only the **mandatory checks**: `authority.coverage` and the three outcome metrics. The feasibility
forecast is recorded but is never a check.

```bash
ananke tensegrity record \
  --release-id guide-r7 --deployment-id guide-canary-01 --requirement-id GUIDE-17 \
  --requirements data/requirements.json --receipt data/receipt.json --decision data/decision.json \
  --model data/model.json --scenario data/scenario-r7.json \
  --trace data/traces/recovered.json --case data/candidates/recovered.json \
  --run-id run-recovered
```

```text
✓ release guide-r7 at guide-canary-01: PASS
┏━━━━━━━━━━━━━━━┳━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━┓
┃ Field         ┃ Value                                                             ┃
┡━━━━━━━━━━━━━━━╇━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━┩
│ authority     │ supported                                                         │
│ feasibility   │ partial                                                           │
│ outcome       │ pass                                                              │
│ gate          │ PASS                                                              │
│ failed        │ -                                                                 │
│ missing       │ -                                                                 │
│ record_sha256 │ 8cae5239daa02457f49a26287cca4c103f189585a53c96655329c840469079b3  │
│ record        │ .ananke/tensegrity/records/guide-r7/guide-canary-01/run-recovered │
└───────────────┴───────────────────────────────────────────────────────────────────┘
```

What it means:

- **All three verdicts.** Authority is `supported`, feasibility `partial` (the 15/15 forecast from step 4), and the
  outcome `pass`.
- **The gate.** All four mandatory checks passed, so the gate is `PASS` and the command exits 0.
- **Where the record went.** The record is the folder under `record`: the sealed `record.json`, a copy of every file
  it pins, and a Dhrithi provenance manifest.
- **Your `record_sha256` will differ.** The seal covers each package's `files_sha256` from the installation
  check, and that digest depends on the platform and the package build. The same inputs therefore seal
  differently on another machine. To compare two records, compare their input and outcome digests instead:
  `case_input_sha256` and `trace_sha256` under `outcome`, `model_sha256` and `input_sha256` under `feasibility`,
  and the contract's `bundle_sha256` under `authority`. Those are the same wherever you run the example.

The late case uses the same command with `--trace data/traces/late.json --case data/candidates/late.json --run-id
run-late`:

```text
✗ release guide-r7 at guide-canary-01: BLOCK
┏━━━━━━━━━━━━━━━┳━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━┓
┃ Field         ┃ Value                                                            ┃
┡━━━━━━━━━━━━━━━╇━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━┩
│ authority     │ supported                                                        │
│ feasibility   │ partial                                                          │
│ outcome       │ fail                                                             │
│ gate          │ BLOCK                                                            │
│ failed        │ outcome.domain_oracle                                            │
│ missing       │ -                                                                │
│ record_sha256 │ 9eabf19d39f01e707dcf512889ef52a3e7d4e158f232cbffdceb5a7643025718 │
│ record        │ .ananke/tensegrity/records/guide-r7/guide-canary-01/run-late     │
└───────────────┴──────────────────────────────────────────────────────────────────┘
[exit 1]
```

The forecast is the same as for the recovered case, but the gate is `BLOCK` and the command exits 1. The gate names
the check that failed.

![Terminal: ananke tensegrity record for three cases](../assets/flows/tensegrity-record.svg)

*`ananke tensegrity record` for the recovered case (`PASS`, exit 0), the late case (`BLOCK`, exit 1, record still
written) and the recovered case with SAMYA switched off (feasibility `extra_missing`, still `PASS`).*
[Open full size](../assets/flows/tensegrity-record.svg)

All four cases, plus three variations, recorded the same way (each line is a real record):

| Run | Inputs that differ | Feasibility | Outcome metrics (native / oracle / causal) | Gate | `failed` / `missing` | Exit |
| --- | --- | --- | --- | --- | --- | --- |
| `run-recovered` | – | partial 15/15 | pass / pass / pass | PASS | – | 0 |
| `run-late` | late trace and case | partial 15/15 | pass / **fail** (`after_deadline`, `no_valid_timely_recovery`) / pass | BLOCK | failed `outcome.domain_oracle` | 1 |
| `run-stale` | stale trace and case, `scenario-r6` | partial 0/30, `ineligible` | pass / **fail** (`stale_revision`, `no_valid_timely_recovery`) / pass | BLOCK | failed `outcome.domain_oracle` | 1 |
| `run-unrecovered` | unrecovered trace and case | partial 15/15 | **fail** / **fail** (`no_valid_timely_recovery`) / unknown (no recovery to check) | BLOCK | failed `outcome.failure_recognition`, `outcome.domain_oracle`; missing `outcome.causal_recovery` | 1 |
| `run-headroom6` | `model-headroom6` | partial 6/24 | pass / pass / pass | PASS | – | 0 |
| `run-incomplete` | a trace that says it is incomplete | partial 15/15 | pass / unknown (`inconclusive`, missing `tool_limit`, `permitted_tools`) / pass | REVIEW | missing `outcome.domain_oracle` | 0 |
| `run-no-samya` | `ANANKE_TENSEGRITY_DISABLE=samya` | `extra_missing`, numbers `null` | pass / pass / pass | PASS | – | 0 |

Three things to notice:

- **The forecast never moves the gate.** `run-headroom6` forecasts 6 instead of 15 and still passes. Its outcome is
  identical to `run-recovered`: same case input digest `772f059b28a2…`, same trace digest `7846d5f6af44…`.
- **An incomplete trace gives `REVIEW`.** `run-incomplete` comes from a trace marked `complete: false`. The oracle
  cannot confirm the attempt limit or the permitted tools from it, so the outcome is `inconclusive`, and the gate
  says `REVIEW` and names `outcome.domain_oracle` under `missing`.
- **SAMYA off still records.** `run-no-samya` is a full record with the same authority, outcome and gate. Only
  feasibility changes:

```json
"feasibility": {
  "availability": "extra_missing",
  "evidence_class": "simulated",
  "status": null,
  "decided_by": null,
  "demand": null,
  "recovered": null,
  "unmet": null,
  "route_mask": {"mirror": true},
  "model_sha256": null,
  "result_sha256": null,
  "error_code": "EXTRA_NOT_INSTALLED",
  "error_message": "samya is disabled by ANANKE_TENSEGRITY_DISABLE; remove it from that variable to use it"
}
```

The excerpt shows the fields that matter; the other identifiers are `null` too. `recovered` is `null`, not 0: SAMYA
was not asked. The route mask comes from the scenario file itself, so it is still known.

An advisory score never changes the gate. Recording the late case with `--advisory semantic_quality=0.99` still
gives `BLOCK` with `failed outcome.domain_oracle`. The record keeps the score exactly as given, under
`gate.advisory`: `[{"name": "semantic_quality", "value": "0.99"}]`.

![Three verdicts and a gate for each recorded case](../assets/figures/tensegrity-three-verdicts.svg)

*Each of the guide's four cases gets three separate verdicts (authority, feasibility, outcome). The gate reads only
the four mandatory checks, never the SAMYA forecast.*

#### The same from Python

`record_release` takes the same inputs as the command, as a `RecordRequest`, and returns the sealed record. This
example records the recovered case into a temporary folder and prints the three verdicts and the gate
([`examples/tensegrity/first_record.py`](https://github.com/Neo-Pragnya/Ananke-Plexus/blob/main/examples/tensegrity/first_record.py)):

<!-- example: tensegrity/first_record.py -->
```python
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
```

It prints:

<!-- expected: tensegrity/first_record.py -->
```text
record written to .ananke/tensegrity/records/guide-r7/guide-canary-01/run-recovered
authority:   supported (preventive rules covered 1 of 1)
feasibility: partial, recovered 15 of 30 reads/min, decided_by capacity_bound
outcome:     pass
  outcome.failure_recognition: pass
  outcome.causal_recovery: pass
  outcome.domain_oracle: pass
gate:        PASS (passed 4 of 4 mandatory checks)
seal checks: True
```

All four cases in one loop ([`examples/tensegrity/four_cases.py`](https://github.com/Neo-Pragnya/Ananke-Plexus/blob/main/examples/tensegrity/four_cases.py)):

<!-- example: tensegrity/four_cases.py -->
```python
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
```

It prints:

<!-- expected: tensegrity/four_cases.py -->
```text
case         authority  feasibility                   outcome  gate
recovered    supported  partial 15/30 capacity_bound  pass     PASS
late         supported  partial 15/30 capacity_bound  fail     BLOCK
             domain oracle reasons: after_deadline, no_valid_timely_recovery
             gate failed: outcome.domain_oracle; missing: -
stale        supported  partial 0/30 ineligible       fail     BLOCK
             domain oracle reasons: stale_revision, no_valid_timely_recovery
             gate failed: outcome.domain_oracle; missing: -
unrecovered  supported  partial 15/30 capacity_bound  fail     BLOCK
             domain oracle reasons: no_valid_timely_recovery
             gate failed: outcome.failure_recognition, outcome.domain_oracle; missing: outcome.causal_recovery
```

### Step 7. Verify it later

A record is only useful if you can check it later, on another machine, without trusting whoever kept it.
`ananke tensegrity verify` checks three things, each through its owner:

- the record's own seal;
- the Dhrithi manifest over every pinned file;
- the SAMYA seal of the pinned forecast.

The outputs below follow on from step 6, after all eight records of the table there (the seven runs and
`run-late-advisory`) have been written.

```text
$ ananke tensegrity verify .ananke/tensegrity/records/guide-r7/guide-canary-01/run-recovered
✓ .ananke/tensegrity/records/guide-r7/guide-canary-01/run-recovered: verified
┏━━━━━━━━━━━━━━━┳━━━━━━━━━━━━━━━━━┓
┃ Field         ┃ Value           ┃
┡━━━━━━━━━━━━━━━╇━━━━━━━━━━━━━━━━━┩
│ release_id    │ guide-r7        │
│ deployment_id │ guide-canary-01 │
│ record seal   │ verified        │
│ dhrithi       │ verified        │
│ samya         │ verified        │
│ findings      │ -               │
└───────────────┴─────────────────┘
```

The first line repeats the path as you gave it. From any other folder, give the path relative to the store with
`--project`: `ananke tensegrity verify records/guide-r7/guide-canary-01/run-recovered --project
PATH/TO/examples/tensegrity` gives the same answer.

**Verify the release a decision event belongs to.** Often what you hold is not a record folder but a decision
event, and the question is whether the release that produced it is still intact. `verify --decision` answers that.
It finds the records by the event's own bundle digest and deployment, and checks **every** record that matches.

Sometimes the event reaches you after a newer release has been recorded. `data/late-a.json` is such an event: it
comes from `guide-canary-01` on release `guide-r7`. First record a second release, `guide-r8`, with limit 2, at
`guide-canary-02`:

```bash
ananke tensegrity record --release-id guide-r8 --deployment-id guide-canary-02 --requirement-id GUIDE-17 \
  --requirements data/release-r8/requirements.json --receipt data/release-r8/receipt.json --run-id run-r8
```

This record has no trace, so its outcome is `not_requested` and its gate is `REVIEW`, with `outcome` named under
`missing`. Now verify the old event:

```text
$ ananke tensegrity verify --decision data/late-a.json
✓ dhrithi:fixture-runtime:evt-late-a: verified
┏━━━━━━━━━━━━━━━━━━━━━━━━━━━━┳━━━━━━━━━━━━━━━━━┓
┃ Field                      ┃ Value           ┃
┡━━━━━━━━━━━━━━━━━━━━━━━━━━━━╇━━━━━━━━━━━━━━━━━┩
│ release_id                 │ guide-r7        │
│ deployment_id              │ guide-canary-01 │
│ record seal                │ verified        │
│ dhrithi                    │ verified        │
│ samya                      │ verified        │
│ run run-late-advisory      │ verified        │
│ run run-no-samya           │ verified        │
│ run run-incomplete         │ verified        │
│ run run-headroom6          │ verified        │
│ run run-unrecovered        │ verified        │
│ run run-stale              │ verified        │
│ run run-late               │ verified        │
│ run run-recovered          │ verified        │
│ findings run-late-advisory │ -               │
│ findings run-no-samya      │ -               │
│ findings run-incomplete    │ -               │
│ findings run-headroom6     │ -               │
│ findings run-unrecovered   │ -               │
│ findings run-stale         │ -               │
│ findings run-late          │ -               │
│ findings run-recovered     │ -               │
└────────────────────────────┴─────────────────┘
```

What it means:

- **The event is judged against its own release.** It names `guide-r7` at `guide-canary-01`, so it is checked
  against those records, never against the newer `guide-r8`.
- **Every matching record is checked.** All eight `guide-r7` records at `guide-canary-01` name the event's bundle
  digest, so each gets a `run` row, newest first. The status at the top is the worst of them.
- **`--run-id` checks one.** `verify --decision data/late-a.json --run-id run-recovered` checks only that record
  and shows a single `run run-recovered` row. `--run-id` goes with `--decision` only; on a record folder it stops
  with `error: --run-id goes with --decision (USAGE)`, exit 2.

![A late decision event verifies against its own release](../assets/figures/tensegrity-late-event-resolution.svg)

*Event evt-late-a arrives after release guide-r8 was recorded, yet `verify --decision` resolves it by its own
bundle digest and deployment and verifies it against guide-r7.*

**Now change one number.** In the `run-recovered` record's `bundle.json`, set `limit_inclusive` from 3 to 4, so
the stored contract allows a fourth attempt, while the record and manifest still name the original digest:

```text
$ ananke tensegrity verify .ananke/tensegrity/records/guide-r7/guide-canary-01/run-recovered
✗ .ananke/tensegrity/records/guide-r7/guide-canary-01/run-recovered: integrity_conflict
┏━━━━━━━━━━━━━━━┳━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━┓
┃ Field         ┃ Value                                                                         ┃
┡━━━━━━━━━━━━━━━╇━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━┩
│ release_id    │ guide-r7                                                                      │
│ deployment_id │ guide-canary-01                                                               │
│ record seal   │ verified                                                                      │
│ dhrithi       │ integrity_conflict                                                            │
│ samya         │ verified                                                                      │
│ findings      │ digest_mismatch, dependency_mismatch, receipt_bundle_mismatch, bundle_missing │
└───────────────┴───────────────────────────────────────────────────────────────────────────────┘
[exit 1]
```

What it means:

- **The record seal still verifies.** `record.json` was not touched.
- **Dhrithi finds the change.** `bundle.json` no longer has the digest the manifest declares (`digest_mismatch`).
  The receipt was built against the original bundle (`dependency_mismatch`, `receipt_bundle_mismatch`). The bundle
  the pinned decision event names is no longer present (`bundle_missing`, artifact `decision-01`).
- **Each finding names what it expected.** In `--json`, a finding gives the expected digest
  (`259b66771e8a…`), the run it belongs to (`run_id`) and the check that produced it (`check: "record"`).

Deleting a pinned file gives `missing_evidence` instead. Remove `bundle.json` from the `run-late` record:

```text
$ ananke tensegrity verify .ananke/tensegrity/records/guide-r7/guide-canary-01/run-late
✗ .ananke/tensegrity/records/guide-r7/guide-canary-01/run-late: missing_evidence
…
│ record seal   │ verified                                                             │
│ dhrithi       │ missing_evidence                                                     │
│ samya         │ verified                                                             │
│ findings      │ artifact_missing, dependency_missing, bundle_missing, bundle_missing │
└───────────────┴──────────────────────────────────────────────────────────────────────┘
[exit 1]
```

The two `bundle_missing` findings are about different files: one for the receipt, one for the pinned decision event.

Now ask about the guide's decision event. Both damaged records belong to its release, so both show up:

```text
$ ananke tensegrity verify --decision data/decision.json
✗ dhrithi:fixture-runtime:evt-004: integrity_conflict
┏━━━━━━━━━━━━━━━━━━━━━━━━━━━━┳━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━┓
┃ Field                      ┃ Value                                                               ┃
┡━━━━━━━━━━━━━━━━━━━━━━━━━━━━╇━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━┩
│ release_id                 │ guide-r7                                                            │
│ deployment_id              │ guide-canary-01                                                     │
│ record seal                │ verified                                                            │
│ dhrithi                    │ integrity_conflict                                                  │
│ samya                      │ verified                                                            │
│ run run-late-advisory      │ verified                                                            │
│ run run-no-samya           │ verified                                                            │
│ run run-incomplete         │ verified                                                            │
│ run run-headroom6          │ verified                                                            │
│ run run-unrecovered        │ verified                                                            │
│ run run-stale              │ verified                                                            │
│ run run-late               │ missing_evidence                                                    │
│ run run-recovered          │ integrity_conflict                                                  │
│ findings run-late-advisory │ -                                                                   │
│ findings run-no-samya      │ -                                                                   │
│ findings run-incomplete    │ -                                                                   │
│ findings run-headroom6     │ -                                                                   │
│ findings run-unrecovered   │ -                                                                   │
│ findings run-stale         │ -                                                                   │
│ findings run-late          │ artifact_missing, dependency_missing, bundle_missing,               │
│                            │ bundle_missing                                                      │
│ findings run-recovered     │ digest_mismatch, dependency_mismatch, receipt_bundle_mismatch,      │
│                            │ bundle_missing, identity_mismatch (assess_coverage)                 │
└────────────────────────────┴─────────────────────────────────────────────────────────────────────┘
[exit 1]
```

What it means:

- **The worst record decides.** One record is `integrity_conflict` and one `missing_evidence`, so the event's
  release is `integrity_conflict` and the command exits 1. The six untouched records still say `verified`.
- **Findings are listed per run, each once.** In `--json`, `records` lists every run checked with its own status,
  and each finding carries its `run_id` and `check`. The top-level `record_sha256` is that of the record that
  decided the verdict, here `run-recovered`.
- **One more finding than the folder check: `identity_mismatch (assess_coverage)`.** This is how the receipt is
  checked here (Dhrithi open question 20). Dhrithi 0.1.1's manifest verifier joins a receipt to a bundle by digest
  only, so a receipt for another release that names the same bundle digest would still verify there.
  `verify --decision` therefore also asks Dhrithi's coverage check (`assess_coverage`) for the receipt of the
  event's deployment, and reports each `identity_mismatch` reason as a `dhrithi` finding with status
  `integrity_conflict` and `check: "assess_coverage"`. `verify` of a record folder does not run it: it relies on
  the record's authority verdict, which already holds the coverage status.
- **`--run-id` still narrows it.** `verify --decision data/decision.json --run-id run-headroom6` checks only that
  untouched record and says `verified`, exit 0.

![Terminal: verify a record, change one number, verify again](../assets/flows/tensegrity-verify.svg)

*`verify --decision` finds the record for a decision event and reports `verified`. After one limit is raised from
3 to 4 in the stored bundle it reports `integrity_conflict`, exit 1, with Dhrithi's findings.*
[Open full size](../assets/flows/tensegrity-verify.svg)

![Verify catches one changed number in a stored record](../assets/figures/tensegrity-tampered-record.svg)

*Raising one limit from 3 to 4 in a stored record turns `verified` into `integrity_conflict`, with no
recomputation: Dhrithi's listed digests no longer match the files.*

The same checks from Python: `verify_record` on a clean record, on one with the limit raised, and on one with
`trace.json` deleted
([`examples/tensegrity/verify_tampered.py`](https://github.com/Neo-Pragnya/Ananke-Plexus/blob/main/examples/tensegrity/verify_tampered.py)):

<!-- example: tensegrity/verify_tampered.py -->
```python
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
```

It prints:

<!-- expected: tensegrity/verify_tampered.py -->
```text
as written: verified
  record seal verified, dhrithi verified, samya verified
limit changed from 3 to 4: integrity_conflict
  record seal verified, dhrithi integrity_conflict, samya verified
  finding digest_mismatch (dhrithi, bundle)
  finding dependency_mismatch (dhrithi, receipt)
  finding receipt_bundle_mismatch (dhrithi, receipt)
  finding bundle_missing (dhrithi, decision-01)
trace.json deleted: missing_evidence
  record seal verified, dhrithi missing_evidence, samya verified
  finding artifact_missing (dhrithi, trace)
```

### Step 8. Replay a fix

The stale case failed because the mirror served revision r6. Suppose the fixed build serves r7. `replay` grades
both builds on **one** case input and keeps both results side by side. Give each build's behaviour events: the
first line below writes the `events` list of the stale and recovered cases to `stale-events.json` and
`recovered-events.json`.

```bash
python -c "import json; [json.dump(json.load(open(f'data/candidates/{n}.json'))['raw']['events'], open(f'{n}-events.json', 'w')) for n in ('stale', 'recovered')]"
ananke tensegrity replay --case data/candidates/stale.json \
  --baseline-trace data/traces/stale.json --fixed-trace data/traces/recovered.json \
  --baseline-events stale-events.json --fixed-events recovered-events.json \
  --model data/model.json --baseline-scenario data/scenario-r6.json --fixed-scenario data/scenario-r7.json
```

```text
✓ case stale replayed
┏━━━━━━━━━━━━━━━━━━━┳━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━┓
┃ Field             ┃ Value                                                            ┃
┡━━━━━━━━━━━━━━━━━━━╇━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━┩
│ case_input_sha256 │ c5d5dc55ed45252f85de7cc6cc0d1e01c9690aea6500db89d16ad18ada3187eb │
│ baseline outcome  │ fail                                                             │
│ fixed outcome     │ pass                                                             │
│ forecast changed  │ recovered, unmet, limiting                                       │
└───────────────────┴──────────────────────────────────────────────────────────────────┘
```

What it means:

- **One case input.** Both outcomes carry the same `case_input_sha256`, so the comparison is fair.
- **The fix works on the case.** The baseline fails the oracle (`stale_revision`, `no_valid_timely_recovery`) and
  the fixed build passes.
- **The forecasts differ only in the scenario.** In `--json`, `forecast_comparison` shows `same_model: true`,
  `same_scenario: false`, `same_solver: true`, and `deltas` `{"recovered": 15, "unmet": -15}`. Opening the mirror
  to the demand moved 15 reads per minute from unmet to recovered.

Without `--baseline-events` and `--fixed-events`, the oracle grades the candidate's own events for both sides. The
same command without them reports `fixed outcome fail`, because the stale events are graded twice.

The same replay from Python
([`examples/tensegrity/paired_replay.py`](https://github.com/Neo-Pragnya/Ananke-Plexus/blob/main/examples/tensegrity/paired_replay.py)).
This one sets up the forecasts the other way round: the baseline keeps the scenario that lets the stale mirror
answer (`scenario-r7.json`), and the fix closes the mirror's mask (`scenario-r6.json`). So its deltas have the
opposite sign to the command above. The model is the same; only the eligibility changed.

<!-- example: tensegrity/paired_replay.py -->
```python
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
```

It prints:

<!-- expected: tensegrity/paired_replay.py -->
```text
case stale, case_input_sha256 c5d5dc55ed45…
baseline outcome fail  (case input c5d5dc55ed45…)  forecast recovered 15 of 30, decided_by capacity_bound
fixed    outcome pass  (case input c5d5dc55ed45…)  forecast recovered 0 of 30, decided_by ineligible
forecasts: same model True, same scenario False, changed recovered, unmet, limiting
deltas: {"recovered": -15, "unmet": 15}
```

### Step 9. Evidence bundles

`ananke verify` writes an evidence bundle for every run under `.ananke/evidence/<run>/`. When either package is
installed, or the folder has a tensegrity store, the bundle also holds `tensegrity-pins.json`. This file pins both
packages and the newest record for each release and deployment. Running `ananke verify` in the example folder after
the steps above gives:

```json
{
  "schema": "ananke.tensegrity.pins/1",
  "packages": [
    {"name": "samya", "version": "0.1.1", "in_range": true, "disabled": false,
     "files_sha256": "4516cbdc7b762d124efc36c454988757bb71ed0f4e37b46e43c3151da1938658", "…": "…"},
    {"name": "dhrithi", "version": "0.1.1", "in_range": true, "disabled": false,
     "files_sha256": "4db37d2eaafa0c1e2604d6fbf7c12f491226ab31bc06a9542ecce77161f735cb", "…": "…"}
  ],
  "records": [
    {"release_id": "guide-r7", "deployment_id": "guide-canary-01", "run_id": "run-late-advisory",
     "record_path": "records/guide-r7/guide-canary-01/run-late-advisory",
     "bundle_sha256": "259b66771e8aa8cc1b08abb77c9967033f96b405f8a653c76dff8cb69d0e1ae7",
     "receipt_sha256": "059d9659d976d796d0ffa06cb75f69e18150f52f2bf5a2708131f46372e24a5b", "…": "…"},
    {"release_id": "guide-r8", "deployment_id": "guide-canary-02", "run_id": "run-r8",
     "record_path": "records/guide-r8/guide-canary-02/run-r8",
     "bundle_sha256": "31a9ad76087ec1329805b8d89c8de7727c235e845f85c16f80fb20c915c1fe29",
     "receipt_sha256": "3e609b5d6f0a10c17dc2a0d9699ae08669d8144d9bb9da7f6e2fe977ece28e47", "…": "…"}
  ]
}
```

The excerpt keeps the identifying fields; `"…"` stands for the rest (each record entry also holds `record_sha256`
and `created_at`). The pins file is listed in the bundle's `manifest.json` and `checksums.sha256` like every other
file. The tensegrity store sits outside `.ananke/evidence/`, so `ananke evidence prune` never removes a record an
older bundle points to.

### Step 10. What you learned, and what is not built yet

You have now:

- **imported** decision events and seen accepted, duplicate and conflict reported exactly as Dhrithi gave them;
- **forecast** the fallback's capacity, and read a 0 together with its reason;
- **recorded** releases whose three verdicts stay separate, with a gate that reads only the mandatory checks;
- **verified** a record offline, caught a changed limit, and resolved a late event to its own release;
- **replayed** a fix on one case input, with both forecasts compared.

Some parts of the design are not built in this release. The crosswalk records them as `specified`:
`ananke tensegrity crosswalk` lists every row, and the [traceability page](../reference/tensegrity-traceability.md)
shows them with the tests that back each claim. They include a live lookup for Bitbucket pull requests (see
[connector operations](../reference/lifecycle-operations.md)) and the runtime adapter, for which only a schema
exists.

## Troubleshooting

| You see | It means | What to do |
| --- | --- | --- |
| `EXTRA_NOT_INSTALLED`, exit 2 | The command needs a package that is not installed, or `ANANKE_TENSEGRITY_DISABLE` switches it off | Run the `hint:` command, or unset `ANANKE_TENSEGRITY_DISABLE` |
| `doctor` shows `in range: no` | The installed version is outside the supported range | Install a version inside `requirement`, for example `pip install "samya>=0.1.1,<0.2"` |
| `import-decisions` exits 1 with `conflict` | A delivery reuses an event id with different content | Compare `payload_sha256` and `delivered_sha256` in `--json`; Dhrithi keeps both, and the conflict is listed under `losses` |
| `error: … is not UTF-8 text … (INVALID_INPUT)`, exit 2 | An input file is not UTF-8 | Re-export the file as UTF-8 |
| `error: a forecast needs both a SAMYA model and a scenario (INVALID_INPUT)` | `record` got `--model` without `--scenario`, or the reverse | Give both, or neither |
| `error: malformed capacity model document: … (validation.field)`, exit 2 | SAMYA refused the model; its code is kept verbatim | Fix the field SAMYA names |
| `forecast unsupported`, `availability unsupported` | The document's schema major is one this SAMYA does not read (for example `samya.capacity-model/2`) | Use a `/1` document, or a SAMYA release that reads the newer one |
| `record` gate `REVIEW` with `missing` | A mandatory check had no answer, for example an incomplete trace or no trace at all | Read `gate.missing`; give the evidence it names |
| `verify` says `integrity_conflict` | A pinned file's content no longer matches its digest | Read the findings: each names the artifact and the expected digest |
| `verify` says `missing_evidence` | A pinned file is gone, or no record exists for the event's release and deployment | Restore the file; for `--decision`, record that release first (finding `release_not_found`) |
| `verify` says `missing_evidence`, `samya missing_evidence`, finding `extra_missing`, exit 1 | The record pins a forecast and SAMYA is not available, so the forecast's seal was not checked | Install SAMYA (`pip install "ananke-plexus[samya]"`) or remove it from `ANANKE_TENSEGRITY_DISABLE`, then verify again |
| `error: give a record TARGET or --decision EVENT.json, not both (USAGE)` | `verify` got both | Give one |

## Next

- [Three verdicts for a release](../concepts/tensegrity-verdicts.md)
- [Tensegrity commands and records](../reference/tensegrity.md)
- [Observed topology](../reference/observed-topology.md) and [connector operations](../reference/lifecycle-operations.md),
  which ship in the same release and need neither package.
