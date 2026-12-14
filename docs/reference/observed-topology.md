---
title: Observed topology
description: ananke graph observed joins observed spans to declared routes by deployment, environment and event time; every row is resolved, ambiguous, unmatched, an observation gap or unresolved, and nothing unknown is dropped.
---

# Observed topology

`ananke graph observed` compares the routes your architecture declares with the calls telemetry actually saw. Each
observed call is attributed to the deployment that was live in its environment **when the call happened**, so a
span that arrives late still lands on its own deployment, not on whatever is running when Plexus reads it. It needs
neither SAMYA nor Dhrithi.

<!-- STAGE2: an animated figure drawn from a real join: two deployments of one service on a time axis, a span with
event time 12:04:58 ingested at 12:06 attaching to the first deployment, with both times on the row
(INT-GRAPH-AC01). -->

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

<!-- STAGE2: a small real input file (examples/observed/input.yaml) quoted as a checked block. -->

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

<!-- STAGE2: real output for INT-GRAPH-AC01 (late span), AC02 (two candidates, ambiguous), AC03 (unmatched row kept,
count 1), staging and production sharing a service name, and a rename by alias; text and --json. -->

## Where this applies

<!-- STAGE2: a concrete situation (a canary and the stable deployment overlapping during a rollout; a collector
that flushes minutes late) with the real rows it produces. -->
