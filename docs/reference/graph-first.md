---
title: Graph-first reading and parallel work (reference)
description: The reference for 0.4.0 as built — a code graph that answers what coding agents ask, shared across worktrees, a planner and claims board for parallel agents, enforcement carried into each assistant, a miss log, a usage ledger and an eval gate. Exact commands, data, hook behaviour, measured figures and known gaps.
---

# Graph-first reading and parallel work

Status: **built for 0.4.0**. This page started as the specification of the work; it now describes what was built.
Where the build differs from the first specification, this page describes the build. The guides show the same
features task by task: [Saving tokens](../guides/saving-tokens.md), [Code graph](../guides/code-graph.md) and
[Parallel agents](../guides/parallel-agents.md). Every command is listed in the
[command reference](commands.md#context).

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
   search for a name the graph knows is refused with the `callers`/`symbol` (or `constant`) command to run instead.
   A search for plain text is never refused.
3. **Hooks are fast and fail open.** A hook never builds the graph. If anything inside the hook fails, the action is
   allowed (exit 0) and the failure is counted in the ledger.
4. **No model, no download, no network at run time.** Structure and lexical ranking only.
5. **What is written where.** Inside a worktree only `.ananke/`. Shared state in the repository's common git folder
   (`git rev-parse --git-common-dir`), under `ananke/`. User-level files only with `--user`. `--local`,
   `--dry-run` and `disable` keep working exactly as before.
6. **The ledger is not a transcript.** Counts, command names and repository-relative paths. No file contents, no
   prompts, no search patterns. Question text only when an agent records a miss itself.

## 1. Data

### 1.1 Shared, content-keyed graph cache (B)

Location: `<common-git-dir>/ananke/cache/v1/`.

| path | content |
|---|---|
| `files/<aa>/<blob>-<stamp>-<pathkey>.json` | One file's **fragment**: its nodes and `owns` edges, every reference as written (import statements, call chains, bases, data-file calls), and its facts. `<blob>` is the git blob hash of the bytes (taken from `git ls-files -s` for a tracked, unchanged file, else computed, so an uncommitted edit gets its own key); `<stamp>` is the extractor stamp; `<pathkey>` is 12 hex characters of the path's SHA-1, because node ids come from the path (two empty `__init__.py` files are different fragments). `references[0]` is the `{"k": "file"}` record. |
| `packs/<id>.json` | A whole tree's fragments in one file, so a new worktree opens one file instead of hundreds. At most 8 are kept. |
| `packs/heads/<commit>`, `packs/latest` | Which pack belongs to a commit, and the newest pack. |
| `index.json` | `{"version": 1, "used": {key: unix seconds}, "damaged": n}` — last-used time per fragment (rewritten at most every 12 hours per key), for pruning. |
| `history/<head>.json` | Co-change counts mined from `git log --no-merges --name-only --no-renames`, with a recency-weighted copy (decay 0.97 per commit). Extended incrementally from the newest history file whose head is an ancestor of `HEAD`; mined again in full after a reset or rebase. At most 5,000 commits; commits touching more than 30 files are skipped and counted. At most 8 files are kept, because other worktrees may sit at older heads. |

The extractor stamp is a hash of the cache version, the format, Ananke's version, the facts version and the bytes of
every module that extracts the graph, so any change to the extractors invalidates every fragment by construction.

Files in each worktree, all under `<worktree>/.ananke/context/`:

| file | content |
|---|---|
| `graph.json` | The resolved graph, keyed by `source_state` (written without default fields) |
| `names.txt` | One name per line: every symbol's short name and every upper-case name assigned at module level. The guard reads it. |
| `build.json` | The last build: `mode` (`shared` or `fallback`), `reason`, `cache`, `files`, `loaded`, `parsed`, `damaged`, `written`, `packed`, `pack`, `seconds` |
| `facts.json` | The facts index the question commands read, keyed per file like the fragments |
| `param-tables.json` | The writers `table` finds through a parameter (path, function, line, table, parameter), for every table, under the source state and a digest of the code that reads them (P25) |
| `tables.json` | The data-model answer `table` falls back to, once per source state |
| `lexicon-v4.json` | The word index `ask` ranks with, per snapshot |
| `map-rank-v1-<budget>-<seed hash>.json` | A ranked map |
| `backtest.json` | Only when you write it (`ananke graph whatif --backtest 30 --json -o .ananke/context/backtest.json`); the planner reads its `ranked_weight` |

Build of a worktree's graph:

1. List files exactly as the resolver always has. Each file's key comes from `git ls-files -s -v -z` for a tracked,
   regular, unchanged file; a modified, assume-unchanged, skip-worktree, conflicted or link entry is hashed from its
   bytes instead.
2. Look each fragment up in the build's pack (the worktree's last pack, else its commit's, else the latest), then in
   `files/`; parse only what is missing and write it (an exclusive temporary file, then an atomic rename). A new
   pack is written when no pack served the build or more than max(16, 10 %) of the files missed it.
3. Resolve: one pass joins references to definitions (imports, re-exports, calls, bases, data paths; JavaScript and
   Rust are linked as before). Everything that depends on other files or the disk is computed here, never cached.
   Tests compare the result field for field, in order, with the resolver that builds without a cache.
4. Write `graph.json`, `names.txt` and `build.json` atomically.

Fragments are never trusted over their key: format, recorded path, blob and stamp, node and edge shapes, facts and
every reference are checked, and anything else is counted as damaged and parsed again. A symbolic link anywhere in
the cache path, a read-only common dir, a missing git folder, or any exception inside the shared path falls back to
the per-worktree build (`mode: fallback`, with the reason in `build.json` and in `cache status`). Nothing is created
outside `<common-git-dir>/ananke/` and `<worktree>/.ananke/`.

Fragments of old stamps and of past edits stay until `ananke context cache prune` (default: not used for 30 days)
or `cache clear`; only packs are pruned automatically.

**Facts.** The graph model has node kinds `literal`, `constant` and `config` and edge kinds `uses_literal`,
`member_of`, `uses_constant`, `reads_table`, `writes_table`, `reads_config`, `registers` and `co_changes`. In 0.4.0
the facts are **not** added to `graph.json` as nodes and edges: they are kept per file (`facts.json` and the
fragments), the question commands read them directly, and co-change stays in `history/`. As built (facts version 1):

- **Literal roles**: `raises`, `compares` (`==`, `!=`, `in`, `is`, tuple members, either side), `keyword:<name>`,
  `dict:<key>`, `decorator`, `match`, and `argument` (a string passed to any call when it has the shape of a reason
  word: words joined by `_ . : - /`, no spaces). Under the keyword and dict-key names `reason`, `code`, `kind`,
  `type`, `event`, `event_type`, `status`, `error`, `cause`, `verdict`, `outcome`, `state` and `action` any string
  counts; under other names only a reason-word-shaped one. f-strings and concatenations are never literal facts
  (`literal` reads their fixed parts from the source when it answers, §2.1); strings over 200 characters are
  skipped.
- **Symbols** are graph names: `func`, `Class.method`; nested functions and classes count as their outer symbol; a
  class body is the class; inside a module-level upper-case constant the constant is the symbol.
- **Constants**: module-level assignments to upper-case names, with their members (strings and names in a list,
  tuple, set, frozenset or dict keys) and what they hold (`str 'x'`, `int 5`, `list of 3`, `f(...)`, `= NAME`).
  `from M import NAME` of upper-case names is recorded as a use.
- **Config reads**: `os.environ[...]`, `.get`/`.setdefault`/`.pop` on `*environ` or `env`, `os.getenv`, `.get` on a
  name ending in `settings`, `config`, `cfg` or `conf`, `"K" in os.environ`, and a key passed by module constant.
- **SQL tables** come from the data model's SQL reader on string constants, the fixed text of f-strings, strings
  passed to database calls, and module or class strings passed by name. SQL held in a constant is answered with
  the code that uses the constant. When no SQL string names the table, `table` asks the data model (ORM models,
  migrations).
- **Registrations**: by decorator call, by dict table, and by `REG["key"] = func`.
- Facts are extracted for `.py` files only: not notebooks, not JavaScript, TypeScript or Rust.

### 1.2 The board (C, D)

One SQLite database: `<common-git-dir>/ananke/board.sqlite`, WAL mode, every write in `BEGIN IMMEDIATE`, busy
timeout 2 s (a hook opens it with 100 ms: a busy board loses one count, never the answer). A hook's connection does
not checkpoint when it closes: the last connection to close otherwise checkpoints and deletes the WAL under an
exclusive lock, and every hook opening the board meanwhile waits (measured: waits of 0.2–1.8 s with 4–16 hooks at
once). Other commands' connections checkpoint on close, and so does a hook that finds the WAL past 2 MB (P27: with
hooks alone it was never reset, and past 1,000 pages each commit wrote the whole of it to the disk again). When no
other connection is open, a hook takes the board for itself (`PRAGMA locking_mode = EXCLUSIVE`) for the milliseconds
it needs: SQLite then keeps the WAL's index in memory, where the first connection otherwise truncates the `-shm` file
the last one left, which on macOS waits for the disk (P27: 5 ms at rest, up to 2.3 s on a busy machine, past the
guard's wall cap). When another connection is open it opens the board as any other. This needs Python
3.12 or later (`sqlite3.Connection.setconfig`); on Python 3.11 a hook's connection checkpoints on close as before,
so many agents at once wait longer there. Schema version in `PRAGMA user_version` (1).

**Python version for the guard hook.** Run the hook on Python 3.12 or newer where you can. On 3.11 the decisions are
identical; what differs is the board's files: measured with one read payload per call, every hook call on 3.11
rewrote the main board file and removed the write-ahead log on close (about three file writes, creations or
removals per call), while on 3.12+ the main file was written on no call and the log was kept. At low concurrency
the time did not differ (40 calls: median about 52 ms on both; 4 hooks at once: medians 55-64 ms on both); the
cost on 3.11 is the extra file work per call and, with many agents, the exclusive lock the close takes.

| table | columns |
|---|---|
| `plans` | `plan_id`, `created_at`, `source`, `json` (the planner output) |
| `tasks` | `task_id` (unique), `plan_id`, `title`, `worktree` (the worktree's real path, nullable), `branch`, `state` (`planned`, `claimed`, `released`, `handed_over`) |
| `claims` | `path` (repository-relative, primary key), `task_id`, `mode` (`own`), `lease_until`, `claimed_at` |
| `watches` | `path`, `task_id` (many tasks may watch a file; a watch never blocks) |
| `ledger` | `day`, `session`, `agent`, `worktree`, `event`, `name`, `path`, `count` — upserted counters |
| `calls` | `day`, `session`, `agent`, `worktree`, `command`, `kind` (`graph`, `miss`, `other`), `answered`, `failed`, `tokens` — what each `ananke` process counted of itself (§2.2) |
| `agents` | `session`, `agent`, `label`, `worktree`, `line_at` — the label an agent gave itself, and where the guard last saw it start a graph command; for the report only |
| `misses` | `id`, `at`, `session`, `agent`, `worktree`, `question`, `ran`, `wanted`, `fallback`, `target`, `expect` (JSON list, nullable) |
| `unlocks` | `session`, `agent`, `target`, `until` (30 minutes) — only targets unlocked by a miss |
| `outlined` | `session`, `agent` (`''` for the main agent), `path`, `at` — files whose outline this agent fetched in this session; key (`session`, `agent`, `path`) |
| `refusals` | `session`, `agent`, `target`, `at` — the last refusal of each agent in a session, so a miss without `--target` unlocks it; key (`session`, `agent`) |

A board whose session tables predate this shape (no `agent` in `outlined`, or no `refusals`) has those two tables
recreated on open; nothing else in it changes.

Times are Unix seconds. An expired claim is free and is replaced inside the next claim's transaction. A claim lease
defaults to 4 hours (`work claim --lease`) and is renewed by any guard event from the claiming worktree, by
`claim_lease` (below). In `ledger` an absent path is stored as `''` and read back as `null`; `worktree` is an id
(`main` or git's name for a linked worktree), never a path. Opening refuses a symbolic link for `ananke/` or any of
the database files and creates nothing outside `<common-git-dir>/ananke/`.

### 1.3 Settings

In `pyproject.toml` `[tool.ananke.context]`, then `.ananke/config.toml` `[context]` (the second wins key by key). A
missing or unreadable file, or a value of the wrong type, gives the default: the guard never fails because of its
settings.

| key | default | meaning |
|---|---|---|
| `read_limit` | 200 | lines above which a whole-file read needs an outline first |
| `enforce` | `"deny"` | `deny`, `advise` (never refuse: count, and print the suggestion where the client shows one) or `off` |
| `source_suffixes` | `.py .ts .tsx .js .jsx .rs .go .java .sql` | files the read rule applies to (a string of words or a list) |
| `claim_lease` | `"4h"` | how far a guard event renews this worktree's claims (`work claim` itself takes `--lease`, default `4h`) |
| `exempt` | `[]` | globs never refused (for example generated files) |
| `range_reads` | `"deny"` | a ranged read inside one definition the graph knows: `deny`, `advise` (allowed, with the command shown as a nudge) or `off` (P28) |
| `diff_limit` | 200 | changed lines of Python above which a text diff needs a `changed` answer first; 0: no limit (P28) |

`enable --enforce` names the `read_limit` in the instruction block it writes.

### 1.4 Module interfaces

| module | interface |
|---|---|
| `graph/facts.py` | `extract(tree: ast.Module, rel: str) -> FileFacts` (never raises; every collection capped); `is_test_path(rel) -> bool`; frozen dataclasses `FileFacts(path, literals, constants, constant_uses, configs, tables, registrations, imports, version)` with `to_json()` / `from_json()`, `LiteralUse(text, role, symbol, line)`, `ConstantDef(name, line, members, value, entries, note)`, `ConstantUse(name, symbol, line)`, `ConfigRead(key, symbol, line)`, `TableUse(name, mode, symbol, line, evidence)`, `Registration(kind, registry, key, target, line, symbol)`; `FACTS_VERSION` (`"2"`: registrations of the form `REG("key")(func)` added, kind `call`; `"3"` (P19): a constant carries its entries and a note) joins the extractor stamp |
| `graph/fragments.py` | `load_or_parse(root, rel, blob) -> Fragment`; `blob_hash(data) -> str`; `cache_status(root)`, `cache_prune(root, *, older_than_days=30)`, `cache_clear(root)`; `Fragment(path, blob, stamp, nodes, edges, references, facts)` |
| `graph/history.py` | `mine(root) -> Path \| None`; `cochange(root, path, top) -> list[tuple[str, float]]`; `related(...)` (the strength the planner and ranked what-if use) |
| `questions.py` | `literal(root, text, *, path=None, match="contains")`, `constant(root, name, *, path=None, candidates=False)`, `table(root, name, *, mode="both")` (`"writes"`, `"reads"`), `config(root, key)`, `tests(root, target, *, depth=2)`, each `-> dict` with `found` (false → exit 1), `text` (ends with the cost line), `rows` and, where available, `mentions`; usage errors raise `ContextError` (exit 2); `facts_index(root) -> dict` (the facts of every file, loaded once) |
| `ranking.py` | `bm25(docs, query, *, top)`; `rank(graph, seeds, *, budget, edges=DEFAULT_EDGES) -> list[Ranked]` (personalized PageRank by local push; global PageRank when no seed is in the graph; cut where the running token estimate would pass the budget); `ask_seeded(root, question, *, seeds, budget=2000)`; `ranked_map(root, *, seeds=(), budget=1500, refresh=False)` |
| `insight/whatif.py` | `run(root, changes, depth, *, both, rank=False, top=8, w_hist=None)`; `rank_files(root, changes, *, graph, top, w_hist)`; `backtest(root, commits, depth)`; `backtest_markdown(result)` |
| `usage.py` | `record_miss(root, question, *, ran, wanted, fallback, target, expect=(), session="", agent="") -> dict` (`id`, `target`, `text`); `misses(root, *, since=None)`; `export_misses(root, out, *, labelled_only=False) -> int`; `report(root, *, by="session", since=None) -> dict` (`groups`, `text`) |
| `guard/` | standard library and `sqlite3` only. `guard.main(argv) -> int` (console script `ananke-guard`); `core.decide(event) -> Decision`; `GuardEvent(client, tool, action, cwd, session, agent, path, pattern, command, graph_command, target, raw)` with `action` one of `read`, `ranged_read`, `search`, `edit`, `graph`, `miss`, `other`; `Decision(allow, message, count, count_name, mode)`; `clients.parse(client, payload)`; `clients.answer(client, decision) -> Answer(exit_code, stdout, stderr)`; `shell.classify(command) -> ShellAction`; `settings.load(root) -> Settings` |
| `planner.py` | `plan(root, tasks, top=8, depth=1, *, w_hist=None) -> Plan`; `load_tasks(path)` (JSON or YAML); `tasks_from_data(data)`; `plan_text(plan)`; `work_tool(root, name, args)` (the `ananke.work.*` tools); `TaskSpec(id, title, seeds, edits, shared)`; `Plan(tasks, conflicts, waves, chains, notes, road)` with `road` `"ranking"` or `"graph"` and `to_json()` |
| `board/store.py` | `Board.open(root, *, create=True, busy_timeout_ms=...)`, `common_dir(root)`, `board_path(root)`; `claim(task, paths, *, worktree, lease_seconds, mode, now) -> ClaimResult(ok, claimed, conflicts)` (all or nothing), `release`, `handover`, `renew`, `claims`, `holder`, `watch`, `watches`, `add_plan`, `plan`, `add_task`, `task`, `tasks`, `task_for_worktree`, `count`, `counters`, `add_miss`, `misses`, `add_unlock`, `unlocked`, `mark_outlined` / `outlined` (with `agent=`), `set_last_refusal` / `last_refusal` |
| `context_enable.py` | `enable(root, *, clients, session_map, local, dry_run, hooks, tool_server, git_hooks, enforce, user)`, `disable(root, *, dry_run=False, user=False)`; re-exported by `context.py` |

## 2. Commands

Conventions as elsewhere: `--json` prints the result; errors go to stderr as `error: <message> (<code>)`. Exit
statuses: **0** done, **1** an outcome a script must detect (named per command), **2** usage or unreadable input.
`--project PATH` (default `.`) on every command.

### 2.1 Questions (A)

| command | answers | exit 1 when |
|---|---|---|
| `context literal TEXT [--path P] [--exact\|--prefix] [--json]` | every symbol that raises, compares, passes or registers the string, with its role and `path:line`; then text-only mentions. Default match: the string contains TEXT | nothing found |
| `context constant NAME [--path P] [--candidates] [--json]` | where an upper-case module name is defined and what it holds, its members, who uses it (resolved), text mentions; with `--candidates`, strings of the members' shape in the definition's top folder that it does not list (and whether another constant lists them) | no such constant |
| `context table NAME [--writes\|--reads] [--verb V] [--column C] [--limit N] [--json]` | code that writes and reads the SQL table, with the SQL as evidence (writers and readers alternate; `--writes` or `--reads` shows one kind; `--verb`/`--column` filter on the evidence, below); 20 rows, or up to N (1 to 1000) with `--limit`; past the rows shown, `... and K more (--limit M shows them all)`; JSON `total_rows` | no such table, or none of the kind asked |
| `context attribute NAME [--class C] [--path FILE] [--json]` | where an attribute gets its value: each assignment with the value as written, the default when there is exactly one, then its reads inside and outside the class (below) | no assignment found, or no such class assigns it |
| `context handlers EXC [--path FILE] [--broad] [--json]` | every `except` clause that catches the exception, with the relation and what the handler does (below) | no clause names it or a related class |
| `context callers NAME --with KW[=VALUE] [--json]` | only the calls passing that keyword (and literal value); the first line counts the calls filtered out and those it cannot tell (below) | no call passes it |
| `context callers NAME --args [--outside PATH] [--json]` | every call of NAME (by its last name, as `--with` finds them) with the call as written, its arguments by position and by keyword (80 characters at most), one row each; 20 rows | no call |
| `context config KEY [--json]` | code that reads the config key or environment variable, then the code that calls those readers | nothing found |
| `context tests NAME\|FILE [--path FILE] [--depth 2] [--json]` | test functions and fixtures that reach the symbol or file through resolved calls, a fixture they request or a helper, or by-name uses in test files, nearest first, with `depth`, the chain and the fixtures in force (below) | no test reaches it |
| `context outline FILE [--rev REV]`, `context symbol NAME [--path P] [--rev REV]` | as before; with `--rev`, the file or symbol as it is at that commit (below); a Python file holding merge conflict markers gives each side (below) | — (not found: exit 2, as before) |
| `context symbol NAME (--part N \| --from LINE) [--path P] [--rev REV]` | another 400 lines of a definition longer than one answer, the lines shown, how many are left and the command for the next (below) | no such lines in it: exit 2, with its lines or number of parts |
| any of `outline symbol callers literal constant table attribute handlers tests` with `--rev REV` | the same answer from that commit's tree, first line `at REV (commit), not the working tree` (below) | as without `--rev` |
| `context outline\|symbol\|callers … [--rev A] --against B` | the rows only at A (or the working tree), only at B, and in both; `symbol` shows a short diff of a body that differs (below) | — |
| `context callers .NAME`, `context attribute .NAME [--path FILE]` | every use of attribute or method NAME on any object (read, write, call, delete, `getattr` with the name), grouped by file, with a count line (below) | no use found |
| `context callers PATH.py [--path FILE]` | the import lines that bind that module file, in every form (`import helper`, `from helper import x`, `from tests import helper`, `from . import helper`), and the uses through them (below) | — (not a module: exit 2) |
| `context callers NAME` for a Python builtin (`open`, `builtins.open`, `io.open`, `exec`, `getattr`, ...) | the builtin's calls, other uses and import lines, a bare name counted by Python's scope rules; bare uses bound to something else listed, not counted; `N sites not decided:` for the rest; project definitions of the same name after it (below) | — (nothing found is said, never `0 callers`) |
| `context fileops [PATH] [--kind K]... [--writes] [--rev REV] [--json]` | every call in PATH of the closed table of file-system callables (open/create, remove, rename/link/copy, mode/owner/time, truncate), grouped by kind; `--writes` leaves out opens a literal mode proves read-only (below) | no call found |
| `context constant NAME --keys \| --key K \| --value V [--rev REV] [--json]` | the keys alone (at most 300, then a "more" count), what NAME maps K to, or the entries whose value holds V; the default answer has the entries, one line each (at most 40; below) | no such entry, or not a literal |
| `context doc PAGE [--all-classes] [--since REV] [--rev REV] [--budget N] [--json]`, `context doc FOLDER --all` | the code names, options and stated values a Markdown page writes, each against the code (below) | no such page |
| `context inherits CLASS \| CLASS.METHOD \| .METHOD [--path P] [--rev REV] [--json]` | a class's bases in order (library bases named and marked external), its method order, the methods it overrides and its subclasses at every level; a method: what it overrides, who overrides it and where its `super()` call goes for each class below; `.METHOD`: every class that defines it (below) | no such class or method |
| `context params P [--annotation A] [--default D] [--path P] [--rev REV] [--json]` | the functions and methods taking a parameter P (annotation and default as written), then the calls passing `P=` by keyword (below) | none |
| `context literal TEXT --history [--path P] [--rev REV] [--json]` | the commits (newest first, at most 20) where the number of lines holding TEXT in tracked files changed, before and after, first seen and last removed (below) | no such commit |
| `context flow F.P [--depth N] [--path P] [--rev REV] [--json]` | where the value passed as parameter P of F comes from at each resolved call site: literal, name bound in the caller (with the binding line), attribute, call result (callee named), conditional (its branches), parameter of the caller (with the `flow` command that follows it); `*args`/`**kwargs` and lambda parameters are `cannot tell`; a site that does not pass P shows the default (below) | no such function, or P is not its parameter |
| `context flow F --returns [--depth N] [--path P] [--rev REV] [--json]` | what each resolved caller does with F's result: bound to a name (then its next uses in the caller), passed as which argument of which callee, returned (with the `flow` command that follows it), compared, used as a condition, discarded (below) | no such function |
| `context constant NAME --full [--budget N] [--from ROW] [--path P] [--rev REV] [--json]` | the whole value as written, whole rows within the budget, then the count left and the command for the rest (below) | no such constant |
| `context calls --to X (--from A,B \| --from-file F\|- \| --from-constant NAME \| --from-class C) [--path P] [--rev REV] [--json]` | one bounded table: `yes` with the lines or `no` per function, then the names not found; a file line may name its own call (`function call` or `module function call`) (below) | — |
| `context symbol NAME --history [--path P] [--rev REV]` / `context table NAME --history [--rev REV]` | the commits (at most 20 listed, 200 read) where the definition's own text (or the table's `CREATE TABLE` statement) changed, first seen and last changed (below) | no such definition or statement |
| `context changed --base A [--head B] [--only NAME\|FILE] [--budget N] [--tests-to-run] [--json]` | a change between two commits (default head: the working tree), per definition: callers and those that no longer fit, what it does now and no longer does, new refusals and the writes before them, readers, tests, lists that name it (below) | no file differs, or `--only` names nothing that changed |
| `context export --rev REV --to FOLDER [--json]` | the clean tree of a commit in a folder, with a marker that lets the guard name the `--rev` command for files there (§2.6) |
| `context ask QUESTION [--seed NAME\|FILE]... [--budget N] [--json]` | the best matching symbols with their source, then what calls them and what they call, within the budget (below) | no candidate |
| `context map [--rank] [--seed ...] [--budget N]` | as before; with `--rank`, files and symbols ordered by PageRank (from the seeds, else global), and Rust crates listed | — |

Every answer ends with one line naming its cost: `(~N tokens; reading the files would be ~M)`, or `(~N tokens; no
file to read instead)` when it found nothing to point at.

How the answers are ordered: `literal` puts the same string before longer ones, code before tests, registrations
and raises first, then text mentions, and names an upper-case constant that holds the value or has it as a member
(`also the value of constant NAME (path:line): ananke context constant NAME`), so `literal basket_full` finds
`BASKET_FULL = "basket_full"`; `constant` lists the definitions first, then resolved users (own file, through
imports, through the module name, or by name when only one file defines it); `table` shows writers and readers
**alternately** (`--writes`/`--reads`: one kind, with `(showing writers only)`); `config` follows each direct reader with the code that
calls it; `tests` ranks by depth, resolved before by-name, aims at code rather than a namesake in a test file, and
also takes a constant (the tests that use it, then the tests that reach its users). Every command also takes words
instead of a name and answers for the name they describe best (word overlap on identifier parts, a light plural
stem, a stop list of question words).

**Merge conflicts.** A Python file that does not parse because it holds conflict markers (`<<<<<<<`, `=======`,
`>>>>>>>`, and `|||||||` in diff3 style) is read side by side: each side is the file with every region's "ours" or
"theirs" lines chosen, parsed like any file (through the shared cache, keyed by the side's own bytes) and shown with
the line numbers of the file on disk. `outline` lists each region (`conflict N: lines A-B (ours …, base …, theirs …)
inside SYMBOLS`) and every symbol once, marked `differs: ours A-B, theirs C-D`, `ours only` / `theirs only` and
`encloses conflict N`; a side that does not parse is named (`the theirs (BRANCH) side does not parse …`) and, when
neither does, the regions are the answer, never "no symbols". `symbol NAME` prints the body per side when they
differ (`--- ours (HEAD): …`, `--- theirs (BRANCH): …`), once when they are the same; `callers NAME` for a name
defined in such a file lists its uses from the source. Every use row from a conflicted file (in `callers`, `callers
--path`, `symbol` of an attribute) ends with its side: `[ours]`, `[theirs]`, `[base]` or `[outside the conflict]`
(a line outside every region, read on both sides, comes once). The fragment of the conflicted bytes has a key of its own,
so a resolved file never gets it. JavaScript, TypeScript and Rust files with markers are outlined as before.

Since P18 the fact questions read such a file per side too. Its facts (literals, constants and their uses, config
keys, SQL tables, registrations) are the union of each side's (`ours`, `base` when the markers carry one, `theirs`),
each side parsed alone, with lines as on disk; a fact on a line outside every region comes once. So `constant`,
`literal`, `table`, `config`, `fileops` and the builtin form of `callers` (`callers open`) answer in a conflicted file,
and each row says its side right after its place: `src/app/kiln.py:13 [ours] heat  writes …` (JSON rows gain
`"side"`). `table` gives each side of one symbol its own row. `symbol NAME` adds the base side after the two others
when the markers carry one (`--- base: FILE:A-B (lines on disk) …`, or `--- base: no NAME on this side`). `tests NAME`
for a name defined only in such a file says so and lists the tests that reach it by name, never "no symbol, file or
constant named". A side that does not parse alone is left out; the other sides still answer. The facts file
(`facts.json`) has its own version (`2.sides`), so a cache written before this change, which held no facts for a
conflicted file, is read again once.

**Library names under a path, and names bound by `import … as`** (P18). `callers NAME --path P` for a name from
outside the project by its dotted name (`json.loads`, `os.chmod`) takes a file or a folder: with a folder, only the
Python files under it are read (`callers json.loads --path tests`). A file or folder with no use of a
standard-library function says `0 uses of os.chmod in src/app/more.py (… looked at the imports and calls of 1 Python
file there); the rest of the repository: ananke context callers os.chmod`, never "no symbol named". A name the graph
does not know because an import binds it with `as` (`from app.help import tidy_up as _tidy`) is answered through
its binding: `symbol _tidy` and `callers _tidy` first print `_tidy is bound by an import in FILE:LINE: <the import
line>` for each binding, then the answer for what it stands for (`symbol of app.help.tidy_up: …`; calls through the
alias resolve to the original). Relative imports are made absolute from the file's package.

**A phrase before its words** (P18). `literal "TEXT"` for several words with no stored fact (a sentence passed as a
plain call argument, such as an error message, is not a fact) first looks for the whole phrase in code lines and
answers with those rows (`argument`, `string`, …); only when the phrase is in no code line does it fall back to
the facts that hold one of its words (`(one of its words)`).

**`--rev REV`.** `outline` and `symbol` read the file from a commit with `git cat-file blob <commit>:<path>`
(argument lists, nothing checked out, nothing written into the work tree; the parse is cached by the blob id). REV is
a plain commit-ish: letters, digits and `_ . / ~ ^ @ { } -`, not starting with `-`, no `..` (so no option, range or
path reaches git), resolved with `git rev-parse --verify --end-of-options REV^{commit}`; anything else is refused
(`INVALID_REQUEST`). During a merge `--rev MERGE_HEAD` reads the other side and `--rev HEAD` this side. Without
`--path`, `symbol` looks in the files at that commit that mention the name (`git grep -l -w`, at most 40). A path or
name missing at that commit is `NOT_FOUND` (`no symbol named X at REV (commit)`, `P isn't a file at REV`). Python
files only.

**Other revisions: `--rev REV` on every reading command, `--against B`** (0.4.0, P15). `callers`, `literal`,
`constant`, `table`, `attribute`, `handlers` and `tests` take `--rev REV` too, and so do their tools (`rev`). The
answer comes from that commit's tree, never from the work tree: the files are listed with `git ls-tree -r` and read
with one `git cat-file --batch`; each Python file's fragment comes from the shared cache by its blob id (the key a
working-tree file with the same bytes has, so an unchanged file is never parsed again) or is parsed from the blob and
kept there; the graph and the facts are joined in memory. `git grep` runs over the commit's tree. Nothing is checked
out, no worktree or temporary file is made, and nothing is written into the work tree or the index (the only writes
are new fragments in the shared cache in the git folder). The first line says where the answer comes from: `at REV
(commit), not the working tree (Python files only at a revision):`. A refusal says it too (`… (at REV (commit), not
the working tree)`), so "not found" is never read as the working tree's. REV is refused before git sees it when it is
not a plain commit-ish or longer than 200 characters (`INVALID_REQUEST`, the form only, nothing echoed); an unknown or
ambiguous one is `NOT_FOUND` with at most its first 40 characters. `outline` and `symbol` keep their own first line
(`FILE at REV (commit)`, `… (at REV, commit)`).

`--against B` (on `outline`, `symbol` and `callers`, and their tools' `against`) answers twice, at `--rev A` (or the
working tree without it) and at B, and splits the rows: `only at A (n):`, `only at B (n):`, `in both (n):`. Rows are
compared without their line numbers (`path` plus the rest of the row; for `outline`, kind and name), so a moved
function is still "in both". `symbol` compares each definition's source: `same source`, or `differs (- B, + A):`
with a unified diff of the body (40 lines at most). A name or file missing on one side is said on the first lines
(`(B (commit): no symbol named …)`), and that side has no rows. When either answer was cut at its row limit the
answer says that rows past it are not compared.

**Every use of an attribute or method, on any object** (0.4.0, P15). `callers .NAME` and `attribute .NAME` (a
leading dot) read the Python files whose text has the word (at most 200, a conflicted file on its "ours" side) and
list each `x.NAME`: `call` (`x.NAME()`), `read`, `write` (`x.NAME = …`, augmented too), `delete`, and `getattr`
(`getattr`/`setattr`/`hasattr`/`delattr` with the name as a literal), with the receiver as written and the enclosing
symbol. The first line counts them: `.link: 14 uses in 5 files (6 calls, 6 reads, 2 writes), on any object:
receiver types are not checked (looked at: N Python files whose text has the word link)`; then one heading per file
with its count (`path (4: 2 reads, 2 writes)`) and its rows, 40 rows in all; files past that are listed with their
counts on one line. No class is chosen: a use through any receiver is listed. `--outside` (on `callers`) leaves out
a file or folder. `attribute NAME` with no assignment found now names this form (`every use on any object, by file:
ananke context attribute .NAME`).

**Python builtins** (0.4.0, P17). `callers NAME` for a callable of the builtins module (also written `builtins.NAME`, and `io.open`, the same function as `open`) reads the Python files whose text has the word and lists, after a first line that says it is a Python builtin with the counts and a line that states the rule: `called at`, `used at` (passed as a value, or assigned to another name: calls through that name are not followed) and `imported at` (`from builtins import open`). A bare `NAME` counts where Python's scope rules give the builtin, decided per scope: no def, class, import, assignment, parameter, loop or `with` target, except name or match capture of NAME in the scope, an enclosing function or the module; `global` and `nonlocal` are followed and a class body's names are not seen from its methods. The bare uses bound to something else are listed with what binds them (`(a parameter in its function)`) and not counted. A module with a star import leaves its bare uses not decided; with files that do not parse and files past 2000 they are counted on `N sites not decided:` and shown. When project definitions share the name, the first line says so and their own answer follows under `project definitions named NAME:`.

**Entries of a constant** (0.4.0, P19). `constant NAME` lists the entries of a dict, a tuple or list of pairs, `dict(k=v)`, a list, tuple or set (members alone), one line each (`key: value as written`, at most 160 characters); a dict value that is itself a dict adds `key.inner` rows (one level). `--keys` gives the keys alone (P30). `--key K` shows what NAME maps K to (and its `K.inner` rows), `--value V` the entries whose value text holds V. A constant built by an operator (`A | B`), unpacking (`{**A, ...}`, `[*A, ...]`) or a comprehension is not evaluated: the answer says `not a literal: built by …` or names what the unpacking adds, and suggests a miss. Stored with the facts (`FACTS_VERSION` 3), so `--rev` and the incremental update work as for every fact.

**Inheritance** (0.4.0, P19). `inherits CLASS` reads the graph's resolved `inherits` edges (through imports, aliases and re-exports) and the class statement for the order of the bases: a base the graph does not resolve is named as written (`argparse.ArgumentParser (external: imported from argparse; …)`, `Exception (builtin)`) and never followed. The method order is C3 over the repository's classes, an external base counting as a leaf (the order past it is said to be unknown). Subclasses are listed at every level, with the class they inherit through; classes nested in another class (not in the graph) are found by the written name of their base, aliases included, and marked "by name". `inherits CLASS.METHOD` gives what it overrides (or that an external base comes first), the classes below that override it, and, when the method calls `super().METHOD()`, the method that call reaches for the class itself and each class below — a mixin's `super()` reaches a different method per class. A call through an instance made in the same expression (`Made().method()`) now resolves like `x = Made(); x.method()`.

**Parameters** (0.4.0, P19). `params P` parses the Python files whose text has the word P: every definition taking a parameter P (positional, keyword-only, `*P`, `**P`; nested functions marked), with its annotation and default as written (`--annotation` and `--default` match a part of them), then every call passing `P=`; calls passing `**kwargs` in those files are counted as "cannot tell", never guessed.

**Strings a line search cannot see** (P29). For a phrase, and for any text the index and the line search do not hold,
`literal` also reads the syntax trees of the Python files holding at least half of the text's (four longest) words,
at most 60 files. It finds adjacent literals joined by the parser, strings written with escapes, `sep.join([...])`
over a written list, and docstrings wrapped over lines. A string whose middle is known only at run time (an f-string,
`+`, `%`, `.format`) matches by its fixed parts and is marked `(partial)`: TEXT may stand in one part, or run over a
value (`kiln k7 is hot` finds `f"kiln {name} is hot"`; at least half of TEXT, and two words, must be fixed text).
A line of a docstring is a mention that names its definition; strings in test files are rows marked `(test)`. The
answer falls back to the single words of a phrase only when the phrase itself stands nowhere, documents included. Each
answer ends with what was searched; files past the limit and files that do not parse are named as `cannot tell`.
Not seen: a string joined from a variable list, or read from a file. TEXT may be given without quotes: words are
joined by one space.

**Tests that mention a text** (P29). `tests --mentions TEXT [--path P] [--rev REV] [--json]` lists the test files, and in
each the functions, whose source holds TEXT: as a name, an attribute, an import, a string, a docstring, a parameter
value or a parametrised id. TEXT may be a name, a refusal word, or a path such as a documentation page; a path is also
looked for by its last part, and such a row says `"guide.md" only`. At most 200 test files are read; more are said.

`changed --tests-to-run` also names test files that reach a changed definition at up to four steps through a
**fixture**, and those that name it in a **string** or a **parametrised id** (a plain word counts only as the whole
string or its last dotted part). Those lines carry the reason after a tab (`tests/test_x.py<TAB># through the fixture
oven`); `cut -f1` gives the paths alone, and `--json` has them in `rows` with `reasons` beside.

**A page against the code** (P30). `doc PAGE` reads the code spans and the fenced blocks of a Markdown page and gives
every name in them one class, the ones to look at first, with the lines of the page:

| Class | What it says |
|---|---|
| not found | a name the page's module or class does not have, a call or a code-shaped word with no definition and no text; close names are offered |
| found elsewhere | another module or class defines it, or another command declares the option: where |
| signature differs | `f(a, b=1)` or `def f(...)` against the parameters of the code, both shown |
| value differs | `LIMIT = 300` against what the code gives; arithmetic and constants of the project are worked out |
| option unknown | no `argparse`, `click` or `typer` parser of the project declares it, and no source holds it |
| text in no source | a plain word or a phrase that is no name and that no string holds, or that only a test or a docstring holds |
| cannot tell | a local name, an option set at run time, a file that was not read, a value that is not a literal |
| text in source | a string of the code holds it; also across a run-time value (`pot 7 is on the shelf`) |
| found | the definition, field, parameter or module, with its place; "whose it is was not checked" for `thing.name()` on an object the page names itself |
| not a code name of this project | Python's own names, other programs' command lines, files, numbers, names from outside |

The answer lists only the classes that are mostly right (P31): signature differs, value differs, option unknown, and
of the names not found those written as a call, with a dot, or as a subcommand of the project's program. Each other
class to look at (a bare name or a file not found, found elsewhere, text in no source, cannot tell) is one line with its
count; `--all-classes` lists them, and what agrees. With `--since` every class is listed. In `--json` each row says
whether it is `listed`.

Command lines of the project's own programs (`[project.scripts]`, `python -m`, a script's path) are followed through
their subcommands, also where a helper is given the parser. Python blocks are read with their imports; `json`, `yaml`
and other data blocks are not read, and counted. `--since REV` keeps the names whose definition changed between REV and
the head, or that it removed. `--all` gives every page of a folder in short. In a span, a call of keywords alone
(`f(limit=)`) is read for the names of the parameters only; one whose own argument names all differ from the
parameters is read as an example, and only its fit is judged. A form that gives a default of the code is read as the
signature: what it leaves out is a difference. Annotations are not compared. Nothing is said about the
prose, and no file is written.

**The whole value of a constant** (P29). `constant NAME --full [--budget N] [--from ROW]` prints the value as it is
written, comments included, for a table that the one-line entries cut: whole rows from ROW on, about N tokens
(default 2,500; one row at least), then how many rows are left and the command that prints them. A value that is not a
dict, list, tuple or set (`A | {...}`, a call) is printed the same way by lines. `--key K` also finds a row by its first element (`("K", ...)`,
`Row("K", ...)`), and gives a row, or an entry longer than one line holds, as written with its lines.

**History of a literal** (0.4.0, P19). `literal TEXT --history` asks git for the commits reachable from HEAD (or `--rev`) where the number of occurrences of TEXT changed (`git log -S`), at most 20, and prints for each the number of lines holding TEXT in tracked files before and after (`git grep -c` at the commit and its parent), marking the oldest as first seen and, when TEXT is gone now, the newest as last removed. Git only: no file is read.

**Value flow, one hop** (0.4.0, P20). `flow` reads the source at question time (nothing is stored, so an edit is seen at once and `--rev` works). The call sites of F are the resolved ones: a call edge of the graph, every call by F's local name inside a caller the graph resolved (so a second call through a re-export or an import alias counts), the calls the source binds to F (its own module, `module.F`, `from … import F as G`, `self.F`/`Class.F` for a method), and, for `outer.inner`, the calls by name inside `outer`. A method and a function of the same name keep their own sites; `Class.m(obj, x)` counts the explicit receiver. `F.P` takes P by keyword or by position (after `self`/`cls`), says `cannot tell` when a `*args` comes at or before its position or a `**kwargs` is passed, and shows the default where P is not passed. A name is looked up in the enclosing lambda or comprehension first, then the caller's parameters, then the caller's bindings (the last one before the call, with a count of the others), then the module's; a name bound nowhere in the file is `cannot tell`. `--returns` reads the parent of each call: bound (then up to five later uses of that name in the caller), argument or keyword of another call, returned, compared, condition, attribute or method on it, indexed, iterated, context manager, yielded, collected by a comprehension, put in a literal, formatted, or discarded. `--depth N` (at most 3) follows a parameter of the caller (for `F.P`) or a return (for `--returns`) as a tree indented under its row, each function once, at most 60 call sites in all.

**Bulk call check** (0.4.0, P20). `calls` answers, for each asked function (its definitions in the graph, at most 3 per name), whether its body calls X, with up to three lines and a "more" count; a call on some paths only, in a lambda, a comprehension or a nested function counts. X is matched as written: `name` by the callee's last name or what an import alias stands for (receivers not checked), `module.name` through the file's imports (`from os import replace as swap` is `os.replace`), `.name` as a method call on any object. `--from-file` reads one function per line, optionally followed by its own call (`keep os.replace`, or `module function call`; quotes, commas and brackets are ignored, so a pasted tuple works), and `--from-file -` reads them from standard input; `--from-constant NAME` (P27) takes the rows of a table kept in the code, the keys of a dict or the members of a list, tuple or set written as strings (`("module", "function", "call")`), and counts the rows written otherwise as not checked; `--from-class C` takes every method of C. At most 200 asked, 60 rows shown.

**A library class that is constructed** (0.4.0, P20). `callers` of a class from outside the project (`argparse.ArgumentParser`, or the name it is imported as) adds `methods called on the instances`: a method called on a local name the construction is bound to (in the same function), on `self.attr` bound in the same class, or straight on the construction; other receivers are not followed. `inherits NAME` for such a class answers with the same rows instead of "no class". A standard-library name that files mention but none uses gets `0 uses of NAME in the repository` (a mention in a string or comment is not a use).

**A definition longer than one answer** (P31). `symbol` shows at most 400 lines of a definition. A longer one ends with
``... cut at 400 lines of 900; 500 left. The next: `ananke context symbol NAME --path P --from LINE` ``, a command that
runs as printed (`--rev` and `--project` are carried along). `--from LINE` is a line of the file inside the definition,
`--part N` its Nth 400 lines; not both. The answer to either says which lines it shows, and ends with what is left or
`... nothing left`. In a file with conflict markers each side is sliced, by `--part` only. The tool takes `part` and
`from`.

**History of a definition or a table** (0.4.0, P20). `symbol NAME --history` (a function, method, class or module-level assignment; `--path` when it is no longer in the working tree) and `table NAME --history` (each file holding `CREATE TABLE NAME (…)` written out at the revision, code before tests, at most 3) cut the definition out of the file at each of its newest 200 commits and compare it with the commit's first parent: `first seen`, `changed (+a -b lines)` or `removed`, then the dates of the last change and the first sight. A merge that only brings a side branch's change is not listed (the side commit is); a merge whose first parent lacked the change is.

**At a revision, receivers, conflicts and `.sql` files** (0.4.0, P21). `symbol NAME --history --rev REV` finds NAME
in REV's own files (as `symbol --rev` does), so a definition since removed from the working tree is found; with
`--rev`, `symbol --history` and `table --history` end with `history ends at REV (sha), not the working tree`.
`calls --to NAME` checks a method call's receiver where the asked function binds it: `self`/`cls` of a method, a
parameter annotated with a project class, a name assigned `C(...)` (and nothing else), or `C(...).NAME()`. A
receiver of a class that neither defines nor inherits NAME (all its bases in the graph) is `no`, with the reason;
a receiver the function does not bind stays `yes`, marked `by name (receiver not resolved)`, as does one whose
class has a base outside the graph. `--to C.NAME` also counts `obj.NAME()` when `obj` is bound to C, a subclass or
a base of C; `--to .NAME` (any object) is not checked. At a merge conflict written with a base (`diff3`), the
outline adds the base side as a third span and says which side changed a symbol (`differs: ours 1-3, theirs 1-7,
base 1-5 (ours and theirs changed it)`, `ours only (theirs removed it)`). `table NAME` also reads tracked `.sql`
files in any folder (a schema kept among documents too), at question time, as rows of symbol
`(SQL file)`; at most 50 files a table; nothing is stored and the facts version is unchanged.

**Where a value goes, attribute receivers, classes of one name** (0.4.0, P22). `flow F.P --forward` starts from
parameter P of F and lists the functions the value is passed to: one row per function reached, naming each of its
parameters that gets the value (`bakery/orders.py:14 bake(loaf)  derived: name (name = order.strip(), line 7) at
line 8`; `mix(dough, size)  dough as is; size derived: order.size`), indented per hop, each hop marked on its own;
`--depth N` (at most 3) follows each again. A call is followed where the graph has its call edge or the source binds
its receiver (as `calls` resolves it); a local name bound from the value (`n = p.strip()`, `for x in p`) is followed
and marked `derived`, as is any expression built from it. `*args`, `**kwargs`, a spread and a call through an
expression are `cannot tell` rows with the reason. Per function, calls outside the project (and methods of a
literal) are one `outside the project, not followed` row, and calls of a name the project also defines on a receiver
the code does not bind are one `cannot tell, not resolved` row, each by name with its lines (at most 5 names, then a
count). A function reached twice is `(listed above)`. A later call written the same way (the same name or chain) in
the same function as a call the graph resolved reaches the same function (P24; the graph keeps one call edge per
caller and callee, on one of its lines, so such calls used to be `cannot tell, not resolved`).
**Through a value stored on `self`** (P24): when a method stores the value (or one derived from it) on the instance,
`self.tray = tray`, the row `stored as self.tray (line 19); read by 2 other methods of Oven:` follows, then each
method of the same class that reads `self.tray` (`bakery/oven.py:24 Oven.light  reads self.tray`) with the calls
it hands the value to, indented, as for a parameter (`n = self.tray` is followed too); `; not passed to any call`
when a reader does nothing the walk follows with it; `not read by another method of Oven` when none reads it. Any
other assignment to `self.tray` in the class's methods is named: `; also set at line 35 (Oven.swap), so a reader may
get that value`. One stored hop: a value a reader stores again is not followed. Only methods whose first parameter
is `self` are read.
**Through the class hierarchy** (P25): the readers are looked for in every class that shares an instance with the
storing method: its own class, its subclasses at every level, the bases they inherit from, and a class beside it
among the bases of a subclass. The header counts them (`read by 1 other method of Oven and 3 methods of its
subclasses or bases:`), and each row says how its class is related: `bakery/kinds.py:8 GasOven.clean  reads self.tray
(subclass of Oven)`, `(base of Oven)`, `(beside Oven among the bases of ShowOven)`. The classes come from the graph's
resolved bases and the method resolution order (C3, as `inherits` shows it): a method that a class earlier in the
order replaces counts only when that class calls it (`super().light()`, `super(C, self).light()` or
`Unit.light(self)`), and the value is stored on a subclass's instances only when the storing method runs there. `also
set at` names assignments in these classes too, with the path when it is another file. What cannot be followed is
said, at most three names a row and then a count:

- `(cannot tell: not a class in the graph, so what it reads, sets or replaces is not followed: outside.kit.Timer, a
  base of ShowOven (bakery/kinds.py:38))` for a base outside the project, made at run time or otherwise not resolved;
- `(cannot tell: a base written Oven that the graph does not resolve, so the class is not followed: ...)` for a class
  nested in a function or class;
- `(cannot tell: the bases of C (path:line) give no consistent method order: its instances are not followed)`;
- `(not stored on instances of a subclass whose method replaces Oven.__init__ without calling it: ToyOven.__init__
  (bakery/kinds.py:26))`;
- `(N more subclasses of Oven are not read)` past 50 subclasses, nearest first.

The last row, `(code outside Oven and these classes is not followed: ananke context attribute tray --class Oven)`,
adds `; record a miss for one that cannot be told` when a row above is `cannot tell`. A useful miss names both
classes: `ananke context miss "flow Oven.__init__.tray --forward: Timer, a base of ShowOven, is not resolved"`.

`--tables` adds `writes T` (or `writes no table`) from the same facts as `table`; a writer whose SQL builds its
table name from a parameter (an f-string or `+` over it, or a lookup in a literal list or dict) gets `writes (table
named by parameter kind: loaves, rolls — from 2 call sites; 1 call site cannot tell: pantry/store.py:25)` (P23):
the values its resolved call sites pass, read from a literal, a name bound once to one (an imported constant too)
or the variable of a loop over a literal collection (`for k in D`, `D.items()`, `.keys()`, `.values()`,
`sorted(...)`); at most 8 names, then a count and, when they come from one constant, `context constant NAME`. A
value that cannot be read (a parameter of the caller, a call result) is `cannot tell` with the call site; a table
named by anything other than a parameter is `cannot tell, not a parameter`. `table NAME` lists such a writer as
`writes  table named by parameter P`, and says so when the statement fixes a part of the name (P26):
`; name partly fixed: stock{suffix}`. When a value of the run-time part cannot be read, the writer is listed for every
NAME that fits the fixed part (three characters or more), marked `(cannot tell: the rest of the name is set at run time)`. Only files where a SQL
write is followed by a run-time part, or by a name that ends in one, on the same line are parsed, and
its callers are the graph's call edges; the rows of every table are kept in `param-tables.json` until any source
file changes (P25, see the limits); `--check C` adds `calls C: yes
(line N)`, `no`, or `by name (…)`, from the code of `calls`. At most 60 rows, then `... and N more`; works at
`--rev`; `flow` stores nothing. `calls` (and `flow`) also resolve a receiver held in an attribute, `self.attr` or
`param.attr`, when the class body binds the attribute to one project class: built by `C(...)`, annotated, or only
ever assigned a parameter annotated with C (`None` aside); a base in the graph that binds it counts. Two project
classes of one name keep their own methods: the class the function's file defines or imports is used; when it
cannot be told and the classes disagree, the row stays `yes`, marked `by name (two classes named X)`.

**File operations** (0.4.0, P17). `fileops [PATH]` lists every call of the closed table in `ananke.plexus.fileops.FILE_OPERATIONS` (the same table as the commands reference, checked by a test), grouped by kind with counts. Functions are resolved by import binding, `open` by the scope rule above; method forms (`.write_text`, `.unlink`, ...) are matched by name on any receiver that is not an imported name and marked `method, by name` (receiver types are not checked); `.replace` and `.rename` count only with one positional argument. `--writes` leaves out opens whose mode proves them read-only (a literal mode without `w`, `a`, `x` or `+`, no mode at all, or `os.open` flags that are `os.O_*` names without a write flag); a mode that is not a literal counts as a write, marked `mode not literal`.

**The import lines of a module, by its path** (0.4.0, P15). `callers tests/helper.py` lists the lines that import
that module file and the uses through them. A dotted name binds the file when its parts are the file's last path
parts and the importing file lies under the folder left over: `import helper` and `from helper import x` from a test
in `tests/` (the folder a test runner puts on the path), `from tests import helper`, `from . import helper`, or
`pkg.mod` under a source folder. Another module with the same short name elsewhere is not this one. A package at its import
root (`src/pkg` in `system/src/pkg/mod.py`) binds `pkg.mod` in any file of the project, a test beside `src/` too (P26),
unless a package of the same name lies at another root. The first line
names the forms found and how many files import it. `callers NAME --path FILE`, when FILE binds NAME to a project
module (a test helper) and a function or class of that name exists elsewhere, answers for the module and names the
namesake (`also a function NAME in P, which FILE does not bind`); `callers NAME` ends with `NAME is also the name of
a project module: P; the lines importing one: ananke context callers P`.

**Attributes and module objects** (from the source, at question time; not graph edges). `symbol`/`callers` of a
name that is not a function, class or module-level name (`_cache`, `self._cache`, `Class.attr`, `mod.attr`) list
where it is `written`, `cleared` (`del`, `= None` or an empty container outside `__init__`, `.clear()`), `read`,
`called` and `imported`, each with `path:line`, the enclosing symbol and the receiver: `self (Class)`, `module a.b`,
`class C`. `getattr`/`setattr`/`delattr`/`hasattr` and `monkeypatch.setattr` with the name as a string count. A
receiver whose type is unknown is listed under `possible (…, not resolved …)`, never dropped and never certain.
`callers` of a function also lists `more uses by import or through the module object, from the source` — calls as
`mod.func(...)`, a second call from a caller the graph already lists, the import line, a monkeypatch — and
`callers NAME --path FILE` where FILE uses but does not define NAME gives the import and the uses in FILE (a plain
`NAME` with no import there is possible).

**Tests, fixtures and outside calls** (from the source, at question time). `tests` links a test (or fixture) to
each fixture it requests by parameter name, found by pytest's rule (its own module, then the `conftest.py` files from
its folder up to the root), and to every autouse fixture in force there. A fixture is a function decorated with a
name whose last part is `fixture` or `yield_fixture` (closed list; `pytest.fixture(autouse=True)` included). Rows say
`fixture, calls`, `through fixture F`, `through autouse fixture F` or `through helper H` (one level at the default
depth 2); each test lists the fixtures it requests (`name (path:line)`, or `name*` for pytest's own or a plugin's)
and a footer the autouse fixtures in force per file. A by-name mention counts only when the name is defined once in
the project or the test file imports its module; the others are counted in one line. `--path FILE` keeps the
definition in FILE; several definitions without it are said (`NAME is ambiguous: N definitions: …`). Nothing found
says what was looked at.

`callers NAME [--path FILE]` for a name the graph does not hold as a symbol reads import bindings: `import json` then
`json.loads(`, `from json import loads` then `loads(`, aliases of both, a builtin called by its bare name (`int`)
unless the module binds that name, and a module itself (`callers firing --path tests/test_x.py`: its import lines
and the uses through it). Each use has its enclosing symbol; the heading says `defined outside this project
(standard library)`, `(a dependency or another installed module)`, `a builtin`, or `a module of this project`.
Python files only; on another file the answer says so. `callers … --outside PATH` leaves out every row in that file
or folder (resolved callers, uses, attribute sites, mentions) and says so in its first line; answer kinds it does not
reach (constants, module-level values, nested functions, files with conflict markers) say that instead.

**Where an attribute gets its value: `attribute`** (from the source, at question time). The Python files whose
text has the word are parsed (at most 200; `--path` reads that file only, and its module level for a bare name).
Assignments are: class-body statements (`in class body`, or `dataclass field` under a decorator whose name ends in
`dataclass`), `self.`/`cls.` writes in `__init__`/`__post_init__` (`in __init__`) and other methods (`in method`),
`setattr(obj, "name", v)`, and writes through any other receiver (`through x`, listed apart: its class is not
known). Each row has `path:line`, the enclosing symbol, the kind and the value re-printed from the parse (`= expr`,
`+= expr` for an augmented write, `unpacked from expr`, `(annotation only, no value)`). The first line names the
default when the class has exactly one class-body, dataclass-field or `__init__` value
(`default: Bed.plot_id = plot_id or 'p-0' (path:line Bed.__init__, in __init__)`), else says there is no single
default. Reads follow: `read inside C` (through `self`/`cls` in C) and `read outside C` (receiver not resolved).
`Class.name` is the same as `--class Class`. A name assigned in several classes and no `--class` gets the list of
classes with how to narrow, and no rows. Nothing found says what was looked at; other files that mention the name
are counted as not read (Python only).

**Which handler catches an exception: `handlers`** (from the source). Every `except` clause naming the exception
alone or in a tuple (`in a tuple`), a superclass of it (`superclass of E (built-in|project), catches it`) or a
subclass (`subclass of E (…), catches part of it`). Built-in relations come from the language's own exception
classes; project relations from the graph's inheritance edges and the `class X(…)` lines of Python files. What the
handler does is a CLOSED list read from its body (nested definitions not entered): `re-raises` (bare `raise` or
`raise e` of the bound name), `raises OTHER('first string argument')` (`OTHER(...)` when there is none),
`returns VALUE`, `continues`, `breaks`; with none of these, `swallows` (only `pass`, `...` or a string),
`logs and goes on` (a call whose last name is a logging level, `log`, `warn` or `print`), else `goes on (other
statements)`. Several roles are joined with `;`. Bare `except:`, `except Exception` and `except BaseException` are
counted from the text as `also catches it: N broad handlers (bare except: a, except Exception: b)` and listed only
with `--broad`; so is a built-in superclass of a project exception (`except ValueError` for `class E(ValueError)`:
`and N handlers of a built-in superclass (ValueError)`). Only the files whose `except` lines name the exception or
a related class are parsed (a line ending in `(` counts, for a tuple over several lines); for an exception that is not an `Exception` (a built-in such as `KeyboardInterrupt`), `except
Exception` is not counted.

**Calls with a given argument: `callers NAME --with KW[=VALUE]`** (from the source). Every call whose callee's last
name is NAME, in the Python files whose text has the word, is sorted into: passes it (`KW=value`, or `by position N
(from the definition path:line)` when the name has one function definition whose positional parameters hold KW),
cannot tell (`**kwargs`, `*args`, or `KW=expr` that is not a literal when VALUE is given), or filtered out (no KW,
or another literal value). VALUE matches the literal as written (`True`, `'a'`, `3`) or its text. The first line
gives all three counts (`2 calls of prepare pass sprinklers=True: 3 filtered out (…), 2 cannot tell (…)`); with none
passing it, a last line says how many calls in how many files were looked at, and a KW the one definition lacks is
said. `--outside` applies; `--path` picks the definition.

**Filtering a table by verb and column: `table T --verb VERB --column COL`.** The facts keep, per table, kind and
symbol, every SQL statement as evidence, cut at 120 characters (P26; its first only, before), and the names
that follow the cut (P27; at most 2,000 characters of them); the filters read that and nothing else (no re-reading of the source). A row stays when one of its statements has the verb and names the column,
and shows the first that does, with its line. It is left out when every statement has another verb of the closed list
(`SELECT INSERT UPDATE DELETE REPLACE MERGE CREATE ALTER DROP`), or the column is in none; it stays, marked `(cannot tell: …)`, when no statement passes and one has no verb of its own (an ORM
row, a table named by a parameter) or has more names than are kept, or puts its columns
together at run time (`INSERT INTO t ({cols})`, P27). A statement behind `WITH` counts by its
own verb. `--verb create` lists the code that holds the table's `CREATE TABLE` (`creates`); without it a definition is
neither a read nor a write and is not listed. The first line counts the rows left out.

**A change read through the graph** (P28). `changed --base A [--head B]` compares two commits (without `--head`: A with
the working tree, files git does not know yet included) from the object store; nothing is checked out. Both graphs
come from the shared fragment cache, so a commit costs its files not parsed before. Every changed Python file is cut
into the definitions the graph names (functions, classes without their methods, methods) and the module's own
statements, and compared by structure: comments, layout and docstrings are counted, not listed. A definition removed
in one place and added in another with the same body `moved`; with the same name and another body it is `changed,
moved from …`, and uses that still name the old place are listed first. For each definition:

- `signature`: before and after, with the parameters added (required or their default), removed, or changed. Each
  resolved call at the head is held against the new signature: `DOES NOT FIT` names an argument no longer taken, one
  too many by position, or a required one left out. `*args`/`**kwargs` at the call hide what is passed: nothing is said. A
  decorator outside a short list may change the signature: `cannot tell`.
- `callers`: calls and other uses the graph or the source binds to it, those in tests counted; then calls by its name
  on an object of unknown type, marked so.
- `now` / `no longer`: SQL tables by verb (and the words by which a statement on the same table differs), file
  operations, exceptions raised and caught, calls (import aliases followed; builtins and container methods left out),
  attributes assigned with the new values, constants, attributes read, dict keys given other values, conditions.
- `new refusals and returns`: each `raise`, `assert` and early `return` not there before (or under another
  condition), with the writes that may have happened before it **on some path**: SQL writes, file operations of the
  closed table and writes into an open file, `commit()`, and calls that lead to a write (followed 3 calls deep; the
  way is shown). A branch that has left the function does not count; a loop's body counts for its next turn; a handler
  counts everything in its `try`. `no write before it` is said, with the calls whose effect is not known (`cannot
  tell: x.put()`): an object of unknown type with no method of that name in the project, a parameter that is called,
  another package. `CREATE TABLE` is not counted, nor is opening a transaction: `inside with …` names the block. A
  refusal that was there before and now comes after a write is listed as `(not new) now comes after`.
- `readers of what it changed`: who reads an attribute given other values (the class's own first), a dict key (by
  name; only counted past 12 places) or a table it now writes differently; for a module's names, who uses each one
  whose value changed, with the entries added and gone.
- `tests`: test functions that reach it (as `context tests`, depth 2), those new or changed here first and marked;
  definitions no test reaches are listed at the top and come first.
- `named in lists`: lists, tuples, sets and dict keys, in source or tests, that hold its name (also after `.` or `:`);
  for a new function, lists naming at least two of its module's functions but not it; for a new or removed module, the
  lists that name the module.

Blocks come with the findings first (does not fit, still used, a refusal after a write), then no test, then removed,
changed, added; what does not fit the budget has one line each, then a count with the `--only` command. Files in other
languages, and files that do not parse, are named under `cannot tell`. A base that is not an ancestor of the head is
said, with the fork to use instead. `--tests-to-run` prints the test files that reach the change (through users for a
changed constant) and the test files changed, one per line. The last line gives the tokens of the answer and of the
text diff of the same Python files. Limits: attribute and key readers are matched by name; a write reached only
through a callback or a fourth call is not seen; nested functions count as part of the function that holds them.

**Literal roles at question time.** A plain string the facts index does not hold is labelled from its parent node:
`conditional expression`, `compares`, `subscript key`, `default value`, `return value`, `match`, `set member`, `list
member`, `dict key`, `dict value`, `argument`, `keyword:NAME` (closed list); any other place is `string`, still a row.
A docstring stays a text mention, like a comment. Comments and documents are not indexed: a `literal` answer for
words, or one that found nothing, ends with the plain search for documents in a form the guard allows (`grep -rn -F
'TEXT' --include='*.md' .`); for a single word, document lines are among its text mentions.

**Built strings.** `literal` also finds its text in the fixed part of a string built at run time and names the
enclosing symbol: `f-string part`, `concatenation part` (`"a" + x + "b"`), `format template` (`"…".format(…)`),
`%-format template` (`"…" % x`). These rows are found among the text mentions (the source is parsed then); they are
not facts.

**How `ask` ranks.** One document per symbol, scored with BM25 over weighted fields: name (×3), docstring (×1.5),
path (×0.4), body (×1: the symbol's own lines and decorators, including whole code names and quoted strings) and
facts (×2). Every module-level upper-case constant is a document of its own (`constant:<path>:<NAME>`). From the
best 60: tests count half unless the question asks about tests; constants count ×1.5 when the question says list or
constant; a code name the question writes whole is its subject (×0.35 when the question asks who uses, tests or
calls it). The best 10, plus every `--seed` (60 % of the restart mass), seed a personalized PageRank over calls,
imports and inheritance; the graph adds 0.3 × its normalised score, but only for questions in plain words or with
seeds (it measurably hurt questions that name a code name or a string). Passages are shown only for candidates
scoring at least half of the best. With `--seed`, `diagnostics.seeds` and `seeds_not_found` are added to the JSON.
The weights were chosen on development question sets and checked on held-out sets; none is keyed by a project.

### 2.2 Misses and usage (D)

`ananke context miss QUESTION [--ran CMD] [--wanted TEXT] [--fallback CMD] [--target PATH|NAME] [--expect NAME]...`
records a miss in the board and prints `miss recorded; <target or "your last refused action"> is unlocked for this
session`, exit 0. The unlock itself is written by the guard, which sees the command go by with the session and
agent ids; run by hand outside a hooked session, the command only records (the message is the same). Outside a git
repository nothing is recorded, and it says so (exit 0: nothing is locked there either). Exit 2 when QUESTION is
empty or longer than 400 characters.

`ananke context misses [--since YYYY-MM-DD] [--json]` lists misses, one line each: `#id  question  [target]`.
`ananke context misses --unrecorded [--since YYYY-MM-DD] [--json]` lists the refusals that were **worked around**
(P28): after the refusal the same session and agent read the same target by a form the guard allows, and recorded no
miss. For a refused file that is a ranged read without an outline; for a refused definition a read of its lines
without `symbol`; for a refused diff a smaller diff of the same two commits without `changed`. For a refused name it
is a search of source for a pattern that holds the name, **also after a graph answer**: the answer did not serve, and
nobody wrote down why. One line each: when, worktree, agent, what was refused and what followed. A miss recorded
later takes the line off the list. The search pattern itself is not kept.
`ananke context misses export OUT.json [--labelled-only]` writes them as eval cases
(`{"question", "expect", "class": "miss"}`); a miss recorded without `--expect` is written with an empty `expect`
and is not scored until labelled. It prints `N cases written to OUT.json`.

`ananke context usage [--by session|agent|worktree|day] [--agent NAME] [--since YYYY-MM-DD] [--json]` prints, per group: graph
calls by command, whole reads (refused / allowed / after outline / after miss), ranged reads, code-name searches
(refused / after miss), text searches, edits, misses the hooks saw, hook failures, time-outs, and the **graph share** = graph
calls ÷ (graph calls + whole reads + code-name searches), every whole read and code-name search counted whether
refused or not. A last line gives `misses recorded in the board: N` (the command-line `miss` carries no session).
Exit 0.

Also counted (P28), each line shown only when there is something in it: ranged reads refused or advised because they
lay inside one definition; **text diffs of code** (refused / allowed / after `changed` / after miss); reads and
searches in marked exports (§2.6); refusals worked around. The graph share keeps its definition, so older figures
compare; beside it stands the share **of all code reading**, whose denominator also holds ranged reads, text diffs,
and the reads and code-name searches in exports. `changed` answers are graph calls by that name.

`--by agent` prints **one line per agent**, fit for a hand-back:
`agent ID [worktrees; days]: graph calls N (by command); whole reads …; ranged reads …; …; graph share S (of all code
reading A)`. The clients that send an agent id with each hook call (Claude Code does, for subagents) give each
subagent its own line within one session; the main agents of all sessions share the line `- (main)`. An agent is not
told its own id, so it finds its line by the worktree and day in the brackets.

**Who counts what (P29).** Every `ananke` process counts itself as it ends: one row of the board's `calls` table per
day, session, agent, worktree and command, with how many answered (exit 0 or 1), how many failed (exit 2), and about
how many tokens they printed (characters ÷ 4). So `a && b`, a `for` loop, a wrapper script and a pipe count every
call that ran, and only those. The guard counts what it alone sees: reads, searches, edits, diffs, tool-server
questions (`graph_call`), and, for a shell line that starts a graph command or a `miss`, the **line** (`graph_line`,
`miss_line`). A line is never added to the calls, which is what keeps one call from being counted twice; `--json` has
it as `graph_lines`. The process writes only where a graph was built or a board exists, waits at most 1 s for a busy
board and then loses the count, never the answer; `enforce = "off"` writes nothing. A process that is killed is not
counted. A tool server is one process that answers many questions: its questions are counted by the guard only.

**The agent's label (P29).** `ANANKE_AGENT=NAME` (letters, digits, `- _ .`, at most 80) names the agent. The process
reads it from its environment. The guard reads it in the shell line (`export ANANKE_AGENT=NAME`, or before a command)
and remembers it for that session and agent id in this repository, so one line is enough and the agent's reads and
searches carry the same name; else from the hook's own environment. Without a label a process belongs to the agent whose graph line the guard
saw last in that worktree: in the same session when the client exports its id (`ANANKE_SESSION`, or the variable
Claude Code sets), else within 2 minutes. That is a guess when several unlabelled agents share one worktree. The label
decides nothing: marks, unlocks and refusals keep the client's ids. `context usage --agent NAME` prints that one
agent's line.

Ledger events: `graph_call` (name = the command, for a tool-server question), `graph_line`, `miss_line`, `read_refused`, `read_allowed`, `read_after_outline`,
`read_unlocked`, `read_advised`, `ranged_read`, `range_refused`, `range_advised`, `text_diff`, `diff_refused`,
`diff_after_changed`, `diff_unlocked`, `diff_advised`, `export_read` and `export_search` (name = the event the same
call would be in the repository), `worked_around` (name = `read`, `range`, `search` or `diff`), `search_refused`, `search_unlocked`, `search_advised`,
`text_search`, `edit`, `edit_refused`, `edit_advised`, `miss`, `hook_failure` (name = the exception class;
`GuardTimeout` when the guard passed its time budget, §3.1, and allowed).

Time-outs are shown apart: each group's line `misses M, hook failures F, time-outs T (allowed)` counts the
`GuardTimeout` failures as time-outs and every other exception as a hook failure, and a line before the last gives
the whole board: `total: guard calls counted N: time-outs T (allowed, P % of calls), hook failures F` (N is every
counted event, the failures included; JSON key `total`). `ananke context status --guard` prints the same totals
line when the repository has a board, and opens none that is not there.

### 2.3 Planner and claims: `ananke work` (C)

`ananke work plan TASKS.(json|yaml) [--top 8] [--depth 1] [--w-hist W] [--write] [--json]`

Input: `{"tasks": [{"id": "T1", "title": "...", "seeds": ["path/or/Symbol", ...], "edits": ["path", ...]?,
"shared": ["CHANGELOG.md"]?}]}`.

- **Prediction.** Each file's score is the ranked what-if score: a noisy-or of graph ties within `--depth` (both
  directions) and co-change strength × `w_hist`. When the ranking cannot run, the plain graph walk is used (no
  history) and the plan says so (`road`).
- **History weight.** `--w-hist W` if given; else `ranked_weight` from `.ananke/context/backtest.json` (write it with
  `ananke graph whatif --backtest 30 --json -o .ananke/context/backtest.json`); else 1.0. The plan says which. On a
  repository with very little history, every file looks as if it changes with every other; use `--w-hist 0` there.
- **Predicted edits** = the declared edits, the seed files, then the best `--top` other files scoring at least 0.3.
  Everything else reached is **watch**. Scores are kept per file.
- Seeds can be paths or symbols. A seed path the graph does not parse (a document, say) still stands for itself. A
  task with no seed and no declared edits (or only seeds the graph does not know) is planned alone, in a wave of
  its own, and a note says so.
- **Conflicts**: predicted edits that intersect outside the files both tasks list as `shared`. **Waves**: greedy
  colouring in input order, no two conflicting tasks in one wave. **Chains**: the connected groups of conflicting
  tasks, in order.
- Every plan's first note: `predicted files are likely, not certain: claims and ananke work check (the git hooks)
  keep edits disjoint, not this plan`.
- `--write` stores the plan and its tasks (and their watches); a task already on the board keeps its state and
  worktree. Exit 0; 1 when two tasks' declared edits conflict; 2 on input errors.

| command | effect | exit 1 when |
|---|---|---|
| `work claim TASK (--files P... \| --from-plan) [--worktree PATH] [--lease 4h] [--add P...]` | claims the files for the task, all or nothing, and binds the task to the worktree (default: this one). `--add` and `--files` are the same set; claiming again renews. `--lease` takes `90s`, `30m`, `4h`, `2d` | a file is held by another live claim: `P is claimed by TASK2 (worktree W, until HH:MM)` per file; or this worktree already holds another live task |
| `work release TASK [--files P...]` | frees the task's claims, or some; releasing the last one sets the task `released` | — |
| `work list [--json]` | tasks, their state and worktree, claimed files with lease ends, watches | — |
| `work check [TASK] [--staged \| --base REF] [--json]` | compares the real change with the task's claim (default: the task bound to this worktree). `--staged`: the staged files; `--base REF`: `REF...HEAD` plus uncommitted; neither: every uncommitted change (staged, unstaged, untracked) | a changed file is outside the claim: each is listed as `(held by T2)`, `(free)` or `(leaves the repository)`; for a worktree without a task, a changed file held by another task's live claim |
| `work handover TASK --to WORKTREE` | moves the task and its claims to another worktree in one transaction | the target worktree already holds a live task |

Rules: a worktree holds **one live task**. Paths are repository-relative; `..`, an absolute path elsewhere, or a path
through a link that leaves the repository is refused (`PATH_ESCAPE`, exit 2). A task id is one word of letters,
digits and `._:/@+-` (at most 100). A worktree that is not one of this repository's is refused
(`WRONG_REPOSITORY`, exit 2). A rename counts as both paths. File names come from git's `-z` output, are never
passed to a shell, and are shown C-escaped when not printable. Claims are opt-in per repository: without a board,
`work check` prints `no claim for this worktree` and exits 0.

**A live claim binds everyone.** One rule (`ananke.plexus.guard.claims.judge`) serves the guard's edit decision and
`work check` (plain, `--hook pre-commit`, `--hook pre-push`):

- a file with a live claim of another task is refused to every worktree but its holder's, **whether or not the
  worktree asking has a task**;
- a worktree with a task may change only the files its task claims;
- a worktree without a task may change every file no live claim holds, so a person committing in a repository that
  uses no claims is never blocked; paths that leave the repository are not findings for it either;
- an expired lease is not a claim.

`work check` in a worktree without a task, when a changed file is held (exit 1):

```
ananke: these staged files are claimed by another task: P (held by T1 until HH:MM). This worktree has no task. Claim your own files under a task id (ananke work claim <task-id> --files <file>), or ask for a handover (ananke work handover T1 --to <worktree>). Or unstage them.
```

and when none is: `no claim for this worktree; none of the N staged files is claimed by another task` (exit 0). In
`--json`, each `outside` entry of a held file carries `until` (the lease end, Unix seconds) beside `path`, `holder`
and `reason`. A board that is there but cannot be read is never taken as "free": plain `work check` exits 2 with
`error: the board can't be read: ... (BOARD_UNREADABLE)`; the git hooks (`--hook`) fail open on their own errors with
`ananke: could not check the claim (...); going ahead` on stderr.

`ananke work` starts in a small entry module that does not load the rest of the command tree; every other
`ananke` command goes to the full application.

### 2.4 Eval gate, ranked what-if and backtest

`ananke context eval CASES [--budget N] [--by-class] [--gate RECALL] [--gate-class CLASS=RECALL]...`: as before,
plus a per-class table (cases may carry `"class"`; with `--by-class` the result gains `by_class: {CLASS: {"cases",
"scored", "recall"}}`, cases without a class under `unclassified`), and exit **1** when overall recall or a named
class is below its gate (one `error: ... below the gate ... (GATE_FAILED)` line per failure on stderr). A malformed
`--gate-class` exits 2. Existing JSON keys are unchanged. The repository ships a synthetic fixture project and
question set (`tests/fixtures/graph_first/`) covering every class.

`ananke graph whatif --change X [--depth N] [--both] --rank [--top 8]` adds `ranked` to the result: the seed files
first, then up to `--top` other files scoring at least 0.3, each with `score`, `graph` (noisy-or over impacted
symbols, 0.3 each × confidence) and `cochange` (recency-weighted strength, normalised among source files). The text
report adds a `## Likely files (ranked)` table (score, graph, co-change, file).

`ananke graph whatif --backtest N [--depth D] [--json] [-o FILE]` replays the last N commits that changed several
source files and measures the prediction; `-o` writes the report. The text gains two lines beside the existing four:
`co-change top 8 (history before each commit)` and `ranked top 8 (graph + co-change weight W)`, and a
`by co-change weight` line. JSON gains `cochange_recall`, `cochange_precision`, `ranked_top`, `ranked_weight`,
`ranked_recall`, `ranked_precision`, `by_weight`, and per case `cochange_*` and `ranked_*`. Co-change for each
commit uses only the commits before it. `ranked_weight` is the weight with the best F1 among 0, 1, 3 and 5 **on the
same commits** (in-sample), which the report's limits say.

### 2.4.1 Question sets for a build: `context evalset` (P23)

`ananke context evalset run --set FILE --repo PATH [--rev REV] [--build LABEL] [--work DIR] [--json]` scores this
build on a question set kept outside any repository, before the build becomes the one agents' hooks run. The set is
JSONL: one `{"set": {"threshold": 0.8, "seconds": 60, "rev": "COMMIT"}}` line (`seconds` and `rev` optional) and one
line per question, `{"id": "q1", "class": "callers", "command": ["context", "callers", "bake"], "expect":
{"rows_all": [...], "rows_any": [...], "absent": [...], "found": true}}` (`from` and `added` may be kept too). The
command is a reading graph command (the guard's list) without `--project` or `--rev`. Expectations are row
fragments, so unrelated changes to an answer do not fail it: **answered** when every `rows_all` fragment, one
`rows_any` fragment (if any) and the `found` exit status (if given) hold and no `absent` fragment appears;
**partly** when some expected fragment appears; **not** otherwise, and on an error or a time-out.

Each question runs as `python -m ananke` of this build, one process each, in a clone of PATH checked out at `--rev`
(else the set's `rev`, else HEAD) inside `--work` (kept for the next run) or a temporary folder: PATH itself is only
read (`git rev-parse`, `git clone`), so uncommitted edits are not seen. The report prints one line per question id
(status and seconds), the counts per class, total, median and P95 time; never a question's text or an answer.
Exit 1 when the answered share is below the threshold, 2 for a set that cannot be run. `evalset check --set FILE`
checks the form only and names problems by line number. Refused: a set inside a work tree of this tool's own
repository, a work folder inside PATH, more than 200 questions, more than 300 seconds a question, a `rev` (the set's
or `--rev`) that starts with `-` (git is also given `--end-of-options` before it).

Hardening (P24). The command-line parser takes no abbreviation of a long option (`--proj`, `--re` are "No such
option") and no command declares a short alias of `--project` or `--rev`, so those two words and their `=` forms are
the only spellings `check` refuses; a test pins this for every reading graph command. With `--work`, a `clone` folder
already there is reused only when it is a plain clone whose `origin` resolves to PATH and whose settings are only
those `git clone` writes; anything else there (another repository's clone, a plain folder, a file, a clone with
added settings) is refused with a plain message and left as it is: never fetched from, never deleted. Clone, fetch,
checkout and every question's own git calls run with no user or system git settings (`GIT_CONFIG_GLOBAL` empty,
`GIT_CONFIG_NOSYSTEM`), no `GIT_*` variable of the caller, hooks off (`core.hooksPath=/dev/null`, an empty template),
no file monitor and no submodule recursion. Measured with a scratch repository: its own hooks, filter drivers,
submodule settings and file monitor never reach a clone (git copies none of its settings), but before this change a
filter driver in the user's settings ran because the repository's attributes named it, and the user's hooks ran on
checkout and on the questions' git calls; now nothing runs. A user's git settings therefore do not apply inside the
clone (a large-file filter, for one, leaves pointer files).

### 2.5 Cache commands

`ananke context cache status` prints JSON: `mode`, `reason`, `path`, `writable`, `stamp`, `fragments`,
`current_stamp`, `bytes`, `damaged`, `index_entries`, `packs`, `pack_bytes`, and `worktree` (`graph_bytes`, `names`,
`last_build`). `cache prune [--older-than 30d]` removes fragments not used for that long (by the later of last use
and file time) and returns `removed`, `packs_removed`, `bytes`, `kept`. `cache clear` removes
`<common-git-dir>/ananke/cache/` (every version); graphs are rebuilt on the next question. Outside git all three
report `mode: fallback` and exit 0.

### 2.6 Exports the graph knows: `context export` (P28)

`ananke context export --rev REV --to FOLDER [--project PATH] [--json]` writes the tree of one commit to FOLDER as
`git archive` does (`export-ignore` and the like apply), and a marker file `.ananke-export.json` naming the commit
and the repository (the worktree it was made from, and the main one for when that is gone). The repository is only
read: no checkout, no ref, no index change. FOLDER must be new or empty, and outside the repository's work trees
unless git ignores it; anything else is refused with exit 2 and left as it was. A tree that could not be written
whole has no marker. The marker lets the guard answer for files in the export (§3.1, step 6b). It is one more
untracked file in the folder: remove it where a tool counts files.

## 3. Enforcement (D)

### 3.1 The guard

`ananke-guard CLIENT` is a second console script that imports only the standard library (and `sqlite3`). It reads
the client's hook JSON on stdin, decides, writes the client's answer, and records counters in the board. It never
builds or loads `graph.json`; it reads `.ananke/context/names.txt`, the settings and the board.

Decisions, in order:

1. Anything fails → **allow**, count `hook_failure`. The guard stops and allows (counting `hook_failure` named
   `GuardTimeout`) when its **own CPU time** passes **120 ms** (`time.process_time()`: user and system time of the
   guard's process, from the import of `ananke.plexus.guard`), or when **1.5 s of wall time** pass from the same
   point. Time spent waiting for a busy core is not the guard's work, so a loaded machine does not turn refusals into
   allows; the wall cap still ends a hung disk or lock in an allow, well inside the 10 s a hook entry gives the
   guard. Both clocks are checked at fixed points of the decision; on the main thread of a POSIX process a timer
   also raises at the wall cap inside a wait. The board is opened with `HOOK_BUSY_TIMEOUT_MS` (100 ms) for writes,
   so a busy board loses one count, never the answer. Both limits are constants in the code: no setting or
   environment variable loosens them.
2. Not in a git worktree, not **switched on** (below), `enforce = off`, or the path matches `exempt` → allow.
   (Graph commands and misses are still counted, steps 3–4.)
3. A graph command (`ananke context outline P`, `symbol`, `callers`, `literal`, `constant`, … as a shell command or a
   tool-server call) → allow; count the graph call; for `outline`, mark `P` outlined for this session and agent
   (not for `outline P --rev REV`, which shows another commit).
   Graph commands count in any git worktree, so the first `outline` already marks. An `outline` run outside the
   hooked session (in a terminal the hooks do not see) does not mark anything for the session.
4. `ananke context miss ... [--target T]` → allow; write an unlock for T (or for this agent's last refusal) for 30
   minutes.
5. **Read** (the Read tool without a range, shell `cat`, `less`, `more`, `bat`, `batcat`, or a shell range wider
   than `read_limit`: see the table below) of a source file over `read_limit` lines, not outlined this session, not
   unlocked → **refuse**:
   ```
   ananke: P has N lines. Run `ananke context outline P --project ROOT` first (about T tokens instead of M), then read the lines you need with a range: a ranged read is allowed after the outline (lines inside one function: after `ananke context symbol NAME --project ROOT`).
   If the outline does not help: ananke context miss "<what you need>" --target P --project ROOT   — then read it.
   ```
   This refusal always names the worktree (P29), because the command is often run from another folder than the one the
   hook saw. The other refusals add `--project ROOT` when the agent stands outside ROOT. Every command a refusal prints
   runs as printed from the agent's folder, paths quoted; only what stands in capitals or `<...>` is for the agent to
   fill in. A test runs each of them.
   T is estimated from the file's definition lines, M = (characters + 3) ÷ 4. A big file with no definition line
   is allowed (an outline would show nothing).
   This applies whether or not the worktree has a graph yet.
6. **Search** (the Grep tool, or shell `grep`, `egrep`, `fgrep`, `rg`, `ag`, `ack`, `git grep`, also run by
   `find … -exec` or `find …|xargs`) that is a **bare-name search** (below) naming at least one name in
   `names.txt`, not unlocked → **refuse** (the first such name is named):
   ```
   ananke: NAME is a symbol here. Run `ananke context callers NAME` (who uses it) or `ananke context symbol NAME` (its source).
   If that does not answer: ananke context miss "<your question>" --target NAME   — then search.
   ```
   When the search names a folder holding more documents than source files (a stray script among the notes), the
   line `To search only the documents there: add --include '*.md' (a search kept to documents is not refused).`
   (the most common document suffix there) is added before the `If that does not answer` line (P18).
   A search written as `class NAME` adds the line ``Its bases, subclasses and overrides: `ananke context inherits
   NAME`.``; one written as `def NAME` or `.NAME` adds ``Every class that defines NAME and what each overrides:
   `ananke context inherits .NAME`.``; a constant searched with context lines (`-A`, `-B`, `-C`) adds ``Its
   entries are in that answer; the keys alone: `ananke context constant NAME --keys` (one: --key K; by value: --value V), as written: --full.``
   Each goes before the `If that does not answer` line; any other form keeps its text, and no decision changes (P19).
   A search written as a call, `NAME(` (also `.NAME(`, `self.NAME(`; not `def NAME(`), adds ``Which functions call
   it, yes or no each: `ananke context calls --from A,B --to NAME` (or --from-class C, --from-file F).`` and
   ``Where its result goes at each call: `ananke context flow NAME --returns`; where a parameter's value comes from:
   `ananke context flow NAME.PARAM`.``; a second refused whole-file read of the same file in a session adds one
   line naming `flow FUNCTION.PARAM`, `flow FUNCTION --returns` and `calls --from A,B --to X` before its `If the
   outline does not help` line. Only the messages change (P21).
   When NAME is also a Python builtin, or the last name of a callable in the file-operation table, one line each
   is added before the `If that does not answer` line (0.4.0, P17):
   ```
   NAME is also a Python builtin: `ananke context callers NAME` lists its calls by scope, then the project's definitions.
   Every file operation (open, create, remove, rename, chmod, truncate): `ananke context fileops` (a PATH after it narrows).
   ```
   An upper-case name in `names.txt` is refused with the constant command instead:
   ```
   ananke: NAME is a constant here. Run `ananke context constant NAME` (where it is defined, its members and who uses it).
   If that does not answer: ananke context miss "<your question>" --target NAME   — then search.
   ```
   A quoted string or plain words are allowed. A search whose include filters all keep it to documents
   (`--include '*.md'`, `-g '*.md'`, `-t md`, the Grep tool's `glob`/`type`: a glob `[DIR/]*.EXT` or `NAME.EXT`
   whose suffix is not a source suffix, or a type among `md`, `markdown`, `txt`, `rst`, `adoc`, `asciidoc`, `org`,
   `tex`) is allowed. A search confined to paths that cannot hold source (every named path
   is a non-source file, or a folder with no file of a source suffix within its first 2,000 entries: `docs/`,
   `README.md`) is allowed and counted as a text search. A path that does not exist but holds `*`, `?` or `[` is a glob
   the shell expands (`docs/plan/*.md`): it is judged by the paths it matches, and refused when it matches none or
   more than 2,000. In a switched-on worktree with no graph yet, see "First use" below. (The first specification also asked for an `also: ananke context
   literal "TEXT"` hint on such an allowed search; it is not built in 0.4.0.)
   **6a. A ranged read inside one definition (P28).** A range (the Read tool's `offset`/`limit`, `sed -n A,Bp`,
   `head -n N`, `tail -n +K`, or these behind `cat FILE |`) of a Python file whose non-blank lines all lie in one
   function, method, or class without methods, with a name in `names.txt` → **refuse**, unless this agent asked
   `symbol` for it (or for its class) in this session or recorded a miss for it or the file. An answer opens the lines
   it shows (P31): for a definition over 400 lines, its first 400, and with `--part N` or `--from LINE` that slice.
   Lines past the cut are refused with ``Run `ananke context symbol NAME --path P --from LINE` (at most 400 lines, always
   current)`` until their slice was asked for or a miss was recorded, which opens the whole definition:
   ```
   ananke: these lines of P lie inside NAME (lines A-B). Run `ananke context symbol NAME --path P` (its whole source, always current); a ranged read of it is allowed after that.
   If that does not answer: ananke context miss "<what you need>" --target NAME   — then read it.
   ```
   The definition is found by the indentation of the text on disk, not from the graph, so an edited file is judged
   as it is now. Lines at module level, in a class body with methods, or in two definitions stay allowed, and so does
   whatever the indentation leaves in doubt. `range_reads` makes it a nudge or turns it off. A function nested in
   another counts as the outer one.

   **6b. Exports (P28).** A read or search whose path lies in a folder `context export` wrote (the nearest marker
   upwards, unless a `.git` comes first) follows steps 5, 6 and 6a with the settings, names and board of the
   repository the marker names, and every command in the refusal carries `--rev COMMIT --project REPOSITORY`. An
   `outline` or `symbol` asked with `--rev` opens the file or definition there (any `--rev`; the commit is not
   compared), not the file on disk. What the repository allows (small files, ranges over several definitions, plain
   text) is allowed in the export too, and counted. A marker that is malformed or names no repository changes nothing.

   **6c. A text diff (P28).** `git diff` or `git show` that shows a patch, with more than `diff_limit` changed lines in
   Python files, and no `changed` answer for the same two commits for this agent → **refuse**:
   ```
   ananke: this diff has N changed lines in K source files. Run `ananke context changed --base A --head B` first: each changed definition with what it does now and no longer does, its callers, new refusals and tests, in about 2,500 tokens (one file or definition: `--only X`). The text diff is allowed after that.
   If that does not answer: ananke context miss "<your question>" --target A..B   — then diff.
   ```
   The size comes from `git diff --numstat` (or `git show`) over the same commits and paths, run by the guard without
   external diff or text conversion programs and given up after 0.6 s (allowed). The two commits are compared by id,
   so any spelling matches; `git show C` is C's parent to C; a diff of the working tree or the index has the working
   tree as its head. Only Python lines count towards the limit because `changed` reads only Python; N counts every
   source file. Never touched: `--stat`, `--name-only` and the other options without a patch, documents, a diff under the limit,
   one written to a file, one piped into anything but a pager, `cat`, or `head`/`tail` over the limit, `git log -p`,
   `git show C:FILE`, `git show` of several commits, diffs with `-S`, `-G` or `--relative`, and words the shell still
   has to expand. The diff is found anywhere on the line; the rest of the line is judged as without it.
7. **Edit/Write** (Edit, Write, MultiEdit, NotebookEdit, apply_patch, create) of a path, by the claim rule of
   [§2.3](#23-planner-and-claims-ananke-work-c): when this worktree's task has claims, outside the claim and held by another task →
   **refuse**:
   ```
   ananke: P is claimed by TASK2 (worktree W, until HH:MM). Your task TASK1 owns: <up to 5 paths>, ...
   Ask the coordinator to hand it over, or plan the change for after TASK2.
   ```
   (`, ...` appears only when the task owns more than five.) Outside the claim and free → **refuse**:
   ```
   ananke: P is not in TASK1's claim. If it belongs to this task: ananke work claim TASK1 --add P   — then edit.
   ```
   No task for this worktree and the path held by another task's live claim → **refuse**:
   ```
   ananke: P is claimed by T1 (worktree W, until HH:MM). This worktree has no task. Claim your own files under a task id (ananke work claim <task-id> --files <file>), or ask for a handover (ananke work handover T1 --to <this worktree>).
   ```
   No task and the path free, or no board → allow. A board that is there but cannot be opened → allow, with
   `ananke: could not check the claims on P (...); going ahead.` shown as context. The claim check does not depend on
   the graph.
8. Otherwise allow; count the action (whole read / ranged read / text search / edit). In `advise` mode refusals
   are counted as `*_advised` and the message is shown where the client shows one; the action is allowed.

P is always repository-relative. When the session does not run in the worktree's top folder (a sub-folder, or
another repository's worktree), every command in a refusal text gets ` --project <worktree>` so it works from
there, and the guard reads `--project` back when the agent runs it.

**Bare-name searches.** A closed list. Every pattern of the search (several `-e`/`--regexp` are read one per line,
as grep reads them; `-f FILE` is unknown and allowed) and every alternative in it (`A|B`, `A\|B`, and
`PRE(A|B)POST` with `(?:…)` or `\(…\)`) must take this form, after `\b`, `\<`, `\>`, a leading `^` and a trailing
`$` are dropped and `\s*`, `\s+`, `[[:space:]]*`, ` *` read as one space: an optional keyword (`def`, `async def`,
`class`, `fn`, `func`, `function`, `import`), an optional receiver (`self.`, `cls.`, `this.` or `.`, the dot escaped
or not), the name, an optional `(` or `\(`. So `grep -rnE 'load|save'`, `rg -e a -e b`, `'\b(a|b)\b'`,
`'^\s*def name\s*('` and `'self\.name'` are bare-name searches; `'name.*other'`, `'name ='`, `'[nN]ame'`,
`'name\w*'` and plain words are not. `|` counts as alternation in every searcher (in a basic `grep` it is a literal
bar; a search for that text is rare and a miss unlocks it). A miss for any of the names found unlocks the search.
`find P… -exec SEARCHER … {} +` and `find P… [-name G] | xargs SEARCHER …` (also `git ls-files [P…] |`) search
the producer's paths, with `-name`/`-iname` globs as include filters; other producers (`ls | xargs grep`) and xargs
options outside its closed list are not taken as searches.

**Searches that read a pipe.** A search program of the list above (not `git grep`) with no file operand (or only
`-`) and no recursive flag (`-r`, `-R`, `--recursive`, `-d recurse`; for `ag` and `ack` also `--recurse`), on the
reading side of a pipe, reads the pipe and is judged by what feeds it: allowed (`pytest 2>&1 | grep -E 'FAILED|name'`,
`git log --oneline | grep name`), unless an earlier command of the pipeline is on this closed list of commands that
pass source text through, which keep their judgement: `cat`, `less`, `more`, `bat`, `nl`, `head`, `tail`, `sed`,
`awk` printing a file, and `sort`, `tac`, `uniq`, `cut`, `strings`, `xxd`, `od` given a file and `tr … < F` (a code
name then follows the whole-read rule of step 5 for that file; plain text is a text search; `xxd -l N` and
`od -N N` print a counted number of bytes and are not judged, like other byte counts); `git show REV:path` and `git cat-file … REV:path` (a search of that path); `git blame`/`annotate` (a search
of the file); patch output of `git diff` or `git show` (unless `--stat`, `--name-only`, `-s` and the like),
`git log -p`/`-L`, `git format-patch --stdout` (a search of the project); `find … -exec cat` and `xargs cat` (a search of
find's paths, or of the project). Outside a pipe nothing changes: `grep`, `egrep` and `fgrep` with no operand read
their input but stay a search of the project, and `rg`, `ag` and `ack` search the working folder. An input
redirect (`grep name < src/m.py`, `<<<`) is not a pipe. An **inverted** match on a pipe (`-v`, `--invert-match`, in
any flag cluster) prints the input minus some lines, so it shows no more than the producer alone: the pipeline
before it is judged as if it ran alone (`git diff … | grep -v X` as `git diff …`, allowed; `cat F | grep -v X` by
the read rule of F). With a file operand or a recursive flag it is a search as before.

**Switched on.** The guard hook may be installed at user level, so it runs before tool calls in every repository on
the machine. It refuses (or advises) only in a worktree where Ananke is switched on; one function decides
(`ananke.plexus.guard.core.switched_on`), for reads, searches and edits alike. A worktree is switched on when any of
these holds:

1. **The graph was built here**: `.ananke/context/names.txt` exists.
2. **The settings name an enforce mode**: `enforce = "deny" | "advise" | "off"` in `pyproject.toml`
   `[tool.ananke.context]` or `.ananke/config.toml` `[context]`. Another setting alone (`read_limit`, say) does not
   switch it on.
3. **`ananke context enable` recorded state for the repository**: a file `enable-<worktree>.json` in
   `<common-git-dir>/ananke/`, written by every `enable` but a dry run (with or without flags, also when no file
   had to change), for this worktree **or any other worktree of the repository**, so a new agent worktree of an
   enabled repository is guarded from its first call. `disable` removes the state. Outside git nothing is recorded
   (there is no worktree for the guard to switch on).

`ananke context status --guard` answers "is it on here, and why?" without changing any file: switched on or not, by
which source, the enforce mode, and every hook file that runs the guard (user level and project level, judged by the
rule of §3.2), with a note when one client runs it from more than one file.

Anywhere else every read, search and edit is allowed, with no board created and no file written. An enable state
file that is there but cannot be read (not JSON, wrong version, a link, no permission) does not switch the worktree
on; it is counted as a `hook_failure` (`EnableStateUnreadable`) on a board that already exists, and no board is
created to record it. Graph commands and misses are still counted in any git worktree.

**First use: switched on, no graph yet.** A new worktree has no `names.txt` until a graph command runs there. Then a
whole read of a big source file is refused with the outline message of step 5, as when the graph exists. A search
whose pattern is a bare name is refused **once per session and agent**:

```
ananke: this worktree has no code graph yet, so NAME may be a symbol. Run `ananke context symbol NAME` first: the first time it builds this worktree's graph (1-2 s if another worktree of this repository has built one, otherwise several seconds) and shows NAME's source; `ananke context callers NAME` then shows who uses it.
If it is plain text, search again (this is asked once), or: ananke context miss "<your question>" --target NAME   — then search.
```

That agent's later searches are allowed (nothing is locked); a miss with `--target NAME` seen by the hook unlocks
the name at once. The "once" is kept in the ledger as event `graph_needed` (a count, no content). Once the graph is
built the rules of step 6 apply. The hook never builds the graph itself. The first `symbol` in a new worktree took
0.50 s on the example project with the shared cache warm; the P7 package measured about 1.4 s in a second worktree
of a repository of about 600 files with a warm shared cache, and 5–7 s for a first build with no shared cache (load
19).

**Which commands leave `names.txt`.** Every command that builds or loads the graph: `map` (also `map --rank`),
`outline`, `symbol`, `callers`, `ask`, `eval`, `observe`, `tests`, `config`, `benchmark`, and the tool-server tools
`ananke.context.map|outline|symbol|callers|tests|config|ask`. These do **not**: `literal`, `constant` and `table`
(they answer from per-file facts and never build the graph) and `refs`, `replace`, `insert` and `rename` (they build
the graph in memory without writing). After only those, the first bare-name search is refused once with the build
command, as above. `ananke graph build` left no `names.txt` in a scratch run; the other `ananke graph` commands
and the `ananke.graph.*` tools were not examined for it.

**Shell ranges.** The shell classifier treats these as reads:

| form | treated as |
|---|---|
| `cat`, `less`, `more`, `bat`, `batcat` FILE | whole read |
| `head FILE` (10 lines), `head -N`, `head -n N`, `head -nN`, `head --lines=N`; `tail` the same | ranged read of N lines; **N above `read_limit` is a whole read** |
| `tail -n +1`, `tail -n+1`, `tail +1` | whole read |
| `head -n -K` (all but the last K lines) | whole read |
| `sed -n 'A,Bp'`, `sed -n 'Ap'`, several joined by `;` | ranged read of the lines named; **more than `read_limit` lines is a whole read** |
| `sed -n '1,$p'` | whole read |
| `cat FILE \| head …`, `\| tail …`, `\| sed -n …`, `\| awk 'NR…'` | as the second command |
| `bat -r A:B`, `awk 'NR>=A && NR<=B'` | ranged read, of any width |

Stated limits, allowed as ranged reads or not recognised at all: `tail -n +K` and `sed -n 'K,$p'` with K above 1
(the width is unknown); `head -c N` and `tail -c N` (bytes); `awk` and `bat -r` ranges of any width; the client's
own Read tool with `offset`/`limit` (always a ranged read, whatever its width: step 6a may still refuse it); and anything else: `python -c`, `perl`, `ruby`,
`node -e`, `xargs cat`, `cp FILE /dev/stdout`, `dd`, editor scripts, `while read` loops, `git show HEAD:FILE`,
`git cat-file`, `nl`, `od`, `strings`, `cut`, `paste`, redirection into a reader (`< FILE`), process substitution
and commands built from variables set outside the line or from command output (those set in the line are resolved:
"Shell forms" below). The classifier is not a sandbox (§5). Checked in a scratch run at
`read_limit = 20` on a 50-line file: refused `head -n 500`, `head -n30`, `head --lines=30`, `tail -30`,
`tail -n +1`, `sed -n 1,500p`, `sed -n '1,15p;20,40p'`, `sed -n '1,$p'`, `cat FILE | head -n 500`; allowed
`head -n 10`, `head --lines=10`, `sed -n '1,10p;12,15p'`, `tail -n +5`, `sed -n '5,$p'`, `head -c 9999`,
`tail -c 99999`, both `awk` forms, `bat -r 1:40`, `nl`, `git show HEAD:FILE`, `python3 -c`, `cat < FILE`.
`tail +1` and `head -n -K` rest on the package's tests.

**Shell forms.** Before it classifies a command, the classifier resolves the forms below, in the same way for graph
commands (counted, an `outline` marks its file, a `miss` unlocks) and for the reads and searches it refuses:

| form | resolved as |
|---|---|
| `NAME=value`, `export NAME=value`, `readonly NAME=value` (quoted or not) earlier in the line, separated by `;`, `&&` or a newline, then `$NAME`, `${NAME}` or `"$NAME"` in a later command, as the program or an argument (`A=/x/ananke; $A context outline F`, `C=cat; $C F`, `F=src/big.py; cat "${F}"`, `D=src; cat $D/big.py`, `K=5000; head -n $K F`) | the value; the last assignment wins |
| a value with `$(`, a backtick, another `$`, a space, or empty; an assignment inside parentheses, in a pipeline, after `\|\|` or before `&`; a name touched by `unset`, `read`, `declare`, `local`, `for`, … | unknown: left as written |
| `NAME=value cmd` (the assignment is for `cmd` alone, after its words are expanded) | not used for `cmd`'s words, as in the shell |
| `'$NAME'`, `\$NAME` | a literal `$`, not resolved |
| leading `NAME=value` pairs; `env` with `-i`, `-`, `-0`, `-u NAME`, `--unset=NAME`, `NAME=value`, `--`; `command [-p]`; `nice [-n N \| -N]`; `time [-p]`; `nohup`; `exec [-c] [-l] [-a NAME]`; `builtin` | skipped: the next word is the program (a closed list; another prefix such as `sudo`, `timeout`, `xargs`, `stdbuf`, or an option not listed such as `env -C`, `command -v`, ends the skipping) |
| the program's base name is `ananke` (any folder, after resolution) | `ananke` |
| the program is a variable the line does not set (`$A context outline F`), followed by exactly `context` and a graph command or `miss`, with no `>` into a file | that graph command or miss |

The last row works one way only: it can add a graph count, an outline mark or a miss unlock, never make a read,
search or edit harmless. A command whose program is an unresolved variable was `other` (allowed) before, and still
is when the words after it do not have the shape. Stated limits: a value that is not resolved stays as written, so
`cat $F` with `F` set outside the line is a read of a file literally named `$F` (none: allowed, as before);
`$C FILE` with `C` set outside the line is not recognised (allowed, as before); `ananke work …` is not a guard action
in any form; `uv run` with options that take a value (`uv run --project D ananke …`) and `python -m` with other
options are not recognised as graph commands.

Subagents: unlocks, last refusals and outline marks are kept per session **and agent**, so a subagent's outline or
miss does not count for the main agent and the main agent's does not count for subagents. An event without an agent
id belongs to the session's main agent.

Measured answer time: see [§4](#4-measured).

### 3.2 What `context enable` writes per client

New flags; without them `enable` writes the files it did before (its result keys unchanged, plus `notes` when no
file had to change). Every `enable` but a dry run records the enable state (§3.1, "Switched on"); run twice, the
second run changes no byte and says `already switched on here: nothing changed`.

| flag | effect |
|---|---|
| `--hooks` | the guard, per client, in the client's project hook file (below); written only when `ananke-guard` is on `PATH`, else skipped with a message |
| `--tool-server` | an `ananke` tool-server entry running `ananke serve-mcp --project .` in the client's project file |
| `--git-hooks` | `pre-commit` and `pre-push` claim checks (§3.3) |
| `--enforce` | all three, and a stronger instruction block (replacing the plain one between the same markers) that names the read rule, the `read_limit` and the miss command |
| `--user` | write the clients' user-level files instead of the project's; refused (`INVALID_REQUEST`) without `--hooks`, `--tool-server` or `--enforce` |
| `--project-hooks` | with `--hooks`: write the project hook even when a user-level hook already runs the guard (below); refused without `--hooks` or `--enforce` |

| client | `--hooks` writes | refusal | `--tool-server` writes |
|---|---|---|---|
| claude-code | `.claude/settings.json` (`--local`: `.claude/settings.local.json`) `hooks.PreToolUse`, matcher `Read\|Grep\|Glob\|Bash\|Edit\|Write\|MultiEdit\|NotebookEdit\|mcp__ananke__.*`, command `ananke-guard claude-code` | exit 2, reason on stderr; advise mode adds context, never a permission decision | `.mcp.json` `mcpServers.ananke` |
| codex | `.codex/hooks.json` `PreToolUse`, matcher `Bash\|exec_command\|shell\|apply_patch\|Edit\|Write\|.*ananke.*`; applies to trusted projects only, and `enable` says so | exit 0 with `hookSpecificOutput.permissionDecision: "deny"` and the reason | `.codex/config.toml` `[mcp_servers.ananke]` (an inline `mcp_servers = {…}` is left alone with a message) |
| copilot | `.github/hooks/ananke.json` `preToolUse` | exit **0** with `permissionDecision: "deny"`, `permissionDecisionReason` (this client blocks on any non-zero exit) | `.vscode/mcp.json` `servers.ananke` (`"type": "stdio"`) |
| kiro | `.kiro/hooks/ananke-guard.json`, Pre Tool Use for `read`, `write`, `shell` | exit 2, reason on stderr; advise text on stdout | `.kiro/settings/mcp.json` `mcpServers.ananke` |
| cursor | `.cursor/hooks.json` `preToolUse`, `beforeShellExecution`, `beforeReadFile` | exit 0 with `{"permission": "deny", "agent_message", "user_message"}`; every answer is JSON. No hook exists before an edit, so claims rely on the git hooks there | `.cursor/mcp.json` `mcpServers.ananke` |
| amazon-q | nothing: `--hooks` prints `amazon-q: no first-party deny contract confirmed; skipped` | — | `.amazonq/mcp.json` `mcpServers.ananke` |

**Not verified against a running client.** No hook adapter was exercised against a live assistant during the 0.4.0
build. Claude Code's adapter follows that client's documented hook input. For the other four, `enable --hooks`
prints a note per client, and these points rest on notes, not on a run:

| client | not verified |
|---|---|
| codex | the field names of the hook input; whether the reason reaches the model |
| copilot | the keys of a hook entry (`bash`, `timeoutSec`) and of the input (`toolArgs`, `toolName`, `sessionId`) |
| kiro | the whole hook input (tool name, input, session, folder) |
| cursor | the fields of the hook input (`hook_event_name`, `conversation_id`, `workspace_roots`, `command`, `file_path`); reports that `beforeReadFile` does not fire in one of its agent modes |

Every adapter reads several spellings of each field and treats anything it cannot read as `other` (allowed).

**One hook, not two.** Before it writes a project hook, `enable --hooks` reads (never writes) the client's
user-level hook file (`~/.claude/settings.json`, `~/.codex/hooks.json`, `~/.copilot/hooks/ananke.json`,
`~/.kiro/hooks/ananke-guard.json`, `~/.cursor/hooks.json`). When a hook there already runs the guard for every tool
the project hook would cover, no project hook is written and `skipped` names the file. "Runs the guard" is a closed
rule: an entry at the place the project hook would take (claude-code and codex `hooks.PreToolUse[].hooks[]` of type
`command`, with its `matcher`; copilot `hooks.preToolUse[].bash`; kiro `hooks[]` with trigger `PreToolUse` and
`action.command`, per category; cursor `hooks.<event>[].command` for each of its three events) whose command's
first word is `ananke-guard` or a path whose last part is `ananke-guard`, and whose second word is this client.
Another program with a similar name, a wrapper (`sh -c …`, `env …`), an entry under another key, a hook on other
tools only, `disableAllHooks: true`, or another client's name do not count, and the project hook is written. A user
file that cannot be read (not a regular file, over 1 MiB, not UTF-8, not a JSON object) counts as no usable hook,
with a note.

With `--user`, the same entries go to the user-level files under `$HOME`. Claude Code keeps its user-level tool
servers in a file the client manages itself, so that one entry is skipped with the client's own command named. A
file that is not valid JSON or TOML is left alone with `SETTINGS_UNREADABLE`, and nothing is written. Hooks are read
at session start: `enable` prints `start new sessions to pick this up`.

**What enable keeps, so disable can undo it.** Per file it changed, `enable` records a hash of what it wrote, a hash
of the file before, and one way to restore it:

| kind | when | what is kept |
|---|---|---|
| `remove` | `enable` created the file | nothing |
| `splice` | `enable` only inserted text (an instruction block, the TOML server table, appended JSON) | the lengths of the unchanged head and tail, and the whitespace dropped between them |
| `copy` | `enable` rewrote the file (a JSON file in another layout), **inside git only** | the earlier text, in `<common-git-dir>/ananke/enable-<worktree>.json` (mode 0600 in a 0700 folder) |
| `structural` | the same, outside git | nothing; `disable` takes out only Ananke's entries |

Outside git the record is `.ananke/enable.json` and holds hashes, lengths and whitespace only. A second `enable`
rebuilds the bytes from before the first, so one `disable` still goes back to the start.

### 3.3 Git hooks (any harness)

`--git-hooks` (and `--enforce`) install claim checks where git reads hooks: the common git dir's `hooks` folder (also
from a linked worktree), or `core.hooksPath` when the repository's own config sets it. A `core.hooksPath` from the
global or system config is refused with a message (hooks there would run for every repository). `hooks install`
uses the same rule, which fixes hooks installed from a linked worktree that git never ran.

| stage | runs | refusal |
|---|---|---|
| pre-commit | `ananke work check --hook pre-commit` (the staged files) | `ananke: these staged files are outside TASK1's claim: P (held by TASK2), Q (free). Claim them (ananke work claim TASK1 --add Q) or unstage them.` exit 1 |
| pre-push | `ananke work check --hook pre-push` (the branch against its upstream, else `origin/HEAD`) | the same for the branch's whole diff; exit 1 |

- **Fails open, fails closed.** The check fails **open** on its own errors (a broken board, git failing, no upstream
  to compare with, `ananke` not on `PATH`): it prints `ananke: could not check the claim (...); going ahead` on
  stderr and the commit or push goes ahead. It fails **closed** (exit 1) only on a real finding.
- Scripts: shebang first, then `# ananke-managed-hook`; no path or caller text inside; the backup is found from
  `"$0"`. Managed hooks of the older layout (marker first) are still recognised.
- Someone else's hook is chained: kept as `<stage>.ananke-backup` and run first, and its failure stops the commit.
  When a backup already exists or a link is in the way, that stage is skipped with a message. `disable` (and
  `hooks uninstall`) rename the original back: same bytes, same mode. A hooks folder, hook or backup that is a
  symbolic link is never written through.
- With `hooks install`'s full hook already there, `--git-hooks` leaves it and turns on a `claim-check` entry in its
  pre-commit and pre-push stages (a flag in `<common-git-dir>/ananke/hooks.json`); without the flag those stages
  run exactly what they ran before.
- No claim for the worktree → exit 0. `git commit --no-verify` still works (git's own escape hatch); the ledger
  cannot see it, and `work check` at merge time can.

### 3.4 Tool server additions

Read-only: `ananke.context.literal`, `.constant`, `.table` (`verb`, `column`), `.config`, `.tests`, `.attribute`
(`name`, `class`, `path`), `.handlers` (`exception`, `path`, `broad`), `.fileops` (`path`, `kind`, `writes`), `.inherits`
(`name`, `path`), `.params` (`name`, `annotation`, `default`, `path`), `.ask`, `.miss`, `.usage`, `key`/`value`/`keys`
on `.constant`, `history` on `.literal`, `.symbol` and `.table`, `.flow` (`name`, `returns`, `depth` 1-3, `path`, `forward`, `tables`, `check`),
`.calls` (`to`, `from` (at most 200), `from_file`, `from_class`, `path`), and `with` on the existing `.callers`;
`ananke.work.plan`, `.list`, `.check`. `rev` on `.outline`, `.symbol`, `.callers`, `.literal`, `.constant`, `.table`,
`.attribute`, `.handlers` and `.tests`; `against` on `.outline`, `.symbol` and `.callers`; `path` on `.tests` (0.4.0,
P15). Mutation (only with `serve-mcp --allow-mutations`): `ananke.work.claim`,
`.release`, `.handover`. Existing tools unchanged. Both the JSON-RPC server and the older action protocol list and
gate them. `ananke.work.plan` takes `tasks` as JSON text or a file inside the project and never writes the board.

### 3.5 `disable`

`ananke context disable [--dry-run] [--user]` removes, for every client: the instruction block, the SessionStart
hook, the guard hook entries, the `ananke` tool-server entries, the claim-check git hooks (restoring a chained
original), the claim-check flag, and the exclude lines. A file that `enable` wrote and nobody changed since is put
back byte for byte (or removed when `enable` created it, with the folders it created); otherwise only Ananke's
entries are taken out.

- **A closed list.** Every write, removal and folder removal goes through one gate that allows only the files
  `enable` documents (the clients' hook, server and instruction files, `.claude/settings(.local).json`,
  `CLAUDE.local.md`, `.git/info/exclude`) and, with `--user` or a trusted record saying `enable --user` wrote them,
  the user-level files. A recorded entry naming anything else is reported as `ignored: not a file enable writes`
  and left alone. Nothing is written through a link.
- **User-level files.** Touched only when the record, read from the common git dir and private to this user, says
  `enable --user` wrote them, or when you pass `--user`. When an untrusted record says so, `disable` leaves them and
  says to run `ananke context disable --user`.
- `--dry-run` lists and changes nothing, each file once, exactly as the real run would act on it.
- It leaves the shared cache and the board, which are data, not configuration. Remove them with
  `ananke context cache clear` and `ananke work release TASK` for each task (`work release --all` is not built in
  0.4.0).

## 4. Measured

Every figure below was measured during the 0.4.0 build. Figures from private repositories are given only as
aggregates or ranges over "private repositories used for measurement"; their question sets are not published.

**Recall on the synthetic fixture** (`tests/fixtures/graph_first/eval.json`, 49 questions, expected symbol in the
first 3), measured for this page on commit `af1a7c1`:

| class | cases | `ask` before 0.4.0 work | `ask` 0.4.0 | question commands 0.4.0 |
|---|---:|---:|---:|---:|
| config | 6 | 1.000 | 1.000 | 1.000 (`config`) |
| doc | 6 | 1.000 | 1.000 | — |
| dynamic | 6 | 1.000 | 1.000 | 1.000 (`literal`) |
| list | 6 | 0.250 | 1.000 | 1.000 (`constant`, `tests`) |
| sql | 6 | 0.833 | 1.000 | 1.000 (`table`) |
| string | 7 | 0.714 | 1.000 | 1.000 (`literal`) |
| task | 6 | 0.833 | 1.000 | — |
| tests | 6 | 1.000 | 1.000 | 1.000 (`tests`) |
| **all** | 49 | **0.827** | **1.000** | |

`ask` 0.4.0 used 8,009 tokens for all 49 answers against 78,944 for reading every file that holds a question word
(saving 0.899). The fixture is small (17 files) and its questions share words with the code, so it is a regression
gate, not evidence of quality on real code. The "before" column was measured on the commit that added the fixture.
With the resolver changes of P8 (§5) recall is unchanged and the 49 answers use 8,762 tokens: more callers resolve,
so answers list more of them.

**Recall on real questions** (mined from what agents searched for; expected symbol among the first 3 rows):

| measure | before | 0.4.0 | target | met |
|---|---:|---:|---:|---|
| string facts through `literal`, private repositories (20 questions) | 0.15 | 1.000 | 0.85 | yes |
| lists through `constant`/`tests`, private repositories (15) | 0.00 | 0.911 | 0.80 | yes |
| config through `config`, private repositories (7) | 0.29 | 1.000 | 0.80 | yes |
| tests through `tests`, private repositories (20) | 0.075 | 0.600 | 0.60 | yes, at the line |
| SQL tables through `table`, private repositories (32 questions) | — | 0.885 | 0.75 | yes |
| SQL tables through `table`, Ananke's own repository (8 questions) | — | 1.000 | 0.75 | yes |
| every class through `ask`, private repositories, per repository | 0.12–0.31 | 0.56–0.77 | 0.55 overall | yes (0.645 over all 91 questions) |
| `task` class through `ask`, a held-out hand-written set on Ananke (10) | 0.45 | 0.90 | 0.70 | yes |

SQL tables: a name counts as a table only when a `CREATE TABLE` string in the tree declares it. Every loss at top 3
is a question with two or three expected names, because `table` lists writers and readers alternately and has no
option to show only one kind; all expected names were within the first 6 rows. The tests class: when several tests
call the target directly, the order among them is path order. The other figures in this table were measured on
commits `30bc848` (facts), `481e3de` (ranking) and `af1a7c1` (tables).

**Prediction** (the last 30 multi-file commits of each repository, each commit one task seeded with its first file;
co-change from the commits before each one only):

| measure | baseline (graph walk, depth 1, both directions) | 0.4.0 | target | met |
|---|---|---|---|---|
| ranked `whatif` top 8, private repositories | recall 0.26–0.65, precision 0.05–0.06 | recall 0.20–0.29, precision 0.115–0.174 (best weight, in-sample) | precision ≥ 0.15 at recall ≥ 0.30 | **no** |
| ranked `whatif` top 8, Ananke | recall 0.45, precision 0.08 | recall 0.37, precision 0.163 | same | yes |
| planner, default weight 1, private repositories | as above | recall 0.15–0.29, precision 0.10–0.16 | same | **no** |
| planner, default weight 1, Ananke | as above | recall 0.37, precision 0.153 | same | yes |

Precision roughly doubles against the graph walk; recall falls because at most 8 files are kept. The planner's
prediction is a likelihood, which every plan says; claims and `work check` keep edits apart. Measured on commits
`481e3de` and `722f531`.

**Speed**:

| measure | before | 0.4.0 | target | met |
|---|---:|---:|---:|---|
| one-line edit, then `outline`, Ananke (load 22–26) | 2.78–2.90 s | 0.77–0.79 s | ≤ 1.0 s | yes |
| first `outline` in a new worktree, cache warm, Ananke | 3.23–4.08 s | 0.78–1.21 s (median 0.98) | ≤ 1.2 s | 2 of 3 runs |
| the same two, private repositories | 2.09–3.05 / 2.45–3.44 s | 0.63–0.89 / 0.94–1.11 s | ≤ 1.0 / 1.2 s | yes |
| per-worktree `.ananke/`, Ananke | 10.6 MB | 8.6 MB | ≤ 10 MB | yes |
| guard, process start to exit, 1,000-event replay on a copy of Ananke | — | P50 57.2 ms, P95 70.7 ms | P50 ≤ 60, P95 ≤ 150 ms | yes |
| guard, synthetic replay | — | P50 50.0 ms, P95 61.1 ms (an earlier run at higher load: P50 62.7 ms) | same | yes in the last run |
| `work claim` / `work check --staged`, a copy of Ananke, through the full command tree | — | 343–437 / 364–399 ms | ≤ 300 ms | no |
| the same through `ananke work` (its own entry), as shipped | — | median 97 / 114 ms | ≤ 300 ms | yes |
| `ask`, warm, new question, Ananke | 0.77 s | 0.74–0.75 s | ≤ 1.0 s | yes |
| question commands, warm, whole process, Ananke | — | 0.38–0.62 s | ≤ 0.8 s | yes |

Both guard replays refused no ranged read and no plain-text search. The claim and check times were measured for
this page on commit `af1a7c1` at load 16; the others on commits `4e0dd5f` (cache), `10afda0` (guard), `30bc848`
(questions) and `481e3de` (`ask`), at the loads given in brackets where known.

**The guard under load** (P16). A seeded scratch repository of 400 Python files (8,695 names), the guard run 1, 4,
8 and 16 at once for 20 s per event kind (a refused read, a ranged read, an edit of a held file, an alternation
search, a `cat F | grep NAME` pipe, and the first call of a new session), on a 32-core machine at a load average of 16–51 (mostly other work). The guard's own work, from its package import
to its answer, used at most 67 ms of CPU time at the 99th percentile of any row; its wall time reached 1.8 s. With the old budget of 120 ms of wall time, 369 of 35,205 calls timed out and
allowed (1.8 % at 1 at once, 3.1 % at 4, 0.7 % at 8, 0.6 % at 16). The waits were SQLite lock waits on opening the
board, behind the exclusive lock a closing connection takes to checkpoint and delete the WAL. With the CPU budget
alone: 88 of 26,058 (the 1.5 s wall cap). With the CPU budget and no checkpoint when a hook's connection closes:
0 of 39,020 (0 of 19,532 at 16 at once); wall P95 44–124 ms, P99 at most 823 ms, the longest call 1.42 s.

**The guard on a machine with a busy disk** (P27). The waits left were the opening of the board (§1.2) and the reading
of module files at start-up. The guard no longer loads `dataclasses` (with it `inspect`, `ast`, `dis` and others),
`typing` or the reader behind `fileops`; `ananke.plexus.records.record` gives its few classes the same behaviour. A
long quoted text is set aside while a command line is split (a quoted script of 130 kB took 0.27 s of CPU time, past
the budget). A refusal that is decided stands when only the closing of the board is late.

## 5. Limits and known gaps

- Python is extracted fully. JavaScript, TypeScript and Rust get symbols and calls as before; **facts (literals,
  constants, config, tables, registrations) are Python only**, and not for notebooks.
- Facts are kept beside the graph, not as graph nodes and edges, so `callers`, `map` and `whatif` do not see them.
- Literals: only the roles above; a string built at run time (f-strings, concatenation, `.format`, `%`) is not a
  literal fact; `literal` finds it among the text mentions, so a fixed part split by a placeholder
  (`"mode=" + m + "&x"` asked as `mode=ro`) or held in a variable first is a text mention only.
- Merge conflicts: only Python files are read side by side, and only the two sides (the base of a diff3 region is
  shown as lines, not parsed); `ask`, `literal` and the other facts commands do not read a conflicted file's sides.
- At a revision (`--rev`, P15): Python files only (JavaScript, TypeScript, Rust and notebooks are not read, and
  `%%writefile` files are not made); the import roots come from the folders' marker files on disk, not at the
  commit; ORM models and migrations are not read for `table` (said in the answer); `config`, `ask` and `map` take
  no `--rev`. `--against` is on `outline`, `symbol` and `callers` only, compares rows without line numbers, and
  does not compare rows past an answer's row limit. A graph at a commit is joined again for each question (its
  fragments are cached by blob, the joined graph is not).
- `callers .NAME` / `attribute .NAME`: receivers are not resolved (a use through any object is listed), at most
  200 files, `getattr` only with the name as a literal; the 40-row limit cuts long answers (files past it keep their
  counts).
- Builtins and `fileops` (P17): a call through another name bound to the builtin (`f = open; f(p)`, `from builtins import open as o`) is not followed (the assignment or import line is listed); `getattr(builtins, "open")` and `globals()` tricks are not seen; a walrus in a comprehension is taken to bind in the comprehension; the guard adds its two hint lines only to a search it already refuses (a builtin's name that no project symbol has is not refused). `fileops`: method forms are matched by name (a project method named `open` or `touch` is listed as one), an imported module's other functions (`tarfile.open` excepted, it is in the table) are not; Python files only; on the tool server since P19.
- P19 questions: `constant --keys` reads literals only (see above); `inherits` sees module-level classes through the graph and nested classes only by the written name of their base, resolves a base only as the graph does (a base made at run time or through an assignment the graph does not follow is "not resolved"), and does not follow metaclasses, `__mro_entries__` or `type(...)`; its `super()` targets are for the zero-argument form in the method itself; `params` reads definitions and calls by name, not by callee (a call of another function with the same keyword is listed); `literal --history` counts lines, not occurrences, and lists no merge commits (as `git log -S` does by default).
- Tables named through a parameter (P23): one hop only (a value the caller itself received as a parameter is
  `cannot tell`, not followed further up); a name rebound in the writer, `.format` and `%` strings are not read;
  `table NAME` matches the full name each writer's callers give. `evalset` answers at a commit, not uncommitted
  edits, and a first run in a new clone builds the graph there (slower than a warm cache).
- `table NAME` with such writers (P24): the facts index is loaded once per question (it was loaded again for every
  imported constant a value came through), and a writer is followed only when its own file or a caller's file holds
  the part as a string or imports a name from a file that does (the only places a value can be read from). Measured
  in one repository with 27 candidate writers: 1.45 s → 1.0 s (0.45 s before P23). What is left is parsing the
  files with run-time SQL writes and walking their functions (about 0.25 s), loading the graph for the call edges
  (0.1-0.15 s) and following the writers whose part some caller's file holds (about 0.15 s).
- `table NAME` with such writers (P25): the rows of every table are read once and kept (`param-tables.json`) under the
  same source state as the graph and the facts index, so an edit, a new, renamed or deleted file, or another commit
  means they are read again; rows read while a file changed are not kept. Which functions have such
  a write is a fact of their file (P27), kept with its others, so a change reads again only the files that have one. Measured in the same repository on a busy
  machine (medians of 8 warm calls, builds taking turns): 1.22 s with P24, 0.60 s now, 0.61 s before P23. The first
  call after a change costs as much as with P24 (the graph is built again for the call edges); at `--rev` the rows
  are read from the commit's blobs each time and kept nowhere.
- `flow --forward` (P22): a value stored in an attribute, a container or a global and read back later is not followed (P24: `self.X` read by another method of the same class is, one hop; P25: of its subclasses and bases too, never past a base the graph does not resolve); a parameter rebound to something else is still followed; calls inside a nested function or lambda of F count as F's; `--tables` names only what the facts attribute to the function itself (not to helpers it does not pass the value to). Attribute receivers: each attribute of a chain is resolved the same way, from what the class's own methods or class body bind (code outside the class that sets it is not read).
- `flow --forward` through the class hierarchy (P25): classes at module level only (the graph holds no nested ones); a
  method replaced by an assignment in a class body, a decorator or `setattr` is not seen; `super(X, self)` starts after
  X in the order of the object's class (P27; before, it was read as `super()`), in `callers` and `inherits` too; a call of a replaced method from another method of a subclass counts
  whether or not that other method runs; at most 50 subclasses, nearest first.
- P21: `calls` binds receivers inside the asked function only (an attribute such as `self.store` or a value returned by another call is not followed); classes are matched by their last name, so two project classes of one name share their methods; `.sql` files are read only when tracked (`git grep`).
- P20 questions: `flow` is one hop per call and never a whole-program analysis; calls through `getattr`, a dict of functions, `functools.partial` or an object of unknown type are not sites (`callers` lists them as possible calls); `nonlocal`/`global` rebinding, attribute values (use `attribute`) and values passed inside `*args` are not followed. `calls` matches by name, not by callee (a method of another class with the same name is a `yes`). Constructed-instance methods: only the three receiver forms above, one file at a time. `--history` does not follow renamed files, reads at most 200 commits of the file, and does not see a `CREATE TABLE` built at run time. Not built in P20 (bound reached): outline's base side as a third column at a merge conflict, `.sql` files in a docs-like folder indexed as SQL, guard lines naming `flow`/`calls`, and the tool-server tools for `flow`, `calls` and the two `--history` forms.
- Module imports by path: `importlib`, `__import__`, star imports and `sys.path` edits are not followed; a bare name
  is taken to bind the file only from files under the module's folder.
- Attribute sites come from the source of the files that mention the name after a dot, in an import or in
  `getattr`/`setattr` (at most 200 files), not from the graph: `map`, `whatif` and `ask` do not see them; an
  attribute set through `**kwargs`, `vars()`, `__dict__` or a dynamic name is not found; a local variable shadowing
  an imported module name is taken as the module.
- Resolution (0.4.0, P8) follows a call through: a local or `self` attribute bound once by a constructor call or an
  annotation (`x = Cls(...)`, `x: Cls`, `self.store = Store()`), a method inherited from a class in the repository
  (`self.m()`, `cls.m()`, `super().m()`), the module a function returns (`mod = _load(); mod.f()`), a function
  imported inside a function, and a module-level alias (`read = other.read`). A base class from outside the
  repository makes an inherited name unknown, never a guess. Both builders (with and without the shared cache) stay
  equal field for field. Still not resolved: dispatch through values (dict tables, `getattr`), receivers bound more
  than once or by a value of unknown type (parameters without annotations, `**kwargs`), and class attributes used as
  instances. `callers` lists calls through such a receiver as `possible call(s) through an object of unknown type
  (not resolved)` — never as edges — then other text mentions.
- Not found is said, never shown as zero: `symbol` and `callers` find module constants (as `constant` does),
  module-level values and nested functions (`outer.<locals>` source and uses inside the outer function); `symbol`
  lists definitions inside functions beside the graph's own, a method of a class written in a function as
  `nested method Class.method (inside outer)` (P26; at `--rev` too since P27; calls of it through an object are not listed); `outline`
  lists module constants; a name that is a table, a string, an attribute or from outside the repository gets the
  reason, the command that answers it and the count of unresolved mentions with the `git grep` that lists them.
  `callers` with no resolved caller says `no caller resolved by the code graph (not proof of none)`.
- No Python source under the folder asked about is said too (P26), with the number of files looked at, the folders
  they lie in and those not entered (links, hidden folders, dependencies): `there is no Python source under NAME/, so
  this says nothing about the name`. The graph reads files git ignores and repositories inside the repository; the text
  searches (`git grep`) do not, so an empty answer names those folders as `not searched as text`.
- The source state that every kept answer is checked against (P26) also counts the source files of ignored folders and
  of repositories inside this one (path, size, time), and works in a folder of the repository: before, a question asked
  from `system/` of a repository could be answered from before the last edit of an uncommitted file. An ignored folder
  with very many files is walked on each question, by the graph's own rules (hidden folders, `node_modules`,
  `site-packages` and virtual environments are not entered).
- `REG("key")(func)` is recorded as a registration (kind `call`); registrations through subscripts of a dict
  (`TABLE[key] = func` inside a function) and keys built at run time are not.
- `literal` names constants that hold a string; strings in other places get their role at question time (§2.1)
  among the files of the first text mentions, Python only; JavaScript, TypeScript and Rust mentions stay text.
- `tests`: fixtures are read for Python only; a fixture defined in a class counts for its whole module; plugin fixtures are not linked;
  `pytest_plugins` and `usefixtures` marks are not read; parametrised fixtures count as one.
- `callers` by import binding: a local name that shadows an import or a builtin inside a function is taken as the
  import; `importlib`, `__import__` and star imports are not followed; at most 200 files are read.
- Who changed a name over time: `literal TEXT --history` (lines holding a text), `symbol NAME --history` and `table NAME --history` (a definition's own text, P20), from git; other history questions stay with `git log`.
- The planner predicts; on the private repositories measured it missed its precision and recall target. Files
  changed together are not always dependent, so recall has a ceiling below 1. Semantic conflicts between disjoint
  file sets are not detected. Plans stored with `--write` record watches, which nothing uses yet.
- `work release --all` is not built.
- The literal hint on an allowed search is not built.
- Claims are advisory where a client has no pre-edit hook (Cursor, Amazon Q) and when `--no-verify` is used; `work
  check` before merge is the backstop.
- The guard recognises common shell read and search forms; a determined script (`python -c "open(...)"`) is not
  parsed. The goal is the default path, not a sandbox.
- A write through a shell variable (`S=/scratch; D=$S/run; … > $D/log`) is judged by every value the line may give the
  name (P27): names within names, the branches of an `if`, the words of a `for`, `HOME`, `TMPDIR` and `$(mktemp)`,
  `$(mktemp -d)`. When all of them are outside the repository it is no edit of it. A name the line does not set, or
  sets from another command (`$(pwd)`, `${X:-/tmp}`), counts as a file of the repository, as before.
- For reads and searches, shell variables are resolved only when the same command line assigns them (one level, nothing evaluated; §3.1,
  "Shell forms"). `$A context <graph command> …` with `A` set elsewhere counts by its shape, which can only add a
  count or a mark; `cat $F` and `$C FILE` with the variable set elsewhere stay unrecognised and allowed, as before.
  Prefixes other than `env`, `command`, `nice`, `time`, `nohup`, `exec` and `builtin` (`sudo`, `timeout`, `xargs`,
  …) hide the command behind them.
- Shell ranges whose width is unknown or not measured (`tail -n +K`, `sed -n 'K,$p'`, `awk` and `bat -r` ranges,
  byte counts) are allowed as ranged reads; the client's Read tool with `offset`/`limit` is always a ranged read
  (§3.1, "Shell ranges").
- `literal`, `constant`, `table`, `refs`, `replace`, `insert` and `rename` do not leave `names.txt`, so after only
  those the first bare-name search in a new worktree is refused once. The `ananke.graph.*` tools and the `ananke
  graph` commands other than `build` were not examined for it.
- A worktree that is not switched on (§3.1) is not guarded at all, even with the hook installed at user level; where
  claims are used without switching the guard on, only the git hooks enforce them.
- Bare-name searches are the closed list of §3.1; a name built by a wider regex (`'name\w*'`, `'[nN]ame'`), a search
  read from a file (`-f`), and searches run through other programs or producers (`ls | xargs grep`, `sudo grep`)
  are allowed as text. "Runs the guard" (§3.2) does not look through wrappers (`sh -c`, `env`) or managed settings;
  such a hook gets a project hook beside it, which `status --guard` shows. `enable` never removes a project hook
  an earlier run wrote when a user-level hook appears later.
- A search reading a pipe is allowed after any producer outside the closed list, also one that prints a file
  (`diff A B`, `paste F`, `python -c …`); of several files given to `cat` only the first is judged, and in a worktree
  with no graph yet `cat F | grep NAME` is asked once like any bare-name search, not judged by the read rule.
- `attribute`, `handlers` and `callers --with` read Python files only, at most 200 files whose text has the word,
  at question time (not graph edges or facts). `attribute` does not follow a value through a local variable,
  `**kwargs`, `vars()` or `__dict__`, a class-body write inside `if`, or nested classes. `handlers` takes the
  relation of a project class from its `class X(…)` line and the graph; a base imported under another name, a
  dynamic tuple (`except ERRORS:`) and `except*` groups are read by name only, and broad handlers are counted from
  the text (`except (Exception, X)` with Exception later in the tuple is not counted). `callers --with` matches the
  callee by its last name, so a method of another class with that name counts; a keyword is matched by position
  only when the name has exactly one definition, and otherwise the filtered-out calls that pass arguments by
  position are counted in a line of their own (`N of the calls filtered out pass arguments by position, not
  matched …`).
- `table --verb/--column` reads the evidence the facts keep and the names after the cut: a column named past the
  first 2,000 characters of those is `cannot tell`, and in a `.sql` file one named after the 120th character is. A
  name counts wherever it stands in the statement, in a `WHERE` or a quoted value too.
- An inverted pipe search is judged by its producers alone; a producer outside the guard's rules (`diff A B`) is
  allowed, as for any pipe search.
- The guard's time budget is its own CPU time; the wall cap of 1.5 s is checked at fixed points and, on the main
  thread of a POSIX process, by a timer that interrupts a sleep or a read. A wait inside one SQLite call (its busy
  handler, at most 2 s when the board is opened, 100 ms after) or a disk the kernel does not let go of ends at the
  next check, so in the worst case later than 1.5 s, still inside the hook entry's own timeout. On Windows only the
  checks bound it. A time-out whose count cannot be written (a busy board, or the cap passing while it is written)
  is not counted.
- Reads and searches are counted by hooks; in a session without hooks only the `ananke` calls themselves are.
- Four of the five hook adapters rest on unverified notes (§3.2); none was run against a live client.
- Not examined in the build: Windows (link checks are skipped there), repositories with submodules or sparse
  checkouts, very long histories (only the last 5,000 commits are mined).
