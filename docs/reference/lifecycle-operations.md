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

![A lost acknowledgement ends in one pull request](../assets/figures/lost-ack-one-pr.svg)

*The remote creates PR-1 but its answer is lost, so the journal stays `attempted`. The retry looks the pull request
up instead of creating it again, and the operation ends `confirmed` with one pull request.*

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
| `remote` | The remote that sent it: `local`, `bitbucket`, `jira` or `custom` (a remote passed in code); `null` for operations journalled before this field existed |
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

The examples on this page use a remote passed in code that creates the pull request and then raises
`TimeoutError`, so the answer never arrives. The remote offers no lookup. The script is synthetic, and so is every
name in it. `[exit N]` lines show each command's exit status.

```python
"""Synthetic: a remote that commits the PR, then loses the acknowledgement, and has no lookup."""
from pathlib import Path

from ananke.plexus.lifecycle.operations import LocalScmRemote
from ananke.plexus.lifecycle.scm import create_pr


class LostAck:
    can_lookup = False

    def __init__(self, root: Path) -> None:
        self.local = LocalScmRemote(root)

    def find_pr(self, branch: str):
        raise NotImplementedError

    def create_pr(self, title: str, branch: str):
        self.local.create_pr(title, branch)  # the remote commits ...
        raise TimeoutError("acknowledgement lost")  # ... and the answer never arrives


print(create_pr(Path("."), "Fix G-17", "feature/g-17", "g17", remote=LostAck(Path("."))))
```

```text
$ python lost_ack.py
{'title': 'Fix G-17', 'branch': 'feature/g-17', 'error': 'TimeoutError: acknowledgement lost', 'status': 'outcome_unknown', 'operation_key': '092ad25b41bb136257418417551b39cb8755d2a71dbf67ca2e39ad02d7b9d6ad', 'operation_state': 'ambiguous', 'mode': 'custom', 'mode_reason': 'explicit-remote'}
[exit 0]
```

The journal now holds one `ambiguous` operation:

```text
$ ananke lifecycle operations
✓ 1 operation(s)
┏━━━━━━━━━━━━━━┳━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━┓
┃ Field        ┃ Value                             ┃
┡━━━━━━━━━━━━━━╇━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━┩
│ 092ad25b41bb │ create_pr feature/g-17: ambiguous │
└──────────────┴───────────────────────────────────┘
[exit 0]
```

After it is resolved (below), `--json` shows the full entry:

```text
$ ananke lifecycle operations --json
[
  {
    "operation_key": "092ad25b41bb136257418417551b39cb8755d2a71dbf67ca2e39ad02d7b9d6ad",
    "fallback_key": "g17",
    "project": "ananke-project",
    "requirement": "",
    "plan_digest": "",
    "action": "create_pr",
    "target": "feature/g-17",
    "state": "confirmed",
    "attempts": 1,
    "receipt": {
      "pr_id": "PR-1",
      "resolved_at": "2026-12-14T03:55:39.291108+00:00",
      "resolved_by": "operator"
    },
    "error": null,
    "remote": "custom",
    "created_at": "2026-12-14T03:55:37.685765Z",
    "updated_at": "2026-12-14T03:55:39.291506Z"
  }
]
[exit 0]
```

A bad `--state` is a usage error:

```text
$ ananke lifecycle operations --state bogus
error: --state must be one of intended, attempted, confirmed, failed, ambiguous (USAGE)
[exit 2]
```

## ananke lifecycle reconcile

```text
ananke lifecycle reconcile [OPTIONS]
```

Resolve connector operations left attempted or ambiguous by looking the result up at the remote before anything is
created again.

| Option | Description |
| --- | --- |
| `--key <str>` | Only this operation key or idempotency key (repeat) |
| `--mode <str>` | Look every operation up in this remote: `local`, `auto`, `remote-dry-run` or `remote-live`. Default: the remote that sent each operation |
| `--resolve <str>` | `KEY=PR_ID`: a person confirms an ambiguous operation with the pull request it created (repeat) |
| `--not-created <str>` | `KEY`: a person states an ambiguous operation was not created; the next submit sends it again (repeat) |
| `--project <path>` | Repository root (default: `.`) |
| `--json` | Machine-readable output |

