---
title: Parallel agents
description: Run several coding agents on one repository without them colliding, and make graph-first reading the way they work. Plan tasks into waves, claim files per task, let git hooks refuse changes outside a claim, let a hook in each assistant refuse wasteful reads, record what the graph could not answer, and measure it.
---

# Parallel agents

When several coding agents work on one repository at once, two things go wrong. They change the same files on
different branches, so merging costs more than the work. And they read whole files and search text for names the
code graph already knows, so they spend tokens Ananke could have saved, because using the graph was only advice.

Ananke 0.4.0 adds one way of working for both:

1. **Plan**: predict the files each task will touch and group the tasks into waves that can run side by side.
2. **Claim**: each task claims its files on a board every worktree can see, all or nothing.
3. **Check**: git hooks refuse a commit or push that changes a file outside the worktree's claim.
4. **Guard**: a hook in each assistant refuses a whole read of a big file before its outline, and a text search for
   a name the graph knows, and names the command to run instead. Nothing is ever locked: recording a miss unlocks it.
5. **Measure**: a usage report per session and agent, and a log of misses that becomes the graph's test set.

Everything here runs offline, needs no account, and writes only `.ananke/` in each worktree and `ananke/` in the
repository's shared git folder. The exact rules are in the [reference](../reference/graph-first.md).

## 1. Plan the tasks

Write the tasks as JSON or YAML. A seed is a file or a symbol the task starts from; `edits` (files you know it
changes) and `shared` (files several tasks may touch, such as a changelog) are optional.

<!-- example: graph-first/tasks.json -->
```json
{"tasks": [
  {"id": "T1", "title": "Refuse negative quantities when moving stock", "seeds": ["larder/store.py"]},
  {"id": "T2", "title": "Half-price markdown for bakery on the last two days", "seeds": ["apply_markdown"]}
]}
```

`ananke work plan tasks.json` scores every file for each task from the code graph (what the seed depends on and
what depends on it) and from co-change history (files that changed together in past commits), keeps the best
eight as the task's **likely edits**, and puts two tasks whose likely edits overlap into different **waves**.
`--write` stores the plan on the board. Every plan says what it is: a likelihood. Measured on the last 30
multi-file commits of Ananke's own repository, the planner's eight files had precision 0.153 at recall 0.37; on the
private repositories used for measurement it reached precision 0.10–0.16 at recall 0.15–0.29, short of its target
(precision 0.15 at recall 0.30). Claims and the checks below, not the plan, keep edits apart.

How much history counts is `w_hist`. Measure your repository's best weight once and the planner uses it:

```bash
ananke graph whatif --backtest 30 --json -o .ananke/context/backtest.json
```

On a young repository with a short history, co-change says every file changes with every other; plan from the
graph alone with `--w-hist 0`, as the example below does.

## 2. Claim, check, hand over

Each task claims the files it will change, bound to its worktree. A claim is all or nothing: if any file is held by
another live task, nothing is claimed. A claim lasts four hours (`--lease`) and is renewed while the guard sees
activity in that worktree. A worktree holds one live task.

