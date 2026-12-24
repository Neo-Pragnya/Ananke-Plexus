---
title: Graph-first reading and parallel work (specification)
description: The specification for 0.4.0 — a code graph that answers what coding agents ask, shared across worktrees, a planner and claims board for parallel agents, enforcement carried into each assistant, a miss log, a usage ledger and an eval gate. Exact commands, data, hook behaviour and limits.
---

# Graph-first reading and parallel work

Status: **specification, not yet built** (target 0.4.0). When a part is built, its section here becomes the
reference and the guide [Saving tokens](../guides/saving-tokens.md) links to it.

Five outcomes:

- **A.** The graph answers the questions agents ask all day: string facts, lists, SQL tables, config keys, tests of a
  symbol, task-relevant code ranked from the task's own seeds.
- **B.** It runs in any git worktree on any branch, includes uncommitted edits, and shares parsed results across all
  worktrees of a repository, so a new branch costs only its changed files.
- **C.** A planner predicts the files each task will touch and groups tasks that can run side by side; a claims board
  shows which task holds which files, from every worktree.
- **D.** Enforcement: hooks before reads, searches and edits in each assistant that offers them, git hooks that
  refuse changes outside a claim, a `miss` command that unlocks the fallback, and a usage ledger.
- **E.** A proper version with docs, examples and eval figures.

## Principles

1. **A fallback is never locked.** Recording a miss unlocks the read or search it was about. Every refusal names
   the exact command to run next.
2. **Read rule.** A whole-file read of a source file longer than `read_limit` lines (default 200) is refused unless
   an outline of that file was fetched in the same session. A read with a line range is always allowed. A text
   search for a name the graph knows is refused with the `callers`/`symbol` command to run instead. A search for
   plain text is never refused.
3. **Hooks are fast and fail open.** A hook never builds the graph. It answers within 150 ms on a warm cache. If
   anything inside the hook fails, the action is allowed (exit 0) and the failure is counted in the ledger.
4. **No model, no download, no network at run time.** Structure and lexical ranking only.
5. **What is written where.** Inside a worktree only `.ananke/`. Shared state in the repository's common git folder
   (`git rev-parse --git-common-dir`), under `ananke/`. User-level settings only with `--user`. `--local`,
   `--dry-run` and `disable` keep working exactly as before.
6. **The ledger is not a transcript.** Counts, command names and repository-relative paths. No file contents, no
   prompts. Question text only when an agent records a miss itself.

## 1. Data

### 1.1 Shared, content-keyed graph cache (B)

Location: `<common-git-dir>/ananke/cache/v1/`.

| path | content |
|---|---|
| `files/<aa>/<blob>-<stamp>.json` | One file's **fragment**: its nodes, its unresolved references (call chains, bases, imports as written), its literals, constants and registrations. `<blob>` is the git blob hash of the file's bytes (computed with `git hash-object` semantics, so an uncommitted edit gets its own key); `<stamp>` is the extractor stamp. |
| `history/<head>.json` | Co-change counts mined from `git log --name-only`, extended incrementally from the last mined commit. |
| `index.json` | Last-used time per fragment, for pruning. |

Build of a worktree's graph:

1. List files: `git ls-files -s` (blob hashes of tracked, unchanged files come free) plus `git status --porcelain`
   for changed and untracked files, which are hashed.
2. Load each fragment by key; parse only missing ones and write them (atomic rename).
3. Resolve: one pass over all fragments joins references to definitions (imports, re-exports, `self.`, bases),
   exactly as the resolver does today.
4. Keep the resolved graph in `<worktree>/.ananke/context/graph.json` keyed by `source_state` as today, and write
   `<worktree>/.ananke/context/names.txt` (one symbol short name per line) for the hooks.

Fragments are immutable; two worktrees writing the same fragment write identical bytes. A read-only or missing
common dir falls back to today's per-worktree build. `ananke context cache status|prune [--older-than 30d]|clear`
manages it (exit 0; 2 on usage).

