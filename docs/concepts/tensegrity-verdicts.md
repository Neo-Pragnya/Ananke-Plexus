---
title: Three verdicts for a release
description: Why Ananke Plexus records authority, feasibility and delivered outcome as three separate verdicts when it uses SAMYA and Dhrithi, what the gate reads and what it ignores, and how unknown stays different from zero.
---

# Three verdicts for a release

When Ananke Plexus records a release with the SAMYA and Dhrithi extras, it keeps three separate answers side by
side and never adds them up into one score. This page explains what each answer means, which one can stop a
release, and why a missing answer is never written as zero.

The integration is called **tensegrity** in the command line (`ananke tensegrity …`). A tensegrity structure keeps
its shape because each member carries its own load; none of them can stand in for another. The three verdicts work
the same way.

![Three verdicts and a gate for each recorded case](../assets/figures/tensegrity-three-verdicts.svg)

*Each of the guide's four cases gets three separate verdicts (authority, feasibility, outcome). The gate reads only
the four mandatory checks, never the SAMYA forecast.*

## Two packages, one place where they meet

- **SAMYA** (`pip install samya`) is a numerical kernel. Given a capacity model and an outage scenario, it works out
  how much of the displaced demand the remaining capacity can absorb, and which limit stops the rest.
- **Dhrithi** (`pip install dhrithi`) handles contracts and evidence. It compiles a requirement set into a contract
  bundle with a canonical digest, checks a runtime's capability receipt against it (coverage), records decision
  events in an evidence store, combines mandatory checks into a verdict, and builds and verifies provenance
  manifests.

Neither package imports Ananke Plexus. Plexus calls them, keeps what they return, and puts the results next to its
own evaluation of what the agent actually did.

## The three questions

| Verdict | The question it answers | Who answers it | Evidence class | Field in the record |
| --- | --- | --- | --- | --- |
| **Authority** | Does the runtime claim it can enforce every rule the requirement asks for, in the deployment being released? | Dhrithi coverage of the compiled contract bundle against the runtime's capability receipt | `capability_claim` | `authority` |
| **Feasibility** | If part of the system fails, can the capacity that is left absorb the demand that moves to it? | A SAMYA capacity forecast | `simulated` | `feasibility` |
| **Delivered outcome** | On this case, did the agent do what the requirement asks? | Plexus evaluators run on the agent's trace; Dhrithi combines their mandatory results | `executed_fixture`, `observed` or `proposed` | `outcome` |

The evidence class says how much each answer is worth. A capability claim is what a runtime says about itself. A
simulation is a calculation over a model. An executed fixture is a real run on a prepared case; an observed result
comes from production. Plexus keeps the class next to each verdict so a reader can see which kind of evidence stands
behind it.

```mermaid
flowchart LR
  R[Requirement set] -->|dhrithi compile + coverage| A[Authority]
  M[Capacity model + outage scenario] -->|samya forecast| F[Feasibility]
  T[Agent trace + case] -->|Plexus evaluators| O[Delivered outcome]
  A --> G{Gate over named mandatory checks}
  O --> G
  F -. recorded, never a check .-> REC[(Release record, sealed)]
  A --> REC
  O --> REC
  G --> REC
```

## Why never one score

Each verdict answers a different question with a different kind of evidence, so a good answer to one says nothing
about another:

- A forecast that says the mirror has room for the displaced reads does not show that the agent used the mirror,
  or that it returned the right revision in time.
- A runtime that claims coverage of a retry ceiling has not shown that it kept to the ceiling on this run.
- An agent that recovered on one case has not shown that the runtime can enforce the rule everywhere it is
  deployed.

A weighted sum would let a strong answer hide a failed one. Plexus therefore keeps the three verdicts as separate
fields everywhere they appear: in the record, in `--json` output, in the evidence bundle and in these docs. Scores
that a team wants to see anyway (for example a model-graded quality score) can be attached as **advisory** values.
They are stored as exact decimal strings and the gate never reads them.

