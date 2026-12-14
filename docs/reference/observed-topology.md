---
title: Observed topology
description: ananke graph observed joins observed spans to declared routes by deployment, environment and event time; every row is resolved, ambiguous, unmatched, an observation gap or unresolved, and nothing unknown is dropped.
---

# Observed topology

`ananke graph observed` compares the routes your architecture declares with the calls telemetry actually saw. Each
observed call is attributed to the deployment that was live in its environment **when the call happened**, so a
span that arrives late still lands on its own deployment, not on whatever is running when Plexus reads it. It needs
neither SAMYA nor Dhrithi.

![A late span attaches to the deployment that sent it](../assets/figures/late-span-attaches.svg)

*Span late-1 has `event_time` 12:04:58 but arrives at 12:06:00, inside guide-B's window. It still resolves to
guide-A, the deployment that was live when it happened.*

## ananke graph observed

```text
ananke graph observed [OPTIONS]
```

Join observed spans to declared routes by deployment, environment and event time: each row resolved, ambiguous
(with every candidate), unmatched, an observation gap (unknown, never absent) or unresolved.

| Option | Description |
| --- | --- |
| `--input <path>` (required) | Deployments, spans, declarations and aliases (JSON or YAML) |
| `--snapshot <path>` | A `GraphSnapshot` JSON whose declared edges are added |
| `--json` | Machine-readable output |
| `--output`, `-o <path>` | Write the report here |

Exit: 0; 2 on invalid input.

## Input

One JSON or YAML document with four lists. Every list may be empty.

| List | Entry fields | Notes |
| --- | --- | --- |
| `deployments` | `deployment_id`, `logical_service`, `environment`, `revision`, `valid_from`, `valid_to` (optional) | Valid over the half-open interval `[valid_from, valid_to)`; no `valid_to` means still live |
| `spans` | `span_id`, `source_service`, `target_service`, `event_time`, `ingested_at`, `deployment_id`, `environment`, `workload` (the last three optional) | Attributed by `event_time`, never by `ingested_at`; both are kept |
| `declarations` | `source`, `target`, `kind` (default `calls`), `environment`, `source_location` | The declared routes; `--snapshot` adds a code graph's declared edges |
| `aliases` | `alias`, `logical_service`, `valid_from`, `valid_to` | A rename applies from `valid_from` on and never rewrites an earlier join |

A small input, `examples/tensegrity/data/observed.yaml` in the repository (synthetic):

```yaml
# Synthetic observed-topology input for `ananke graph observed --input observed.yaml`.
# Service "guide" is rolled out in production at 12:05 UTC: deployment guide-A (revision r6) hands over to
# guide-B (revision r7). Validity is half-open: [valid_from, valid_to). A canary of r7 runs next to guide-B from
# 12:20 to 12:40.
deployments:
  - {deployment_id: guide-A, logical_service: guide, environment: production, revision: r6, valid_from: "2026-12-01T11:00:00Z", valid_to: "2026-12-01T12:05:00Z"}
  - {deployment_id: guide-B, logical_service: guide, environment: production, revision: r7, valid_from: "2026-12-01T12:05:00Z"}
  - {deployment_id: guide-canary, logical_service: guide, environment: production, revision: r7, valid_from: "2026-12-01T12:20:00Z", valid_to: "2026-12-01T12:40:00Z"}
aliases: []
declarations:
  - {source: guide, target: primary, environment: production}
  - {source: guide, target: mirror, environment: production}
  - {source: guide, target: audit, environment: production}
spans:
  # sent by guide-A two seconds before the handover, but collected a minute later
  - {span_id: late-1, source_service: guide, target_service: primary, event_time: "2026-12-01T12:04:58Z", ingested_at: "2026-12-01T12:06:00Z", deployment_id: guide-A}
  # no deployment id: only guide-B is valid at 12:10
  - {span_id: span-2, source_service: guide, target_service: mirror, event_time: "2026-12-01T12:10:00Z", ingested_at: "2026-12-01T12:10:01Z", environment: production}
  # no deployment id during the canary: guide-B and guide-canary are both valid
  - {span_id: span-3, source_service: guide, target_service: mirror, event_time: "2026-12-01T12:30:00Z", ingested_at: "2026-12-01T12:30:01Z", environment: production}
  # a route nobody declared
  - {span_id: span-4, source_service: guide, target_service: cache, event_time: "2026-12-01T12:50:00Z", ingested_at: "2026-12-01T12:50:01Z", deployment_id: guide-B}
```