Graph additions (new node and edge kinds, all `extracted` unless stated):

| node kind | id | from |
|---|---|---|
| `literal` | `literal:<sha1 of text>` with `name` = the text (≤ 200 chars) | a string constant used as an exception argument, a keyword argument named `reason`, `code`, `kind`, `type`, `event`, `event_type`, `status`, `error`, a dict value under such a key, an `==`/`!=`/`in` comparison, a `match` case, a decorator argument |
| `constant` | `constant:<path>:<NAME>` | a module-level assignment (annotated or not) to an upper-case name; `members` metadata lists string/name members of a list, tuple, set, frozenset or dict keys (≤ 500) |
| `table` | `table:<name>` | `intel.data_model` (SQL in strings, ORM models, migrations) |
| `config` | `config:<key>` | `os.environ[...]`, `os.environ.get`, `os.getenv`, and `.get("key")` on a name ending in `settings`/`config` |
| `test` | existing `function`/`method` ids, with `test: true` metadata | files under `tests/`, `test_*.py`, `*_test.py`, `conftest.py` |

| edge kind | from → to |
|---|---|
| `uses_literal` | symbol → literal, with `role` = `raises`, `compares`, `keyword:<name>`, `dict:<key>`, `decorator` |
| `member_of` | literal or symbol → constant |
| `uses_constant` | symbol → constant (name or attribute access resolved through imports) |
| `reads_table` / `writes_table` | symbol → table (`inferred`) |
| `reads_config` | symbol → config |
| `registers` | decorator call or dict table → function (`inferred`); its caller edge from the registry owner makes `callers` show the registration |
| `co_changes` | file → file, `confidence` = share of the seed's commits that also changed the target (kept in `history/`, merged at query time, never in `graph.json`) |

### 1.2 The board (C, D)

One SQLite database: `<common-git-dir>/ananke/board.sqlite`, WAL mode, every write in `BEGIN IMMEDIATE`, busy
timeout 2 s. Tables (schema version in `PRAGMA user_version`):

| table | columns |
|---|---|
| `plans` | `plan_id`, `created_at`, `source` (path of the plan file), `json` (the planner output) |
| `tasks` | `task_id` (unique), `plan_id`, `title`, `worktree` (absolute path, nullable), `branch`, `state` (`planned`, `claimed`, `released`, `handed_over`) |
| `claims` | `path` (repository-relative, **unique** among live claims), `task_id`, `mode` (`own`), `lease_until`, `claimed_at` |
| `watches` | `path`, `task_id` (many tasks may watch a file; a watch never blocks) |
| `ledger` | `day`, `session`, `agent`, `worktree`, `event`, `name`, `path` (nullable), `count` — upserted counters |
| `misses` | `at`, `session`, `agent`, `worktree`, `question`, `ran`, `wanted`, `fallback`, `target`, `expect` (JSON list, nullable) |
| `unlocks` | `session`, `agent`, `target`, `until` (end of session or 30 min) |
| `outlined` | `session`, `path`, `at` — files whose outline was fetched in this session |

A claim lease defaults to 4 hours and is renewed by any hook event from the claiming worktree. An expired claim is
free. Nothing is ever written in the worktree except `.ananke/`.

### 1.3 Settings

In `pyproject.toml` `[tool.ananke.context]` or `.ananke/config.toml` `[context]`:

| key | default | meaning |
|---|---|---|
| `read_limit` | 200 | lines above which a whole-file read needs an outline first |
| `enforce` | `"deny"` | `deny`, `advise` (never refuse, only count and print the suggestion) or `off` |
| `source_suffixes` | `.py .ts .tsx .js .jsx .rs .go .java .sql` | files the read rule applies to |
| `claim_lease` | `"4h"` | default lease |
| `exempt` | `[]` | globs never refused (for example generated files) |

### 1.4 Interfaces frozen for the build