Here is an advisory score of 0.99 next to a failed mandatory check. The guide's late case is recorded with
`--advisory semantic_quality=0.99`; the full command is in the
[guide, step 6](../guides/samya-dhrithi.md#step-6-record-the-release). It exits 1, and the record's gate reads:

```json
{
  "verdict": "BLOCK",
  "availability": "recorded",
  "status": "fail",
  "mandatory": [
    "authority.coverage",
    "outcome.failure_recognition",
    "outcome.causal_recovery",
    "outcome.domain_oracle"
  ],
  "passed": [
    "authority.coverage",
    "outcome.failure_recognition",
    "outcome.causal_recovery"
  ],
  "failed": [
    "outcome.domain_oracle"
  ],
  "missing": [],
  "total": 4,
  "advisory": [
    {
      "name": "semantic_quality",
      "value": "0.99"
    }
  ]
}
```

The score is kept exactly as given, and the gate is the same as without it. The same holds when the failed check is
`authority.coverage` (coverage `insufficient_coverage`); the test for INT-QUALITY-AC01 pins that case.

## What the gate reads, and what it does not

The gate is a policy outcome over **named mandatory checks**. It is not a score and it is not an average.

| Check | Comes from | pass | fail | unknown |
| --- | --- | --- | --- | --- |
| `authority.coverage` | the authority verdict | coverage `supported` | coverage `insufficient_coverage` or `identity_mismatch` | anything else, including coverage not assessed |
| one check per mandatory outcome metric | each evaluator result marked mandatory | evaluator `pass` or `warn` | evaluator `fail` | evaluator `review`, `error` or `skipped` |
| `outcome` | added only when no outcome was recorded | | | always |

Dhrithi's `aggregate_verdict` combines these checks, and Plexus maps its answer to a gate verdict:

| Dhrithi verdict | Gate | `ananke tensegrity record` exits |
| --- | --- | --- |
| `pass` | `PASS` | 0 |
| `inconclusive` (a check is unknown) | `REVIEW` | 0 |
| `fail` (a check failed) | `BLOCK` | 1 |

The record lists the checks by name under `gate.passed`, `gate.failed` and `gate.missing`, so a `REVIEW` always
says which check had no answer.

The gate does **not** read:

- **Feasibility.** A SAMYA forecast is a simulation. It is recorded with its digests so a later release can be
  compared with it, but it is never a check.
- **Advisory scores.** Kept, shown, never read.
- **Plexus's general evaluation gate** (`ananke eval` and `evals.policy`). That policy reads a missing score as 0
  and lets a skipped evaluator satisfy a required rule. Both are wrong for a release record, so tensegrity verdicts
  never pass through it.

## Unknown is not zero

No number in a tensegrity record defaults to 0. When a value is not known, the field is `null`, and two other
fields say why: `availability` (did the package run at all) and `status` (what the package answered).

| `availability` | Meaning |
| --- | --- |
| `recorded` | The package or evaluation ran and its answer is recorded. |
| `not_requested` | No input was given for this verdict (for example, no capacity model, so no forecast). |
| `extra_missing` | The package is not installed, or `ANANKE_TENSEGRITY_DISABLE` switches it off. |
| `unsupported` | The package refused the input as unsupported, or returned a value outside the contract. |
| `failed` | The package raised an error; its code is kept in `error_code` exactly as the package gave it. |

So a feasibility verdict with `recovered: null` and `availability: "extra_missing"` means "SAMYA was not there to
ask". It is a different statement from `recovered: 0`, which is SAMYA's answer that nothing could be recovered.
Even a real zero needs its reason: SAMYA reports `decided_by` beside the numbers, which separates "the route is
closed to this demand" from "the route is full".

The guide's three feasibility verdicts show the difference (from `ananke tensegrity forecast --json` and a record
made with SAMYA switched off):

| Situation | `availability` | `status` | `decided_by` | `recovered` / `unmet` | `limiting` |
| --- | --- | --- | --- | --- | --- |
| Mirror open to the demand (`scenario-r7`) | `recorded` | `partial` | `capacity_bound` | 15 / 15 | `route_capacity` mirror, available 15 |
| Mirror closed to the demand (`scenario-r6`) | `recorded` | `partial` | `ineligible` | 0 / 30 | `eligibility` mirror, available 0 |
| SAMYA switched off (`ANANKE_TENSEGRITY_DISABLE=samya`) | `extra_missing` | `null` | `null` | `null` / `null` | none |

The second row is a real zero, and it comes with its reason. The third row is no answer at all, and it says why
(`error_code: "EXTRA_NOT_INSTALLED"`). The release record is still written in the third case, with the same
authority, outcome and gate.

![Unknown feasibility is null, never 0](../assets/figures/tensegrity-unknown-not-zero.svg)

*With SAMYA switched off, `feasibility.recovered` is `null` (`extra_missing`, nothing computed). With the mirror
closed it is a computed `0` with its reason.*

Package statuses and reason codes are kept verbatim. Plexus does not translate them into its own words:

| Verdict | Status values (from the package) |
| --- | --- |
| Authority | `supported`, `insufficient_coverage`, `identity_mismatch`, `unsupported_major` (Dhrithi coverage) |
| Feasibility | `complete`, `partial`, `unknown`, `resource_limited` (SAMYA allocation) |
| Delivered outcome | `pass`, `fail`, `inconclusive` (Dhrithi verdict) |
| Verification | `verified`, `missing_evidence`, `invalid_evidence`, `integrity_conflict` (Dhrithi and SAMYA) |

A trace that says it is incomplete (`complete: false`) keeps whatever was measured, but its outcome becomes
`inconclusive` and the missing evidence is named, so the gate answers `REVIEW` rather than `PASS`.

The guide's recovered case, re-recorded from a trace marked `complete: false`, gives exactly this:

