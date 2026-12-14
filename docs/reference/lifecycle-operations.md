---
title: Connector operations
description: Pull requests and issue transitions are journalled before the remote call, keyed by what they do, and reconciled by looking the result up, so a lost acknowledgement never creates a second pull request.
---

# Connector operations

When Ananke Plexus opens a pull request or moves an issue through a connector, it writes down what it is about to
do **before** it calls the remote service. If the answer is lost on the way back (a timeout after the remote has
already acted), the next attempt looks the result up instead of acting again, so you get one pull request, not
two. `ananke lifecycle operations` lists the journal and `ananke lifecycle reconcile` resolves what is left open.
Neither needs SAMYA or Dhrithi.

<!-- STAGE2: an animated figure from a real run with a fake remote that commits and then raises: intent written,
attempt, acknowledgement lost, retry looks the PR up, one PR, state confirmed (INT-ADLC-AC01). -->

## Operation keys and states

An operation's key is derived from what it does, not supplied by the caller: the SHA-256 of the canonical JSON of
`[project, requirement, plan_digest, action, target]`. A caller's `--idempotency-key` is kept as a fallback key, and
either key finds the operation.

```text
intended → attempted → confirmed
                     → failed      a real failure: retried on the next attempt, never replayed
                     → ambiguous   the outcome is unknown and the remote offers no lookup
```

| Field | Meaning |
| --- | --- |
| `operation_key` | The derived key |
| `fallback_key` | The caller's `--idempotency-key`, if given |
| `project`, `requirement`, `plan_digest` | What the operation belongs to |
| `action` | `create_pr` or `transition_issue` |
| `target` | The branch or issue it acts on |
| `state` | `intended`, `attempted`, `confirmed`, `failed` or `ambiguous` |
| `attempts` | How many times the remote was called |
| `receipt` | The remote's answer verbatim once known (`pr_id` for a pull request) |
| `error` | The last error, if any |
| `created_at`, `updated_at` | When the operation was journalled and last changed |

The journal is `.ananke/state/operations.json`, written atomically (a temporary file, then a replace) under a file
lock.

## ananke lifecycle operations

```text
ananke lifecycle operations [OPTIONS]
```

The connector-operation journal: each operation's derived key, action, target, state and receipt.

| Option | Description |
| --- | --- |
| `--state <str>` | Only operations in this state (`intended`, `attempted`, `confirmed`, `failed`, `ambiguous`) |
| `--project <path>` | Repository root (default: `.`) |
| `--json` | Machine-readable output |

Exit: 0; 2 on a bad `--state`.

<!-- STAGE2: real output of a journal after a confirmed and an ambiguous operation. -->

## ananke lifecycle reconcile

```text
ananke lifecycle reconcile [OPTIONS]
```

Resolve connector operations left attempted or ambiguous by looking the result up at the remote before anything is
created again.

| Option | Description |
| --- | --- |
| `--key <str>` | Only this operation key or idempotency key (repeat) |
| `--mode <str>` | `local`, `auto`, `remote-dry-run` or `remote-live` (default: `auto`) |
| `--project <path>` | Repository root (default: `.`) |
| `--json` | Machine-readable output |

Exit: 0; **1** when an operation is still ambiguous.

The report (schema `ananke.lifecycle.reconcile/1`) lists each operation with its state before and after, the pull
request id when one was found, and a detail line.

<!-- STAGE2: real output for a lost acknowledgement reconciled to one PR, and for a remote with no lookup
(ambiguous, exit 1). -->

## What changed in 0.3.47

<!-- STAGE2: the `ananke lifecycle pr-create` behaviour change, before and after, exactly as in CHANGELOG `### Fixed`:
a failed result is no longer replayed under its key, intent is written before the remote call, and a replay now
returns the PR id. -->

Live lookups exist for the local remote only in this release. Without a lookup, an operation whose outcome is
unknown stays `ambiguous` rather than being created again.

<!-- STAGE2: confirm the supported remotes against WP-C's `remote_for` and say which modes can look up. -->
