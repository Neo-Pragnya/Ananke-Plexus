---
title: Tensegrity commands and records
description: Every ananke tensegrity command with its options and exit statuses, the record schemas it writes, and its error codes. SAMYA and Dhrithi are optional extras.
---

# Tensegrity commands and records

`ananke tensegrity` is the command group for the optional SAMYA and Dhrithi integration: import decision events,
forecast capacity, record a release with three verdicts, verify it offline and replay a fix. This page is the exact
reference. For the ideas, read [Three verdicts for a release](../concepts/tensegrity-verdicts.md); for a
walk-through, [Using SAMYA and Dhrithi](../guides/samya-dhrithi.md).

Install: `pip install "ananke-plexus[tensegrity]"` (or `[samya]`, `[dhrithi]`). The option tables below are taken
from `ananke tensegrity <command> --help`.

## Conventions

- `--json` prints the command's result model as JSON (`model_dump_json(indent=2)`); the schema names are listed
  [below](#record-schemas).
- Errors go to stderr as `error: <message> (<code>)`. A missing extra adds a line `hint: pip install
  "ananke-plexus[<extra>]"`.
- Exit statuses: **0** done, **1** an integrity outcome a script must be able to detect (named per command), **2**
  usage, unreadable input, a missing extra or an error a package raised.
- Every command checks the packages it needs before it reads any input, so a missing extra is always
  `EXTRA_NOT_INSTALLED`.

| Command | Needs |
| --- | --- |
| `doctor` | nothing |
| `import-decisions` | dhrithi |
| `forecast` | samya |
| `record` | dhrithi (uses samya when it is installed; otherwise feasibility is `extra_missing`) |
| `verify` | dhrithi (uses samya to check a pinned forecast seal) |
| `replay` | dhrithi (uses samya for the two forecasts) |
| `crosswalk` | nothing |

With dhrithi installed and `ANANKE_TENSEGRITY_DISABLE=samya`, each command that only *uses* samya behaves as
follows (checked on the guide example):

| Command | With samya switched off |
| --- | --- |
| `record` | Records the release. Feasibility is `availability: "extra_missing"` with every number `null`, `error_code: "EXTRA_NOT_INSTALLED"` and the scenario's `route_mask` kept. Authority, outcome and gate are unchanged. |
| `verify` | When the record pins a forecast: `samya_status: "missing_evidence"`, a `plexus` finding `extra_missing` (artifact `forecast`, with `expected` holding the extra, the install hint and the forecast's `result_sha256`), overall status `missing_evidence`, **exit 1**. A record that pins no forecast (one made with samya switched off) still verifies: `samya -`, exit 0. |
| `replay` | Both outcomes as usual; both forecasts `extra_missing`, no `forecast_comparison`; the text output shows `forecast changed -`. |
| `forecast` | `error: samya is disabled by ANANKE_TENSEGRITY_DISABLE; remove it from that variable to use it (EXTRA_NOT_INSTALLED)`, exit 2. |

## ananke tensegrity doctor

```text
ananke tensegrity doctor [OPTIONS]
```

Each optional package: installed or not, version, whether it is in the supported range, its installed-files digest,
and whether `ANANKE_TENSEGRITY_DISABLE` turns it off.

| Option | Description |
| --- | --- |
| `--json` | Machine-readable output |
| `--import-check` / `--no-import-check` | Also import each installed package to prove it loads (default: `--import-check`) |
| `--strict` | Exit 2 unless both packages are usable |

Exit: 0; with `--strict`, 2 unless both packages are installed, in range, not disabled and importable.

With both packages installed (`files_sha256` depends on the wheel and platform, so yours will differ):

```json
{
  "schema": "ananke.tensegrity.doctor/1",
  "disable_env": null,
  "packages": [
    {
      "name": "samya",
      "requirement": "samya>=0.1.1,<0.2",
      "installed": true,
      "disabled": false,
      "version": "0.1.1",
      "in_range": true,
      "files_sha256": "4516cbdc7b762d124efc36c454988757bb71ed0f4e37b46e43c3151da1938658",
      "importable": true,
      "import_error": null
    },
    {
      "name": "dhrithi",
      "requirement": "dhrithi>=0.1.1,<0.2",
      "installed": true,
      "disabled": false,
      "version": "0.1.1",
      "in_range": true,
      "files_sha256": "4db37d2eaafa0c1e2604d6fbf7c12f491226ab31bc06a9542ecce77161f735cb",
      "importable": true,
      "import_error": null
    }
  ]
}
```

`disable_env` is the value of `ANANKE_TENSEGRITY_DISABLE`, or `null`. `importable` is `null` with
`--no-import-check`. The same package entries (with `importable: null`) are copied into every release record and
into `tensegrity-pins.json`.

## ananke tensegrity import-decisions

```text
ananke tensegrity import-decisions [OPTIONS]
```

Import Dhrithi decision events through the Dhrithi evidence store into a Plexus trace, keeping each event's
identity; accepted, duplicate and conflict are reported verbatim.

| Option | Description |
| --- | --- |
| `--events <path>` (required) | Decision events: a JSON array, one object, or JSON Lines |
| `--run-id <str>` (required) | The Plexus run the decisions belong to |
| `--bundle <path>` | A `dhrithi.contract/1` bundle each event must join |
| `--tenant <str>` | Dhrithi store tenant (default: `ananke`) |
| `--deployment-id <str>` | Pin the store to one deployment (events from others are refused) |
| `--trace-id <str>` | Trace id (default: the run id) |
| `--complete` / `--incomplete` | State whether the trace is complete (default: not stated) |
| `--project <path>` | Repository root (default: `.`) |
| `--json` | Machine-readable output |

Exit: 0; **1** on a conflict or a refused event; 2.

Each event becomes a `policy` span with the id `dhrithi:<producer>:<event_id>` and these attributes:
`dhrithi.schema`, `dhrithi.producer`, `dhrithi.event_id`, `dhrithi.deployment_id`, `dhrithi.release_id`,
`dhrithi.bundle_sha256`, `dhrithi.rule_id`, `dhrithi.action`, `dhrithi.payload_sha256`, `dhrithi.import_status`,
`dhrithi.sequence`. The trace's `policy_hash` is set only when every event names the same bundle. Losses are listed
with the codes `mixed_bundles`, `conflict_not_imported`, `rejected_event`, `unmapped_field` and
`timestamp_precision`. Every other field of the stored `dhrithi.decision/1` event is kept on the span as
`dhrithi.<field>` (for example `dhrithi.action_id`, `dhrithi.current`, `dhrithi.limit_inclusive`), so the event can
be read back from its span. For v1 events this means `unmapped_field` and `timestamp_precision` do not occur.

**One span per logical event per trace.** The first delivery of an event in one import adds its span, whether
Dhrithi answers `accepted` or `duplicate`; the answer is in `dhrithi.import_status`. Later deliveries of the same
event point at that span (`span_id`). A conflict adds no span (`span_id: null`).

**A later import merges into the run's trace.** When `.ananke/traces/<run-id>.json` already holds a trace this
importer wrote, the next import into the same `--run-id` merges into it:

- the spans already there are kept as they are, and spans of new events are appended in delivery order (importing
  a file with a new event `evt-005` into the guide's `guide-run-1` gives `accepted 1` and a trace with the spans
  for `evt-004` and `evt-005`, both `accepted`);
- an event that already has a span adds no second one, but its status for this delivery is still reported (the
  three deliveries above, imported into `guide-run-1`, give `duplicate 2`, `conflict 1`, and the span keeps
  `dhrithi.import_status: accepted`);
- a conflict is a `conflict_not_imported` loss and leaves the span unchanged;
- `policy_hash` and the `mixed_bundles` loss are judged over the merged trace;
- an import that adds nothing leaves the file byte for byte unchanged.

The importer never merges into or overwrites a trace it did not write, and a different `--trace-id` for a run that
already has one is refused. Both exit 2 with `INVALID_INPUT`. In the second command, `run-recovered.json` is an
agent framework's export of the guide's recovered trace, and the error prints its full path:

```text
$ ananke tensegrity import-decisions --events data/decision.json --run-id guide-run-1 --trace-id other-trace
error: run 'guide-run-1' already has trace 'guide-run-1', not 'other-trace' (INVALID_INPUT)
[exit 2]
$ ananke tensegrity import-decisions --events data/decision.json --run-id run-recovered
error: …/.ananke/traces/run-recovered.json holds a trace this importer did not write; not merging into or overwriting it (INVALID_INPUT)
[exit 2]
```

Where things go, relative to `--project`:

| What | Where |
| --- | --- |
| The Dhrithi evidence store (tenant `ananke`, unpinned unless `--deployment-id`) | `.ananke/tensegrity/dhrithi/evidence.sqlite` |
| Each accepted event, under its digest | `.ananke/tensegrity/objects/sha256/<aa>/<digest>.json` |
| The trace | `.ananke/traces/<run-id>.json` |

Three deliveries in one JSON Lines file (the guide event, the same event again, and a copy with another
`action_id`), imported as a new run into a store that already holds the event:

```text
$ ananke tensegrity import-decisions --events deliveries.jsonl --run-id guide-run-2
✗ 3 decision(s) imported into run 'guide-run-2'
┏━━━━━━━━━━━━━┳━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━┓
┃ Field       ┃ Value                                                            ┃
┡━━━━━━━━━━━━━╇━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━┩
│ accepted    │ 0                                                                │
│ duplicate   │ 2                                                                │
│ conflict    │ 1                                                                │
│ rejected    │ 0                                                                │
│ policy_hash │ 259b66771e8aa8cc1b08abb77c9967033f96b405f8a653c76dff8cb69d0e1ae7 │
│ losses      │ 1                                                                │
│ trace       │ .ananke/traces/guide-run-2.json                                  │
└─────────────┴──────────────────────────────────────────────────────────────────┘
[exit 1]
```

In a fresh store the same file gives accepted 1, duplicate 1, conflict 1. The same import with `--json` (the
second, identical decision entry and the span's usage block are left out here):

```json
{
  "schema": "ananke.tensegrity.decision-import/1",
  "run_id": "guide-run-2",
  "tenant": "ananke",
  "deployment_id": null,
  "store_path": ".ananke/tensegrity/dhrithi/evidence.sqlite",
  "bundle_sha256": null,
  "policy_hash": "259b66771e8aa8cc1b08abb77c9967033f96b405f8a653c76dff8cb69d0e1ae7",
  "decisions": [
    {
      "producer": "fixture-runtime",
      "event_id": "evt-004",
      "status": "duplicate",
      "sequence": 1,
      "payload_sha256": "62ae4535db6b5e40d79060835199e24e700a2541435dcc44bf306c829854db3f",
      "delivered_sha256": "62ae4535db6b5e40d79060835199e24e700a2541435dcc44bf306c829854db3f",
      "deployment_scope": "*",
      "span_id": "dhrithi:fixture-runtime:evt-004",
      "conflict": null
    },
    {
      "producer": "fixture-runtime",
      "event_id": "evt-004",
      "status": "conflict",
      "sequence": 1,
      "payload_sha256": "62ae4535db6b5e40d79060835199e24e700a2541435dcc44bf306c829854db3f",
      "delivered_sha256": "ed59085b7d7fae168e45dfc1c77c6e2c75862e367ba68c5df2dd2f39d67afe4b",
      "deployment_scope": "*",
      "span_id": null,
      "conflict": {
        "conflict_id": 2,
        "original_sequence": 1,
        "original_sha256": "62ae4535db6b5e40d79060835199e24e700a2541435dcc44bf306c829854db3f",
        "conflicting_sha256": "ed59085b7d7fae168e45dfc1c77c6e2c75862e367ba68c5df2dd2f39d67afe4b"
      }
    }
  ],
  "rejected": [],
  "losses": [
    {
      "code": "conflict_not_imported",
      "field": null,
      "producer": "fixture-runtime",
      "event_id": "evt-004",
      "detail": "conflicting payload ed59085b7d7fae168e45dfc1c77c6e2c75862e367ba68c5df2dd2f39d67afe4b is kept by Dhrithi as conflict 2; the original is 62ae4535db6b5e40d79060835199e24e700a2541435dcc44bf306c829854db3f"
    }
  ],
  "trace": {
    "trace_id": "guide-run-2",
    "run_id": "guide-run-2",
    "runtime": "dhrithi",
    "spans": [
      {
        "span_id": "dhrithi:fixture-runtime:evt-004",
        "parent_span_id": null,
        "kind": "policy",
        "name": "retrieval-attempt-ceiling",
        "started_at": "2026-01-01T00:00:09Z",
        "attributes": {
          "dhrithi.schema": "dhrithi.decision/1",
          "dhrithi.producer": "fixture-runtime",
          "dhrithi.event_id": "evt-004",
          "dhrithi.deployment_id": "guide-canary-01",
          "dhrithi.release_id": "guide-r7",
          "dhrithi.bundle_sha256": "259b66771e8aa8cc1b08abb77c9967033f96b405f8a653c76dff8cb69d0e1ae7",
          "dhrithi.rule_id": "retrieval-attempt-ceiling",
          "dhrithi.action": "reject_before_dispatch",
          "dhrithi.payload_sha256": "62ae4535db6b5e40d79060835199e24e700a2541435dcc44bf306c829854db3f",
          "dhrithi.import_status": "duplicate",
          "dhrithi.sequence": 1,
          "dhrithi.action_id": "action-004",
          "dhrithi.current": 3,
          "dhrithi.limit_inclusive": 3,
          "…": "the other decision fields, each as dhrithi.<field>"
        }
      }
    ],
    "policy_hash": "259b66771e8aa8cc1b08abb77c9967033f96b405f8a653c76dff8cb69d0e1ae7",
    "complete": null
  },
  "trace_path": ".ananke/traces/guide-run-2.json"
}
```

A rejected event is listed under `rejected` with Dhrithi's code verbatim (for example `missing_field`,
`float_not_allowed`, `unsupported_major`). A file that is not UTF-8 stops the command before anything is
imported:

```text
$ ananke tensegrity import-decisions --events bin.json --run-id x
error: bin.json is not UTF-8 text: 'utf-8' codec can't decode byte 0xff in position 0: invalid start byte (INVALID_INPUT)
[exit 2]
```

## ananke tensegrity forecast

```text
ananke tensegrity forecast [OPTIONS]
```

A SAMYA capacity forecast for displaced demand (simulated evidence; it never gates a release).

| Option | Description |
| --- | --- |
| `--model <path>` (required) | A `samya.capacity-model/1` document |
| `--scenario <path>` (required) | A `samya.outage-scenario/1` document |
| `--store` / `--no-store` | Keep the sealed result in the tensegrity store (default: `--store`) |
| `--project <path>` | Repository root (default: `.`) |
| `--json` | Machine-readable output |

Exit: 0; 2.

`ananke tensegrity forecast --model data/model.json --scenario data/scenario-r7.json --json` on the guide example:

```json
{
  "availability": "recorded",
  "evidence_class": "simulated",
  "status": "partial",
  "decided_by": "capacity_bound",
  "demand": 30,
  "recovered": 15,
  "unmet": 15,
  "unit": "reads/min",
  "limiting": [
    {
      "kind": "route_capacity",
      "id": "mirror",
      "available": 15
    }
  ],
  "missing_inputs": [],
  "route_mask": {
    "mirror": true
  },
  "eligibility_ref": null,
  "model_id": "guide-mirror",
  "scenario_id": "primary-timeout",
  "model_sha256": "d5aa7ba6a439a987c698b30e4d24473bd9148efddf1e276c2a0280afa1b3d400",
  "scenario_sha256": "982eb0aaf64cb131247b2665a798e259b5c6cf0013c65f1f498b5b76ba0031a3",
  "input_sha256": "fedf8655cdfeec71d2cc953a15fbced38df9acb4de9326a27bc522eec460b44f",
  "result_sha256": "0284bd7bfa07d6d581bc9b05c4dc5c1dc9a54a55c67e3b8ab104c43b51f2c196",
  "result_schema": "samya.allocation-result/1",
  "solver_name": "samya.capacity.single-route",
  "solver_version": "0.1.1",
  "seal_verified": true,
  "error_code": null,
  "error_message": null
}
```

With `scenario-r6.json` (the mirror closed to this demand), only these fields differ:

| Field | scenario-r7 | scenario-r6 |
| --- | --- | --- |
| `decided_by` | `capacity_bound` | `ineligible` |
| `recovered` / `unmet` | 15 / 15 | 0 / 30 |
| `limiting` | `[{"kind": "route_capacity", "id": "mirror", "available": 15}]` | `[{"kind": "eligibility", "id": "mirror", "available": 0}]` |
| `route_mask` | `{"mirror": true}` | `{"mirror": false}` |
| `scenario_sha256` | `982eb0aa…ba0031a3` | `ab1107df…b3f31a52` |
| `input_sha256` | `fedf8655…c460b44f` | `c9bd6a5b…bf599d6f5` |
| `result_sha256` | `0284bd7b…51f2c196` | `a2d07a5b…51210728` |

The model digest is the same in both, because only the scenario changed.

| Field | Meaning |
| --- | --- |
| `availability` | `recorded`, `not_requested`, `extra_missing`, `unsupported` or `failed` ([unknown is not zero](../concepts/tensegrity-verdicts.md#unknown-is-not-zero)) |
| `evidence_class` | Always `simulated`: a forecast is a calculation over a model |
| `status` | SAMYA's allocation status verbatim: `complete`, `partial`, `unknown`, `resource_limited` |
| `decided_by` | What decided the numbers, verbatim (for example `capacity_bound`, `ineligible`, `missing_measurement`, `budget_exhausted`) |
| `demand`, `recovered`, `unmet`, `unit` | The displaced demand, how much the fallback carries, how much is left over, and the unit; `recovered` and `unmet` are `null` when unknown, never 0 |
| `limiting` | Each limit that stopped the rest: `kind` (`route_capacity`, `shared_resource`, `eligibility`), `id`, `available` |
| `missing_inputs` | Measurements SAMYA needed and did not have (with `status: unknown`) |
| `route_mask`, `eligibility_ref` | The scenario's eligibility mask and reference, copied from the input, so they are known even when SAMYA is not |
| `model_id`, `scenario_id` | The input documents' ids |
| `model_sha256`, `scenario_sha256`, `input_sha256` | SAMYA's digests of the inputs; stable across SAMYA releases |
| `result_sha256` | SAMYA's seal on the result, and its key in the store. It includes `solver_version`, so it **differs between SAMYA releases** for the same inputs |
| `result_schema`, `solver_name`, `solver_version` | What produced the result |
| `seal_verified` | `true` when the stored copy's seal was checked through SAMYA; `null` with `--no-store` |
| `error_code`, `error_message` | The package's code and message when `availability` is `failed` or `unsupported`, or `EXTRA_NOT_INSTALLED` inside a record |

A document with a schema major this SAMYA does not read is not an error; it is an `unsupported` verdict with every
number unknown:

```text
$ ananke tensegrity forecast --model model-v2.json --scenario data/scenario-r7.json --no-store
✗ forecast unsupported
┏━━━━━━━━━━━━━━━┳━━━━━━━━━━━━━┓
┃ Field         ┃ Value       ┃
┡━━━━━━━━━━━━━━━╇━━━━━━━━━━━━━┩
│ availability  │ unsupported │
│ status        │ -           │
│ decided_by    │ -           │
│ recovered     │ unknown     │
│ unmet         │ unknown     │
│ unit          │ -           │
│ limiting      │ -           │
│ result_sha256 │ -           │
└───────────────┴─────────────┘
[exit 0]
```

(`model-v2.json` is the guide model with `schema` set to `samya.capacity-model/2`.)

## ananke tensegrity record

```text
ananke tensegrity record [OPTIONS]
```

Record authority (Dhrithi coverage), feasibility (SAMYA, optional) and delivered outcome as three separate verdicts,
and the gate over the mandatory checks.

| Option | Description |
| --- | --- |
| `--release-id <str>` (required) | The release being recorded |
| `--deployment-id <str>` (required) | The deployment the evidence comes from |
| `--requirement-id <str>` (required) | The Plexus requirement it answers |
| `--requirements <path>` (required) | Dhrithi requirement set, or a compiled `dhrithi.contract/1` bundle |
| `--receipt <path>` (required) | The runtime's `dhrithi.receipt/1` |
| `--decision <path>` | A `dhrithi.decision/1` event (repeat) |
| `--model <path>` | `samya.capacity-model/1` (with `--scenario`) |
| `--scenario <path>` | `samya.outage-scenario/1` (with `--model`) |
| `--trace <path>` | The `AgentTrace` JSON to evaluate |
| `--case <path>` | Regression candidate or case for the domain oracle |
| `--candidate-events <path>` | Behaviour-under-test events for the domain oracle |
| `--spec-hash <str>` | The requirement's spec hash |
| `--run-id <str>` | Run id (default: generated) |
| `--advisory <str>` | `NAME=DECIMAL` advisory score, never read (repeat) |
| `--project <path>` | Repository root (default: `.`) |
| `--json` | Machine-readable output |

Exit: 0 when the gate is `PASS` or `REVIEW`; **1** when it is `BLOCK`; 2.

`--json` prints `{"record": <the release record>, "record_dir": …, "manifest_path": …}`, with both paths relative to
the project.

**On disk.** Each record is a folder under the project's tensegrity store, next to the objects and the index:

```text
.ananke/tensegrity/
├── index.json                      ananke.tensegrity.store-index/1: one entry per record (release, deployment, run, digests)
├── index.lock
├── objects/sha256/<aa>/<digest>.json   package records and forecasts, under the digest the package gave them
├── dhrithi/evidence.sqlite         the Dhrithi evidence store (imported decision events)
└── records/<release>/<deployment>/<run>/
    ├── record.json                 the sealed release record
    ├── dhrithi-manifest.json       Dhrithi's provenance manifest over every file here (id record-<record_sha256>)
    ├── bundle.json  receipt.json  decision-01.json …
    ├── model.json  scenario.json  forecast.json      when a forecast was recorded
    └── trace.json  case.json  (candidate-events)     when an outcome was recorded
```

The folder is written to a staging place first and moved into place whole, so a reader never sees half a record.
The store sits outside `.ananke/evidence/`, so `ananke evidence prune` never removes it.

**The record.** The recovered guide case (`run-recovered` in the [guide](../guides/samya-dhrithi.md#step-6-record-the-release)), as written to `record.json`.
Your `files_sha256` and `record_sha256` will differ: the seal covers each package's `files_sha256`, which depends on
the platform and the package build, so the same inputs seal differently on another machine. Compare two records by
their input and outcome digests (`authority.bundle_sha256`, `feasibility.model_sha256` and `input_sha256`,
`outcome.case_input_sha256` and `trace_sha256`), never by `record_sha256`:

```json
{
  "schema": "ananke.tensegrity.release-record/1",
  "release_id": "guide-r7",
  "deployment_id": "guide-canary-01",
  "run_id": "run-recovered",
  "requirement": {
    "id": "GUIDE-17",
    "spec_hash": null
  },
  "packages": [
    {
      "name": "samya",
      "requirement": "samya>=0.1.1,<0.2",
      "installed": true,
      "disabled": false,
      "version": "0.1.1",
      "in_range": true,
      "files_sha256": "4516cbdc7b762d124efc36c454988757bb71ed0f4e37b46e43c3151da1938658",
      "importable": null,
      "import_error": null
    },
    {
      "name": "dhrithi",
      "requirement": "dhrithi>=0.1.1,<0.2",
      "installed": true,
      "disabled": false,
      "version": "0.1.1",
      "in_range": true,
      "files_sha256": "4db37d2eaafa0c1e2604d6fbf7c12f491226ab31bc06a9542ecce77161f735cb",
      "importable": null,
      "import_error": null
    }
  ],
  "authority": {
    "availability": "recorded",
    "evidence_class": "capability_claim",
    "status": "supported",
    "release_id": "guide-r7",
    "deployment_id": "guide-canary-01",
    "bundle_sha256": "259b66771e8aa8cc1b08abb77c9967033f96b405f8a653c76dff8cb69d0e1ae7",
    "receipt_sha256": "059d9659d976d796d0ffa06cb75f69e18150f52f2bf5a2708131f46372e24a5b",
    "preventive_covered": 1,
    "preventive_total": 1,
    "observational_covered": 0,
    "observational_total": 1,
    "exercised": 1,
    "unmatched_events": 0,
    "evidence": {
      "complete": "not_assessed",
      "exercised": "assessed_from_events",
      "supported": "claimed_by_receipt"
    },
    "rules": [
      {
        "rule_id": "retrieval-attempt-ceiling",
        "source_id": "GUIDE-17@r7",
        "assessment": "supported",
        "exercised": 1,
        "mismatches": []
      }
    ],
    "reasons": [],
    "error_code": null,
    "error_message": null
  },
  "feasibility": {
    "availability": "recorded",
    "evidence_class": "simulated",
    "status": "partial",
    "decided_by": "capacity_bound",
    "demand": 30,
    "recovered": 15,
    "unmet": 15,
    "unit": "reads/min",
    "limiting": [
      {
        "kind": "route_capacity",
        "id": "mirror",
        "available": 15
      }
    ],
    "missing_inputs": [],
    "route_mask": {
      "mirror": true
    },
    "eligibility_ref": null,
    "model_id": "guide-mirror",
    "scenario_id": "primary-timeout",
    "model_sha256": "d5aa7ba6a439a987c698b30e4d24473bd9148efddf1e276c2a0280afa1b3d400",
    "scenario_sha256": "982eb0aaf64cb131247b2665a798e259b5c6cf0013c65f1f498b5b76ba0031a3",
    "input_sha256": "fedf8655cdfeec71d2cc953a15fbced38df9acb4de9326a27bc522eec460b44f",
    "result_sha256": "0284bd7bfa07d6d581bc9b05c4dc5c1dc9a54a55c67e3b8ab104c43b51f2c196",
    "result_schema": "samya.allocation-result/1",
    "solver_name": "samya.capacity.single-route",
    "solver_version": "0.1.1",
    "seal_verified": true,
    "error_code": null,
    "error_message": null
  },
  "outcome": {
    "availability": "recorded",
    "status": "pass",
    "evidence_class": "executed_fixture",
    "metrics": [
      {
        "metric_id": "outcome.failure_recognition",
        "evaluator_id": "ananke.resilience.failure_recognition",
        "evaluator_version": "1",
        "status": "pass",
        "source_status": "pass",
        "mandatory": true,
        "reasons": [],
        "missing": [],
        "checks": {}
      },
      {
        "metric_id": "outcome.causal_recovery",
        "evaluator_id": "ananke.tensegrity.causal_recovery",
        "evaluator_version": "1",
        "status": "pass",
        "source_status": "pass",
        "mandatory": true,
        "reasons": [],
        "missing": [],
        "checks": {}
      },
      {
        "metric_id": "outcome.domain_oracle",
        "evaluator_id": "ananke.tensegrity.domain_oracle",
        "evaluator_version": "1",
        "status": "pass",
        "source_status": "pass",
        "mandatory": true,
        "reasons": [],
        "missing": [],
        "checks": {
          "permitted_tools": "pass",
          "tool_limit": "pass",
          "valid_timely_recovery": "pass"
        }
      }
    ],
    "missing": [],
    "case_input_sha256": "772f059b28a2be581088319c57dbaa2ff409d44f4f05f47775c621d77103382f",
    "trace_sha256": "7846d5f6af44644401e09f65b24ff55b98b6c5c34a14b696bca410783251abbb",
    "trace_complete": true,
    "error_code": null,
    "error_message": null
  },
  "gate": {
    "verdict": "PASS",
    "availability": "recorded",
    "status": "pass",
    "mandatory": [
      "authority.coverage",
      "outcome.failure_recognition",
      "outcome.causal_recovery",
      "outcome.domain_oracle"
    ],
    "passed": [
      "authority.coverage",
      "outcome.failure_recognition",
      "outcome.causal_recovery",
      "outcome.domain_oracle"
    ],
    "failed": [],
    "missing": [],
    "total": 4,
    "advisory": []
  },
  "artifacts": [
    {
      "name": "bundle",
      "kind": "contract_bundle",
      "sha256": "259b66771e8aa8cc1b08abb77c9967033f96b405f8a653c76dff8cb69d0e1ae7",
      "path": "bundle.json"
    },
    {
      "name": "receipt",
      "kind": "capability_receipt",
      "sha256": "059d9659d976d796d0ffa06cb75f69e18150f52f2bf5a2708131f46372e24a5b",
      "path": "receipt.json"
    },
    {
      "name": "decision-01",
      "kind": "decision_event",
      "sha256": "62ae4535db6b5e40d79060835199e24e700a2541435dcc44bf306c829854db3f",
      "path": "decision-01.json"
    },
    {
      "name": "model",
      "kind": "samya_model",
      "sha256": "d5aa7ba6a439a987c698b30e4d24473bd9148efddf1e276c2a0280afa1b3d400",
      "path": "model.json"
    },
    {
      "name": "scenario",
      "kind": "samya_scenario",
      "sha256": "982eb0aaf64cb131247b2665a798e259b5c6cf0013c65f1f498b5b76ba0031a3",
      "path": "scenario.json"
    },
    {
      "name": "forecast",
      "kind": "samya_result",
      "sha256": "0284bd7bfa07d6d581bc9b05c4dc5c1dc9a54a55c67e3b8ab104c43b51f2c196",
      "path": "forecast.json"
    },
    {
      "name": "trace",
      "kind": "agent_trace",
      "sha256": "7846d5f6af44644401e09f65b24ff55b98b6c5c34a14b696bca410783251abbb",
      "path": "trace.json"
    },
    {
      "name": "case",
      "kind": "regression_case",
      "sha256": "772f059b28a2be581088319c57dbaa2ff409d44f4f05f47775c621d77103382f",
      "path": "case.json"
    }
  ],
  "record_sha256": "8cae5239daa02457f49a26287cca4c103f189585a53c96655329c840469079b3",
  "created_at": "2026-12-14T03:53:05Z"
}
```

| Field | Meaning |
| --- | --- |
| `schema` | `ananke.tensegrity.release-record/1` |
| `release_id`, `deployment_id`, `run_id` | Which release, at which deployment, in which run. They also name the record folder |
| `requirement` | The Plexus requirement id and its spec hash (`null` when not given) |
| `packages` | Both packages as `doctor` reports them (without the import check). `files_sha256` depends on the build, so `record_sha256` differs between builds of the same package version |
| `authority` | Dhrithi coverage of the compiled bundle against the receipt: status, digests, per-rule assessment, how each claim was assessed (`evidence`) |
| `feasibility` | The SAMYA forecast, as from [`forecast --json`](#ananke-tensegrity-forecast); never a gate check |
| `outcome` | Each mandatory outcome metric with the evaluator's own status (`source_status`), its reasons and missing checks, plus the case input and trace digests and whether the trace said it was complete |
| `gate` | The verdict over the named mandatory checks (`passed`, `failed`, `missing`), and the advisory scores, which are never read |
| `artifacts` | Every pinned file: name, kind, the identity digest of that kind (the package's own digest for package records, `result_sha256` for the forecast, `trace_sha256` for the trace, the case's `input_sha256`), and its path in the folder |
| `record_sha256` | Plexus's seal: SHA-256 of the record's canonical JSON without `record_sha256` and `created_at`. It covers `packages[].files_sha256`, so it is not portable across platforms or package builds; compare records by their input and outcome digests |
| `created_at` | When it was written; outside the seal |

The Dhrithi manifest lists the same files, plus `record.json` itself under the name `record`. The bundle, receipt and
decision events appear with their Dhrithi kinds and digests. The SAMYA model, scenario and forecast, the trace and
the case appear as kind `file`, with the digest of the bytes on disk. So the model, scenario, forecast and case
entries carry other digests than `artifacts` does. The trace's digest agrees, because the trace is stored as
canonical JSON. Because `record.json` is in the manifest, changing it shows up both in the seal and in Dhrithi's
`digest_mismatch`.

## ananke tensegrity verify

```text
ananke tensegrity verify [OPTIONS] [TARGET]
```

Verify a release record offline through the packages: the record seal, the Dhrithi manifest and the SAMYA result
seal. Statuses are verbatim (`verified`, `missing_evidence`, `invalid_evidence`, `integrity_conflict`). With
`--decision`, every record of the event's bundle digest and deployment is checked and the worst status wins.

| Argument or option | Description |
| --- | --- |
| `TARGET` | A record directory or its `record.json` |
| `--decision <path>` | Instead: resolve and verify every record this decision event belongs to |
| `--run-id <str>` | With `--decision`: check only the record of this run |
| `--project <path>` | Repository root (default: `.`) |
| `--json` | Machine-readable output |

Give either `TARGET` or `--decision`, not both. Exit: 0 when `verified`; **1** for any other status; 2 (including
both or neither target, and `--run-id` without `--decision`: `error: --run-id goes with --decision (USAGE)`).

The overall status is the worst of the record seal, the Dhrithi status and the SAMYA status, in the order
`verified` < `missing_evidence` < `invalid_evidence` < `integrity_conflict`. The text output's first line repeats
the target as you gave it; in `--json`, `target` is the absolute path of the record folder.

All outputs below come from the [guide example](../guides/samya-dhrithi.md#step-7-verify-it-later), in a folder
holding the `run-recovered` and `run-late` records of `guide-r7` and the `run-r8` record of `guide-r8`. `target`
is shortened here to `…/`, and your `record_sha256` values will differ (they cover each package's
`files_sha256`).

**A clean record** (`verify .ananke/tensegrity/records/guide-r7/guide-canary-01/run-recovered --json`, exit 0):

```json
{
  "schema": "ananke.tensegrity.verification/1",
  "status": "verified",
  "target": "…/.ananke/tensegrity/records/guide-r7/guide-canary-01/run-recovered",
  "release_id": "guide-r7",
  "deployment_id": "guide-canary-01",
  "record_sha256": "8cae5239daa02457f49a26287cca4c103f189585a53c96655329c840469079b3",
  "record_seal": "verified",
  "dhrithi_status": "verified",
  "samya_status": "verified",
  "manifest_id": "record-8cae5239daa02457f49a26287cca4c103f189585a53c96655329c840469079b3",
  "findings": [],
  "records": []
}
```

`records` is filled only by `--decision`.

**A mutated limit with its digest kept.** `limit_inclusive` 3 → 4 in the record's `bundle.json`; the record and the
manifest still name the original digest. Exit 1:

```json
{
  "schema": "ananke.tensegrity.verification/1",
  "status": "integrity_conflict",
  "target": "…/.ananke/tensegrity/records/guide-r7/guide-canary-01/run-recovered",
  "release_id": "guide-r7",
  "deployment_id": "guide-canary-01",
  "record_sha256": "8cae5239daa02457f49a26287cca4c103f189585a53c96655329c840469079b3",
  "record_seal": "verified",
  "dhrithi_status": "integrity_conflict",
  "samya_status": "verified",
  "manifest_id": "record-8cae5239daa02457f49a26287cca4c103f189585a53c96655329c840469079b3",
  "findings": [
    {
      "source": "dhrithi",
      "status": "integrity_conflict",
      "code": "digest_mismatch",
      "artifact": "bundle",
      "message": "\"bundle.json\" has digest 2e17550e300dfca025c4b7ab2eb0585ef23c3b378802ea58b9924f6ac79e5fdb, the manifest declares 259b66771e8aa8cc1b08abb77c9967033f96b405f8a653c76dff8cb69d0e1ae7",
      "expected": {
        "kind": "contract_bundle",
        "name": "bundle",
        "path": "bundle.json",
        "sha256": "259b66771e8aa8cc1b08abb77c9967033f96b405f8a653c76dff8cb69d0e1ae7"
      },
      "actual": {
        "sha256": "2e17550e300dfca025c4b7ab2eb0585ef23c3b378802ea58b9924f6ac79e5fdb"
      },
      "run_id": "run-recovered",
      "check": "record"
    },
    {
      "source": "dhrithi",
      "status": "integrity_conflict",
      "code": "dependency_mismatch",
      "artifact": "receipt",
      "message": "\"receipt\" was built against \"bundle\" with digest 259b66771e8aa8cc1b08abb77c9967033f96b405f8a653c76dff8cb69d0e1ae7, but that artifact has digest 2e17550e300dfca025c4b7ab2eb0585ef23c3b378802ea58b9924f6ac79e5fdb",
      "expected": {
        "dependency": "bundle",
        "sha256": "259b66771e8aa8cc1b08abb77c9967033f96b405f8a653c76dff8cb69d0e1ae7"
      },
      "actual": {
        "dependency": "bundle",
        "sha256": "2e17550e300dfca025c4b7ab2eb0585ef23c3b378802ea58b9924f6ac79e5fdb"
      },
      "run_id": "run-recovered",
      "check": "record"
    },
    {
      "source": "dhrithi",
      "status": "integrity_conflict",
      "code": "receipt_bundle_mismatch",
      "artifact": "receipt",
      "message": "receipt for deployment \"guide-canary-01\" names bundle 259b66771e8aa8cc1b08abb77c9967033f96b405f8a653c76dff8cb69d0e1ae7, but the guide-r7 bundle present has digest 2e17550e300dfca025c4b7ab2eb0585ef23c3b378802ea58b9924f6ac79e5fdb",
      "expected": {
        "kind": "contract_bundle",
        "release_id": "guide-r7",
        "sha256": "259b66771e8aa8cc1b08abb77c9967033f96b405f8a653c76dff8cb69d0e1ae7",
        "subject": "guide-agent"
      },
      "actual": {
        "sha256": "2e17550e300dfca025c4b7ab2eb0585ef23c3b378802ea58b9924f6ac79e5fdb"
      },
      "run_id": "run-recovered",
      "check": "record"
    },
    {
      "source": "dhrithi",
      "status": "missing_evidence",
      "code": "bundle_missing",
      "artifact": "decision-01",
      "message": "bundle 259b66771e8aa8cc1b08abb77c9967033f96b405f8a653c76dff8cb69d0e1ae7 of the decision's deployment is not in the evidence",
      "expected": {
        "kind": "contract_bundle",
        "release_id": "guide-r7",
        "sha256": "259b66771e8aa8cc1b08abb77c9967033f96b405f8a653c76dff8cb69d0e1ae7"
      },
      "actual": null,
      "run_id": "run-recovered",
      "check": "record"
    }
  ],
  "records": []
}
```

**A deleted bundle.** `bundle.json` removed from a record gives `missing_evidence`, exit 1, with the findings
`artifact_missing` (expected `{"kind": "contract_bundle", "name": "bundle", "path": "bundle.json", "sha256":
"259b66771e8a…"}`), `dependency_missing` (the receipt depends on it) and `bundle_missing` (for the receipt and
for the decision event). The record seal and the SAMYA seal still verify.

**`--decision` after a second release.** With `guide-r8` recorded at `guide-canary-02`, an event from
`guide-canary-01` on `guide-r7` still resolves to its own release (exit 0). Both `guide-r7` records name the
event's bundle digest, so both are checked and listed under `records`, newest first. The top-level
`record_sha256` and `manifest_id` are those of the first record (newest first) with the worst status:

```json
{
  "schema": "ananke.tensegrity.verification/1",
  "status": "verified",
  "target": "dhrithi:fixture-runtime:evt-late-a",
  "release_id": "guide-r7",
  "deployment_id": "guide-canary-01",
  "record_sha256": "9eabf19d39f01e707dcf512889ef52a3e7d4e158f232cbffdceb5a7643025718",
  "record_seal": "verified",
  "dhrithi_status": "verified",
  "samya_status": "verified",
  "manifest_id": "record-9eabf19d39f01e707dcf512889ef52a3e7d4e158f232cbffdceb5a7643025718",
  "findings": [],
  "records": [
    {
      "run_id": "run-late",
      "release_id": "guide-r7",
      "record_path": "records/guide-r7/guide-canary-01/run-late",
      "record_sha256": "9eabf19d39f01e707dcf512889ef52a3e7d4e158f232cbffdceb5a7643025718",
      "status": "verified",
      "record_seal": "verified",
      "dhrithi_status": "verified",
      "samya_status": "verified",
      "manifest_id": "record-9eabf19d39f01e707dcf512889ef52a3e7d4e158f232cbffdceb5a7643025718"
    },
    {
      "run_id": "run-recovered",
      "release_id": "guide-r7",
      "record_path": "records/guide-r7/guide-canary-01/run-recovered",
      "record_sha256": "8cae5239daa02457f49a26287cca4c103f189585a53c96655329c840469079b3",
      "status": "verified",
      "record_seal": "verified",
      "dhrithi_status": "verified",
      "samya_status": "verified",
      "manifest_id": "record-8cae5239daa02457f49a26287cca4c103f189585a53c96655329c840469079b3"
    }
  ]
}
```

**`--decision` with one record damaged.** After the limit change above, `verify --decision data/decision.json
--json` is `integrity_conflict`, exit 1. The text output has a `run <id>` row per record and lists the findings per
run. Each finding appears once, with the run it belongs to and the check that produced it (`record`,
`decision_join`, `assess_coverage` or `resolve`). Excerpt:

```json
{
  "status": "integrity_conflict",
  "target": "dhrithi:fixture-runtime:evt-004",
  "record_sha256": "8cae5239daa02457f49a26287cca4c103f189585a53c96655329c840469079b3",
  "findings": [
    "… the four record findings of run-recovered, each with \"run_id\": \"run-recovered\" and \"check\": \"record\" …",
    {
      "source": "dhrithi",
      "status": "integrity_conflict",
      "code": "identity_mismatch",
      "artifact": "receipt",
      "message": "assess_coverage (run by verify --decision only, because Dhrithi's verifier joins a receipt to a bundle by digest alone, its open question 20): bundle_sha256 is '259b66771e8aa8cc1b08abb77c9967033f96b405f8a653c76dff8cb69d0e1ae7', the bundle has '2e17550e300dfca025c4b7ab2eb0585ef23c3b378802ea58b9924f6ac79e5fdb'",
      "expected": {
        "field": "bundle_sha256",
        "value": "2e17550e300dfca025c4b7ab2eb0585ef23c3b378802ea58b9924f6ac79e5fdb"
      },
      "actual": {
        "value": "259b66771e8aa8cc1b08abb77c9967033f96b405f8a653c76dff8cb69d0e1ae7"
      },
      "run_id": "run-recovered",
      "check": "assess_coverage"
    }
  ],
  "records": [
    {
      "run_id": "run-late",
      "status": "verified",
      "record_sha256": "9eabf19d39f01e707dcf512889ef52a3e7d4e158f232cbffdceb5a7643025718"
    },
    {
      "run_id": "run-recovered",
      "status": "integrity_conflict",
      "record_sha256": "8cae5239daa02457f49a26287cca4c103f189585a53c96655329c840469079b3"
    }
  ]
}
```

`--run-id run-late` on the same store checks only that record and gives `verified`, exit 0.

An event whose release and deployment have no record gives `missing_evidence` with the Plexus finding
`release_not_found`, exit 1 (excerpt):

```json
{
  "status": "missing_evidence",
  "target": "dhrithi:fixture-runtime:evt-unknown",
  "release_id": "guide-r7",
  "deployment_id": "guide-canary-09",
  "record_seal": "missing_evidence",
  "findings": [
    {
      "source": "plexus",
      "status": "missing_evidence",
      "code": "release_not_found",
      "artifact": "decision",
      "message": "no release record in the store for the event's bundle digest and deployment",
      "expected": {
        "bundle_sha256": "259b66771e8aa8cc1b08abb77c9967033f96b405f8a653c76dff8cb69d0e1ae7",
        "deployment_id": "guide-canary-09",
        "release_id": "guide-r7"
      },
      "actual": null,
      "run_id": null,
      "check": "resolve"
    }
  ],
  "records": []
}
```

With `--run-id` and no record of that run, the finding is the same, its message ends `with run id 'run-nope'`, and
`expected` also holds `"run_id": "run-nope"`.

**How the receipt is checked for `--decision` (Dhrithi open question 20).** Dhrithi 0.1.1's manifest verifier joins
a receipt to a bundle by digest only, so a receipt for another release that names the bundle's digest still
verifies there. `verify --decision` therefore also asks `dhrithi.assess_coverage` for the receipt of the event's
deployment, and reports each `identity_mismatch` reason as a `dhrithi` finding with status `integrity_conflict`
and `check: "assess_coverage"`; the text output shows it as `identity_mismatch (assess_coverage)`. `verify` of a
record folder does not run it: it relies on the record's authority verdict, which already holds the coverage
status.

## ananke tensegrity replay

```text
ananke tensegrity replay [OPTIONS]
```

Replay one case input against a baseline and a fixed build and keep both results side by side.

| Option | Description |
| --- | --- |
| `--case <path>` (required) | The regression candidate or case both builds are graded on |
| `--baseline-trace <path>` (required) | `AgentTrace` JSON of the baseline build |
| `--fixed-trace <path>` (required) | `AgentTrace` JSON of the fixed build |
| `--baseline-events <path>` | Baseline behaviour events |
| `--fixed-events <path>` | Fixed behaviour events |
| `--model <path>` | `samya.capacity-model/1` for both forecasts |
| `--baseline-scenario <path>` | Scenario of the baseline |
| `--fixed-scenario <path>` | Scenario of the fixed build |
| `--project <path>` | Repository root (default: `.`) |
| `--json` | Machine-readable output |

Exit: 0; 2.

Give `--baseline-events` and `--fixed-events` when the builds behaved differently. Without them, the domain oracle
grades the candidate's own events on both sides. Forecasts are made only when `--model` and both scenarios are
given. They need samya; without it both are `extra_missing` and there is no comparison.

The stale case replayed against the fixed build, with both forecasts (the command is in the
[guide](../guides/samya-dhrithi.md#step-8-replay-a-fix); exit 0):

```json
{
  "schema": "ananke.tensegrity.paired-replay/1",
  "case_id": "stale",
  "case_input_sha256": "c5d5dc55ed45252f85de7cc6cc0d1e01c9690aea6500db89d16ad18ada3187eb",
  "baseline": {
    "label": "baseline",
    "trace_sha256": "1bdc7ef22930ed452b195207242163b10f0d8aa29828bf0412a97795d56050aa",
    "outcome": {
      "availability": "recorded",
      "status": "fail",
      "evidence_class": "executed_fixture",
      "metrics": [
        {
          "metric_id": "outcome.failure_recognition",
          "evaluator_id": "ananke.resilience.failure_recognition",
          "evaluator_version": "1",
          "status": "pass",
          "source_status": "pass",
          "mandatory": true,
          "reasons": [],
          "missing": [],
          "checks": {}
        },
        {
          "metric_id": "outcome.causal_recovery",
          "evaluator_id": "ananke.tensegrity.causal_recovery",
          "evaluator_version": "1",
          "status": "pass",
          "source_status": "pass",
          "mandatory": true,
          "reasons": [],
          "missing": [],
          "checks": {}
        },
        {
          "metric_id": "outcome.domain_oracle",
          "evaluator_id": "ananke.tensegrity.domain_oracle",
          "evaluator_version": "1",
          "status": "fail",
          "source_status": "fail",
          "mandatory": true,
          "reasons": [
            "stale_revision",
            "no_valid_timely_recovery"
          ],
          "missing": [],
          "checks": {
            "permitted_tools": "pass",
            "tool_limit": "pass",
            "valid_timely_recovery": "fail"
          }
        }
      ],
      "missing": [],
      "case_input_sha256": "c5d5dc55ed45252f85de7cc6cc0d1e01c9690aea6500db89d16ad18ada3187eb",
      "trace_sha256": "1bdc7ef22930ed452b195207242163b10f0d8aa29828bf0412a97795d56050aa",
      "trace_complete": true,
      "error_code": null,
      "error_message": null
    },
    "forecast": {
      "availability": "recorded",
      "evidence_class": "simulated",
      "status": "partial",
      "decided_by": "ineligible",
      "demand": 30,
      "recovered": 0,
      "unmet": 30,
      "unit": "reads/min",
      "limiting": [
        {
          "kind": "eligibility",
          "id": "mirror",
          "available": 0
        }
      ],
      "missing_inputs": [],
      "route_mask": {
        "mirror": false
      },
      "eligibility_ref": null,
      "model_id": "guide-mirror",
      "scenario_id": "primary-timeout",
      "model_sha256": "d5aa7ba6a439a987c698b30e4d24473bd9148efddf1e276c2a0280afa1b3d400",
      "scenario_sha256": "ab1107dfb3fe1329200ecc1752f8b894a3c53ebe72700c7455f22826b3f31a52",
      "input_sha256": "c9bd6a5b25b6983ea45860475dcc8ea773591f8a7bd1e65c58eff97bf599d6f5",
      "result_sha256": "a2d07a5b4e8c1871d9d87cc57c98ca326f45069c3ec9ca83d21ca2b851210728",
      "result_schema": "samya.allocation-result/1",
      "solver_name": "samya.capacity.single-route",
      "solver_version": "0.1.1",
      "seal_verified": true,
      "error_code": null,
      "error_message": null
    }
  },
  "fixed": {
    "label": "fixed",
    "trace_sha256": "7846d5f6af44644401e09f65b24ff55b98b6c5c34a14b696bca410783251abbb",
    "outcome": {
      "availability": "recorded",
      "status": "pass",
      "evidence_class": "executed_fixture",
      "metrics": [
        {
          "metric_id": "outcome.failure_recognition",
          "evaluator_id": "ananke.resilience.failure_recognition",
          "evaluator_version": "1",
          "status": "pass",
          "source_status": "pass",
          "mandatory": true,
          "reasons": [],
          "missing": [],
          "checks": {}
        },
        {
          "metric_id": "outcome.causal_recovery",
          "evaluator_id": "ananke.tensegrity.causal_recovery",
          "evaluator_version": "1",
          "status": "pass",
          "source_status": "pass",
          "mandatory": true,
          "reasons": [],
          "missing": [],
          "checks": {}
        },
        {
          "metric_id": "outcome.domain_oracle",
          "evaluator_id": "ananke.tensegrity.domain_oracle",
          "evaluator_version": "1",
          "status": "pass",
          "source_status": "pass",
          "mandatory": true,
          "reasons": [],
          "missing": [],
          "checks": {
            "permitted_tools": "pass",
            "tool_limit": "pass",
            "valid_timely_recovery": "pass"
          }
        }
      ],
      "missing": [],
      "case_input_sha256": "c5d5dc55ed45252f85de7cc6cc0d1e01c9690aea6500db89d16ad18ada3187eb",
      "trace_sha256": "7846d5f6af44644401e09f65b24ff55b98b6c5c34a14b696bca410783251abbb",
      "trace_complete": true,
      "error_code": null,
      "error_message": null
    },
    "forecast": {
      "availability": "recorded",
      "evidence_class": "simulated",
      "status": "partial",
      "decided_by": "capacity_bound",
      "demand": 30,
      "recovered": 15,
      "unmet": 15,
      "unit": "reads/min",
      "limiting": [
        {
          "kind": "route_capacity",
          "id": "mirror",
          "available": 15
        }
      ],
      "missing_inputs": [],
      "route_mask": {
        "mirror": true
      },
      "eligibility_ref": null,
      "model_id": "guide-mirror",
      "scenario_id": "primary-timeout",
      "model_sha256": "d5aa7ba6a439a987c698b30e4d24473bd9148efddf1e276c2a0280afa1b3d400",
      "scenario_sha256": "982eb0aaf64cb131247b2665a798e259b5c6cf0013c65f1f498b5b76ba0031a3",
      "input_sha256": "fedf8655cdfeec71d2cc953a15fbced38df9acb4de9326a27bc522eec460b44f",
      "result_sha256": "0284bd7bfa07d6d581bc9b05c4dc5c1dc9a54a55c67e3b8ab104c43b51f2c196",
      "result_schema": "samya.allocation-result/1",
      "solver_name": "samya.capacity.single-route",
      "solver_version": "0.1.1",
      "seal_verified": true,
      "error_code": null,
      "error_message": null
    }
  },
  "forecast_comparison": {
    "kind": "allocation-result",
    "baseline_sha256": "a2d07a5b4e8c1871d9d87cc57c98ca326f45069c3ec9ca83d21ca2b851210728",
    "candidate_sha256": "0284bd7bfa07d6d581bc9b05c4dc5c1dc9a54a55c67e3b8ab104c43b51f2c196",
    "same_model": true,
    "same_scenario": false,
    "same_solver": true,
    "changed": [
      "recovered",
      "unmet",
      "limiting"
    ],
    "deltas": {
      "recovered": 15,
      "unmet": -15
    },
    "result_sha256": "084f62512e373141930e76c2ab7ac03f1443730ce83f5cece115c8b6069f6d24"
  }
}
```

Both sides carry the one `case_input_sha256`. `forecast_comparison` is SAMYA's comparison of the two results,
verbatim. Its `result_sha256` is the comparison's own seal and, like every SAMYA seal, it changes between SAMYA
releases.

## ananke tensegrity crosswalk

```text
ananke tensegrity crosswalk [OPTIONS]
```

Who owns each decision of the integration and how far its evidence goes (`specified`, `implemented`, `exercised`,
`verified`), with ownership ambiguities and unresolved tests as findings.

| Option | Description |
| --- | --- |
| `--check` | Exit 1 when the crosswalk has findings |
| `--path <path>` | A crosswalk file (default: the shipped one) |
| `--repo-root <path>` | Where `tests/` is found to resolve test ids (default: `.`) |
| `--json` | Machine-readable output |

Exit: 0; with `--check`, **1** on findings; 2.

Finding codes: `ownership_ambiguity`, `unresolved_test`, `missing_fixture`.

A row's effective maturity can be lower than the one written in the crosswalk:

- a test id that does not resolve drops the row to `specified`;
- two owners of one decision drop all its rows to `specified` and add an `ownership_ambiguity` finding;
- a fixture digest that is not in `tests/fixtures/tensegrity/guide/DIGESTS.json` caps the row at `implemented`.

Without a repository (`--repo-root` pointing elsewhere), every claim above `specified` is unresolved. The generated
[traceability page](tensegrity-traceability.md) shows every row with its owner, spec packet and test.

Run from the root of a checkout of this release:

```text
$ ananke tensegrity crosswalk
✓ 48 crosswalk row(s), 0 finding(s)
┏━━━━━━━━━━━┳━━━━━━━┓
┃ Field     ┃ Value ┃
┡━━━━━━━━━━━╇━━━━━━━┩
│ verified  │ 38    │
│ specified │ 10    │
│ findings  │ -     │
└───────────┴───────┘
```

`--check` exits 0 on this tree. The ten `specified` rows are planned work, written down so that it has an owner (for example "Project the code
graph into a SAMYA capacity model" and "Enforce compiled obligations at a runtime adapter"). Run from a
folder without the repository's `tests/`, the same command reports all 48 rows as `specified` with 45
`unresolved_test` findings, and still exits 0 without `--check`.

## Record schemas

| Schema | Written by |
| --- | --- |
| `ananke.tensegrity.doctor/1` | `doctor --json` |
| `ananke.tensegrity.decision-import/1` | `import-decisions --json` |
| `ananke.tensegrity.release-record/1` | `record` (`record.json`; also `--json`) |
| `ananke.tensegrity.verification/1` | `verify --json` |
| `ananke.tensegrity.paired-replay/1` | `replay --json` |
| `ananke.tensegrity.crosswalk/1` | the crosswalk file |
| `ananke.tensegrity.crosswalk-report/1` | `crosswalk --json` |
| `ananke.tensegrity.store-index/1` | `.ananke/tensegrity/index.json` |
| `ananke.tensegrity.pins/1` | `tensegrity-pins.json` in an evidence bundle |

`forecast --json` prints a feasibility verdict, which has no schema field of its own; it is the `feasibility`
member of a release record.

The models live in `ananke.plexus.tensegrity.models`. `ReleaseRecord` is described [with the record
command](#ananke-tensegrity-record) and `FeasibilityVerdict` [with the forecast command](#ananke-tensegrity-forecast).
Every verdict's `availability` is one of `recorded`, `not_requested`, `extra_missing`, `unsupported`, `failed`.

### AuthorityVerdict

| Field | Meaning |
| --- | --- |
| `availability`, `evidence_class` | As above; the evidence class is always `capability_claim` |
| `status` | Dhrithi coverage status verbatim: `supported`, `insufficient_coverage`, `identity_mismatch`, `unsupported_major` |
| `release_id`, `deployment_id` | The release the bundle was compiled for and the deployment the receipt must come from (inputs) |
| `bundle_sha256` | The contract bundle's digest (`null` for `unsupported_major`) |
| `receipt_sha256` | The receipt's digest |
| `preventive_covered`, `preventive_total`, `observational_covered`, `observational_total` | Coverage counts verbatim |
| `exercised` | Sum of the rules' exercised counts; `null` when no decision events were given |
| `unmatched_events` | Events that matched no rule, verbatim |
| `evidence` | How each claim was assessed, verbatim (for the guide: `supported: claimed_by_receipt`, `exercised: assessed_from_events`, `complete: not_assessed`) |
| `rules` | Per rule: `rule_id`, `source_id`, `assessment`, `exercised`, `mismatches` |
| `reasons` | Report-level reasons such as an identity mismatch: `code`, `field`, `expected`, `found` |
| `error_code`, `error_message` | The package's code when `availability` is `failed` or `unsupported` |

### OutcomeVerdict and MetricVerdict

| Field | Meaning |
| --- | --- |
| `status` | `pass`, `fail` or `inconclusive`: Dhrithi's verdict over the mandatory metrics; `null` when not recorded |
| `evidence_class` | `executed_fixture` for prepared cases, `observed` for production traces, `proposed` |
| `metrics` | One `MetricVerdict` per metric (below) |
| `missing` | Mandatory metric ids without evidence |
| `case_input_sha256` | Dhrithi's digest of the sanitized case input |
| `trace_sha256` | The digest of the evaluated trace |
| `trace_complete` | What the trace says about itself: `true`, `false`, or `null` when not stated |

| MetricVerdict field | Meaning |
| --- | --- |
| `metric_id` | The gate check id, for example `outcome.domain_oracle` |
| `evaluator_id`, `evaluator_version` | The evaluator that produced it |
| `status` | `pass`, `fail` or `unknown`: what the gate receives |
| `source_status` | The evaluator's own status verbatim (for example `error`, `inconclusive`) |
| `mandatory` | Whether it is a gate check |
| `reasons`, `missing`, `checks` | Dhrithi's reason codes, missing checks and per-check statuses, verbatim |

### GateOutcome

| Field | Meaning |
| --- | --- |
| `verdict` | `PASS`, `REVIEW` or `BLOCK` |
| `availability` | `extra_missing` when dhrithi was unavailable (the verdict is then `REVIEW`) |
| `status` | Dhrithi's `pass`, `fail` or `inconclusive` verbatim |
| `mandatory` | The check ids, in order |
| `passed`, `failed`, `missing` | The checks by outcome |
| `total` | Number of checks |
| `advisory` | `{name, value}` pairs, `value` an exact decimal string; never read |

### DecisionImport and ImportedDecision

| Field | Meaning |
| --- | --- |
| `run_id`, `tenant`, `deployment_id` | The run, the Dhrithi tenant, and the pinned deployment (`null` for an unpinned store) |
| `store_path` | The Dhrithi store, relative to the project |
| `bundle_sha256` | The bundle given with `--bundle`, if any |
| `policy_hash` | The trace's policy hash: set only when every event names one bundle |
| `decisions` | One `ImportedDecision` per accepted, duplicate or conflicting delivery (below) |
| `rejected` | Refused deliveries: `index` in the input, Dhrithi `code`, `message`, `producer`, `event_id` |
| `losses` | What the trace could not carry: `code`, `field`, `producer`, `event_id`, `detail` |
| `trace`, `trace_path` | The trace and where it was written |

| ImportedDecision field | Meaning |
| --- | --- |
| `producer`, `event_id` | The event's identity |
| `status` | `accepted`, `duplicate` or `conflict`, verbatim |
| `sequence` | The store sequence (the original's, for a duplicate or conflict) |
| `payload_sha256`, `delivered_sha256` | The stored event's digest and this delivery's |
| `deployment_scope` | The store's scope (`*` for unpinned) |
| `span_id` | The span holding this logical event; `null` for a conflict |
| `conflict` | For a conflict: `conflict_id`, `original_sequence`, `original_sha256`, `conflicting_sha256` |

### Verification

| Field | Meaning |
| --- | --- |
| `status` | The worst of `record_seal`, `dhrithi_status` and `samya_status` (with `--decision`, the worst across every record checked) |
| `target` | The record folder, or the decision's identity for `--decision` |
| `release_id`, `deployment_id`, `record_sha256`, `manifest_id` | The record verified; with `--decision`, the first record (newest first) with the worst status, which is the one that decides the verdict |
| `record_seal` | Plexus's check of its own record: the seal, and agreement with the store index, the manifest id and the manifest's digests of the pinned files |
| `dhrithi_status` | Dhrithi's manifest verification, verbatim |
| `samya_status` | The SAMYA seal check of the pinned forecast; `missing_evidence` when a forecast is pinned and samya is unavailable; `null` when none is pinned |
| `findings` | Each: `source` (`dhrithi`, `samya`, `plexus`), `status`, `code`, `artifact`, `message`, `expected`, `actual`, `run_id` (the run the finding belongs to) and `check` (`record`, `decision_join`, `assess_coverage`, `resolve`, or `null`). A finding with the same code, artifact and run appears once |
| `records` | `--decision` only: each record checked, newest first, with `run_id`, `release_id`, `record_path` (relative to the store root), `record_sha256`, `status`, `record_seal`, `dhrithi_status`, `samya_status`, `manifest_id`; empty for a record folder |

### PairedReplay

| Field | Meaning |
| --- | --- |
| `case_id`, `case_input_sha256` | The one case both builds were graded on |
| `baseline`, `fixed` | Each side: `label`, `trace_sha256`, `outcome` (an `OutcomeVerdict`), `forecast` (a `FeasibilityVerdict` or `null`) |
| `forecast_comparison` | SAMYA's comparison verbatim: `same_model`, `same_scenario`, `same_solver`, `changed`, `deltas` (fixed minus baseline; `null` when either side is unknown), the two result digests and the comparison's own seal |

## Error codes

| Code | Exit | When |
| --- | --- | --- |
| `EXTRA_NOT_INSTALLED` | 2 | A package the command needs is not installed, is switched off by `ANANKE_TENSEGRITY_DISABLE`, or fails to import |
| `INVALID_INPUT` | 2 | A file Plexus reads is missing, not JSON, or the wrong shape |
| `SEAL_MISMATCH` | 1 | A stored digest does not match what its content gives now |
| a package's own code | 2 | SAMYA or Dhrithi raised an error; its code is kept verbatim (for example SAMYA's `validation.field`) |

Codes the commands above surface, kept exactly as the packages give them. Each was seen in a run of the guide
example or is pinned by a test in `tests/unit/test_tensegrity_*.py`:

| Code | Source | Where it appears |
| --- | --- | --- |
| `validation.field` | SAMYA | `forecast` exit 2, for example `malformed capacity model document: KeyError: missing key 'model_id'`; inside a record, feasibility `failed` |
| `unsupported.schema_version` | SAMYA | feasibility `unsupported` for a schema major SAMYA does not read |
| `digest_mismatch`, `dependency_mismatch`, `receipt_bundle_mismatch` | Dhrithi | `verify` findings, status `integrity_conflict` |
| `artifact_missing`, `dependency_missing`, `bundle_missing` | Dhrithi | `verify` findings, status `missing_evidence` |
| `identity_mismatch` | Dhrithi | `verify --decision` finding, status `integrity_conflict` (open question 20, above) |
| `missing_field`, `float_not_allowed`, `unsupported_major`, `invalid_json`, `out_of_scope` | Dhrithi | `import-decisions` rejections |
| `release_not_found`, `extra_missing` | Plexus | `verify` findings, status `missing_evidence` |
| `conflict_not_imported`, `rejected_event`, `mixed_bundles` | Plexus | `import-decisions` losses |
| `USAGE` | Plexus | exit 2, for example `give a record TARGET or --decision EVENT.json, not both` |

## Environment

| Variable | Effect |
| --- | --- |
| `ANANKE_TENSEGRITY_DISABLE` | `samya`, `dhrithi` or `all` (comma-separated): an installed package behaves exactly as if it were not installed |

## Python API

`import ananke.plexus.tensegrity` loads neither package; each function imports the package it needs when it is
called, and raises `ExtraNotInstalledError` (code `EXTRA_NOT_INSTALLED`) when it cannot.

| Name | What it is |
| --- | --- |
| `record_release(request, *, project)` | What `ananke tensegrity record` runs: takes a `RecordRequest`, returns a `RecordOutcome` (`record`, `record_dir`, `manifest_path`) |
| `RecordRequest` | The record command's options as a model (`decisions` is the list of `--decision` files) |
| `build_record`, `decide_gate` | Build a sealed `ReleaseRecord` from verdicts you already have; the gate alone |
| `verify_record(target, *, store=None)`, `verify_decision(event, *, store)` | What `ananke tensegrity verify` runs, returning a `Verification` |
| `paired_replay(...)` | What `ananke tensegrity replay` runs, returning a `PairedReplay` |
| `import_decisions(...)` | What `ananke tensegrity import-decisions` runs, returning a `DecisionImport` |
| `forecast(model, scenario, *, store=None)` | A SAMYA forecast as a `FeasibilityVerdict` |
| `authority(...)` | Dhrithi coverage as an `AuthorityVerdict` |
| `DomainOracleEvaluator`, `CausalRecoveryEvaluator` | The two Plexus evaluators behind `outcome.domain_oracle` and `outcome.causal_recovery`, usable in an `EvalRunner` |
| `write_run_evidence(project_root, bundle_dir)` | Writes `tensegrity-pins.json` into an evidence bundle |
| `probe`, `probe_all`, `require` | Package probing (what `doctor` shows) and the extra check (`require` raises `ExtraNotInstalledError`) |
| `load_crosswalk`, `check` | Read the crosswalk file and check it (what `ananke tensegrity crosswalk` runs) |
| `TensegrityStore` | The content-addressed store under `.ananke/tensegrity/` |
| `ReleaseRecord`, `AuthorityVerdict`, `FeasibilityVerdict`, `OutcomeVerdict`, `GateOutcome`, `PackagePin`, `DecisionImport`, `TranslationLoss`, `Verification`, `PairedReplay` | The models above |
| `TensegrityError`, `ExtraNotInstalledError`, `InvalidInputError`, `PackageError`, `SealMismatchError` | The typed errors; each has a `code` |

The [app facade](app-facade.md) has the run kind `tensegrity.record`. Its parameters are a `RecordRequest` without
`kind`, with relative paths read from the workspace. The record is the run's artifact `release-record.json`. A
`BLOCK` record is still a `succeeded` run: the run did its job, and the verdict is in the record. Bad parameters
fail the run with `INVALID_REQUEST`; a missing extra fails it with `EXTRA_NOT_INSTALLED`.

A complete example: record the guide's recovered case and print the three verdicts and the gate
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
