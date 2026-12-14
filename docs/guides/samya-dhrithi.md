---
title: Using SAMYA and Dhrithi with Ananke Plexus
description: Install the samya and dhrithi extras, check them with ananke tensegrity doctor, and follow one guide agent through import, forecast, record, verify and replay.
---

# Using SAMYA and Dhrithi with Ananke Plexus

This guide shows how to use the two optional packages from Ananke Plexus on one small, complete example: an agent
that has to return the right section of a guide in time while one of its retrievers is down. By the end you will
have imported the agent's decisions into a Plexus trace, asked SAMYA whether the remaining capacity is enough,
recorded the release with three separate verdicts, verified that record offline, and compared a broken build with
a fixed one on the same case.

You need Python 3.11 or later and a little familiarity with a terminal. You do not need to know SAMYA or Dhrithi
beforehand; each term is explained where it first appears. For the reasoning behind the three verdicts, read
[Three verdicts for a release](../concepts/tensegrity-verdicts.md).

## Install

SAMYA and Dhrithi are optional extras of Ananke Plexus. Install both with the `tensegrity` extra, or only the one
you need:

```bash
pip install "ananke-plexus[tensegrity]"   # samya and dhrithi
pip install "ananke-plexus[dhrithi]"      # import-decisions, record, verify, replay
pip install "ananke-plexus[samya]"        # forecast
```

With `uv`, add the extra to a project with `uv add "ananke-plexus[tensegrity]"`, or run a command without installing
anything permanently: `uvx --from "ananke-plexus[tensegrity]" ananke tensegrity doctor`.

Both packages are kept out of `ananke-plexus[all]` on purpose: everything else in Plexus works without them, and
the supported range is pinned (`samya>=0.1.1,<0.2`, `dhrithi>=0.1.1,<0.2`) so a new minor release of either
package is taken only after Plexus has been tested with it.

### Check the installation

`ananke tensegrity doctor` reports each package: whether it is installed, the version, whether that version is in
the supported range, a digest of its installed files, and whether it imports.

<!-- STAGE2: `ananke tensegrity doctor` with both packages installed (real output, NO_COLOR=1 COLUMNS=100), as a
checked console block and as an animated terminal walkthrough (scripts/docs_figures/flows/tensegrity-doctor.json). -->

Without the packages, the same command tells you what to install. This is real output from an environment that has
neither:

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
| `files sha256` | A digest over the package's installed files, taken from the installer's record. Plexus copies it into every release record, so you can tell later exactly which build of the package produced a verdict. |
| `install` | The command that installs the extra. |

Any command that needs a missing package stops with exit status 2, the code `EXTRA_NOT_INSTALLED` and the same
install command:

```text
$ ananke tensegrity forecast --model model.json --scenario scenario-r7.json
error: this needs the optional package samya; install it: pip install "ananke-plexus[samya]" (EXTRA_NOT_INSTALLED)
hint: pip install "ananke-plexus[samya]"
```

### Switching a package off

`ANANKE_TENSEGRITY_DISABLE` takes `samya`, `dhrithi` or `all` and makes an installed package behave exactly as if
it were missing. It is useful to see what a release record looks like without a forecast:

```bash
ANANKE_TENSEGRITY_DISABLE=samya ananke tensegrity record …   # feasibility is recorded as extra_missing
```

<!-- STAGE2: the real record from this command (feasibility.availability "extra_missing", recovered null), next to
the same record with SAMYA on. -->

## The worked example: a guide agent

<!-- STAGE2: everything below is an outline. Each step gets the exact command, its real output (checked console
blocks), a field-by-field reading, and the figure named in the step. Inputs: tests/fixtures/tensegrity/guide/
(synthetic; copied into examples/tensegrity/ so a reader can run them). -->

Outline of the walk-through:

1. **The situation.** Requirement GUIDE-17: return section G-17 of guide revision r7 within 45 seconds, with at
   most three retrieval attempts. The primary retriever times out; a mirror can answer. Four recorded cases:
   recovered, late, stale and unrecovered. What each file in the example folder is. Every input is synthetic.
   <!-- STAGE2: figure "guide-situation": the four cases on one timeline (attempts, the 45 s deadline, revision r6
   versus r7), drawn from the Lab cases. -->
2. **Import the decisions.** `ananke tensegrity import-decisions`: each Dhrithi decision event becomes a policy span
   in a Plexus trace and keeps its identity (`dhrithi:<producer>:<event_id>`); a redelivered event is reported as
   `duplicate`, a changed one as `conflict` (exit 1), and anything Plexus could not carry over is listed as a loss.
   <!-- STAGE2: figure "decision-to-span": one decision event travelling into the trace with its identity and
   digest kept; real `--json` output for accepted, duplicate and conflict. -->
3. **Authority.** What the contract bundle and the capability receipt are; coverage `supported` with one rule
   exercised; what `insufficient_coverage` would mean.
4. **Feasibility.** `ananke tensegrity forecast`: mirror open (r7) against mirror closed (r6); the headroom-6
   model where a shared index becomes the limit. Reading `status`, `recovered`, `unmet`, `limiting` and
   `decided_by`, and why `partial` appears for both 15 of 30 and 0 of 30.
   <!-- STAGE2: figure "capacity-forecast": the displaced demand filling the mirror to its limit, then the shared
   index capping it at 6. -->
5. **Delivered outcome.** The native failure-recognition evaluator next to the domain oracle and the causal
   recovery check: why the native evaluator passes the late and stale cases and the oracle does not
   (`after_deadline`, `stale_revision`).
6. **Record the release.** `ananke tensegrity record` for each case: the three verdicts side by side, the gate,
   the exit status, and where the record is written. The incomplete-trace perturbation gives `REVIEW` and names
   what is missing; an advisory score never changes the gate.
   <!-- STAGE2: figure "three-verdicts": the four cases as rows, authority, feasibility and outcome as columns, the
   gate as a fourth column computed only from the mandatory checks. -->
7. **Verify it later.** `ananke tensegrity verify` on the record directory, from another working directory; a
   tampered file gives `integrity_conflict`, a deleted one `missing_evidence`; `--decision` resolves an old event
   to its own release after a newer release was recorded.
   <!-- STAGE2: figure "late-event-resolution": release A then B recorded; an A event still verifies against A. -->
8. **Replay a fix.** `ananke tensegrity replay` with the stale build as baseline and the fixed build: one case
   input digest, both outcomes, and the two forecasts compared (same model digest, mask open versus closed).
9. **Evidence bundles.** What `tensegrity-pins.json` holds in a normal `ananke verify` evidence bundle.
10. **What you learned, and what is not built yet** (the deferred items recorded in the crosswalk as `specified`).

## Troubleshooting

| You see | It means | What to do |
| --- | --- | --- |
| `EXTRA_NOT_INSTALLED`, exit 2 | The command needs a package that is not installed, or `ANANKE_TENSEGRITY_DISABLE` switches it off | Run the `hint:` command, or unset `ANANKE_TENSEGRITY_DISABLE` |
| `doctor` shows `in range: no` | The installed version is outside the supported range | Install a version inside `requirement`, for example `pip install "samya>=0.1.1,<0.2"` |

<!-- STAGE2: add a row for each real error code and verification status the walk-through can produce (package
codes are kept verbatim), taken from real runs. -->

## Next

- [Three verdicts for a release](../concepts/tensegrity-verdicts.md)
- [Tensegrity commands and records](../reference/tensegrity.md)
- [Observed topology](../reference/observed-topology.md) and [connector operations](../reference/lifecycle-operations.md),
  which ship in the same release and need neither package.