## Row classifications

| Classification | Meaning |
| --- | --- |
| `resolved` | Exactly one deployment matches, by `deployment_id` or by service, environment and time |
| `ambiguous` | More than one deployment matches; `candidates` lists every one |
| `unmatched_declaration` | An observed route with no declaration; the row is kept and counted |
| `observation_gap` | A declared route with no span: its observed state is unknown (`observed: null`), never absent |
| `unresolved_identity` | No deployment or alias resolves the span's identity |

The report (schema `ananke.graph.topology-join/1`) has `rows`, `counts` with every classification present (0 when
none), the `snapshot_id` when a snapshot was given, and `report_sha256`, a digest of the sorted rows: the same input
in any order gives the same digest and counts.

`ananke graph observed --input data/observed.yaml`, run from `examples/tensegrity/`:

```text
✓ 5 row(s) joined
┏━━━━━━━━━━━━━━━━━━━━━━━┳━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━┓
┃ Field                 ┃ Value                                                            ┃
┡━━━━━━━━━━━━━━━━━━━━━━━╇━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━┩
│ resolved              │ 2                                                                │
│ ambiguous             │ 1                                                                │
│ unmatched_declaration │ 1                                                                │
│ observation_gap       │ 1                                                                │
│ unresolved_identity   │ 0                                                                │
│ report_sha256         │ 16959c8c62d9f83bb1702f764d88f461d9b0b51072b57b35411bcb0d670fb435 │
└───────────────────────┴──────────────────────────────────────────────────────────────────┘
```

With `--json`, the rows are:

```json
{
  "schema": "ananke.graph.topology-join/1",
  "snapshot_id": null,
  "rows": [
    {
      "classification": "observation_gap",
      "source": "guide",
      "target": "audit",
      "environment": "production",
      "span_id": null,
      "deployment_id": null,
      "candidates": [],
      "event_time": null,
      "ingested_at": null,
      "declared": true,
      "observed": null
    },
    {
      "classification": "unmatched_declaration",
      "source": "guide",
      "target": "cache",
      "environment": "production",
      "span_id": "span-4",
      "deployment_id": "guide-B",
      "candidates": [
        "guide-B"
      ],
      "event_time": "2026-12-01T12:50:00Z",
      "ingested_at": "2026-12-01T12:50:01Z",
      "declared": false,
      "observed": true
    },
    {
      "classification": "ambiguous",
      "source": "guide",
      "target": "mirror",
      "environment": "production",
      "span_id": "span-3",
      "deployment_id": null,
      "candidates": [
        "guide-B",
        "guide-canary"
      ],
      "event_time": "2026-12-01T12:30:00Z",
      "ingested_at": "2026-12-01T12:30:01Z",
      "declared": true,
      "observed": true
    },
    {
      "classification": "resolved",
      "source": "guide",
      "target": "mirror",
      "environment": "production",
      "span_id": "span-2",
      "deployment_id": "guide-B",
      "candidates": [
        "guide-B"
      ],
      "event_time": "2026-12-01T12:10:00Z",
      "ingested_at": "2026-12-01T12:10:01Z",
      "declared": true,
      "observed": true
    },
    {
      "classification": "resolved",
      "source": "guide",
      "target": "primary",
      "environment": "production",
      "span_id": "late-1",
      "deployment_id": "guide-A",
      "candidates": [
        "guide-A"
      ],
      "event_time": "2026-12-01T12:04:58Z",
      "ingested_at": "2026-12-01T12:06:00Z",
      "declared": true,
      "observed": true
    }
  ],
  "counts": {
    "resolved": 2,
    "ambiguous": 1,
    "unmatched_declaration": 1,
    "observation_gap": 1,
    "unresolved_identity": 0
  },
  "report_sha256": "16959c8c62d9f83bb1702f764d88f461d9b0b51072b57b35411bcb0d670fb435"
}
```