The modules below exist from the first build step with these signatures; until a part is built its functions raise
`NotImplementedError` naming the section here. Guard and board modules import only the standard library.

| module | interface |
|---|---|
| `graph/facts.py` | `extract(tree: ast.Module, rel: str) -> FileFacts`; `is_test_path(rel: str) -> bool`; frozen dataclasses `FileFacts(path, literals, constants, constant_uses, configs, tables, registrations, version)` with `to_json()` / `from_json()`, `LiteralUse(text, role, symbol, line)`, `ConstantDef(name, line, members)`, `ConstantUse(name, symbol, line)`, `ConfigRead(key, symbol, line)`, `TableUse(name, mode, symbol, line, evidence)`, `Registration(kind, registry, key, target, line, symbol)`; `FACTS_VERSION` joins the extractor stamp |
| `graph/fragments.py` | `load_or_parse(root: Path, rel: str, blob: str) -> Fragment`; `blob_hash(data: bytes) -> str`; `cache_status(root) -> dict`, `cache_prune(root, *, older_than_days=30) -> dict`, `cache_clear(root) -> dict`; `Fragment(path, blob, stamp, nodes: list[GraphNode], edges: list[GraphEdge], references: list[dict], facts: FileFacts \| None)` (the shape of `references` is the cache's own) |
| `graph/history.py` | `mine(root) -> Path \| None`; `cochange(root: Path, path: str, top: int) -> list[tuple[str, float]]` (share, highest first) |
| `questions.py` | `literal(root, text, *, path=None, match="contains")` (`match`: `exact`, `prefix`, `contains`; the command's default, with neither `--exact` nor `--prefix`, is `contains`), `constant(root, name, *, path=None, candidates=False)`, `table(root, name)`, `config(root, key)`, `tests(root, target, *, depth=2)`, each `-> dict` with `found: bool` (false → exit 1), `text` (ends with the cost line), `rows` (`symbol`, `path`, `line`, `role` or `evidence`) and, where available, `mentions`; usage errors raise `ContextError` (exit 2) |
| `ranking.py` | `rank(graph: GraphSnapshot, seeds: Mapping[str, float], *, budget: int, edges=DEFAULT_EDGES) -> list[Ranked]` (seeds: node id → weight; cut where the running `Ranked.tokens` would pass `budget`); `Ranked(node_id, name, path, score, tokens)`; `bm25(docs: Mapping[str, str], query, *, top) -> list[tuple[str, float]]`; `ask_seeded(root, question, *, seeds, budget=2000) -> dict` (the shape of `retrieval.ask`); `ranked_map(root, *, seeds=(), budget=1500, refresh=False) -> dict` (the shape of `repo_map`) |
| `usage.py` | `record_miss(root, question, *, ran, wanted, fallback, target, expect=(), session="", agent="") -> dict` (`id`, `target`, `text`); `misses(root, *, since: date \| None) -> list[dict]`; `export_misses(root, out, *, labelled_only=False) -> int`; `report(root, *, by="session", since=None) -> dict` (`groups`, `text`) |
| `guard/` | `guard.main(argv) -> int` (console script `ananke-guard`); `core.decide(event: GuardEvent) -> Decision`; `GuardEvent(client, tool, action, cwd, session, agent, path, pattern, command, graph_command, target, raw)` with `action` one of `read`, `ranged_read`, `search`, `edit`, `graph`, `miss`, `other`; `Decision(allow, message, count, count_name, mode)`; `clients.parse(client, payload) -> GuardEvent`; `clients.answer(client, decision) -> Answer(exit_code, stdout, stderr)`; `shell.classify(command) -> ShellAction(action, path, pattern, graph_command, target)` |
| `planner.py` | `plan(root, tasks: Sequence[TaskSpec], top=8, depth=1) -> Plan`; `load_tasks(path) -> list[TaskSpec]`; `work_tool(root, name, args) -> dict` (the `ananke.work.*` tools); `TaskSpec(id, title, seeds, edits, shared)`, `Plan(tasks: PlannedTask(id, edits, watch, scores), conflicts: Conflict(a, b, files, declared), waves, chains)` |
| `board/store.py` | built: `Board.open(root, *, create=True) -> Board \| None`, `common_dir(root)`, `board_path(root)`, and the methods of §1.2 (below) |
| `context_enable.py` | `enable(root, *, clients, session_map, local, dry_run, hooks, tool_server, git_hooks, enforce, user)`, `disable(root, *, dry_run=False)`; re-exported by `context.py`, helpers looked up in `context` at call time |

Board store choices: times are Unix seconds (`REAL`); `claims.path` is the primary key (an expired claim is
replaced, so it stays unique among live claims) and a claim's worktree is its task's; `misses` has an `id`; in
`ledger` an absent path is stored as `''` so the counter key stays unique, and read back as `null`; opening refuses a
symbolic link for `ananke/` or any database file and creates nothing outside `<common-git-dir>/ananke/`; switching
a new database to WAL is retried for up to the busy timeout. Methods: `claim(task, paths, *, worktree, lease_seconds,
now) -> ClaimResult(ok, claimed, conflicts)` (all or nothing), `release(task, paths=None)`, `handover(task,
worktree)`, `renew(*, worktree | task_id, lease_seconds, now)`, `claims()`, `holder(path)`, `watch`, `watches`,
`add_plan`, `plan`, `add_task`, `task`, `tasks`, `task_for_worktree`, `count(...)` (upsert), `counters(**where)`,
`add_miss`, `misses`, `add_unlock`, `unlocked`, `mark_outlined`, `outlined`.

## 2. Commands

Conventions as elsewhere: `--json` prints the result model; errors go to stderr as `error: <message> (<code>)`.
Exit statuses: **0** done, **1** an outcome a script must detect (named per command), **2** usage or unreadable
input. `--project PATH` (default `.`) on every command.

### 2.1 New `ananke context` questions (A)

| command | answers | exit 1 when |
|---|---|---|
| `context literal TEXT [--path P] [--exact\|--prefix]` | every symbol that raises, compares, passes or registers the string, with its role and `path:line`; then text-only mentions (as `callers` does) | nothing found |
| `context constant NAME [--path P] [--candidates]` | where the constant is defined, its members, who uses it (resolved), and with `--candidates` the literals of the same shape used in the same package but not listed (the "not yet listed" question) | no such constant |
| `context table NAME` | symbols that read and write the SQL table, with evidence | no such table |
| `context config KEY` | symbols that read the config key or environment variable | nothing found |
| `context tests NAME\|FILE [--depth 2]` | test functions that reach the symbol or file through calls/imports, nearest first, with the chain | no test reaches it |
| `context ask QUESTION [--seed NAME\|FILE]... [--budget N]` | as today, but candidates come from BM25 over names, docstrings, literals and constants, then **seeded ranking** (personalized PageRank from the candidates and `--seed`s over calls, imports, inherits, `uses_*` edges) fills the budget | no candidate |
| `context map [--rank] [--seed ...]` | as today; with `--rank`, files and symbols ordered by importance (from the seeds, else global), and Rust crates listed | — |

Every answer ends with one line naming its cost: `(~N tokens; reading the files would be ~M)`.

### 2.2 Misses and usage (D)

`ananke context miss QUESTION [--ran CMD] [--wanted TEXT] [--fallback CMD] [--target PATH|NAME] [--expect NAME]...`
Records a miss in the board, prints `miss recorded; <target or "your last refused action"> is unlocked for this
session`, exit 0. The unlock itself is written by the guard hook, which sees the command (it carries the session and
agent ids); outside a hooked session the command only records. Exit 2 when QUESTION is empty or longer than 400
characters.

`ananke context misses [--since DATE] [--json]` lists misses (question text included, as the agent wrote it).
`ananke context misses export OUT.json [--labelled-only]` writes them as eval cases
(`{"question", "expect", "class": "miss"}`); a miss without `--expect` is written with an empty `expect` and is not
scored until labelled.

`ananke context usage [--by session|agent|worktree|day] [--since DATE] [--json]` prints, per group: graph calls by
command, whole reads (refused / allowed / after outline), ranged reads, code-name searches (refused / after miss),
text searches, misses, hook failures, and the **graph share** = graph calls ÷ (graph calls + whole reads + code-name
searches). Exit 0.

### 2.3 Planner and claims: `ananke work` (C)

`ananke work plan TASKS.(json|yaml) [--top 8] [--depth 1] [--write]`

Input: `{"tasks": [{"id": "T1", "title": "...", "seeds": ["path/or/Symbol", ...], "edits": ["path", ...]?,
"shared": ["CHANGELOG.md"]?}]}`. For each task the planner scores every file:
`score = max(seed files = 1.0, graph reach (whatif, both directions, depth --depth) × confidence,
co-change share × w_hist)`, where `w_hist` is set per repository from `graph whatif --backtest` (0 when history is
squash-merged and the backtest shows co-change below the graph walk). **Predicted edits** = declared `edits` ∪ the
top `--top` files above 0.3; **watch** = the rest of the reach. Two tasks **conflict** when their predicted edits
intersect outside the files both list as `shared`. Output: per task its edits, watch and score per file; the
conflict pairs with the files; **waves** (greedy colouring: no two conflicting tasks in one wave); **chains**
(conflicting tasks in order). `--write` stores the plan in the board. Exit 0; 1 when a task's declared edits
conflict with another task's declared edits (no wave can hold both); 2 on input errors.

| command | effect | exit 1 when |
|---|---|---|
| `work claim TASK (--files P... \| --from-plan) [--worktree PATH] [--lease 4h] [--add P...]` | claims the files for the task atomically (all or nothing) and binds the task to the worktree (default: the current one) | any file is held by another live claim: prints `P is claimed by TASK2 (worktree W, until HH:MM)` per file |
| `work release TASK [--files P...]` | frees the task's claims (or some) | — |
| `work list [--json]` | tasks, worktrees, claimed files, lease ends, watches | — |
| `work check [TASK] [--staged \| --base REF]` | compares the real change (staged files, or `git diff --name-only REF...HEAD` plus uncommitted) with the task's claim (default: the task bound to this worktree) | a changed file is outside the claim; lists each with its holder if any |
| `work handover TASK --to WORKTREE` | moves the task and its claims to another worktree in one transaction | — |

Without a board, or when the worktree has no bound task, `work check` prints `no claim for this worktree` and exits
0: claims are opt-in per repository.

### 2.4 Eval gate

`ananke context eval CASES [--by-class] [--gate RECALL] [--gate-class CLASS=RECALL]...`: as today, plus a per-class
table (cases may carry `"class"`; with `--by-class` the result gains `by_class: {CLASS: {"cases", "scored",
"recall"}}`, cases without a class under `unclassified`), and exit **1** when overall recall or a named class is
below its gate (one `error: ... below the gate ... (GATE_FAILED)` line per failure on stderr). The
repository ships a synthetic fixture project and question set (`tests/fixtures/graph_first/`) covering every
class; CI runs the gate on it. Release rule: recall on the accumulated, labelled misses (exported with `misses
export --labelled-only`) does not fall between releases, and each class built in 0.4.0 meets the acceptance
number in its work package.

## 3. Enforcement (D)

### 3.1 The guard

`ananke-guard CLIENT` is a second console script that imports only the standard library (and `sqlite3`). It reads
the client's hook JSON on stdin, decides, writes the client's answer, and records counters in the board. It never
builds or loads `graph.json`; it reads `.ananke/context/names.txt` and the board.

Decisions, in order:

1. Anything fails → **allow**, count `hook_failure`.
2. Not in a git worktree, `enforce = off`, or the path matches `exempt` → allow.
3. `ananke context outline P` / `symbol` / `callers` / `literal` / ... (shell or tool-server call) → allow; count the
   graph call; for `outline`, mark `P` outlined for this session.
4. `ananke context miss ... [--target T]` → allow; write an unlock for T (or for this agent's last refusal).
5. **Read** (Read tool without range, or shell `cat P`, `less P`, `bat P`; not `head`, `tail`, `sed -n a,bp`, `awk
   'NR>=..'`, which are ranged) of a source file over `read_limit` lines, not outlined this session, not unlocked →
   **refuse**:
   ```
   ananke: P has N lines. Run `ananke context outline P` first (about T tokens instead of M), then read the lines you need with a range.
   If the outline does not help: ananke context miss "<what you need>" --target P   — then read it.
   ```
6. **Search** (Grep tool, or shell `grep`, `rg`, `git grep`, `ag`) whose pattern is exactly a symbol name in
   `names.txt` (optionally with `def `/`class ` or a trailing `(`), not unlocked → **refuse**:
   ```
   ananke: NAME is a symbol here. Run `ananke context callers NAME` (who uses it) or `ananke context symbol NAME` (its source).
   If that does not answer: ananke context miss "<your question>" --target NAME   — then search.
   ```
   A pattern that is an upper-case constant in the graph is refused the same way with `ananke context constant
   NAME`. A quoted string or plain words are allowed; when the literal index has the string, the allow carries the
   hint `also: ananke context literal "TEXT"` where the client can show it.
7. **Edit/Write** (Edit, Write, MultiEdit, NotebookEdit, apply_patch, create) of a path, when this worktree's task
   has claims: outside the claim and held by another task → **refuse**:
   ```
   ananke: P is claimed by TASK2 (worktree W, until HH:MM). Your task TASK1 owns: <up to 5 paths>, ...
   Ask the coordinator to hand it over, or plan the change for after TASK2.
   ```
   outside the claim and free → **refuse**:
   ```
   ananke: P is not in TASK1's claim. If it belongs to this task: ananke work claim TASK1 --add P   — then edit.
   ```
   No board or no task for this worktree → allow.
8. Otherwise allow; count the action (whole read / ranged read / text search) in the ledger. In `advise` mode the
   refusals are recorded and printed where the client shows a message, and the action is allowed.

Answer time: measured from process start to exit, at most 150 ms on a warm cache (P95 over the guard benchmark);
the guard aborts its own work at 120 ms and allows.

### 3.2 What `context enable` writes per client

New flags; without them `enable` does exactly what it does today.

| flag | effect |
|---|---|
| `--hooks` | the guard, per client, in the client's project hook file (below) |
| `--tool-server` | an `ananke` tool-server entry running `ananke serve-mcp --project .` in the client's project file |
| `--git-hooks` | `pre-commit` and `pre-push` claim checks (below) |
| `--enforce` | all three, plus a stronger instruction block that names the read rule and the miss command |
| `--user` | write to the client's user-level file instead of the project (never without this flag) |

| client | `--hooks` writes | refusal channel | `--tool-server` writes |
|---|---|---|---|
| claude-code | `.claude/settings.json` (`--local`: `.claude/settings.local.json`) `hooks.PreToolUse` matcher `Read\|Grep\|Glob\|Bash\|Edit\|Write\|MultiEdit\|NotebookEdit\|mcp__ananke__.*`, command `ananke-guard claude-code` | exit 2, reason on stderr | `.mcp.json` `mcpServers.ananke` |
| codex | `.codex/hooks.json` `PreToolUse` (applies to trusted projects only; `enable` says so) | JSON `permissionDecision: "deny"` with the reason | `.codex/config.toml` `[mcp_servers.ananke]` |
| copilot | `.github/hooks/ananke.json` `preToolUse` | JSON `permissionDecision: "deny"`, `permissionDecisionReason`; the guard always exits 0 (this client blocks on any non-zero exit) | `.vscode/mcp.json` `servers.ananke` |
| kiro | `.kiro/hooks/ananke-guard.json` Pre Tool Use for `read`, `write`, `shell` | non-zero exit with the reason on stderr; internal errors exit 0 | `.kiro/settings/mcp.json` `mcpServers.ananke` |
| cursor | `.cursor/hooks.json` `preToolUse`, `beforeShellExecution`, `beforeReadFile` | JSON `permission: "deny"`, `agent_message`; no hook exists before an edit, so claims rely on git hooks there | `.cursor/mcp.json` `mcpServers.ananke` |
| amazon-q | instructions and tool server only; `--hooks` prints `amazon-q: no first-party deny contract confirmed; skipped` | — | `.amazonq/mcp.json` `mcpServers.ananke` |

Every entry Ananke writes is identifiable (the command starts with `ananke-guard` or the server key is `ananke` with
command `ananke`), so `disable` removes exactly it. A file that is not valid JSON/TOML is left alone with
`SETTINGS_UNREADABLE`, as today. Hooks are read at session start: `enable` prints `start new sessions to pick
this up`.

### 3.3 Git hooks (any harness)

`--git-hooks` installs, through the existing hook manager in **the common git dir's hooks folder** (fixing today's
worktree bug: `git rev-parse --git-path hooks`, honouring `core.hooksPath`), and chained with any existing hook:

| stage | runs | refusal |
|---|---|---|
| pre-commit | `ananke work check --staged` | `ananke: these staged files are outside TASK1's claim: P (held by TASK2), Q (free). Claim them (ananke work claim TASK1 --add Q) or unstage them.` exit 1 |
| pre-push | `ananke work check --base <upstream or origin/HEAD>` | same text for the branch's whole diff; exit 1 |

No claim for the worktree → exit 0. `git commit --no-verify` still works (git's own escape hatch); the ledger
cannot see it, `work check` at merge time can.

### 3.4 Tool server additions

`ananke.context.literal`, `.constant`, `.table`, `.config`, `.tests`, `.ask`, `.miss`, `.usage`;
`ananke.work.plan`, `.list`, `.check` (read-only), `ananke.work.claim`, `.release`, `.handover` (only with
`--allow-mutations`). Existing tools unchanged. The names live in `mcp/tools.py` (`GRAPH_FIRST_READ_ONLY_TOOLS`,
`GRAPH_FIRST_MUTATION_TOOLS`) and join the shared permission map in the JSON-RPC server (`mcp/jsonrpc.py`
`PERMISSIONS`), which is what MCP clients speak.

### 3.5 `disable`

Removes, for every client: the instruction block (today), our SessionStart hook (today), our guard hook entries,
our `ananke` tool-server entries, our managed git hook lines (restoring a chained original), our exclude lines.
It leaves the shared cache and the board (data, not configuration); `ananke context cache clear` and `ananke work
release --all` remove those. `disable --dry-run` lists what it would remove.

## 4. Limits

- Python is extracted fully; JavaScript/TypeScript and Rust get symbols and calls as today, and literals and
  constants only for Python in 0.4.0.
- Literals: only the roles listed in 1.1; a string built at run time (f-strings, concatenation) is not a literal
  node; text mentions still show it.
- Resolution is unchanged: dispatch through values, `getattr` and attribute calls on unknown types stay "not
  resolved (text only)"; registrations by decorator call or dict table are the exception.
- The planner predicts; it is measured by `graph whatif --backtest` and shown with its precision. Files changed
  together are not always dependent, so recall has a ceiling below 1. Semantic conflicts between disjoint file sets
  are not detected.
- Claims are advisory where a client has no pre-edit hook (Cursor, Amazon Q) and when `--no-verify` is used; `work
  check` before merge is the backstop.
- The guard recognises common shell read and search forms; a determined script (`python -c "open(...)"`) is not
  parsed. The goal is the default path, not a sandbox.
- The ledger counts what passes through hooks; sessions without hooks are invisible to it.