- **The outcome.** `outcome.status` is `inconclusive`, `outcome.trace_complete` is `false` and `outcome.missing`
  is `["outcome.domain_oracle"]`. The oracle's own entry has `source_status: "inconclusive"` and `missing:
  ["tool_limit", "permitted_tools"]`, while `valid_timely_recovery` still passes.
- **The gate.** `gate.verdict` is `REVIEW`, `gate.missing` is `["outcome.domain_oracle"]`, and the other three
  checks pass.
- **What is kept.** The forecast is kept unchanged (`partial`, 15 recovered, 15 unmet).

## Optional extras

SAMYA and Dhrithi are optional. Ananke Plexus installs, runs and passes its whole test suite with neither of them.

```bash
pip install "ananke-plexus[tensegrity]"   # both packages
pip install "ananke-plexus[dhrithi]"      # Dhrithi only: import, record, verify, replay
pip install "ananke-plexus[samya]"        # SAMYA only: forecast
```

`all` does not include them. Plexus imports each package only inside the command that needs it, so nothing is
loaded until it is used. A command that needs a package it cannot use stops with exit status 2 and says what to
install:

```text
$ ananke tensegrity forecast --model model.json --scenario scenario-r7.json
error: this needs the optional package samya; install it: pip install "ananke-plexus[samya]" (EXTRA_NOT_INSTALLED)
hint: pip install "ananke-plexus[samya]"
```

`ananke tensegrity doctor` shows, for each package, whether it is installed, its version, whether that version is
in the supported range (`>=0.1.1,<0.2`), a digest of its installed files, and whether it loads. With `--strict` it
exits 2 unless both are usable, which is how CI proves an environment is ready.

`ANANKE_TENSEGRITY_DISABLE` takes `samya`, `dhrithi` or `all` and makes an installed package behave exactly as if it
were missing. Use it to see what a record looks like without a forecast, or to test the missing-extra path.

`ananke tensegrity crosswalk`, `ananke graph observed`, `ananke lifecycle reconcile` and `ananke lifecycle
operations` need neither package.

## What Plexus stores, and what it never recomputes

Plexus keeps what the packages return and checks it only through the packages.

| Kept by Plexus | Where |
| --- | --- |
| Each package record, under the digest the package gave it | `.ananke/tensegrity/objects/sha256/` |
| The release record and the files it pins | `.ananke/tensegrity/records/<release>/<deployment>/<run>/record.json` |
| A Dhrithi provenance manifest over those files | `dhrithi-manifest.json` in the same folder |
| An index by release and deployment | `.ananke/tensegrity/index.json` |
| Imported decision events | `.ananke/tensegrity/dhrithi/evidence.sqlite` (a Dhrithi evidence store) |
| The package versions and record digests of a run | `tensegrity-pins.json` in that run's evidence bundle |

The store sits outside `.ananke/evidence/`, so `ananke evidence prune` can never remove what an older release
needs to be verified.

Plexus seals the release record itself: `record_sha256` is the SHA-256 of the record's canonical JSON (keys sorted,
no spaces), leaving out the seal and `created_at`. Everything else is the packages' work, and Plexus never
recomputes it:

- capacity allocations and their result seals (SAMYA);
- coverage, contract bundle digests and the combined verdict (Dhrithi);
- the digest of a sanitized case input (Dhrithi);
- manifest verification (Dhrithi) and result-seal checks (SAMYA).

The seal proves a record has not changed since it was written. It does not identify the inputs: it covers each
package's installed-files digest (`files_sha256`), which differs by platform and package build, so the same inputs
recorded on another machine seal differently. To ask whether two records describe the same release on the same
case, compare their input and outcome digests (contract bundle, capacity model and scenario input, case input and
trace).

`ananke tensegrity verify` asks the packages, and reports their statuses unchanged.

On the guide example, a clean record gives `status: "verified"` with `record_seal`, `dhrithi_status` and
`samya_status` all `verified`. The same record, with the limit in its stored `bundle.json` changed from 3 to 4,
gives `status: "integrity_conflict"`: the record seal still verifies, and Dhrithi reports `digest_mismatch`,
`dependency_mismatch` and `receipt_bundle_mismatch`. A decision event from release `guide-r7` still verifies
against `guide-r7` after `guide-r8` has been recorded: `verify --decision` checks every record of the event's
bundle digest and deployment, names each run it checked, and reports the worst status. The full outputs are in the
[reference](../reference/tensegrity.md#ananke-tensegrity-verify).

![A late decision event verifies against its own release](../assets/figures/tensegrity-late-event-resolution.svg)

*Event evt-late-a arrives after release guide-r8 was recorded, yet `verify --decision` resolves it by its own
bundle digest and deployment and verifies it against guide-r7.*
![Verify catches one changed number in a stored record](../assets/figures/tensegrity-tampered-record.svg)

*Raising one limit from 3 to 4 in a stored record turns `verified` into `integrity_conflict`, with no
recomputation: Dhrithi's listed digests no longer match the files.*

## Where to go next

- [Using SAMYA and Dhrithi with Ananke Plexus](../guides/samya-dhrithi.md): install the extras and follow the guide
  agent through all four cases.
- [Tensegrity commands and records](../reference/tensegrity.md): every command, option, schema and error code.
- [Enterprise evaluation harness](evaluation.md): the evaluators the delivered outcome is built from.