The whole flow, run on the synthetic project in a scratch repository with three worktrees (the script is
[`examples/graph-first/parallel.sh`](https://github.com/Neo-Pragnya/Ananke-Plexus/blob/main/examples/graph-first/parallel.sh);
`run` prints the command, then its output, then any non-zero exit status):

<!-- example: graph-first/parallel.sh -->
```sh
# Two tasks in two worktrees of one repository: plan, claim, check, the git hook, hand over, release.
. ./lib.sh
make_repo
cd repo
cp ../tasks.json .
git add tasks.json && git commit -q -m "the tasks"
# The history here is two commits long, so co-change says little: plan from the graph alone.
run ananke work plan tasks.json --w-hist 0
git worktree add -q ../t2 -b t2
git worktree add -q ../t3 -b t3
run ananke work claim T1 --files larder/store.py --files larder/errors.py
run ananke work claim T2 --files larder/pricing.py --files larder/errors.py --worktree ../t2
run ananke work claim T2 --files larder/pricing.py --files tests/test_pricing.py --worktree ../t2
run ananke work list
echo "# a change outside the claim" >> larder/kinds.py
echo "# a change to a file T2 holds" >> larder/pricing.py
git add larder/kinds.py larder/pricing.py
run ananke work check --staged
run ananke context enable --client claude-code --git-hooks --local
run git commit -q -m "too much"
git restore --staged larder/pricing.py
git checkout -q larder/pricing.py
run ananke work claim T1 --add larder/kinds.py
run git commit -q -m "inside the claim"
run ananke work handover T2 --to ../t3
run ananke work release T2
run ananke work list
run ananke context disable
```

<!-- console: graph-first -->
````console
$ sh parallel.sh
+ ananke work plan tasks.json --w-hist 0
wave 1: T1
wave 2: T2
T1  likely edits: larder/store.py, larder/handlers.py, larder/errors.py, larder/kinds.py  (watch 1)
T2  likely edits: larder/pricing.py, larder/kinds.py, tests/test_pricing.py
conflict T1 ~ T2: larder/kinds.py
chain: T1 -> T2
note: predicted files are likely, not certain: claims and `ananke work check` (the git hooks) keep edits disjoint, not this plan
note: predicted from graph ties and co-change history; co-change history weight 0 (given)
+ ananke work claim T1 --files larder/store.py --files larder/errors.py
claimed 2 files for T1 (worktree <tmp>/work/repo, until HH:MM): larder/errors.py, larder/store.py
+ ananke work claim T2 --files larder/pricing.py --files larder/errors.py --worktree ../t2
larder/errors.py is claimed by T1 (worktree <tmp>/work/repo, until HH:MM)
[exit 1]
+ ananke work claim T2 --files larder/pricing.py --files tests/test_pricing.py --worktree ../t2
claimed 2 files for T2 (worktree <tmp>/work/t2, until HH:MM): larder/pricing.py, tests/test_pricing.py
+ ananke work list
T1  claimed  <tmp>/work/repo
  larder/errors.py  until HH:MM
  larder/store.py  until HH:MM
T2  claimed  <tmp>/work/t2
  larder/pricing.py  until HH:MM
  tests/test_pricing.py  until HH:MM
+ ananke work check --staged
ananke: these staged files are outside T1's claim: larder/kinds.py (free), larder/pricing.py (held by T2). Claim them (ananke work claim T1 --add larder/kinds.py) or unstage them.
[exit 1]
+ ananke context enable --client claude-code --git-hooks --local
{
 "clients": [
  "claude-code"
 ],
 "changes": [
  "CLAUDE.local.md: add a short block on reading this repository (claude-code)",
  "git hooks: pre-commit: claim check installed",
  "git hooks: pre-push: claim check installed"
 ],
 "skipped": [],
 "local": true,
 "dry_run": false,
 "enabled": true,
 "hooks": false,
 "tool_server": false,
 "user": false,
 "notes": []
}
+ git commit -q -m 'too much'
ananke: these staged files are outside T1's claim: larder/kinds.py (free), larder/pricing.py (held by T2). Claim them (ananke work claim T1 --add larder/kinds.py) or unstage them.
[exit 1]
+ ananke work claim T1 --add larder/kinds.py
claimed 1 file for T1 (worktree <tmp>/work/repo, until HH:MM): larder/kinds.py
+ git commit -q -m 'inside the claim'
+ ananke work handover T2 --to ../t3
T2 and its 2 claim(s) now belong to worktree <tmp>/work/t3
+ ananke work release T2
released 2 claim(s) of T2
+ ananke work list
T1  claimed  <tmp>/work/repo
  larder/errors.py  until HH:MM
  larder/kinds.py  until HH:MM
  larder/store.py  until HH:MM
T2  released  <tmp>/work/t3
+ ananke context disable
{
 "changes": [
  "CLAUDE.local.md: put back as it was before enable",
  ".git/info/exclude: removed our lines",
  "git hooks: pre-commit: claim check removed",
  "git hooks: pre-push: claim check removed",
  "git hooks: claim check flag removed"
 ],
 "enabled": false
}
````

What happened:

- T2's first claim asked for `larder/errors.py`, which T1 holds, so nothing was claimed (exit 1).
- `work check --staged` compared the staged files with T1's claim: one file is free (claim it with `--add`), one is
  held by T2 (hand it over or leave it). `--base main` checks a whole branch instead; with neither flag it checks
  every uncommitted change.
- `enable --git-hooks` installed the same check as `pre-commit` and `pre-push` hooks, in the folder git really reads
  hooks from (also from a linked worktree), chained after any hook that was already there. The first commit was
  refused; after the claim it went through.
- `handover` moved T2 and its claims to another worktree in one step; `release` freed them.

The check **fails open** on its own errors (a broken board, no upstream, `ananke` missing from `PATH`: it says so on
stderr and lets the commit through) and **fails closed** only on a real finding. `git commit --no-verify` still
works; run `ananke work check --base main` before merging as the backstop.

A file with a live claim belongs to its holder: a worktree with no task of its own may not edit, commit or push a
file another task holds either, and is told how to claim its own files or ask for a handover. Every file no live
claim holds stays free for it, so a person committing in a repository that uses no claims is never blocked. An
expired lease is not a claim. If the board is there but cannot be read, `work check` stops with `BOARD_UNREADABLE`
(exit 2) rather than calling the files free; the git hooks let the commit through and say so. The example in
[First use](#first-use-a-new-worktree-and-a-held-file) shows a held file refused to a worktree without a task.

## 3. Make graph-first reading mandatory

`ananke context enable --enforce` sets a project up so that an assistant reads code through the graph:

| flag | adds |
| --- | --- |
| `--hooks` | `ananke-guard` before reads, searches and edits, in each assistant that offers hooks |
| `--tool-server` | an `ananke` tool-server entry, so the graph's commands are tools too |
| `--git-hooks` | the claim checks of section 2 |
| `--enforce` | all three, and instructions that name the read rule and the miss command |

Try it with `--dry-run` first, add `--local` to keep it out of commits (each file is listed in `.git/info/exclude`),
and name the assistants with `--client`. For Claude Code:

<!-- example: graph-first/enforce.sh -->
```sh
# Make graph-first reading the way of working for Claude Code in a project, then take it all out again.
. ./lib.sh
make_repo
cd repo
run ananke context enable --client claude-code --enforce --dry-run
run ananke context enable --client claude-code --enforce
git status --short
sed -n '1,4p' .claude/settings.json
run ananke context disable
git status --short
echo "files left by enable: $(git status --short | wc -l | tr -d ' ')"
```

<!-- console: graph-first -->
````console
$ sh enforce.sh
+ ananke context enable --client claude-code --enforce --dry-run
{
 "clients": [
  "claude-code"
 ],
 "changes": [
  "CLAUDE.md: add a short block on reading this repository (claude-code)",
  "CLAUDE.md: name the read rule and the miss command (claude-code)",
  ".claude/settings.json: run ananke-guard before reads, searches and edits (claude-code)",
  ".mcp.json: add the ananke tool server (claude-code)",
  "git hooks: pre-commit: claim check installed",
  "git hooks: pre-push: claim check installed"
 ],
 "skipped": [],
 "local": false,
 "dry_run": true,
 "enabled": true,
 "hooks": true,
 "tool_server": true,
 "user": false,
 "notes": [
  "start new sessions to pick this up"
 ]
}
+ ananke context enable --client claude-code --enforce
{
 "clients": [
  "claude-code"
 ],
 "changes": [
  "CLAUDE.md: add a short block on reading this repository (claude-code)",
  "CLAUDE.md: name the read rule and the miss command (claude-code)",
  ".claude/settings.json: run ananke-guard before reads, searches and edits (claude-code)",
  ".mcp.json: add the ananke tool server (claude-code)",
  "git hooks: pre-commit: claim check installed",
  "git hooks: pre-push: claim check installed"
 ],
 "skipped": [],
 "local": false,
 "dry_run": false,
 "enabled": true,
 "hooks": true,
 "tool_server": true,
 "user": false,
 "notes": [
  "start new sessions to pick this up"
 ]
}
?? .claude/
?? .mcp.json
?? CLAUDE.md
{
  "hooks": {
    "PreToolUse": [
      {
+ ananke context disable
{
 "changes": [
  "CLAUDE.md: put back as it was before enable",
  ".claude/settings.json: put back as it was before enable",
  ".mcp.json: put back as it was before enable",
  "git hooks: pre-commit: claim check removed",
  "git hooks: pre-push: claim check removed",
  "git hooks: claim check flag removed"
 ],
 "enabled": false
}
files left by enable: 0
````

Hooks are read when a session starts, so start new sessions afterwards. For a team, commit the files `enable` wrote
(without `--local`); everyone then needs Ananke installed, since the hook runs `ananke-guard`.

### What is refused, and what is not

| The agent does | The guard |
| --- | --- |
| reads a whole source file over 200 lines (Read tool, `cat`, `less`, `bat`) before its outline in this session | refuses: run `ananke context outline P` first, then read a line range |
| reads with a line range (`offset`/`limit`, `sed -n a,bp`, `head -n N`) | allows, unless a shell range is wider than the limit (then it counts as a whole read) or the lines lie inside one definition the graph knows: then `ananke context symbol NAME` first, and for lines past the 400 an answer shows, the `--from LINE` slice the refusal names (`range_reads` in the settings) |
| a text diff (`git diff`, `git show`) of more than 200 changed lines of Python | refuses until `ananke context changed` was asked for the same two commits; `--stat`, `--name-only`, small diffs and documents are allowed |
| reads and searches in a folder `ananke context export` wrote | as in the repository, naming the command with `--rev` |
| searches for a name the graph knows (Grep, `grep`, `rg`, `git grep`; also `a\|b`, several `-e`, `def name`, `name(`, `self.name`) | refuses: run `callers NAME` or `symbol NAME`, or `constant NAME` for an upper-case constant |
| searches for plain text or a quoted phrase | allows, always |
| edits a file outside its task's claim | refuses: claim it with `--add`, or ask for it to be handed over |
| runs any `ananke context` command | allows, counts it, and marks an outlined file |
| records a miss | allows, and unlocks that read or search for this session |

Every refusal names the next command. The limit of 200 lines and the files it applies to are settings
(`read_limit`, `source_suffixes`, `exempt` in `.ananke/config.toml` `[context]` or `pyproject.toml`
`[tool.ananke.context]`). `enforce = "advise"` never refuses but counts and shows the suggestion, which suits a
first week of collecting misses; `enforce = "off"` turns the guard off without removing it.

The guard is a small program that imports only the standard library: on a copy of Ananke's repository, 1,000
replayed events took 57 ms at the median and 71 ms at the 95th percentile from process start to exit, and none of
them refused a plain-text search (measured before the rules for ranges inside one definition and for text diffs). If anything inside it fails, it allows the action and counts the
failure. It also allows when its own work passes 120 ms of CPU time or 1.5 s of wall time; a time-out is counted
apart (`context usage`, `status --guard`). The budget is CPU time, not wall time, so a machine busy with many
agents does not turn refusals into allows: waiting for a core is not the guard's work.

The guard acts only in a worktree where Ananke is **switched on**: its graph was built there, the settings name
`enforce`, or `enable` was run (with or without flags) in any worktree of the repository. Everywhere else it allows
everything and writes nothing, so a guard installed at user level leaves other repositories alone. With the guard
already in your user-level settings, `enable --hooks` writes no second hook into the project (`--project-hooks`
forces one), and `ananke context status --guard` says whether the guard is on and which hooks run it:
[Switching on](#switching-on-with-a-user-level-guard) shows both. The rules apply from the first session in a new worktree of a switched-on
repository, before its graph is built: see [First use](#first-use-a-new-worktree-and-a-held-file).

`head -n N`, `tail -n N` and `sed -n 'A,Bp'` with more lines than the limit, `tail -n +1` and `sed -n '1,$p'` count as
whole reads. Ranges of unknown width (`tail -n +K`, `sed -n 'K,$p'`), `awk` and `bat -r` ranges, byte counts and
other programs (`python -c`, `git show`, `nl`, …) are not caught; the full table is in the
[reference](../reference/graph-first.md#31-the-guard).

Here is what it decides in a Claude Code session, fed the hook's JSON by hand (`read_limit` is lowered to 20
because the synthetic project's files are small):

<!-- example: graph-first/guard.sh -->
```sh
# What the guard decides in a Claude Code session, fed the hook's JSON by hand.
. ./lib.sh
make_repo
cd repo
mkdir -p .ananke
printf '[context]\nread_limit = 20\n' > .ananke/config.toml   # small files here: lower the limit to see the rule
export ANANKE_SESSION=s1                                        # Claude Code sets its own variable for the session
ananke context outline larder/settings.py > /dev/null           # a graph command builds the graph and names.txt
hook() {  # hook 'WHAT' TOOL INPUT: send the event Claude Code sends before a tool runs
    printf '{"session_id": "s1", "cwd": "%s", "tool_name": "%s", "tool_input": %s}' "$PWD" "$2" "$3" > ../event.json
    printf '+ ananke-guard claude-code < event.json   # %s\n' "$1"
    ananke-guard claude-code < ../event.json 2>&1
    echo "exit $?"
}
hook 'Read larder/store.py, whole' Read '{"file_path": "larder/store.py"}'
hook 'Bash: ananke context outline larder/store.py' Bash '{"command": "ananke context outline larder/store.py"}'
ananke context outline larder/store.py > /dev/null              # the command itself: it counts itself
hook 'Read larder/store.py, whole, after its outline' Read '{"file_path": "larder/store.py"}'
hook 'Bash: cat larder/events.py' Bash '{"command": "cat larder/events.py"}'
hook 'Bash: sed -n 20,27p larder/events.py' Bash '{"command": "sed -n 20,27p larder/events.py"}'
hook 'Read larder/events.py, lines 20-27' Read '{"file_path": "larder/events.py", "offset": 20, "limit": 8}'
hook 'Grep emit_low_stock' Grep '{"pattern": "emit_low_stock"}'
hook 'Grep PERISHABLE_KINDS' Grep '{"pattern": "PERISHABLE_KINDS"}'
hook 'Grep "runs low"' Grep '{"pattern": "runs low"}'
hook 'Bash: ananke context miss ... --target emit_low_stock' Bash '{"command": "ananke context miss \"which code builds the low-stock event, through the dispatch table\" --target emit_low_stock"}'
run ananke context miss "which code builds the low-stock event, through the dispatch table" --target emit_low_stock
hook 'Grep emit_low_stock, after the miss' Grep '{"pattern": "emit_low_stock"}'
run ananke work claim T1 --files larder/store.py
hook 'Edit larder/pricing.py, outside the claim' Edit '{"file_path": "larder/pricing.py", "old_string": "a", "new_string": "b"}'
hook 'Edit larder/store.py, inside the claim' Edit '{"file_path": "larder/store.py", "old_string": "a", "new_string": "b"}'
run ananke context usage
run ananke context misses
```

<!-- console: graph-first -->
````console
$ sh guard.sh
+ ananke-guard claude-code < event.json   # Read larder/store.py, whole
ananke: larder/store.py has 50 lines. Run `ananke context outline larder/store.py --project <tmp>/work/repo` first (about 58 tokens instead of 500), then read the lines you need with a range: a ranged read is allowed after the outline (lines inside one function: after `ananke context symbol NAME --project <tmp>/work/repo`).
If the outline does not help: ananke context miss "<what you need>" --target larder/store.py --project <tmp>/work/repo   — then read it.
exit 2
+ ananke-guard claude-code < event.json   # Bash: ananke context outline larder/store.py
exit 0
+ ananke-guard claude-code < event.json   # Read larder/store.py, whole, after its outline
exit 0
+ ananke-guard claude-code < event.json   # Bash: cat larder/events.py
ananke: larder/events.py has 27 lines. Run `ananke context outline larder/events.py --project <tmp>/work/repo` first (about 33 tokens instead of 223), then read the lines you need with a range: a ranged read is allowed after the outline (lines inside one function: after `ananke context symbol NAME --project <tmp>/work/repo`).
If the outline does not help: ananke context miss "<what you need>" --target larder/events.py --project <tmp>/work/repo   — then read it.
exit 2
+ ananke-guard claude-code < event.json   # Bash: sed -n 20,27p larder/events.py
exit 0
+ ananke-guard claude-code < event.json   # Read larder/events.py, lines 20-27
exit 0
+ ananke-guard claude-code < event.json   # Grep emit_low_stock
ananke: emit_low_stock is a symbol here. Run `ananke context callers emit_low_stock` (who uses it) or `ananke context symbol emit_low_stock` (its source).
If that does not answer: ananke context miss "<your question>" --target emit_low_stock   — then search.
exit 2
+ ananke-guard claude-code < event.json   # Grep PERISHABLE_KINDS
ananke: PERISHABLE_KINDS is a constant here. Run `ananke context constant PERISHABLE_KINDS` (where it is defined, its members and who uses it).
If that does not answer: ananke context miss "<your question>" --target PERISHABLE_KINDS   — then search.
exit 2
+ ananke-guard claude-code < event.json   # Grep "runs low"
exit 0
+ ananke-guard claude-code < event.json   # Bash: ananke context miss ... --target emit_low_stock
exit 0
+ ananke context miss 'which code builds the low-stock event, through the dispatch table' --target emit_low_stock
miss recorded; emit_low_stock is unlocked for this session
+ ananke-guard claude-code < event.json   # Grep emit_low_stock, after the miss
exit 0
+ ananke work claim T1 --files larder/store.py
claimed 1 file for T1 (worktree <tmp>/work/repo, until HH:MM): larder/store.py
+ ananke-guard claude-code < event.json   # Edit larder/pricing.py, outside the claim
ananke: larder/pricing.py is not in T1's claim. If it belongs to this task: ananke work claim T1 --add larder/pricing.py   — then edit.
exit 2
+ ananke-guard claude-code < event.json   # Edit larder/store.py, inside the claim
exit 0
+ ananke context usage
session s1
  graph calls 2 (outline 2; about 122 tokens)
  whole reads 3: refused 2, allowed 0, after outline 1, after miss 0
  ranged reads 2
  code-name searches 3: refused 2, after miss 1
  text searches 1
  edits 2: refused 1
  misses 1, hook failures 0, time-outs 0 (allowed)
  refusals worked around 1 (ananke context misses --unrecorded)
  graph share 0.25 (of all code reading 0.20)
total: guard calls counted 14: time-outs 0 (allowed, 0.00 % of calls), hook failures 0
misses recorded in the board: 1
+ ananke context misses
#1  which code builds the low-stock event, through the dispatch table  [emit_low_stock]
````

The outline has to go through the session (as a command the agent runs, or a tool call) for the guard to see it;
an outline run in another terminal does not count. Unlocks and outline marks are per session and per agent, so a
subagent's outline does not unlock a read for the main agent.

### Switching on with a user-level guard

Any `enable` switches the guard on for the repository: it records the enable state in the common git folder, also
when the instruction note was already there and no file changed. When the assistant already runs `ananke-guard`
from its user-level settings, `enable --hooks` writes no second hook into the project (the guard would run twice per
tool call) and says where the existing one is; `--project-hooks` writes it anyway. The user-level file is only read.
`ananke context status --guard` answers "is it on here, and why?" and changes nothing:

<!-- example: graph-first/switch-on.sh -->
```sh
# Switch the guard on in a project whose assistant already runs ananke-guard from its user-level settings.
. ./lib.sh
make_repo
cd repo
mkdir -p "$HOME/.claude"   # the scratch HOME of lib.sh: the guard hook as a user would have it
printf '{"hooks": {"PreToolUse": [{"matcher": "", "hooks": [{"type": "command", "command": "ananke-guard claude-code"}]}]}}\n' > "$HOME/.claude/settings.json"
run ananke context status --guard
run ananke context enable --client claude-code --hooks --local
run ananke context status --guard
run ananke context enable --client claude-code --hooks --local
git status --short
ananke context outline larder/settings.py > /dev/null   # build the graph, so names.txt lists the code names
hook() {  # hook 'WHAT' INPUT: send the event Claude Code sends before a Bash command runs
    printf '{"session_id": "s1", "cwd": "%s", "tool_name": "Bash", "tool_input": %s}' "$PWD" "$2" > ../event.json
    printf '+ ananke-guard claude-code < event.json   # %s\n' "$1"
    ananke-guard claude-code < ../event.json 2>&1
    echo "exit $?"
}
hook "grep -rnE 'emit_low_stock|PERISHABLE_KINDS' larder" '{"command": "grep -rnE '"'"'emit_low_stock|PERISHABLE_KINDS'"'"' larder"}'
hook "rg -n emit_low_stock -g '*.md'" '{"command": "rg -n emit_low_stock -g '"'"'*.md'"'"'"}'
```

<!-- console: graph-first -->
````console
$ sh switch-on.sh
+ ananke context status --guard
switched on: no
sources: graph no, settings no, enable state off
hook: claude-code, user level, ~/.claude/settings.json: runs ananke-guard
+ ananke context enable --client claude-code --hooks --local
{
 "clients": [
  "claude-code"
 ],
 "changes": [
  "CLAUDE.local.md: add a short block on reading this repository (claude-code)"
 ],
 "skipped": [
  "claude-code: ~/.claude/settings.json already runs ananke-guard for these tools, so no project hook was written (--project-hooks writes one anyway)"
 ],
 "local": true,
 "dry_run": false,
 "enabled": true,
 "hooks": true,
 "tool_server": false,
 "user": false,
 "notes": []
}
+ ananke context status --guard
switched on: yes (ananke context enable ran in this repository); enforce = deny
sources: graph no, settings no, enable state on
hook: claude-code, user level, ~/.claude/settings.json: runs ananke-guard
+ ananke context enable --client claude-code --hooks --local
{
 "clients": [
  "claude-code"
 ],
 "changes": [],
 "skipped": [
  "claude-code: ~/.claude/settings.json already runs ananke-guard for these tools, so no project hook was written (--project-hooks writes one anyway)"
 ],
 "local": true,
 "dry_run": false,
 "enabled": true,
 "hooks": true,
 "tool_server": false,
 "user": false,
 "notes": [
  "already switched on here: nothing changed"
 ]
}
+ ananke-guard claude-code < event.json   # grep -rnE 'emit_low_stock|PERISHABLE_KINDS' larder
ananke: emit_low_stock is a symbol here. Run `ananke context callers emit_low_stock` (who uses it) or `ananke context symbol emit_low_stock` (its source).
If that does not answer: ananke context miss "<your question>" --target emit_low_stock   — then search.
exit 2
+ ananke-guard claude-code < event.json   # rg -n emit_low_stock -g '*.md'
exit 0
````

The search `grep -rnE 'a|b'` is a bare-name search: every alternative is a name, so it is refused like `grep a`.
The second search is kept to Markdown files by its `-g '*.md'` filter, so it is allowed. The closed list of
bare-name forms is in [the reference](../reference/graph-first.md#31-the-guard).

### First use: a new worktree and a held file

A new agent worktree of a switched-on repository has no graph until a graph command runs there. A whole read is
refused with the outline message as usual; a search for a bare name is asked **once** per session and agent, with
the command that builds the graph (from the shared cache this takes about a second), and then allowed. The once is
counted in the ledger as `graph_needed`. Only the commands that build or load the graph leave the names file the
guard reads (`map`, `outline`, `symbol`, `callers`, `ask`, `tests`, `config`, …); `literal`, `constant`, `table`,
`refs`, `replace`, `insert` and `rename` do not.

<!-- example: graph-first/first-use.sh -->
```sh
# First use: a new worktree of a switched-on repository, before any graph is built there,
# and a file another task holds, edited and committed from a worktree that has no task.
. ./lib.sh
make_repo
cd repo
# enable with --git-hooks records enable state in the shared git folder: every worktree is switched on.
ananke context enable --client claude-code --git-hooks --local > /dev/null
git worktree add -q ../w2 -b w2
cd ../w2
mkdir -p .ananke
printf '[context]\nread_limit = 20\n' > .ananke/config.toml   # small files here: lower the limit to see the rule
hook() {  # hook 'WHAT' TOOL INPUT: send the event Claude Code sends before a tool runs
    printf '{"session_id": "s1", "cwd": "%s", "tool_name": "%s", "tool_input": %s}' "$PWD" "$2" "$3" > ../event.json
    printf '+ ananke-guard claude-code < event.json   # %s\n' "$1"
    ananke-guard claude-code < ../event.json > ../.hook-output 2>&1
    status=$?
    sed -E 's/until [0-9]{2}:[0-9]{2}/until HH:MM/g' ../.hook-output
    echo "exit $status"
}
echo "names.txt here: $(ls .ananke/context/names.txt 2>/dev/null || echo none)"
hook 'Read larder/store.py, whole' Read '{"file_path": "larder/store.py"}'
hook 'Bash: head -n 500 larder/store.py' Bash '{"command": "head -n 500 larder/store.py"}'
hook 'Grep emit_low_stock' Grep '{"pattern": "emit_low_stock"}'
hook 'Grep emit_low_stock, again' Grep '{"pattern": "emit_low_stock"}'
ananke context symbol emit_low_stock > /dev/null   # builds this worktree's graph from the shared cache
echo "names.txt here: $(ls .ananke/context/names.txt 2>/dev/null || echo none)"
hook 'Grep record_move, with the graph built' Grep '{"pattern": "record_move"}'
# Another task holds larder/store.py; this worktree has no task.
(cd ../repo && ananke work claim T1 --files larder/store.py > /dev/null)
hook 'Edit larder/store.py, held by T1' Edit '{"file_path": "larder/store.py", "old_string": "a", "new_string": "b"}'
hook 'Edit larder/pricing.py, free' Edit '{"file_path": "larder/pricing.py", "old_string": "a", "new_string": "b"}'
echo "# a free file" >> larder/pricing.py
git add larder/pricing.py
run ananke work check --staged
echo "# a held file" >> larder/store.py
git add larder/store.py
run ananke work check --staged
run git commit -q -m "edits a held file"
cd ../repo
run ananke context disable
```

<!-- console: graph-first -->
```console
$ sh first-use.sh
names.txt here: none
+ ananke-guard claude-code < event.json   # Read larder/store.py, whole
ananke: larder/store.py has 50 lines. Run `ananke context outline larder/store.py --project <tmp>/work/w2` first (about 58 tokens instead of 500), then read the lines you need with a range: a ranged read is allowed after the outline (lines inside one function: after `ananke context symbol NAME --project <tmp>/work/w2`).
If the outline does not help: ananke context miss "<what you need>" --target larder/store.py --project <tmp>/work/w2   — then read it.
exit 2
+ ananke-guard claude-code < event.json   # Bash: head -n 500 larder/store.py
ananke: larder/store.py has 50 lines. Run `ananke context outline larder/store.py --project <tmp>/work/w2` first (about 58 tokens instead of 500), then read the lines you need with a range: a ranged read is allowed after the outline (lines inside one function: after `ananke context symbol NAME --project <tmp>/work/w2`).
If the question is where a value comes from or where a result goes: `ananke context flow FUNCTION.PARAM` or `ananke context flow FUNCTION --returns`; which functions call X: `ananke context calls --from A,B --to X`.
If the outline does not help: ananke context miss "<what you need>" --target larder/store.py --project <tmp>/work/w2   — then read it.
exit 2
+ ananke-guard claude-code < event.json   # Grep emit_low_stock
ananke: this worktree has no code graph yet, so emit_low_stock may be a symbol. Run `ananke context symbol emit_low_stock` first: the first time it builds this worktree's graph (1-2 s if another worktree of this repository has built one, otherwise several seconds) and shows emit_low_stock's source; `ananke context callers emit_low_stock` then shows who uses it.
If it is plain text, search again (this is asked once), or: ananke context miss "<your question>" --target emit_low_stock   — then search.
exit 2
+ ananke-guard claude-code < event.json   # Grep emit_low_stock, again
exit 0
names.txt here: .ananke/context/names.txt
+ ananke-guard claude-code < event.json   # Grep record_move, with the graph built
ananke: record_move is a symbol here. Run `ananke context callers record_move` (who uses it) or `ananke context symbol record_move` (its source).
If that does not answer: ananke context miss "<your question>" --target record_move   — then search.
exit 2
+ ananke-guard claude-code < event.json   # Edit larder/store.py, held by T1
ananke: larder/store.py is claimed by T1 (worktree <tmp>/work/repo, until HH:MM). This worktree has no task. Claim your own files under a task id (ananke work claim <task-id> --files <file>), or ask for a handover (ananke work handover T1 --to <tmp>/work/w2).
exit 2
+ ananke-guard claude-code < event.json   # Edit larder/pricing.py, free
exit 0
+ ananke work check --staged
no claim for this worktree; none of the 1 staged files is claimed by another task
+ ananke work check --staged
ananke: these staged files are claimed by another task: larder/store.py (held by T1 until HH:MM). This worktree has no task. Claim your own files under a task id (ananke work claim <task-id> --files <file>), or ask for a handover (ananke work handover T1 --to <tmp>/work/w2). Or unstage them.
[exit 1]
+ git commit -q -m 'edits a held file'
ananke: these staged files are claimed by another task: larder/store.py (held by T1 until HH:MM). This worktree has no task. Claim your own files under a task id (ananke work claim <task-id> --files <file>), or ask for a handover (ananke work handover T1 --to <tmp>/work/w2). Or unstage them.
[exit 1]
+ ananke context disable
{
 "changes": [
  "CLAUDE.local.md: put back as it was before enable",
  ".git/info/exclude: removed our lines",
  "git hooks: pre-commit: claim check removed",
  "git hooks: pre-push: claim check removed",
  "git hooks: claim check flag removed"
 ],
 "enabled": false
}
```

### Assistants other than Claude Code

`enable --hooks` writes the guard into each assistant's own hook file and answers in each one's own way (the table
is in the [reference](../reference/graph-first.md#32-what-context-enable-writes-per-client)):

| `--client` | hook | how it refuses |
| --- | --- | --- |
| `claude-code` | `.claude/settings.json` (`--local`: `settings.local.json`) | exit 2 with the reason |
| `codex` | `.codex/hooks.json` (trusted projects only) | a `deny` decision with the reason |
| `copilot` | `.github/hooks/ananke.json` | a `deny` decision, always exit 0 |
| `kiro` | `.kiro/hooks/ananke-guard.json` | exit 2 with the reason |
| `cursor` | `.cursor/hooks.json` (no hook before an edit: claims rely on the git hooks) | a `deny` answer |
| `amazon-q` | none (no deny contract confirmed): instructions and tool server only | — |

**Not verified against a running client:** no adapter was run against a live assistant during the 0.4.0 build.
Claude Code's follows its documented hook input; for Codex, Copilot, Kiro and Cursor, `enable --hooks` prints a note
naming the part of the hook format that rests on notes rather than a run. Every adapter treats a field it cannot
read as "other" and allows the action.

### When the graph cannot answer: a miss

A refusal is never a dead end. When the outline or the lookup does not answer the question, the agent records it and
then reads or searches:

```bash
ananke context miss "which code builds the low-stock event, through the dispatch table" \
  --ran "ananke context callers emit_low_stock" --target emit_low_stock --expect emit_low_stock
```

The guard sees the command and unlocks that target for this session (without `--target`, the agent's last refused
action). Each miss is kept on the board with the question as the agent wrote it, and that is how it turns into an
improvement:

```bash
ananke context misses                                   # what the graph could not answer, newest last
ananke context misses export misses.json --labelled-only   # misses recorded with --expect, as eval cases
ananke context eval misses.json --by-class --gate 0.8   # exit 1 when recall falls below the gate
```

A miss without `--expect` is exported with an empty expectation and is not scored until someone adds the symbol
that answers it. Keeping the exported file in the repository and running the gate in CI means a question the graph
learns to answer stays answered.

### Measure it

`ananke context usage` reports, per session (or `--by agent`, `worktree`, `day`): graph calls by command, whole reads
(refused, allowed, after outline, after miss), ranged reads, code-name searches (refused, after miss), text searches,
text diffs of code, edits, misses, refusals worked around, hook failures, the guard's time-outs, and the **graph share**: graph calls ÷ (graph calls + whole reads
+ code-name searches). Give each agent a name with
`export ANANKE_AGENT=NAME` and `--agent NAME` prints its line alone. `--by agent` prints one line per agent, ready for a
hand-back; `ananke context misses --unrecorded` lists the refusals somebody read around without recording why.
A `total:` line counts the guard calls of the whole board and how many ended in a time-out
(the guard allowed them): a share above zero means some refusals were missed. `ananke context status --guard` shows
the same line. The ledger holds counts, command names and repository-relative paths only: no file contents, prompts or
search patterns. Sessions without hooks are invisible to it.

### Switch it off again

```bash
ananke context disable --dry-run    # what would be removed
ananke context disable              # remove exactly what enable added, for every assistant
```

`disable` puts back every file `enable` changed and nobody touched since, byte for byte (or removes it if `enable`
created it), removes the guard entries, tool-server entries, claim-check git hooks (renaming a chained hook back)
and exclude lines, and touches no other file. It leaves the board and the shared cache, which are data; remove those
with `ananke work release TASK` per task and `ananke context cache clear`.

`--user`: `enable --hooks --user` (or `--tool-server --user`) writes the assistants' user-level files under your
home folder instead of the project's, so every repository you open gets the guard. `disable` takes those entries out
only when the record `enable` kept (private to you, in the shared git folder) says it wrote them; otherwise it leaves
your home folder alone and tells you to run `ananke context disable --user`, which removes Ananke's entries from the
user-level files.

## Limits

- The plan is a prediction; semantic conflicts between disjoint files are not detected.
- Claims are advisory where an assistant has no hook before an edit (Cursor, Amazon Q) and with `--no-verify`.
- The guard recognises the common shell forms of reading and searching; a script that opens a file itself is not
  parsed. It guards the default path, not a sandbox.
- `work release --all` is not built in 0.4.0; release each task.
- Plans stored with `--write` record watches (files a task reaches but does not edit); nothing uses them yet.
