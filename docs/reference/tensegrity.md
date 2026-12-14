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

<!-- STAGE2: confirm each "uses samya" behaviour against a real run with ANANKE_TENSEGRITY_DISABLE=samya. -->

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

<!-- STAGE2: real `--json` output with both packages installed (schema ananke.tensegrity.doctor/1). -->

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
`timestamp_precision`.

<!-- STAGE2: real output (text and --json, schema ananke.tensegrity.decision-import/1) for an accepted event, its
redelivery (duplicate) and a changed copy (conflict, exit 1); where the trace file is written. -->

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

<!-- STAGE2: real --json output (a FeasibilityVerdict) for scenario-r7 and scenario-r6, and every field explained. -->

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

<!-- STAGE2: the record layout on disk and a full real record (schema ananke.tensegrity.release-record/1), field by
field: packages, authority, feasibility, outcome, gate, artifacts, record_sha256. -->

## ananke tensegrity verify

```text
ananke tensegrity verify [OPTIONS] [TARGET]
```

Verify a release record offline through the packages: the record seal, the Dhrithi manifest and the SAMYA result
seal. Statuses are verbatim (`verified`, `missing_evidence`, `invalid_evidence`, `integrity_conflict`).

| Argument or option | Description |
| --- | --- |
| `TARGET` | A record directory or its `record.json` |
| `--decision <path>` | Instead: resolve and verify the release this decision event belongs to |
| `--project <path>` | Repository root (default: `.`) |
| `--json` | Machine-readable output |

Give either `TARGET` or `--decision`, not both. Exit: 0 when `verified`; **1** for any other status; 2 (including
both or neither target).

The overall status is the worst of the record seal, the Dhrithi status and the SAMYA status, in the order
`verified` < `missing_evidence` < `invalid_evidence` < `integrity_conflict`.

<!-- STAGE2: real output for a clean record, a mutated limit with its digest kept (integrity_conflict) and a deleted
bundle (missing_evidence); --decision after a second release. -->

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

<!-- STAGE2: real --json output (schema ananke.tensegrity.paired-replay/1) for stale → recovered with both forecasts. -->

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

<!-- STAGE2: real output of `ananke tensegrity crosswalk` and a link to the generated traceability page. -->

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

<!-- STAGE2: field tables for ReleaseRecord, AuthorityVerdict, FeasibilityVerdict, OutcomeVerdict, GateOutcome,
DecisionImport, Verification, PairedReplay, checked against src/ananke/plexus/tensegrity/models.py. -->

## Error codes

| Code | Exit | When |
| --- | --- | --- |
| `EXTRA_NOT_INSTALLED` | 2 | A package the command needs is not installed, is switched off by `ANANKE_TENSEGRITY_DISABLE`, or fails to import |
| `INVALID_INPUT` | 2 | A file Plexus reads is missing, not JSON, or the wrong shape |
| `SEAL_MISMATCH` | 1 | A stored digest does not match what its content gives now |
| a package's own code | 2 | SAMYA or Dhrithi raised an error; its code is kept verbatim (for example SAMYA's `validation.field`) |

<!-- STAGE2: the real Dhrithi and SAMYA codes the commands above can surface, from runs. -->

## Environment

| Variable | Effect |
| --- | --- |
| `ANANKE_TENSEGRITY_DISABLE` | `samya`, `dhrithi` or `all` (comma-separated): an installed package behaves exactly as if it were not installed |

## Python API

<!-- STAGE2: `ananke.plexus.tensegrity` public names (record_release, RecordRequest, verify_record, paired_replay,
DomainOracleEvaluator, CausalRecoveryEvaluator) and the app-facade run kind `tensegrity.record`, with a checked
example. -->