Reading the rows against the input:

| Row | Classification | Why |
| --- | --- | --- |
| `late-1` | `resolved` to `guide-A` | Its event time, 12:04:58, is inside guide-A's validity. It was ingested at 12:06, after the handover to guide-B, but ingestion time is never used. Both times stay on the row (INT-GRAPH-AC01) |
| `span-2` | `resolved` to `guide-B` | No deployment id; at 12:10 only guide-B is valid in production |
| `span-3` | `ambiguous`, candidates `guide-B`, `guide-canary` | No deployment id, and both are valid at 12:30. Plexus does not guess; it lists every candidate (INT-GRAPH-AC02) |
| `span-4` | `unmatched_declaration` | `guide → cache` was observed but never declared. The row is kept and counted (INT-GRAPH-AC03) |
| `guide → audit` | `observation_gap` | Declared, never observed. `observed` is `null`: unknown, not absent |

**Shared names and renames.** In this second synthetic input, staging and production both run a service called
`search`, and from 13:00 the staging service also answers to the name `finder`:

```yaml
# Synthetic. Staging and production both run a service called "search"; at 13:00 the staging
# service starts answering to the name "finder" as well.
deployments:
  - {deployment_id: search-prod, logical_service: search, environment: production, revision: r7, valid_from: "2026-12-01T10:00:00Z"}
  - {deployment_id: search-stg, logical_service: search, environment: staging, revision: r8, valid_from: "2026-12-01T10:00:00Z"}
aliases:
  - {alias: finder, logical_service: search, valid_from: "2026-12-01T13:00:00Z"}
declarations:
  - {source: search, target: index, environment: production}
  - {source: search, target: index, environment: staging}
spans:
  - {span_id: s-prod, source_service: search, target_service: index, event_time: "2026-12-01T12:00:00Z", ingested_at: "2026-12-01T12:00:01Z", environment: production}
  - {span_id: s-stg, source_service: search, target_service: index, event_time: "2026-12-01T12:00:00Z", ingested_at: "2026-12-01T12:00:01Z", environment: staging}
  - {span_id: f-early, source_service: finder, target_service: index, event_time: "2026-12-01T12:30:00Z", ingested_at: "2026-12-01T12:30:01Z", environment: staging}
  - {span_id: f-late, source_service: finder, target_service: index, event_time: "2026-12-01T13:30:00Z", ingested_at: "2026-12-01T13:30:01Z", environment: staging}
```

The rows of `ananke graph observed --input observed-names.yaml --json`:

| `span_id` | `classification` | `source` → `target` | `environment` | `deployment_id` | `candidates` | `event_time` |
| --- | --- | --- | --- | --- | --- | --- |
| `s-prod` | `resolved` | `search` → `index` | `production` | `search-prod` | `search-prod` | `2026-12-01T12:00:00Z` |
| `f-early` | `unresolved_identity` | `finder` → `index` | `staging` | `null` | `[]` | `2026-12-01T12:30:00Z` |
| `s-stg` | `resolved` | `search` → `index` | `staging` | `search-stg` | `search-stg` | `2026-12-01T12:00:00Z` |
| `f-late` | `resolved` | `search` → `index` | `staging` | `search-stg` | `search-stg` | `2026-12-01T13:30:00Z` |

`s-prod` and `s-stg` share the name `search` at the same moment, but each resolves inside its own environment. The
alias `finder` is valid only from 13:00. So `f-early` (12:30) is `unresolved_identity`, while `f-late` (13:30)
resolves to `search-stg`: a rename never rewrites an earlier join. Counts: resolved 3, unresolved_identity 1,
`report_sha256` `db05d3b64175627a6057c4c9fda4b701bf393acb73b74cbc886fa96bced486d6`.

Invalid input stops the command with exit 2 before anything is joined:

