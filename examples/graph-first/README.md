# Graph-first examples

Runnable examples for the 0.4.0 graph-first features. Each script builds everything it needs inside the folder it
runs in: a scratch git repository (`repo/`) made from the synthetic project in `project/` (a copy of
`tests/fixtures/graph_first/project/`), and a scratch `HOME`, so no user-level file is read or written.

| script | shows |
| --- | --- |
| `questions.sh` | `context literal`, `constant --candidates`, `table`, `config`, `tests`, seeded `ask`, and the eval gate on `eval.json` |
| `cache.sh` | the shared cache: a second worktree parses nothing, an edit parses one file; `cache status` and `prune` |
| `parallel.sh` | `work plan`, `claim`, `list`, `check --staged`, the claim-check git hook, `handover`, `release` |
| `guard.sh` | what `ananke-guard` decides for a Claude Code session: the read rule, code-name searches, a miss, an edit outside the claim, the usage report |
| `first-use.sh` | a new worktree of a switched-on repository before its graph is built (whole read refused, a bare-name search asked once), and a held file refused to a worktree without a task by the guard, `work check` and the git hook |
| `enforce.sh` | `context enable --enforce` for Claude Code, then `disable` leaving nothing behind |
| `switch-on.sh` | `context enable` with the guard already in the user-level settings: no second hook, `context status --guard`, and a bare-name alternation search refused |

Run one from a copy of this folder, with `ananke` on `PATH`:

```bash
cp -R examples/graph-first /path/to/scratch/graph-first && cd /path/to/scratch/graph-first
sh questions.sh
```

The docs quote each script and its output, and `make examples-check` runs them again in a fresh copy of this folder
and fails on any difference (see `docs/guides/parallel-agents.md`, `docs/guides/saving-tokens.md` and
`docs/guides/code-graph.md`). A claim's lease end is a clock time, so the scripts print it as `HH:MM`.