Exit: 0; **1** when an operation is still ambiguous; 2 on a usage error or an invalid key.

A key can be an operation key, an idempotency key, or a unique prefix of 8 or more characters; the listing shows 12.

Without `--mode`, each operation is looked up in the remote that sent it:

| Remote | Lookup |
| --- | --- |
| `local` | yes: the local pull-request registry `.ananke/state/local-scm.json` |
| `bitbucket`, `jira`, `custom` | none in this release |
| `null` (journalled before 0.3.47's `remote` field) | the remote `--mode` selects, else the default |

With `--mode`, `local` gives the local remote and `remote-live` the Bitbucket remote, which has no lookup in this
release. `remote-dry-run` makes no remote effect, so it has nothing to look up. `auto` resolves to one of these as
the connector commands do (local without credentials).

What a lookup does:

- **It finds the pull request.** The operation becomes `confirmed` with that `pr_id`.
- **It finds nothing.** The operation becomes `failed`, so the next `pr-create` creates it.
- **No lookup exists.** The operation stays `ambiguous` and the command exits 1.

Issue transitions are left `attempted`: moving an issue to a named state is safe to repeat.

The report (schema `ananke.lifecycle.reconcile/1`) lists each operation with its state before and after, the pull
request id when one was found, and a detail line.

**A remote with no lookup.** For the operation above, the sending remote (`custom`) cannot look anything up:

```text
$ ananke lifecycle reconcile
✗ 1 operation(s) reconciled
┏━━━━━━━━━━━━━━┳━━━━━━━━━━━━━━━━━━━━━━━━┓
┃ Field        ┃ Value                  ┃
┡━━━━━━━━━━━━━━╇━━━━━━━━━━━━━━━━━━━━━━━━┩
│ 092ad25b41bb │ ambiguous -> ambiguous │
└──────────────┴────────────────────────┘
[exit 1]
```

```text
$ ananke lifecycle reconcile --json
{
  "schema": "ananke.lifecycle.reconcile/1",
  "items": [
    {
      "operation_key": "092ad25b41bb136257418417551b39cb8755d2a71dbf67ca2e39ad02d7b9d6ad",
      "before": "ambiguous",
      "after": "ambiguous",
      "pr_id": null,
      "detail": "no remote lookup is available: check the remote for a PR from feature/g-17 and record it, or retry once it is known not to exist"
    }
  ]
}
[exit 1]
```

**A lost acknowledgement reconciled to one pull request.** In this run the remote committed the pull request to the
local registry before the answer was lost. Reconciling against the local remote finds it, and nothing is created
again (INT-ADLC-AC01):

```text
$ ananke lifecycle reconcile --mode local
✓ 1 operation(s) reconciled
┏━━━━━━━━━━━━━━┳━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━┓
┃ Field        ┃ Value                         ┃
┡━━━━━━━━━━━━━━╇━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━┩
│ 092ad25b41bb │ ambiguous -> confirmed (PR-1) │
└──────────────┴───────────────────────────────┘
[exit 0]
```

## Resolving an ambiguous operation by hand

When no remote can look the operation up, a person can. First **check the remote**: look for a pull request from
the operation's branch (`feature/g-17` here). Then record what you found.

**It exists.** Confirm it with its id. The receipt records that a person resolved it:

```text
$ ananke lifecycle reconcile --resolve 092ad25b41bb=PR-1
✓ 1 operation(s) reconciled
┏━━━━━━━━━━━━━━┳━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━┓
┃ Field        ┃ Value                         ┃
┡━━━━━━━━━━━━━━╇━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━┩
│ 092ad25b41bb │ ambiguous -> confirmed (PR-1) │
└──────────────┴───────────────────────────────┘
[exit 0]
```

The operation is now `confirmed` (the journal entry is shown above). The next `pr-create` for the same work replays
it instead of creating a second one:

```text
$ ananke lifecycle pr-create --title "Fix G-17" --branch feature/g-17 --idempotency-key g17 --mode local
✓ PR lifecycle processed.
┏━━━━━━━━━━━━━━━━━┳━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━┓
┃ Field           ┃ Value                                                            ┃
┡━━━━━━━━━━━━━━━━━╇━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━┩
│ title           │ Fix G-17                                                         │
│ branch          │ feature/g-17                                                     │
│ pr_id           │ PR-1                                                             │
│ resolved_at     │ 2026-12-14T03:55:39.291108+00:00                                 │
│ resolved_by     │ operator                                                         │
│ status          │ idempotent_replay                                                │
│ operation_key   │ 092ad25b41bb136257418417551b39cb8755d2a71dbf67ca2e39ad02d7b9d6ad │
│ operation_state │ confirmed                                                        │
│ mode            │ local                                                            │
│ mode_reason     │ explicit                                                         │
└─────────────────┴──────────────────────────────────────────────────────────────────┘
[exit 0]
```

Resolving it again is refused, because only an `ambiguous` operation can be resolved:

```text
$ ananke lifecycle reconcile --resolve 092ad25b41bb=PR-1
error: operation 092ad25b41bb is confirmed, not ambiguous: nothing to resolve (INVALID_INPUT)
[exit 2]
```

**It does not exist.** State that it was not created. The operation becomes `failed`, and the next submit sends it
again:

```text
$ ananke lifecycle reconcile --not-created g17
✓ 1 operation(s) reconciled
┏━━━━━━━━━━━━━━┳━━━━━━━━━━━━━━━━━━━━━┓
┃ Field        ┃ Value               ┃
┡━━━━━━━━━━━━━━╇━━━━━━━━━━━━━━━━━━━━━┩
│ 092ad25b41bb │ ambiguous -> failed │
└──────────────┴─────────────────────┘
[exit 0]
```

```text
$ ananke lifecycle pr-create --title "Fix G-17" --branch feature/g-17 --idempotency-key g17 --mode local
✓ PR lifecycle processed.
┏━━━━━━━━━━━━━━━━━┳━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━┓
┃ Field           ┃ Value                                                            ┃
┡━━━━━━━━━━━━━━━━━╇━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━┩
│ title           │ Fix G-17                                                         │
│ branch          │ feature/g-17                                                     │
│ status          │ created                                                          │
│ pr_id           │ PR-2                                                             │
│ operation_key   │ 092ad25b41bb136257418417551b39cb8755d2a71dbf67ca2e39ad02d7b9d6ad │
│ operation_state │ confirmed                                                        │
│ mode            │ local                                                            │
│ mode_reason     │ explicit                                                         │
└─────────────────┴──────────────────────────────────────────────────────────────────┘
[exit 0]
```

`--not-created` trusts you. In this run the remote **had** in fact created `PR-1` before the answer was lost, so
the retry opened a second pull request, `PR-2`. Use `--not-created` only after checking the remote and finding
nothing there.

Every key is checked before anything is written. These are refused with exit 2:

- an unknown key;
- a prefix that matches more than one operation;
- an operation that is not `ambiguous`;
- a key named twice;
- an empty PR id;
- a malformed `--resolve`;
- `--resolve` or `--not-created` combined with `--key` or `--mode`.

```text
$ ananke lifecycle reconcile --not-created unknown-key
error: no operation matches unknown-key (INVALID_INPUT)
[exit 2]
$ ananke lifecycle reconcile --resolve g17
error: --resolve takes KEY=PR_ID, got 'g17' (USAGE)
[exit 2]
```

## What changed in 0.3.47

`ananke lifecycle pr-create` and `issue-transition` now go through the journal. Each run below starts in an empty
folder, first with 0.3.46 and then with 0.3.47.

**A failed result is no longer replayed.** A live create without credentials fails with `missing_credentials`. With
0.3.46 the failure was stored under the key, so the retry answered `idempotent_replay` without calling the remote,
even after credentials were added:

```text
$ ananke lifecycle pr-create --title "Fix G-17" --branch feature/g-17 --idempotency-key g17 --mode remote-live
✓ PR lifecycle processed.
┏━━━━━━━━┳━━━━━━━━━━━━━━━━━━━┓
┃ Field  ┃ Value             ┃
┡━━━━━━━━╇━━━━━━━━━━━━━━━━━━━┩
│ status │ idempotent_replay │
│ title  │ Fix G-17          │
│ branch │ feature/g-17      │
└────────┴───────────────────┘
[exit 0]
```

With 0.3.47 the failure is journalled as `failed`, and the retry calls the remote again (here, still without
credentials):

```text
$ ananke lifecycle pr-create --title "Fix G-17" --branch feature/g-17 --idempotency-key g17 --mode remote-live
✓ PR lifecycle processed.
┏━━━━━━━━━━━━━━━━━┳━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━┓
┃ Field           ┃ Value                                                                          ┃
┡━━━━━━━━━━━━━━━━━╇━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━┩
│ title           │ Fix G-17                                                                       │
│ branch          │ feature/g-17                                                                   │
│ status          │ missing_credentials                                                            │
│ service         │ bitbucket                                                                      │
│ missing         │ ANANKE_BITBUCKET_WORKSPACE,ANANKE_BITBUCKET_REPO_SLUG,ANANKE_BITBUCKET_BEARER… │
│ operation_key   │ 092ad25b41bb136257418417551b39cb8755d2a71dbf67ca2e39ad02d7b9d6ad               │
│ operation_state │ failed                                                                         │
│ mode            │ remote-live                                                                    │
│ mode_reason     │ explicit                                                                       │
└─────────────────┴────────────────────────────────────────────────────────────────────────────────┘
[exit 0]
```

**The same work under another idempotency key is the same operation.** Two `pr-create` runs for the same branch,
with keys `g17-first` and then `g17-second`. With 0.3.46 the second run opened a second pull request:

```text
$ ananke lifecycle pr-create --title "Fix G-17" --branch feature/g-17 --idempotency-key g17-second --mode local
✓ PR lifecycle processed.
┏━━━━━━━━━━━━━┳━━━━━━━━━━━━━━┓
┃ Field       ┃ Value        ┃
┡━━━━━━━━━━━━━╇━━━━━━━━━━━━━━┩
│ status      │ created      │
│ pr_id       │ PR-2         │
│ title       │ Fix G-17     │
│ branch      │ feature/g-17 │
│ mode        │ local        │
│ mode_reason │ explicit     │
└─────────────┴──────────────┘
[exit 0]
```

With 0.3.47 the operation key is derived from what the operation does, so the second run replays the first. The
replay now includes the `pr_id`, the `operation_key` and the `operation_state`:

```text
$ ananke lifecycle pr-create --title "Fix G-17" --branch feature/g-17 --idempotency-key g17-second --mode local
✓ PR lifecycle processed.
┏━━━━━━━━━━━━━━━━━┳━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━┓
┃ Field           ┃ Value                                                            ┃
┡━━━━━━━━━━━━━━━━━╇━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━┩
│ title           │ Fix G-17                                                         │
│ branch          │ feature/g-17                                                     │
│ pr_id           │ PR-1                                                             │
│ status          │ idempotent_replay                                                │
│ operation_key   │ 092ad25b41bb136257418417551b39cb8755d2a71dbf67ca2e39ad02d7b9d6ad │
│ operation_state │ confirmed                                                        │
│ mode            │ local                                                            │
│ mode_reason     │ explicit                                                         │
└─────────────────┴──────────────────────────────────────────────────────────────────┘
[exit 0]
```

The other changes:

| | Before (0.3.46) | After (0.3.47) |
| --- | --- | --- |
| Before the remote call | nothing written | the journal says `intended`, then `attempted` |
| Lost acknowledgement | nothing stored, so a retry created a second pull request | with a lookup (local remote), the retry looks first and replays what it finds; without one (Bitbucket), the operation becomes `ambiguous` and is never created on a guess |
| A create POST after a timeout or 5xx | re-sent up to twice inside one call | sent once; the unknown outcome reaches the journal |
| Exit status of `pr-create` / `issue-transition` | always 0 | 1 when the outcome is unknown (`outcome_unknown`) or the create is `ambiguous` |
| `--requirement`, `--plan-digest` | – | new options that feed the derived operation key |
| Bitbucket pull-request id | dropped | kept as `pr_id` |
| Store writes | `lifecycle.json` written in place, no lock | the journal is written atomically under a lock; a per-operation lock covers the whole submit; `lifecycle.json` writes are atomic too |
| `remote-dry-run` | replayed under the key | not journalled: there is no remote effect to deduplicate |
| MCP tools `ananke.lifecycle.create_pr` / `transition_issue` | raised `AttributeError` | create or transition through the journal |

**Upgrading.** A success recorded in `lifecycle.json` under the same idempotency key is replayed once and imported
into the journal. A failure recorded there is retried.

Live lookups exist for the local remote only in this release. Without a lookup, an operation whose outcome is
unknown stays `ambiguous` rather than being created again.

## A lost acknowledgement, from Python

This example opens a pull request against a local remote that loses its answer, then reconciles and retries
([`examples/tensegrity/reconcile_lost_ack.py`](https://github.com/Neo-Pragnya/Ananke-Plexus/blob/main/examples/tensegrity/reconcile_lost_ack.py)):

<!-- example: tensegrity/reconcile_lost_ack.py -->
```python
"""A pull request whose acknowledgement is lost still ends as one pull request.

Plexus writes each connector operation to a journal (.ananke/state/operations.json) before it calls the remote.
Here a synthetic remote commits the pull request and then loses its answer: Plexus reports outcome_unknown and keeps
the operation "attempted". reconcile looks the branch up instead of creating it again and confirms the pull
request; a later retry replays it. Needs neither samya nor dhrithi.

    pip install ananke-plexus
    python reconcile_lost_ack.py
"""

import tempfile
from pathlib import Path

from ananke.plexus.lifecycle.operations import OperationJournal, reconcile
from ananke.plexus.lifecycle.scm import create_pr


class LostAnswerRemote:
    """A remote with a lookup. Its first create commits the pull request, then the answer never arrives."""

    can_lookup = True

    def __init__(self) -> None:
        self.prs: list[dict] = []
        self.creates = 0

    def find_pr(self, branch: str) -> dict | None:
        return next((dict(pr) for pr in self.prs if pr["branch"] == branch), None)

    def create_pr(self, title: str, branch: str) -> dict:
        self.creates += 1
        pr = {"pr_id": f"PR-{len(self.prs) + 1}", "title": title, "branch": branch}
        self.prs.append(pr)
        if self.creates == 1:
            raise TimeoutError("acknowledgement lost after the remote committed")
        return {"status": "created", **pr}


remote = LostAnswerRemote()
with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp)
    first = create_pr(root, "Fix G-17", "feature/g-17", "g17", remote=remote)
    (op,) = OperationJournal(root).all()
    print(f"create_pr: {first['status']} ({first['error']})")
    print(
        f"journal:   {op.operation_key[:12]} {op.action} {op.target}: {op.state}, attempts {op.attempts}"
    )

    report = reconcile(root, remote=remote)
    for item in report.items:
        print(f"reconcile: {item.before} -> {item.after} ({item.pr_id})")

    again = create_pr(root, "Fix G-17", "feature/g-17", "g17", remote=remote)
    print(
        f"retry:     {again['status']}, pr_id {again['pr_id']}, operation_state {again['operation_state']}"
    )

print(f"pull requests on the remote: {len(remote.prs)}; create calls: {remote.creates}")
```

It prints:

<!-- expected: tensegrity/reconcile_lost_ack.py -->
```text
create_pr: outcome_unknown (TimeoutError: acknowledgement lost after the remote committed)
journal:   092ad25b41bb create_pr feature/g-17: attempted, attempts 1
reconcile: attempted -> confirmed (PR-1)
retry:     idempotent_replay, pr_id PR-1, operation_state confirmed
pull requests on the remote: 1; create calls: 1
```