```text
$ ananke graph observed --input bad.json
error: bad.json is not a valid observation input: 1 validation error for ObservationInput
x
  Extra inputs are not permitted [type=extra_forbidden, input_value=1, input_type=int]
    For further information visit https://errors.pydantic.dev/2.13/v/extra_forbidden (INVALID_INPUT)
```

(`bad.json` holds `{"x": 1}`.)

## Where this applies

The example above is the common case: a rollout, a canary and a collector that flushes late.

- **A collector flushes late.** `late-1` was sent two seconds before the handover and collected a minute after it.
  A join by ingestion time would charge it to guide-B, the new revision, and blame the wrong release for its
  behaviour. Joining by event time keeps it on guide-A.
- **A canary overlaps the stable deployment.** Between 12:20 and 12:40, guide-B and guide-canary both serve
  production. A span with no deployment id in that window is `ambiguous` with both candidates. That tells you to
  add `deployment_id` to your spans before you compare the canary with the stable deployment.
- **A route nobody declared.** `guide → cache` is either an undocumented dependency or a declaration that is out
  of date. It is counted under `unmatched_declaration` and never dropped.
- **A declared route that saw no traffic.** `guide → audit` is an `observation_gap`. It may be dead code, or the
  telemetry may be missing; the join cannot tell which, so it records `observed: null` rather than a false.

## From Python

`load_observation_input` and `join_observations` run the same join from Python. This example joins the input
shown above, kept at `examples/tensegrity/data/observed.yaml`, and prints every row and the counts
([`examples/tensegrity/observed_join.py`](https://github.com/Neo-Pragnya/Ananke-Plexus/blob/main/examples/tensegrity/observed_join.py)):

<!-- example: tensegrity/observed_join.py -->
```python
"""Join observed spans to declared routes by deployment and event time.

A rollout of service "guide" hands over from deployment guide-A to guide-B at 12:05. A span sent by guide-A at
12:04:58 but collected at 12:06 still belongs to guide-A: Plexus attributes a span by its event_time, never by when
it was ingested, and keeps both times on the row. Needs neither samya nor dhrithi.

    pip install ananke-plexus
    python observed_join.py

data/observed.yaml is synthetic.
"""

from pathlib import Path

from ananke.plexus.graph.observed import join_observations, load_observation_input

DATA = Path(__file__).resolve().parent / "data"

observed = load_observation_input(DATA / "observed.yaml")
join = join_observations(
    None, observed.deployments, observed.spans, observed.declarations, observed.aliases
)

for row in join.rows:
    when = row.event_time.strftime("%H:%M:%S") if row.event_time else "-"
    ingested = row.ingested_at.strftime("%H:%M:%S") if row.ingested_at else "-"
    print(
        f"{row.classification:<22} {row.source} -> {row.target:<8} span {row.span_id or '-':<7} "
        f"event {when:<8} ingested {ingested:<8} deployment {row.deployment_id or '-':<8} "
        f"candidates [{', '.join(row.candidates)}]"
    )
print("counts:", ", ".join(f"{k} {v}" for k, v in join.counts.items()))
print(f"report_sha256 {join.report_sha256[:12]}…")
```

It prints:

<!-- expected: tensegrity/observed_join.py -->
```text
observation_gap        guide -> audit    span -       event -        ingested -        deployment -        candidates []
unmatched_declaration  guide -> cache    span span-4  event 12:50:00 ingested 12:50:01 deployment guide-B  candidates [guide-B]
ambiguous              guide -> mirror   span span-3  event 12:30:00 ingested 12:30:01 deployment -        candidates [guide-B, guide-canary]
resolved               guide -> mirror   span span-2  event 12:10:00 ingested 12:10:01 deployment guide-B  candidates [guide-B]
resolved               guide -> primary  span late-1  event 12:04:58 ingested 12:06:00 deployment guide-A  candidates [guide-A]
counts: resolved 2, ambiguous 1, unmatched_declaration 1, observation_gap 1, unresolved_identity 0
report_sha256 16959c8c62d9…
```
