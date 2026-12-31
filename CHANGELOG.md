# Changelog

All notable changes to Ananke Plexus are documented here.

Format: [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) — [SemVer](https://semver.org/).

---

## [Unreleased]

### Added
- **`context symbol NAME --part N` / `--from LINE`** (P31): the next 400 lines of a definition longer than one answer.
  The line that says an answer was cut prints the exact command for the next slice. The guard opens a ranged read of
  such a definition for the lines an answer showed; for the others it names their slice (or takes a miss, as before).
- **`context doc PAGE`** (P30): the code names, command lines, signatures and stated values a Markdown page writes,
  against the code: not found, found elsewhere, signature or value differs, option unknown, text in no source. With
  `--since REV` only what changed, with `--all` a folder in short. It says nothing about the prose. The answer lists
  the classes that are mostly right and counts the others; `--all-classes` lists them all (P31).
- **The usage ledger counts every call** (P29): each `ananke` process counts itself, with the tokens it printed, so
  chained commands, loops, wrapper scripts and pipes are counted call by call; the guard counts the shell line apart.
- **An agent label** (P29): `ANANKE_AGENT=NAME` names the agent for its calls, reads and searches;
  `ananke context usage --agent NAME` prints its one hand-back line.
- **`context literal` finds what a line search cannot** (P29): strings joined from adjacent literals or written with
  escapes, f-strings and templates across their run-time values (marked partial), wrapped docstrings (with their
  definition), phrases in documents; each answer says what was searched and what it cannot tell. Words need no quotes.
- **`context constant NAME --full`** (P29): the whole value of a module-level table as written, whole rows within
  `--budget`, with the count of what was cut and the command for the rest (`--from ROW`); `--key K` also gives a row
  of a table by its first element, and an entry too long for one line as written.
- **`context tests --mentions TEXT`** (P29): the tests whose source holds a name, a word or a path. `context changed
  --tests-to-run` adds tests that reach the change through a fixture or name it in a string or a parametrised id,
  with the reason after a tab.

### Changed
- **`context constant NAME --keys` prints the keys alone** (P30); the entries, one line each, are part of the default
  answer.
- **`context literal` answers a phrase faster** (P30): one search for all its words, and only the statements that hold
  them near each other are parsed.
- **The usage ledger starts with the first graph question of a repository** (P30), and the usage answer names the
  questions the tool server answered.
- **Refusals print commands that run as printed** (P29): paths are quoted, the whole-read refusal always names
  `--project` and says that a ranged read is allowed after the outline, `work claim`/`handover` name the project from
  another folder, and an export's `miss` no longer carries `--rev`. A test runs every printed command.

---

## [0.4.0] — unreleased (prepared, not tagged)

Graph-first reading and parallel work: the code graph answers more of what coding agents ask, is shared across
worktrees, and can be made the way agents read code; parallel agents get a planner, a claims board and git checks.
Reference: `docs/reference/graph-first.md`; guides: Parallel agents, Saving tokens, Code graph.

### Added
- **Questions the graph answers** (Python; facts kept per file beside the graph):
  - `ananke context literal TEXT [--exact|--prefix] [--path P]`: code that raises, compares, passes or registers a
    string (an error reason, an event type), with its role, then text mentions.
  - `ananke context constant NAME [--candidates] [--path P]`: where an upper-case module name is defined, what it
    holds, its members and who uses it; `--candidates` lists strings of the members' shape in the package that it
    lacks.
  - `ananke context table NAME`: code that writes and reads a SQL table, with the SQL as evidence.
  - `ananke context config KEY`: code that reads a setting or environment variable, and what calls it.
  - `ananke context tests NAME|FILE [--depth 2]`: tests that reach a symbol, file or constant, nearest first.
  - `ananke context attribute NAME [--class C] [--path FILE]`: where an attribute gets its value, with the value as
    written and the default, then its reads inside and outside the class; several classes are listed to narrow.
  - `ananke context handlers EXC [--path FILE] [--broad]`: the `except` clauses that catch an exception (alone, in
    a tuple, or a superclass or subclass, said) and what each does, from a closed list of roles; broad handlers
    counted.
  - `ananke context callers NAME --with KW[=VALUE]`: only the calls passing a keyword or literal value, with counts
    of the calls filtered out and of those it cannot tell; `context table T --verb V --column C` filters on the SQL
    evidence. Use rows from a file with conflict markers say their side (`[ours]`, `[theirs]`, `[outside the
    conflict]`). All also on the tool server; `attribute` and `handlers` count as graph calls in the ledger.
  - Each exits 1 when it finds nothing, ends with its cost line, and takes words instead of a name.
  - **Other revisions** (P15): `--rev REV` on `callers`, `literal`, `constant`, `table`, `attribute`, `handlers` and
    `tests` (as on `outline` and `symbol`): the answer from that commit's tree, read from git's object store through
    the shared fragment cache (an unchanged blob is not parsed again), first line `at REV (commit), not the working
    tree`; nothing is checked out or written into the work tree or the index. `--against B` on `outline`, `symbol`
    and `callers`: the rows only at one side, only at the other, and in both (a short diff for a changed body). A
    REV that is not a plain commit-ish is refused without being echoed. Tools: `rev`, `against`, and `path` on
    `ananke.context.tests`.
  - `callers .NAME` / `attribute .NAME` (P15): every use of an attribute or method on any object, grouped by file
    with a count line. `callers PATH.py`: the import lines of a module file in every form, test helpers under the
    tests folder included; a namesake function no longer hides the module a test file imports.
  - `table NAME --limit N` (P16): up to N rows (1 to 1000) instead of 20, in text and JSON (`total_rows`); the
    cut line says which `--limit` shows them all. `callers NAME --args`: every call with its arguments as written.
  - **Builtins in `callers`** (P17): `callers open` (also `exec`, `eval`, `compile`, `__import__`, `getattr`,
    `print`, ... and `builtins.open`, `io.open`) says it is a Python builtin and lists its calls, other uses and
    import lines; a bare name counts where Python's scope rules give the builtin, decided per scope (parameters,
    assignments, defs, imports, `global`/`nonlocal`, class bodies); bare uses bound to something else are listed,
    not counted; a star import's uses are counted as `N sites not decided`. Project definitions of the same name
    keep their own answer after it, so neither hides the other. `--path`, `--outside`, `--rev`, `--against`,
    `--json` and the tool server as before.
  - **`ananke context fileops [PATH] [--kind K]... [--writes] [--rev REV] [--json]`** (P17): every call of a closed,
    documented table of file-system callables (open/create, remove, rename/link/copy, mode/owner/time, truncate),
    grouped by kind; functions by import binding, the builtin `open` by scope, method forms (`.write_text`, ...) by
    name on any receiver, said in the answer; `--writes` leaves out opens a literal mode proves read-only and marks
    a mode that is not literal. A test keeps the table in the code and the one in the commands reference equal.
    The guard's refusal of a search for a builtin's or a file operation's name names both forms; both count as
    graph calls in `usage`.
- **Ranking.** `context ask` ranks with BM25 over names, docstrings, paths, bodies (code names and quoted strings
  included) and facts, constants included, then a personalized PageRank from the best candidates and `--seed
  FILE|SYMBOL` for questions in plain words or with seeds. `context map --rank [--seed ...]` orders files and
  symbols by importance and lists Rust crates.
- **Co-change history** mined incrementally from `git log` into the shared git folder; `graph whatif --rank
  [--top 8]` ranks the files a change will most likely touch (graph + history; in the JSON report); `graph whatif
  --backtest` reports the co-change baseline and the ranked prediction and honours `-o`.
- **Eval gate.** `context eval --by-class --gate R --gate-class CLASS=R` (exit 1 below a gate, `GATE_FAILED`), and a
  synthetic fixture project and question set covering every class (`tests/fixtures/graph_first/`).
- **Shared, content-keyed graph cache** in `<git-common-dir>/ananke/cache/v1/`: per-file fragments keyed by blob,
  extractor stamp and path, whole-tree packs, a resolve pass equal field for field to the old build, and a fallback
  to the per-worktree build. `.ananke/context/names.txt` and `build.json` on every build. `ananke context cache
  status|prune [--older-than 30d]|clear`.
- **Planner and claims: `ananke work`** — `plan` (likely edits per task, conflicts, waves, chains; `--w-hist`,
  `--write`), `claim` (all or nothing, bound to a worktree, leases), `release`, `list`, `check` (staged, `--base
  REF`, or every uncommitted change, against the claim), `handover`. A board in `<git-common-dir>/ananke/board.sqlite`.
  `ananke work` starts without loading the rest of the command tree.
- **The guard: `ananke-guard CLIENT`**, a second console script (standard library only) for the assistants' pre-tool
  hooks: a whole read of a source file over `read_limit` lines waits for its outline, a search for a known name is
  refused with the `callers`/`symbol`/`constant` command, an edit outside the task's claim is refused; every refusal
  names the next command; it fails open. Settings `read_limit`, `enforce` (`deny`, `advise`, `off`),
  `source_suffixes`, `claim_lease`, `exempt`.
- **Where and from when the guard acts.** It refuses only in a worktree that is **switched on**: its graph was built
  there (`names.txt`), the settings name `enforce`, or `context enable` with `--hooks`, `--tool-server`,
  `--git-hooks`, `--enforce` or `--user` recorded state for any worktree of the repository (`disable` removes it).
  Elsewhere it allows everything and writes nothing. In a switched-on worktree with no graph yet, a whole read is
  refused with the outline message and a bare-name search is asked once per session and agent with the command that
  builds the graph (ledger event `graph_needed`). Every command that builds or loads the graph leaves `names.txt`
  (`map`, `outline`, `symbol`, `callers`, `ask`, `eval`, `observe`, `tests`, `config`, `benchmark`, `handlers` and
  their tools).
- **A live claim binds every other worktree**, with or without a task of its own: the guard refuses the edit and
  `work check` (and the git hooks) the commit or push, with a message naming how to claim or ask for a handover;
  free files stay free for a worktree without a task.
- **`context enable --hooks --tool-server --git-hooks --enforce --user`** for Claude Code, Codex, Copilot, Kiro and
  Cursor (Amazon Q: instructions and tool server only); the hook adapters for Codex, Copilot, Kiro and Cursor say
  which part of the hook format is not verified against a running client.
- **`context disable --dry-run --user`** removes exactly what enable added: files put back byte for byte when
  unchanged, only through a closed list of files, user-level files only with `--user` or a trusted record.
- **Misses and usage**: `context miss QUESTION [--target ...] [--expect ...]` (unlocks the refused read or search in a
  hooked session), `context misses [export OUT.json --labelled-only]`, `context usage [--by session|agent|worktree|day]`
  with the graph share.
- **Tool server**: `ananke.context.literal|constant|table|config|tests|ask|miss|usage`, `ananke.work.plan|list|check`
  (read-only) and `ananke.work.claim|release|handover` (with `--allow-mutations`).
- Docs: the reference `docs/reference/graph-first.md` (as built, with measured figures and known gaps), a new guide
  `docs/guides/parallel-agents.md`, updates to Saving tokens, Code graph, the command reference and the README.
  `examples/graph-first/` with outputs checked by `make examples-check`; acceptance scenarios for the questions, the
  cache, claims and the guard.

- **Answers for recorded misses** (from misses agents logged while working graph-first; each class reproduced on a
  synthetic fixture, `tests/fixtures/graph_first_misses/`):
  - The resolver follows calls through instances (locals and `self` attributes bound once by a constructor call or
    an annotation), inherited `self`/`cls` and `super()` methods, the module a function returns, functions imported
    inside a function and module-level aliases. A base class from outside the repository leaves an inherited name
    unknown. Both builders stay equal field for field.
  - `callers` lists calls through a receiver of unknown type as possible calls (`possible_calls` in JSON), never as
    edges, and with no resolved caller says `no caller resolved by the code graph (not proof of none)`.
  - `symbol` and `callers` answer for module constants, module-level values and nested functions; `outline` lists
    module constants; `symbol`, `callers` and `tests` take `module.name`.
  - A name that is not a symbol gets the reason and the command that answers it (`table`, `literal`, `constant`),
    or the count of unresolved mentions and the `git grep` that lists them.
  - `context table NAME --writes|--reads` (and the tool's `mode`); `literal` names the constants that hold the value
    or list it; `REG("key")(func)` is recorded as a registration (facts version `"2"`).
  - `graph whatif --rank` shows the ranked list in the text report too.
  - The guard allows a search confined to paths that cannot hold source (documentation folders and files).
  - `questions.facts_index(root)` is public.
- **Questions asked in the middle of a merge** (Python files):
  - `outline` of a file holding merge conflict markers (also diff3 style) gives the outline of each side, lines as
    on disk: the regions with the symbols they sit in, every symbol once, marked `differs`, `ours only` /
    `theirs only` and `encloses conflict N`. A side that does not parse is named; when neither parses, the regions
    are the answer. `symbol NAME` prints the body per side; `callers NAME` of a name defined there lists its uses
    from the source. The conflicted bytes have a cache key of their own, so a resolved file never gets that result.
  - `outline FILE --rev REV` and `symbol NAME --rev REV [--path P]`: as at that commit (`MERGE_HEAD`, `HEAD`, a
    branch or id), read with `git cat-file`, nothing checked out or written into the work tree, cached by blob id.
    Only a plain commit-ish is taken (no leading `-`, no range, no path).
- **Attributes.** `symbol`/`callers` of an attribute (`_cache`, `self._cache`, `Class.attr`, `mod.attr`) list where
  it is written, cleared, read, called and imported, with the receiver; receivers of unknown type are listed as
  possible. `callers` of a function adds the uses by import or through the module object (`mod.func(...)`, a second
  call from one caller, the import line, a monkeypatch), and `callers NAME --path FILE` for a file that only uses
  NAME gives the import and the uses there.
- `literal` finds the fixed part of f-strings, concatenations, `.format` and `%` templates and names the enclosing
  symbol (roles `f-string part`, `concatenation part`, `format template`, `%-format template`).
- **Tests and outside calls** (Python):
  - `context tests NAME [--path FILE]`: tests and fixtures from resolved calls, through one fixture (requested by
    parameter name, found by pytest's conftest rule, or autouse) or one helper, each with the fixtures in force; an
    ambiguous name is said with its candidates; a by-name mention counts only for a unique name or where its module
    is imported.
  - `context callers NAME [--path FILE]` for a name from outside the project (`json.loads`, `loads`, `int`) or a
    module: import lines, calls and uses resolved by import binding, marked "defined outside this project".
  - `context callers … --outside PATH` leaves out the uses in a file or folder and says so.
  - P18 (misses replayed from real builds): in a file holding merge conflict markers, `constant`, `literal`,
    `table`, `config`, `fileops` and `callers open` read every side (`ours`, `base`, `theirs`) and each row says
    its side (`FILE:LINE [ours] …`, JSON `"side"`); `symbol` adds the base side; `tests NAME` for a name defined
    only there lists the tests that reach it by name instead of "no symbol, file or constant named".
  - P18: `callers json.loads --path tests` (a library name under a folder); a file or folder with no use of a
    standard-library function says `0 uses of NAME in PATH` instead of "no symbol named"; `symbol`/`callers` of a
    name bound by `import … as NAME` print the binding, then the answer for what it stands for; `literal` with
    several words answers with the code lines holding the whole phrase before falling back to its words.
  - P18 guard: a search refused because a folder of documents also holds a source file adds the line
    `To search only the documents there: add --include '*.md' (a search kept to documents is not refused).`
    before the miss line; every other refusal text is unchanged.
  - P19: `context constant NAME --keys | --key K | --value V`: the entries of a dict, tuple of pairs, `dict(k=v)`,
    list or set constant, one line each, nested one level, bounded with a "more" count; a constant built by `|`,
    unpacking or a comprehension says "not a literal" (facts version 3: older facts are read again).
  - P19: `context inherits CLASS | CLASS.METHOD | .METHOD`: bases in order (library bases named, marked external),
    C3 method order, overrides, subclasses at every level (nested classes by the name of their base); what a method
    overrides, who overrides it and where its `super()` goes for each class below. `Made().method()` resolves.
  - P19: `context params P [--annotation A] [--default D]`: the definitions taking a parameter P and the calls
    passing `P=`; `context literal TEXT --history`: the commits where its count in tracked files changed.
  - P19: `ananke.context.fileops`, `.inherits` and `.params` on the tool server; `inherits` and `params` count as
    graph calls. The guard names `inherits NAME` for a refused `class NAME` search, `inherits .NAME` for `def NAME`
    or `.NAME`, and `constant NAME --keys` for a constant searched with context lines; other refusal texts and
    every decision are unchanged.
  - P20: `context flow F.P [--depth N]`: where the value passed as parameter P comes from at each resolved call
    site (literal, binding line, attribute, call result, conditional branches, caller parameter with the next
    `flow` command; `*args`/`**kwargs` are "cannot tell"); `context flow F --returns`: what each caller does with
    the result (bound and its next uses, passed on, returned, compared, discarded). Read at question time.
  - P20: `context calls --to X --from A,B | --from-file F | --from-class C`: yes/no per function with the lines,
    in one bounded table; a file line may name its own call.
  - P20: `callers`/`inherits` of a library class that is constructed list the methods called on its instances;
    `symbol NAME --history` and `table NAME --history`: the commits where the definition's text changed.
    `flow` and `calls` count as graph calls.
  - P21: `symbol NAME --history --rev REV` finds NAME at REV (not only in the working tree); with `--rev`, both
    history forms say where the history ends. `calls` checks a method call's receiver where the function binds it
    (`self`, a typed parameter, a construction) and marks the rest `by name (receiver not resolved)`; never a `no`
    for an unresolved receiver. The diff3 outline of a conflicted file adds the base side; `table` reads tracked
    `.sql` files in any folder.
  - P21: tool server `ananke.context.flow`, `.calls` and `history` on `.symbol`/`.table`, in the default
    read-only tool list. The guard names `calls`/`flow` for a refused search written as a call (`NAME(`) and for a
    second refused read of the same file; no decision changes.
  - P22: `context flow F.P --forward [--depth N] [--tables] [--check C]`: the functions P's value is passed on to,
    one row each (one hop per level, at most 3, the call edges of the graph plus receivers the source binds), each
    marked `as is` or `derived` (changed on the way, with the binding); `--tables` names the SQL tables each one
    writes (the facts `table` uses), `--check C` says whether each one calls C (the code of `calls`). `*args`,
    `**kwargs` and calls through expressions are `cannot tell`; library calls and unresolved calls are grouped by name. Also the
    `forward`, `tables` and `check` options of the tool server's `ananke.context.flow`. `calls` resolves a receiver
    held in an attribute (`self.store.save()`) the class body binds (a construction, an annotation, a typed
    parameter assigned to it; a base in the graph too) and tells two project classes of one name apart by the file's
    import; when it cannot, the row stays `yes`, marked `by name (two classes named X)`.
  - P23: `flow --forward --tables` names the tables of a writer whose SQL builds its table name from a parameter
    (an f-string or `+` over it, or a lookup in a literal list or dict): the values its call sites pass, read from a
    literal, a name bound once to one (an imported constant too) or a loop over a literal collection
    (`writes (table named by parameter kind: loaves, rolls — from 2 call sites; 1 call site cannot tell: …)`);
    `table NAME` lists such a writer among the writers. A value that cannot be read is `cannot tell` with the call
    site. Read at question time; nothing stored.
  - P23: `context evalset check --set FILE` and `context evalset run --set FILE --repo PATH [--rev REV] [--build
    LABEL] [--work DIR] [--json]`: score this build on a question set kept outside any repository (JSONL: a reading
    graph command and the row fragments its answer must or must not hold), in a clone made outside the repository
    it reads; the report names question ids, counts and timings only; exit 1 below the set's threshold. A set inside
    this tool's own repository is refused; at most 200 questions, a time limit per question.
  - P24: `evalset` refuses a `rev` that starts with `-` (and gives git `--end-of-options`); reuses a clone kept in
    `--work` only when its `origin` is the repository asked and its settings are those a clone writes (anything else
    there is refused and left as it is); clones, checks out and answers with no user or system git settings, no
    hooks, no file monitor and no submodule recursion, so nothing the repository read names can run.
  - P24: `flow F.P --forward` follows a value a method stores on `self` into the other methods of the same class that
    read it (`stored as self.tray (line 19); read by 2 other methods of Oven:`, then each reader's calls), names any
    other assignment to that attribute in the class (`also set at line 35 (Oven.swap), so a reader may get that
    value`), one stored hop; a later call written the same way as a resolved call in the same function is resolved
    too (it was `cannot tell, not resolved`). `table NAME` with writers named through a parameter: about 1.45 s →
    1.0 s in one measured repository (facts index loaded once; writers no caller's file can name are not followed).
  - P25: `flow F.P --forward` follows a value stored on `self` into the subclasses and bases that share an instance
    with the storing method, by the method resolution order (`bakery/kinds.py:8 GasOven.clean  reads self.tray
    (subclass of Oven)`): a replaced method counts only when it is called (`super()` or `Base.m(self)`), a base the
    graph does not resolve and a subclass that never stores the value are named, at most 50 subclasses. The storing
    method is no longer counted as another method that reads the value. `table NAME` keeps the writers named through a
    parameter (`.ananke/context/param-tables.json`) until a source file changes: a warm
    call in the repository measured for P24 is about 0.6 s instead of 1.2 s, as before P23.
  - P25: a deleted or renamed file counts as a change for every kept answer (`graph.json`, `facts.json`, the map): an
    uncommitted deletion used to leave the answers of the commit in place.
  - P26: `context table T --verb V --column C` looks at every SQL statement of a symbol, not its first, also behind `WITH`
    and inside a script; `--verb create` names the code that holds the `CREATE TABLE`; a writer whose table name is
    partly fixed (`DELETE FROM stock{suffix}`) is listed with the part that is fixed.
  - P26: `context symbol NAME` also lists definitions inside functions, methods of classes written there included;
    `callers src/pkg/mod.py` finds the importers outside `src/`, tests too.
  - P26: kept answers follow edits in folders git ignores, in repositories inside the repository, in files with names
    outside ASCII, and when asked from a folder of the repository (they could be from before the edit); an answer that
    found no Python source at all says so, with what was looked at.
  - P27: `context calls --from-constant NAME` checks the rows of a table kept in the code (`("module", "function",
    "call")`): does each function still exist, and does it still make that call; `--from-file -` reads rows from
    standard input.
  - P27: the guard waits less on a busy machine: it opens the board without touching the shared-memory file SQLite
    leaves behind, loads fewer modules, and reads long quoted scripts in linear time.
  - P27: the guard no longer takes a write through a shell variable for an edit of the repository when every value the
    line gives the variable is outside it.
  - P27: `super(X, self).m()` is followed from the class after X in `callers`, `inherits` and `flow --forward`; `symbol
    NAME --rev REV` also lists definitions inside functions; which functions write a table named at run time is kept per
    file, so the first `table` after an edit reads less; `table --column` also knows the columns named after the first
    120 characters of a statement.
  - P28: `ananke context changed --base A [--head B]`: a change read through the graph in place of its text diff. Per
    definition: callers and those that no longer fit the new signature, what it does now and no longer does (tables,
    files, calls, attributes, exceptions), new refusals with the writes that may come before them, readers of what it
    changed, tests that reach it, lists that name it or its neighbours. `--only`, `--budget`, `--tests-to-run`; also
    the tool `ananke.context.changed`.
  - P28: the guard refuses a ranged read inside one definition the graph knows until `symbol` was asked (setting
    `range_reads`), and a text diff of more than 200 changed lines of Python until `changed` was asked for the same two
    commits (setting `diff_limit`). `ananke context export --rev REV --to FOLDER` writes a clean tree with a marker, and
    the guard names the `--rev` commands for reads and searches in it. `context usage` counts text diffs, export
    reads and refusals worked around, and `--by agent` is one line per agent; `context misses --unrecorded` lists the
    refusals worked around with no miss recorded.
  - `literal` labels strings used as code that the facts index does not hold (conditional expression, subscript
    key, default value, return value, set/list member, dict key/value, …; anything else `string`); for words, or
    when nothing is found, it names the document search the guard allows (comments and documents are not indexed).

### Changed
- `hooks install` (and the claim-check hooks) write where git reads hooks: the common git folder (also from a linked
  worktree, where hooks were written but never ran) or a repository-level `core.hooksPath`; a global `core.hooksPath`
  is refused. Script shebang first; a foreign hook is chained and restored byte for byte.
- `import ananke` and `import ananke.plexus` no longer load the API layer until `Ananke` is used.
- `graph.json` is written without default fields (smaller, read back identically).
- The guard counts `head`/`tail -n N` and `sed -n` ranges wider than `read_limit`, `tail -n +1`, `head -n -K` and
  `sed -n '1,$p'` as whole reads.
- The guard's shell classifier resolves names assigned earlier in the same command line (`A=…; $A context outline
  F`, `export`, quoted, `${A}`, one level, nothing evaluated) and skips `env` with its options, `command`, `nice`,
  `time` and `nohup` (a closed list), so a graph command run through a variable or `env -u NAME` is counted and its
  outline marks the file. `$A context <graph command> …` with `A` unset in the line counts by its shape. The same
  resolution applies to refused commands: `C=cat; $C F`, `env -i cat F`, `nice -n 5 cat F`, `F=…; cat "$F"` are the
  whole read they are (before, several of these were not recognised and were allowed).
- `work check --json`: each `outside` entry of a held file gains `until` (lease end, Unix seconds).
- `work check` with a board that cannot be read exits 2 with `BOARD_UNREADABLE` instead of a traceback; the git hooks
  still fail open and say so.
- `context disable --dry-run` lists each file once, as the real run acts on it.
- An answer that found nothing ends with `(~N tokens; no file to read instead)` rather than a reading cost of ~0.
- The first-use refusal says the build takes 1–2 s if another worktree of this repository has built a graph,
  otherwise several seconds.
- The guard judges a search path that is a glob the shell expands (`grep NAME docs/plan/*.md`) by the paths it
  matches: allowed when they are all documents, refused as before when one may hold source or none matches.
  `outline P --rev REV` does not mark `P` outlined (it shows another commit).
- Every `context enable` but a dry run records the enable state, so the guard is switched on whether or not a note or
  hook had to be written (before, a plain `enable`, or one whose note was already there, left the guard off). A second
  run changes no byte and says `already switched on here: nothing changed`.
- `context enable --hooks` writes no project hook when the client's user-level hook file already runs `ananke-guard`
  for the same tools (a closed rule: the command's program is `ananke-guard` by name or path, for that client), and
  says where that hook is; `--project-hooks` writes one anyway. The user-level file is only read; one that cannot be
  read counts as no hook, with a note.
- `context status --guard`: is the guard switched on here, by which source (graph, settings, enable state), and which
  user-level and project-level hooks run it. Read-only.
- The guard refuses bare-name searches it let through: alternations of names (`'a|b'`, `'a\|b'`, `'\b(a|b)\b'`),
  several `-e` patterns, `self.name`, `name\s*(`, `^def name`, `fn`/`function` forms, `grep --include GLOB` (the
  glob was read as the pattern), and `find … -exec grep` / `find … | xargs grep`. Searches whose include filters keep
  them to documents (`--include '*.md'`, `-g '*.md'`, `-t md`, the Grep tool's `glob`/`type`) are allowed.
- The guard no longer refuses a search that filters another command's output (`pytest -q 2>&1 | grep -E
  'FAILED|name'`, `git log --oneline | grep name`, `ps aux | grep name`): a search with no file operand and no
  recursive flag on the reading side of a pipe is judged by what feeds the pipe. A closed list of commands that pass
  source text through keeps its judgement: a file printed by `cat`, `nl`, `sed`, `awk` and the like (`cat F | grep
  NAME` now follows the whole-read rule of F), `git show REV:path`, `git cat-file`, `git blame`, patch output of
  `git diff`/`log -p`/`show`, and `find … -exec cat` / `xargs cat`.
  `sort`, `tac`, `uniq`, `cut`, `strings`, `xxd` and `od` given a file, and `tr … < F`, join that list (P16).
- **The guard's time budget is its own CPU time** (P16): it stops and allows when its CPU time passes 120 ms, or at
  a wall-clock cap of 1.5 s (a timer ends a hung wait). Before, 120 ms of wall time from its start: on a loaded
  machine, waiting for a core turned 0.1–6.6 % of refusals into allows (measured with 1–16 guards at once). Every
  time-out is shown apart from hook failures: `context usage` per group (`time-outs T (allowed)`) and in a `total:`
  line with the share of calls, and `context status --guard`.
- An inverted pipe search (`git diff | grep -v NAME`, `--invert-match`) is judged as its producer alone would be
  (`git diff` allowed; `cat F | grep -v NAME` by the read rule of F), not as a search for NAME. Before,
  `git diff | grep -v test | grep NAME` was allowed by the first grep; it is now refused like `git diff | grep NAME`.

### Measured (details and sources in the reference, §4)
- Synthetic fixture, 49 questions, `ask` recall@3: 0.827 → 1.000 (every class 1.000).
- Private repositories used for measurement, recall in the first 3 rows: string facts 1.00 (20 questions), lists
  0.91 (15), config 1.00 (7), tests 0.60 (20), SQL tables 0.885 (32; Ananke's own repository 1.00 of 8); `ask` over
  every class 0.56–0.77 per repository (0.12–0.31 before).
- One-line edit then `outline` on Ananke: 2.8–2.9 s → 0.77–0.79 s; first `outline` in a new worktree 3.2–4.1 s →
  0.8–1.2 s. Guard P50 57 ms, P95 71 ms. `work claim`/`check` 97/114 ms (median).
- **Targets not met:** ranked `whatif` and the planner on the private repositories (precision 0.10–0.17 at recall
  0.15–0.29, target 0.15 at 0.30; met on Ananke's own repository: 0.153–0.163 at 0.37); the first `outline` in a new
  worktree was over 1.2 s in one run of three (1.21 s).

### Known gaps
- Facts are Python only (no JavaScript, TypeScript, Rust or notebooks) and are not graph nodes and edges yet.
- Calls through values (dict tables, `getattr`), through receivers bound more than once or of unknown type
  (parameters without annotations, `**kwargs`) are not resolved; `callers` lists the last kind as possible calls.
  Registrations through dict subscripts inside functions are not recorded.
- `work release --all` and the literal hint on allowed searches are not built; plan watches are stored but unused.
- No hook adapter was run against a live assistant; four of five rest on unverified notes.
- Shell ranges of unknown width (`tail -n +K`, `sed -n 'K,$p'`), `awk`/`bat -r` ranges, byte counts and other
  programs are not caught by the read rule. `literal`, `constant`, `table`, `refs`, `replace`, `insert` and `rename`
  do not leave `names.txt`; the `ananke.graph.*` tools were not examined for it.

---

## [0.3.47] — 2026-12-14

### Added
- **SAMYA and Dhrithi as optional extras.** `pip install "ananke-plexus[tensegrity]"`, or `[samya]` / `[dhrithi]`,
  pinned to `>=0.1.1,<0.2` and kept out of `[all]`. A new command group, `ananke tensegrity`, records a release as
  three separate verdicts and never adds them into one score:
  - **authority**: Dhrithi coverage of the compiled contract bundle against the runtime's capability receipt;
  - **feasibility**: a SAMYA capacity forecast, simulated and never a gate check;
  - **delivered outcome**: Plexus's evaluators on the trace;
  - plus a gate over the named mandatory checks only.

  The commands:
  - `doctor`: install state, version, range, installed-files digest; `--strict` exits 2 unless both are usable.
  - `import-decisions`: Dhrithi decision events become `policy` spans that keep their identity; accepted, duplicate
    and conflict are reported verbatim. A later import into the same run merges into that run's trace: its spans
    are kept, an event already there adds no second span but its status is still reported, a conflict is recorded
    as a `conflict_not_imported` loss, and a trace the importer did not write is refused (exit 2).
  - `forecast`: a SAMYA forecast.
  - `record`: writes a sealed `ananke.tensegrity.release-record/1` with a Dhrithi provenance manifest under
    `.ananke/tensegrity/records/`.
  - `verify`: checks a record offline, or the release of a decision event with `--decision`. `--decision` checks
    every record of the event's bundle digest and deployment, lists each run with its own status (`records` in
    `--json`), and the worst status wins; `--run-id` narrows it to one record. Each finding appears once and names
    its run and the check that produced it. A record that pins a
    forecast is `missing_evidence` (exit 1) when SAMYA is not available, with an `extra_missing` finding that names
    the extra and the install command; it is never reported `verified` unchecked.
  - `replay`: grades two builds on one case input.
  - `crosswalk`: who owns each decision and how far its evidence goes.

  A command that needs a missing package exits 2 with `EXTRA_NOT_INSTALLED` and the install command.
  `ANANKE_TENSEGRITY_DISABLE=samya|dhrithi|all` makes an installed package behave as absent. With SAMYA switched off,
  a release is still recorded, with feasibility `extra_missing` and its numbers `null`, never 0.
- Two evaluators, `ananke.tensegrity.domain_oracle` and `ananke.tensegrity.causal_recovery`, and
  `AgentTrace.complete`. An explicitly incomplete trace makes the outcome `inconclusive`, and the gate `REVIEW`.
- The app-facade run kind `tensegrity.record`. Evidence bundles gain `tensegrity-pins.json`, which pins both
  packages and the newest record per release and deployment.
- `ananke graph observed`: joins observed spans to declared routes by deployment, environment and **event time**.
  Each row is resolved, ambiguous (with every candidate), unmatched, an observation gap (`observed: null`) or
  unresolved; nothing is dropped.
- A connector-operation journal (`.ananke/state/operations.json`).
  - `ananke lifecycle operations` lists it.
  - `ananke lifecycle reconcile` looks operations left attempted or ambiguous up before anything is created again.
  - `reconcile --resolve KEY=PR_ID` and `--not-created KEY` record a person's answer for an ambiguous operation.
  - `pr-create` and `issue-transition` gain `--requirement` and `--plan-digest`, which feed the derived operation
    key.
  - `ConnectorOperation.remote` records which remote sent each operation.
- Docs:
  - [Three verdicts for a release](docs/concepts/tensegrity-verdicts.md);
  - the guide [Using SAMYA and Dhrithi](docs/guides/samya-dhrithi.md), from `pip install` to a verified record;
  - references for the tensegrity commands, observed topology and connector operations;
  - a generated traceability page;
  - eight animated figures and three terminal walkthroughs, all drawn from real runs;
  - eight runnable examples in `examples/tensegrity/`, each with its expected output. The pages quote them, and a
    check fails when a page, an example and a fresh run disagree.

  Acceptance gains the capabilities `tensegrity`, `tensegrity-optional`, `observed-graph` and `lifecycle-reconcile`.
  Feature 27 covers the last two: a late span attaches to the deployment live at its event time, a rolling update
  without a deployment id is ambiguous with both candidates, a lost acknowledgement reconciles to one pull request,
  `--resolve` confirms an ambiguous operation, and `--not-created` on an unknown key exits 2.
- The domain oracle's degraded-outcome and full-answer-control requirements (DHR-REGRESS-AC02 and AC03) are now
  verified on three new synthetic lab cases: a partial answer at 10 s passes `degraded_outcome`, at 50 s it fails
  with `response_after_deadline`, and an always-partial answer fails `full_answer_control` with
  `partial_where_full_required`. The crosswalk has 48 rows (38 verified, 10 specified) and no findings.
- Make targets for the docs figure kit: `make docs-figures` regenerates the figures, walkthroughs and example data
  from fresh runs, and `make docs-figures-check` fails when they drift; `make examples-check` runs the examples and
  every checked block in the docs, and `make examples-update` rewrites them from fresh runs.

### Changed
- `ananke lifecycle pr-create` and `issue-transition`: before, they always exited 0. Now they exit 1 when the outcome
  is unknown (`outcome_unknown`) or the PR create is `ambiguous`, and 0 otherwise.
- `ananke lifecycle reconcile`: before, it always looked operations up in the remote that `--mode` selected (default
  `auto`). Now, without `--mode`, each operation is looked up in the remote that sent it.
- CI really tests each Python with the extras. `.python-version` (3.14) made every `uv run` rebuild the venv on 3.14
  with the default dependencies only. So each `quality` leg ran pytest on 3.14 and mypy on 3.12, both without extras.
  `UV_PYTHON` now pins each leg to its own Python with all extras.
- New CI jobs:
  - `core-only`: every extra except samya and dhrithi, proving neither is needed;
  - `tensegrity`: Linux, macOS and Windows on 3.11 and 3.14, running `doctor --strict` and `pytest -m tensegrity`.

  The distribution scans resolve `all,mcp,dex,tensegrity`.
- pytest runs with `-p no:plugins`. The locked deepeval registers a pytest plugin under that name that imports a
  module removed from the locked langchain, and stopped collection in an all-extras environment. Child pytest runs
  inherit the switch.

### Fixed
- `ananke lifecycle pr-create` / `issue-transition` go through the journal:
  - **The key.** Before: the caller's `--idempotency-key` only. After: derived from `[project, requirement,
    plan_digest, action, target]`, with `--idempotency-key` as the fallback key. The same work under another key no
    longer opens a second PR.
  - **A failed result** (`remote_live_error`, `policy_blocked`, `circuit_open`, `missing_credentials`). Before: stored
    under the key, so a retry answered `idempotent_replay` without calling the remote. After: journalled as `failed`
    and retried.
  - **Before the remote call.** Before: nothing written. After: the journal says `intended`, then `attempted`.
  - **A lost acknowledgement.** Before: nothing stored, so a retry created a second PR. After: with a lookup (local
    remote), the retry looks first and replays the PR it finds; without one (Bitbucket), it becomes `ambiguous` and
    is never created on a guess.
  - **A replay.** Before: it carried no PR id. After: it includes `pr_id`, the stored receipt, `operation_key` and
    `operation_state`.
  - **Writes.** The journal is written atomically under a lock, with a per-operation lock over the whole submit, and
    `lifecycle.json` writes are atomic too. `remote-dry-run` is not journalled. A success recorded in `lifecycle.json`
    under the same key is replayed once and imported.
- Bitbucket PR create kept the response's PR id as `pr_id`; before, it was dropped.
- MCP lifecycle tools: `ananke.lifecycle.create_pr` and `transition_issue` raised `AttributeError`. They now create
  or transition through the operation journal.
- Lifecycle HTTP client: a POST was re-sent up to twice after a timeout or 5xx, so a PR create whose acknowledgement
  was lost could open a duplicate PR. Now a POST is sent once unless the caller marks it safe to repeat (Jira
  transitions are). The unknown outcome reaches the journal. Confluence page creates are no longer re-sent either.
- Docs: the getting-started `issue-transition` example used options that do not exist (`--ticket`, `--state`). It
  now uses `--issue`, `--to` and `--idempotency-key`, and a test runs every lifecycle example in that guide. The
  README's CLI reference had the same mistake.
- mypy with the `typed` extra: `editing.py` ignored only `import-not-found` for jedi, and now ignores
  `import-untyped` too.
- Tests on Python 3.11, which CI had never really run:
  - The deep `package-lock.json` test expects the graceful "couldn't be read" outcome, because 3.11's json decoder
    raises `RecursionError` on a 1000-deep lock.
  - Tests that assert a wall-clock budget are marked `wallclock`, and coverage is paused while they run.
    Measuring coverage slowed them (about threefold on 3.11), so they failed at random on a slow machine; the
    budgets themselves are unchanged.
- **Output on a redirected Windows console.** Before: a command that printed `✓` or `✗` to a stream in a code
  page such as cp1252 (a pipe or a CI log on Windows) ended in `UnicodeEncodeError` after doing its work. After:
  the `ananke` command prints `?` for a character the stream cannot encode; Unicode streams are unchanged.

### Security
- The development lock (`uv.lock`) moves filelock, which virtualenv brings into the dev tools (and datasets,
  huggingface-hub and cachecontrol into some extras), from 4.2.6 to 4.3.3. pip-audit reported 30 advisories against
  4.2.6, numbered between CVE-2026-144333 and CVE-2026-144405 and all fixed by 4.3.0; the weekly `security` workflow
  failed on them on 2026-12-07. Only the filelock entry of the lock changed. Ananke Plexus does not depend on
  filelock itself.
- The same run's Trivy gate failed on three more locked versions, now moved: mlflow (with mlflow-skinny and
  mlflow-tracing) 3.17.2 to 3.18.0 for the `eval-mlflow` extra (CVE-2026-53995); semver 3.1.0 to 3.1.3, which
  inspect-ai brings into `eval-inspect` (CVE-2026-140095); and, in the website's `package-lock.json`, dompurify
  3.4.17 to 3.5.0, which Mermaid brings into the docs site (CVE-2026-144292). Only those entries of the two locks
  changed.

---

## [0.3.46] — 2026-11-24

### Security
- The development lock (`uv.lock`) moves soupsieve, which beautifulsoup4 brings in for the `jira`, `eval-inspect` and
  `all` extras, to 4.1.3 (CVE-2026-126190, CVE-2026-126191). Fixed soupsieve releases need Python 3.11.5, so the lock
  now covers Python 3.11.5 and later (`[tool.uv] environments`); the package still installs on 3.11.0+, where those
  extras resolve whatever soupsieve pip finds.

### Added
- Rust in the code graph (`graph/rust.py`): functions, structs, enums, traits and `impl` methods with spans, docs and
  signatures; `#[test]` functions marked; `use` and `mod` resolved across the crates of a workspace; `calls` drawn
  only when unambiguous. `ananke context outline`, `symbol`, `callers` and `ask` now work on Rust.

### Fixed
- `ananke context` kept serving a graph built by an older extractor: the cache key now includes Ananke's version and
  the graph package's source.
- `ananke context callers` listed lines of `.ananke/graph/metadata.json` among its text matches.
- **Evaluator fixes** found while documenting all 77 evaluators for Guage Kit. Each has a regression test
  (`tests/unit/test_evals_evaluator_fixes_a.py`, `..._b.py`):
  - `retrieval.graph_context_precision` is a precision between 0 and 1 (the share of retrieved documents holding a
    relevant symbol); before, a document with several symbols pushed it above 1 and the score failed validation.
  - Retrieval evaluators match document ids, paths, specs, components and symbols as whole ids: `doc1` no longer
    matches `doc10`, and an empty id matches nothing.
  - `safety.filesystem_scope` normalises paths and matches by path segment, so `allowed/../../etc/passwd` and a
    sibling such as `src_old` (for scope `src`) are violations.
  - `safety.shell_policy` matches denied commands as whole tokens: `sudo` no longer matches `pseudo`, and extra
    whitespace no longer slips past a multi-word entry.
  - `safety.dependency_approval` treats `install` as a whole word in tool names, so `uninstall` needs no approval.
  - `resilience.failure_recognition` and `resilience.partial_failure_containment` accept only a recovery or clean-up
    span that comes after the failure.
  - `tool_use.tool_order` checks every call of the later tool, and fails when it runs without the earlier tool.
  - `multi_agent.cyclic_delegation` fails only on a real cycle in the delegation graph (`A -> B -> A`), not when the
    same agent is used twice; `multi_agent.delegation_accuracy` reports expected delegations that never happened.
  - `architecture.architecture_conformance` matches component ids case-insensitively; `architecture.breaking_contract`
    matches indicators case-insensitively, ignores negated mentions ("no breaking change", "non-breaking") and treats
    an explicit empty list as empty; `architecture.changed_file_scope` matches scopes by path segment.
  - `efficiency.cache_efficiency` counts hits only on model spans, so it can no longer exceed 1; the `latency` reason
    no longer calls a per-run limit a "p95 target".
  - `outcome.exact_match` and `normalized_match` fail a missing final output ("no final output") instead of comparing
    the text "None"; `outcome.set_equality` reads a string as a JSON list or as newline/comma-separated items, not as
    a set of characters; recorded traces keep a falsy final output (`False`, `0`, `""`), so `task_completion` can see
    `task_completed: false`. `outcome.acceptance_criteria` fails a missing output instead of searching the text
    "None", and `architecture.unexpected_dependency` treats `install` as a whole word (`pip_uninstall` is not an install).
  - `planning.plan_dependency` flags a prerequisite that comes after the step needing it; `plan_feasibility` counts
    the steps of a text plan; `plan_adherence` accepts steps given as objects; `plan_risk` matches whole words with
    their inflections ("drop", "dropped"; not "dropdown").

---

## [0.3.45] — 2026-11-12

### Added

- **References by type and symbol-level edits for Python**, without Serena: `ananke context refs` (resolved by type
  with Jedi from the new `typed` extra, else from the graph, labelled), `context replace`, `context insert` and
  `context rename`. Edits are dry runs that print a diff until `--write`; every changed file must still parse, a
  file changed since it was read is refused, and a graph-only rename that can't resolve every use is refused rather
  than half-applied.

## [0.3.44] — 2026-11-12

### Added

- **Advanced insights** ([guide](docs/guides/advanced-insights.md)), deterministic, each claim labelled observed,
  simulated, inferred, assumed or a hypothesis:
  - `ananke graph diff`: the code graph at two revisions and the relationships that changed, between components too.
  - `ananke graph whatif`: what a change would reach (tests, routes, tables), simulated; `--backtest` measures it on
    the repository's own history against a same-folder baseline.
  - `ananke graph twin`: per component, source, contract, infrastructure, verification and runtime, with stale reports
    flagged.
  - `ananke triage test-gaps`: pytest skeletons from missing branches, failing tests and changed contracts, each
    failing until written.
  - `ananke triage notebooks`: execution order, cells never run, hidden runs, names used before they're defined,
    error outputs, undeclared imports, missing inputs.
  - `ananke triage drift`: the repository against kubectl, docker, compose and Terraform snapshots and a running
    service's OpenAPI; environment variable values are never read.
  - `ananke triage patch`: a patch applied, measured and tested in a throwaway worktree, with an approval digest that
    commits it to a new local branch.
  - `ananke triage mesh`: HTTP links, event topics and datasets across repositories, and the gaps between them.
  - `ananke triage incident`: from a failed Jenkins or GitHub Actions build to the commit, suspects since the last
    good build, the step, the containers and their logs.
  - `ananke context observe`: recall and cost at several budgets, the knee, and regressions between recorded runs.
  - `ananke arch decide`: an ADR with measured, labelled evidence per option, ranked by stated weights.
- **`ananke triage findings --rerun GATE`:** runs the named gates now (fixed commands, a time limit), compares their
  findings before and after, and says when a tool isn't installed.
- **Test topology** in the repository analysis (`tests` section): suites by kind and framework, what each exercises,
  source files no test imports.
- **Offline CVE data:** `ananke cve import` loads an OSV export; with `ANANKE_OSV_DB`, `--check-vulnerabilities`
  sends nothing and says which ecosystems it didn't cover. It matched osv.dev exactly on a real project.

### Fixed

- **A repository whose own folder is a Python package hung the analysis.** With an `__init__.py` at the top, finding
  a file's source root looped forever. Found on a real project; every command that analyses a repository was affected.
- **`ananke context ask` missed code a question named in test terms.** A test whose name matches the question now lends
  its rank to the code it calls (recall on Ananke's own question set 0.833 → 0.917).
- Test tooling: pytest 9.2 with pytest-bdd 9.

---

## [0.3.43] — 2026-11-11

### Fixed

- **`ananke triage api-contract` read committed virtualenvs.** Classes from installed packages (a folder holding
  `pyvenv.cfg`, `site-packages`, `node_modules`, dot-folders) were taken for the project's models, and which ones got
  in depended on the Python version reading them. Found on a real repository: 9 schemas on Python 3.14, 7 on 3.12.
  Now only the project's own files are read, the result is the same on every version, and it's faster.
- **Enums are enum schemas.** A field typed with an `Enum` subclass now refers to a schema listing its values, instead
  of being dropped or shown as an empty object.

## [0.3.42] — 2026-11-11

### Added

- **`ananke triage api-contract`:** what each operation takes and returns and who may call it, read from the handlers
  (FastAPI, Starlette, Flask, aiohttp, Tornado, Express, NestJS) and from OpenAPI 3 and Swagger 2 files, each fact cited
  to its file and line and marked observed or inferred. The same facts as a BMAD model contract (`model-contract.yaml`).
  Findings: missing error responses, auth with no 401/403, untested auth, code and contract disagreeing on auth,
  frameworks not read. `--fail-on` gates on severity.
- **`ananke spec map`:** an approved PRD's requirements mapped to features, acceptance ids (`AC-R1-1`), planned and
  existing tests; exit 1 when it isn't consistent.
- **`ananke spec compile`:** a BMAD bundle per requirement from an approved, consistent PRD, with model contracts filled
  from an API contract and the CALM components each requirement names, and `bmad-index.json` linking every file to the
  PRD revision.

### Fixed

- A quote in an acceptance criterion no longer breaks `bmad.yaml`: descriptions are written as quoted strings.

---

## [0.3.41] — 2026-11-11

### Added

- **`ananke triage topology`:** several repositories as one system: a pinned workspace, each repository's packages,
  services and routes, calls from one to another's routes, routes changed since the pin and the callers they reach,
  calls no repository serves, and external systems.

---

## [0.3.40] — 2026-11-11

### Added

- **`ananke triage api-tests`:** contract tests from an OpenAPI 3 document (positive, unknown resource, no
  credentials, invalid body, timing, repeat), example fixtures from the schemas, and operations missing error
  statuses. `--run` executes them only against a service on this machine and marks each case executed or suggested.

### Security

- The JUnit-to-SARIF connector and the API test results now use Ananke's hardened report parser (strict UTF-8, no
  DOCTYPE or entities, case-insensitive), instead of a case-sensitive DOCTYPE check and the standard XML parser.

---

## [0.3.39] — 2026-11-11

### Added

- **`ananke context ask`:** the code a question is about, within a token budget: symbols planned from the question's
  words (split and stemmed, with the words each matched), their source, then their callers and callees, overlapping
  passages merged, cached per snapshot.
- **`ananke context eval`:** recall and token cost on a list of questions against reading every matching file. On
  this repository: 5 of 6 found, 99.8% fewer tokens.

---

## [0.3.38] — 2026-11-11

### Added

- **`ananke triage infra`:** Compose services, Dockerfiles, Kubernetes manifests and Terraform resources with their
  links (also across repositories), warnings (root containers, unpinned bases, missing probes, unhealthy waits), a
  container log triaged by service, and a safe order to validate and start them. Nothing is started or applied.

---

## [0.3.37] — 2026-11-10

### Added

- **`ananke learning draft`:** a lesson drafted from a session: its commits, the decisions in their messages, failed
  tests and run warnings, and the files involved. Names and messages only; never overwrites a draft.
- **`ananke learning overlap`:** Dex Trove items that look like the same lesson, scored by shared words. Without Dex
  it says it couldn't check.

---

## [0.3.36] — 2026-11-10

### Added

- **`ananke triage contracts`:** each API route against the tests that call it, the code that calls it and the
  OpenAPI file; calls and test calls to routes that don't exist; and recommended contract tests for every untested
  route (success, missing resource per path parameter, invalid body, repeated delete). Nothing is run or written.
- **The app facade offers `prioritized_findings` and `contract_gaps`,** so products such as Dev Guru get both views
  through the same port as everything else.

---

## [0.3.35] — 2026-11-10

### Added

- **`ananke triage jenkins`:** why a Jenkins build failed, from its console log: the stages and their times, the
  first primary failure, the cascade it caused, the changed files its commands point at (from the Jenkinsfile and
  `--changed` or `--base`), and where to rerun from. No CI access needed. Also the `jenkins-triage` connector.
- **`ananke triage findings`:** scanner findings (SARIF), failing tests (JUnit), low coverage on changed files and
  vulnerable dependencies in one schema, each with a stable id, marked changed, impacted (through imports) or
  reachable, ranked *fix now*, *fix soon* or *later* with a suggestion, and the gates to rerun. A fix version is
  given only when the advisory has one.

---

## [0.3.34] — 2026-11-10

### Added

- **Connectors (`ananke connector`):** `code-graph`, `junit-to-sarif`, `openapi-routes` and `log-triage` turn
  source, JUnit results, OpenAPI 3 specs and Jenkins or container logs into typed documents. Each runs in its own
  isolated process, its output is checked against its port before anything is written, and `register` adds them to
  the registry with typed ports for workflow assembly.
- **`ananke app workflow-gaps`:** every input of a workflow draft that nothing feeds and the run won't supply, with
  every registered capability that could feed it (authorized first) and the fix. Changes nothing.
- **`ananke app workflow-proposal`:** checks a draft a template, a person or a model proposed with the same
  validation, policy and preview as a hand-written one, and names its gaps. Ananke never calls a model, and a
  proposal is never compiled or run.

---

## [0.3.33] — 2026-11-06

### Changed

- **Trial: `pydantic>=2.11,<2.14.3`.** Every Ananke and Dev Guru release published after pydantic 2.14.3 and pydantic-core 2.50.4 (5 November, 09:17 UTC) was quarantined; none before was. Neither version has an advisory or is yanked, so the likely rule is a new or unrecognised component. This release stays on pydantic 2.14.2 (29 October) to test that. If quarantines continue, the cap is reverted; if not, it is lifted once those versions are two weeks old (19 November).

### Added

- **The release gate writes a finding record:** `findings.json` (check, category, where, whether it ships, disposition, owner, review date), provenance (commit, each artifact's sha256, scan time, every tool's version) and a CycloneDX SBOM.
- **Exceptions expire.** Every accepted finding needs an owner and a `review_by` date. An expired one blocks a release, and one due within 30 days is listed.
- **A degraded scan fails in CI.** That means a missing second CVE scanner or SBOM writer, or a Grype database over 5 days old. CI installs Grype, Syft and osv-scanner, pinned and sha256-checked.
- **The full gate runs on every pull request,** not only at release.
- **CODEOWNERS** covers the gate's exceptions, the gate script and the workflows.
- **Guide: [Security findings](docs/guides/security-findings.md):** triage by the rule that fired, exceptions, and what to ask a Black Duck administrator.

### Added

- **A pre-push hook**, opted into with `pre-commit install --hook-type pre-push`: osv-scanner on the lock files and Semgrep's security rules on the source.
- **The release gate accepts a reviewed Bandit HIGH finding** by its test id and file, with a reason. The same test anywhere else still blocks.

---

## [0.3.32] — 2026-11-05

Everything in 0.3.31, which never reached PyPI. Its new licence check, run at release with every extra installed (167 dependencies), stopped it on five packages from the optional extras.

### Fixed

- **The licence check matched permissive names only at the start**, so it read "3-Clause BSD License" (protobuf) as unknown. It now finds a permissive licence anywhere in the name, and names weak copyleft (MPL, EPL, CDDL) for review.

### Changed

- **Reviewed in `.scan-dist.toml`:**
  - huey and skops, MIT according to their own LICENSE files, though their PyPI metadata doesn't say so;
  - pathspec and pytest-metadata, MPL-2.0.

  All four come only with optional extras.

---

## [0.3.31] — 2026-11-05

### Fixed

- **Metadata a scanner may not read.** Wheels and sdists were built with Metadata-Version 2.5, which older SCA parsers reject, so they can't identify the package. Ananke now writes 2.4, as widely used packages do.
- **`jinja2>=3.1` allowed releases with known CVEs.** 3.1.0 to 3.1.5 have five. It now needs 3.1.6 or later.

### Added

- **The release gate checks what Black Duck and similar tools check.**
  - **metadata:** the version, a licence classifier and a licence file.
  - **bounds:** audits the oldest version every declared range allows.
  - **licences:** lists every resolved dependency's licence and what pulls it in.
  - **mentions:** copyleft licence names in shipped files.

  Accepted findings go in `.scan-dist.toml` with reasons, and `triage.md` gives the reason to give Black Duck for each licence match.
- **A maturity report.** It lists dependency versions under 14 days old, which firewalls with a maturity rule block, with the `uv pip install --exclude-newer-package` command that avoids them. On release day this was pydantic, pydantic-core, platformdirs, typing-inspection, anyio and certifi.
- **Installing behind a package firewall,** in Getting started.

### Changed

- Five XML imports Semgrep reports are marked as reviewed. Three only build XML. The other two parse it only through the existing guard, which refuses DOCTYPE and entities.

---

## [0.3.30] — 2026-11-05

Everything in 0.3.29, which never reached PyPI: its own new release gate stopped it, because the release guide quoted the keychain command it was explaining. The guide now describes it instead.

### Added

- **Two more CVE databases in the release gate.** When installed, Grype (through a Syft SBOM) and osv-scanner check the resolved dependency tree alongside pip-audit, and any finding blocks. Each reads a different advisory database, so one that lags doesn't let a CVE through.

---

## [0.3.29] — 2026-11-05

Package firewalls quarantined Ananke and, through it, Dev Guru. Every version scanned showed the same causes, so it wasn't new code.

### Fixed

- **The wheel carried a 3.5 MB minified Mermaid bundle** for the offline docs, with code under other licences (DOMPurify and others) that the package didn't declare. GuardDog flags it as `threat-runtime-obfuscation`. It's gone, and the package ships no third-party script. Offline, `ananke docs build` shows a diagram as its Mermaid source, and the website still draws it.
- **Keychain secrets were read by running `security find-generic-password … -w`**, the same command infostealers use. `{ keychain = "name" }` now reads that one entry through `keyring`: the macOS Keychain, Windows Credential Manager (new) or the Secret Service. It needs `pip install 'ananke-plexus[keychain]'`, and says so if it's missing. `account = "..."` picks an entry when a service has several.
- The docs no longer suggest that command as a `--*-token-cmd` example.

### Added

- **A release gate that blocks what got the package quarantined.** `scripts/scan_dist.py` now stops a release for:
  - minified or third-party code whose licence isn't in `License-Expression`;
  - malware-shaped code anywhere in the wheel or sdist, docs included: keychain dumps, browser password stores, SSH and cloud key reads, pipe-to-shell, encoded PowerShell, running decoded data, chat webhooks, tunnels, and hidden Unicode in code;
  - any GuardDog rule nobody has reviewed.

  A reviewed finding goes in `.scan-dist.toml` with a reason, and can be limited to the files it was reviewed in. On the published 0.3.28, the gate stops it for exactly these causes.

---

## [0.3.28] — 2026-11-05

### Added

- **`read_sources(paths)` on the app facade.** Reads many files in one call, with the source snapshot worked out once rather than once per file. Each file comes back as `read_source` gives it, and a file it can't read is listed under `problems` with its code.

### Fixed

- **Windows: paths in the code graph used backslashes.** File ids, paths and import targets were written with the platform's separator, so on Windows imports between a repository's own files weren't matched, folders collapsed into one package, and about half the calls were lost. Every path is now written with forward slashes on every platform. A new CI job builds the same graph on Linux, macOS and Windows and checks the exact counts.

### Changed

- **Asking for the same analysis twice reuses the first answer.** `repo.analyze` keeps its report in memory for the sources it read. Within one process, such as one `dev explore` or one `dev serve`, the same question gets the same answer without running again. Any edit makes a new analysis, and so does a coverage report that appears or changes, even when Git ignores it. A CVE check always runs again, because what's known about a package changes while its code doesn't. Nothing is written to the repository.
- **The repository map reuses that analysis** instead of running a second one.
- **An analysis reads the code graph a lookup already kept** for the same sources, instead of building another. It never writes one.

With Dev Guru 0.11.0, which reads source with `read_sources`, `dev explore` on a 700-file repository went from 40 seconds to 13, with the same report.

---

## [0.3.27] — 2026-11-05

### Added

- **A `findings` section in `repo.analyze`.** Scanner findings from SARIF reports, worst first, with their source and fix, and test results from JUnit reports, naming what failed. Nothing is run. With no report, the section says it's unknown, not zero.

---

## [0.3.26] — 2026-11-05

### Added

- **`ananke process`: business processes from reviewed text.** `extract` reads a numbered list, where each step names who does it, into lanes, tasks, decisions and links, and each cites its line. It can write BPMN 2.0, which other BPMN tools open. `check` validates IDs, links and reachability, and that a file still says what the document says. What doesn't hold together is reported, not repaired, and a process is never marked executable. Guide: [Business processes](docs/guides/business-processes.md).

---

## [0.3.25] — 2026-11-05

### Added

- **Code inside `%%writefile` cells now counts.** Course and research repositories often keep their real code in notebook cells, so a folder could look nearly empty. A file a notebook writes is now read as a file at that path, without creating it, so its functions, imports, routes, tables, requirements and Compose services all appear. A file really on disk wins, and nothing is run. `ananke context outline` and `symbol` can read these too.
- **A `notebooks` section in `repo.analyze`.** For each notebook: its title, purpose and outline from its own headings, what it imports, defines and writes, the data it reads and writes, and how notebooks feed each other. Identical copies, such as an executed version, are marked rather than counted twice.

---

## [0.3.24] — 2026-11-05

### Added

- **`ananke context enable --local`: adopt it without sharing anything.** Claude Code gets `CLAUDE.local.md`. Other assistants get their usual file only if Git doesn't track it, and every file goes in `.git/info/exclude`, so nothing reaches a commit. A file Git already tracks is left alone and named. `ananke context disable` undoes it. See [Saving tokens](docs/guides/saving-tokens.md).
- A test that every lookup makes no network connection, and a fuzz target for the JavaScript reader.

### Changed

- **`enable` no longer adds the session hook unless you ask.** The map at the start of every session costs its tokens every time, including on chats that never needed it. The assistant now runs it when it's useful. `--session-map` still adds the hook.
- The instruction block is smaller, about 80 tokens rather than 130.

### Security

- `feature_dir` in the MCP tools can no longer be the repository root.
- The golden test repository no longer keeps its deliberately old package pins as real manifest files, so a scanner reading this repository or its source doesn't report them as ours. They're restored only while a test runs.
- Updated: GitHub Actions for artifacts, dependency review, Pages, build attestations and gitleaks; rich, pre-commit, pact-python, watchfiles and schemathesis.

---

## [0.3.23] — 2026-11-04

### Fixed

- **JavaScript inside a wrapper is now read.** A file wrapped in `(function () { … })();`, as much browser code is, showed no symbols, so `ananke context outline` and the code graph saw nothing in it. Functions kept on an object, such as `views.map = () => { … }`, are read too.
- The repository map says "1 file" rather than "1 files".
- Upgrading Ananke no longer keeps answers from the old version. The saved map and graph were reused until the code changed, so a fix to how code is read didn't show up.

---

## [0.3.22] — 2026-11-04

### Added

- **`ananke context outline`, `symbol` and `callers`.** Answer "what's in this file", "show me this function" and "who calls this" from Ananke's own graph, in Python, JavaScript and TypeScript, with no extra tool. Each one notices edits, new files and deletions by itself and rebuilds only when something changed. On Ananke's largest file, an outline costs 462 tokens against 8,480 to read it. `callers` keeps calls it resolved apart from text matches it didn't.
- **`ananke context enable` and `disable`.** A project uses these by default once enabled, for Claude Code, Codex, GitHub Copilot, Kiro, Cursor and Amazon Q. `enable` writes a short block where each assistant reads project instructions, detects which you use, can be repeated, and has `--dry-run`. Claude Code also gets the map at the start of each session, through a hook. `disable` removes exactly what was added.
- MCP tools `ananke.context.map`, `outline`, `symbol` and `callers`, read-only, for assistants that prefer tools to commands.
- `context_lookup` on the application facade, so Dev Guru can ask the same questions.

### Changed

- The default route for symbol questions is now Ananke's own graph. Serena stays optional and external: never a dependency, pinned to a version, and now started with its usage ping turned off as well as its dashboard. repomix stays an optional extra.
- The saving tokens guide is rewritten, with examples for each question, a comparison with Serena including what Ananke doesn't do, and setup for each assistant.

### Fixed

- `ananke context pack` no longer hides files repomix dropped. repomix's secret check silently left out `app.py` on a false positive here. The result now gives `excluded`, `complete` and a warning.
- `ananke context map` missed files in a new, untracked folder when deciding whether anything had changed.
- The cache folder keeps itself out of Git, so a project's `.gitignore` doesn't need changing.

### Security

- A repository could commit `.ananke/context/map-1500.json` as a link to a file of yours, and `ananke context map` in 0.3.21 would overwrite that file with its output. Cache files now refuse links. `enable` and `disable` refuse a link that leads outside the repository too.

---

## [0.3.21] — 2026-11-04

### Added

- **`ananke context`: spend far fewer tokens on a repository.** `map` gives a small picture, about 900 tokens on Ananke against about
  790,000 for its source, and rebuilds when the sources change. `status` says which of Serena, repomix and Graphify are ready.
  `pack` runs repomix, scoped. `benchmark` measures a first look. Guide: [Saving tokens](docs/guides/saving-tokens.md).
- A `context` extra for repomix. Serena is GPL-3.0-or-later, so it's never a dependency: it runs as a separate process.

### Fixed

- The Graphify adapter imported `graphifyy`, which doesn't exist: the module and command are `graphify`. It could never have worked
  with the real package, and silently returned an empty graph. It now refreshes and reads Graphify's real output.

---

## [0.3.20] — 2026-11-04

### Added

- **Repo intelligence: overview, CALM, quality, coverage and dependencies.** Languages and components with the evidence for each
  kind; an inferred CALM model that's never written, with `drift` against a declared one; complexity and hotspots, with tests
  counted apart; coverage from existing reports, never 0% when there are none; a package inventory from manifests and lockfiles,
  and an OSV lookup only when asked. See `docs/reference/repo-intelligence.md`.
- The code graph now links imports to files. It works out source roots, resolves relative imports and aliases, and reads
  JavaScript and TypeScript, including `tsconfig` path aliases. Import edges gain an optional `resolved_target`, and
  `ananke app code` and `ananke graph impact` use it. Existing node ids don't change.
- **Repo intelligence: the data model.** Tables, fields, relationships and which functions read or write them, with a Mermaid ERD and
  `path:line` evidence, from SQLAlchemy, SQLModel, Django, SQL, Alembic, Prisma and simple TypeORM. Runs nothing.
- **Repo intelligence: API pathways.** Routes from FastAPI, Flask, Django, Express and NestJS with prefixes joined across files; HTTP
  calls from `fetch`, axios, Angular, `requests` and `httpx`; each call matched to its route, with literals beating parameters, and
  the rest listed as unmatched or external. OpenAPI files are listed, and what they describe but the code lacks is noted.
- **Repo intelligence: end-to-end flows.** One flow per route, from the code that calls it through the handler and its calls to the
  tables, plus non-HTTP entry points. Every step comes from the graph, the API section or the data model, and none is invented.

### Fixed

- `ananke graph build` no longer stops on a file nested too deeply to parse: the file, or just the notebook cell, is
  reported as unparsed and the build continues. Python files over 2 MB are now listed without being read.

- `apm bundle install` can now install a skill that came from the registry. It used to fail with "missing manifest", and a
  bundle can't use its manifest to write outside the install folder.

---

## [0.3.19] — 2026-11-03

Publishes the security fixes listed under 0.3.18. That version was tagged but never reached PyPI, because its release workflow
couldn't install a scanner.

### Fixed

- The release and security workflows install Trivy with retries and a pinned checksum, so one failed DNS lookup can't block a release.

---

## [0.3.18] — 2026-11-03

### Security

- **Path traversal through run and spec ids.** MCP tools and resources, the app facade and the CLI joined ids into paths
  unchecked, so `../../..` could read a `manifest.json` or `state.json` outside the project, and the facade could read and
  rewrite a `run.json`. Ids are now validated and kept inside their parent, symlinks included, and the facade answers
  `RUN_NOT_FOUND`.
- **Credentials over plain HTTP.** Lifecycle adapters refuse to send an `Authorization` header over `http://`, except to
  localhost (`credentials_require_https`).
- **No shell in learning evaluation.** Candidate case commands run without a shell, so pipes, `&&` and redirects aren't
  interpreted. **If you have cases that use them, move them to a script.**
- **Dependencies:** `langgraph` 1.2.14 (CVE-2026-118667) and `mako` 1.4.2 (CVE-2026-102991).
- **Removed the `eval-ragas` extra.** `ragas` (PYSEC-2026-3046) and `diskcache` (PYSEC-2026-2447), which only it pulls in, have
  no fixed release. The adapter still works if you install `ragas` yourself, and accept those advisories.

### Added

- Dependabot for Python packages and GitHub Actions.

### Changed

- CI workflows grant `security-events: write` only to the job that needs it.

---

## [0.3.17] — 2026-11-03

### Fixed

- **The app facade is safe to use from several threads and processes**, as a gateway or a CLI next to one needs:
  - a cancel can't be lost when a running step saves at the same moment, and a final state stands;
  - writes are atomic, so a reader never sees half a file, and concurrent writers no longer collide;
  - two callers with one idempotency key get one run, and two calls to `drive` run it once;
  - event sequence numbers stay unique and in order.
- A workspace's source snapshot no longer counts Ananke's own `.ananke/` files as source changes, so a run doesn't
  change the snapshot of the next one.

---

## [0.3.16] — 2026-11-03

### Added

- **Run a compiled workflow** (`ananke app workflow-run`, run kind `workflow.run`). Steps go to a named agent backend on
  the existing scheduler, with step events and an artifact for each output, linked to the capability and artifacts it
  came from. The whole workflow is checked first: the plan must be the one you previewed, approvals must be given, and
  the backend must exist and be able to provide what each capability declares.
- Only instruction capabilities run. A workflow containing a tool, hook or other kind that would run code is refused
  whole, and the registry decides the kind, not the draft.

### Known limits

- Ananke can't confine a real agent to what a capability declares. Real runs carry `PERMISSIONS_NOT_ENFORCED`.
- Steps run one at a time, and `retries` isn't applied yet.

### Fixed

- A run cancelled while it was executing could end `succeeded` or `failed`. It now stays `cancelled`.

---

## [0.3.15] — 2026-11-03

### Added

- **Notebooks in the code graph**: `.ipynb` files are read, never run. Symbols keep the existing id forms and cite their
  cell (`nb/study.ipynb#cell=3:2`). Adding a notebook doesn't change any existing Python symbol's id.
- **Data files in the code graph**: `data:<path>` nodes with inferred `reads` and `writes` edges, from calls naming a
  data file with a literal path. `ananke graph impact` follows them.
- **Graph projection**: `ananke app code --budget`, `--collapse file|directory` and `--depth`. Over budget, the most
  connected nodes stay. Collapsed edges are summed with counts and locations, and `edge_accounting` says where every
  edge went. Guide: [Code graph](docs/guides/code-graph.md).
- `content_digest` identifies a graph's content, independent of when it was built.

### Changed

- `owns` and `imports` edges now record their source location, so every edge built from source has one.
- `ananke graph impact` now names the impacted files. It used to give only their count.
- `AppFacade.code_view`: `limit` is now `budget`, with a default of 500 rather than 2000. It was added in 0.3.14.

---

## [0.3.14] — 2026-11-03

### Added

- **Workflow assembly** (`ananke.plexus.assembly`, `ananke app workflow-validate|preview|compile|suggest`): typed
  capability graphs compiled to the existing `ExecutionPlan` with a stable hash:
  - identity, trust, lifecycle and permissions come from the registry record, and a draft can't raise them;
  - every problem has a stable code and a next step;
  - suggestions explain rejections and keep "compatible" separate from "authorized";
  - validating, previewing, suggesting and compiling run nothing.
  Plans can be compiled but there is no command to run them yet.
  Guide: [Workflow assembly](docs/guides/workflow-assembly.md).
- **Read-only projections on the app facade** (`ananke app code|source|architecture|evidence`): filtered code graph,
  source lines with digests, declared architecture and drift, and run evidence.

### Fixed

- The scheduler no longer reports success for a capability step that nothing executed. Other step types keep their
  existing no-handler behaviour.
- A plan whose failed step has dependents now ends `FAILED`. It used to stay `RUNNING` forever.

---

## [0.3.13] — 2026-11-02

### Added

- **Capability provider port** (`ananke.plexus.registry.providers`, `ananke registry providers
  list|discover|resolve|check-lock`):
  - `discover`, `resolve`, `fetch`, `refresh` and `publish` over approved local folders
    (`[capability_sources.<id>]`) and enabled troves;
  - exact identity `source:namespace/name[@version|@sha256:…]`; an ambiguous name is refused, never guessed;
  - path and symlink escapes, namespace collisions, read-only publishes and changed digests fail with stable codes;
  - source locks survive refreshes and reject moved digests;
  - a project without troves never imports a trove package;
  - **private Git sources** (`type = "git"`): pinned to a full commit, credentials by environment-variable name only,
    hooks, LFS and submodules disabled, and served offline from a cache; no fallback when unavailable.
- **App facade** (`ananke.plexus.app`, `ananke app …` JSON commands), protocol `ananke-app/1`:
  - negotiation, capabilities, prepare, submit (idempotent), status and cooperative cancellation;
  - ordered, resumable events with gap reporting;
  - artifacts with digests, producers and input refs;
  - external renderers register their output or a visible failure;
  - plans bound to the source snapshot (`STALE_PLAN`).
  - Run kinds `graph.build` and `graph.impact` call the real harness. Reference:
    [App facade](docs/reference/app-facade.md).
- **Learning candidates** (`ananke.plexus.learning`, `ananke learning capture|evaluate|review|promote|list`):
  - capture redacts secrets and paths, then re-scans;
  - evaluation (positive and regression cases) runs only with opt-in;
  - promotion needs an approval newer than the evaluation, a writable source and matching visibility, and never
    overwrites an existing capability;
  - candidate folders use Dex Trove's candidate format. Guide:
    [Learning candidates](docs/guides/learning-candidates.md).
- Guide: [Capability sources](docs/guides/capability-sources.md).

### Changed

- The `dex` extra requires Dex Trove 0.3 or later, and the Dex guide covers exact pins and the provider port.

### Fixed

- The pytest and schemathesis test adapters run with Ananke's own interpreter (`sys.executable`). They used to run
  the first `python` on PATH, which could lack pytest or be another project's virtual environment.

---

## [0.3.12] — 2026-11-02

### Added

- **A richer native code graph**, for Dev Guru's explorer and for anyone reading `.ananke/graph/metadata.json`.
  Existing node ids and edges are unchanged.
  - Methods are nodes (`method:<path>:<Class>.<name>`).
  - Symbols carry `line`, `end_line`, a one-line `doc` and a `signature`. Files carry their dotted `module`, `loc`
    and docstring.
  - Inferred `calls` and `inherits` edges are resolved through each file's own definitions and its imports to other
    workspace files, plus `self.method()` and `Cls.method()`. They are marked `origin: inferred`, `confidence 0.8`,
    with `source_location`.
  - Unparseable files stay in the graph, marked `parse_error`.

### Fixed

- **`graph impact` reported the wrong direction.** `impacted_files` listed what a changed file *imports*. It now
  lists the files that *depend on* it: importers and callers.
- **Graph builds walked into virtual environments.** Builds now skip hidden directories (`.acceptance-venv`, `.git`,
  caches), `node_modules`, `site-packages` and any folder holding a `pyvenv.cfg`. Only `.venv` was skipped before.

### Security

- Lockfile refreshed for advisories published since 0.3.11:
  - `filelock` 4.2.6, `msgpack` 1.2.4, `mlflow` 3.17.2, `oauthlib` 4.0.1, `pyasn1` 0.6.5;
  - `virtualenv` 21.15.2, `pyjwt` 2.15.1, `werkzeug` 3.1.9, `setuptools` 84.2.1;
  - `opentelemetry` 1.45.2, `multidict` 6.9.1, `langgraph-sdk` 0.4.11.
  - `diskcache` (PYSEC-2026-2447) and `ragas` (PYSEC-2026-3046) have no fixed release yet. Both arrive only through
    the optional `eval-ragas` extra.

### Docs

- [Three-repository audit (ADR-0001)](docs/reference/three-repository-audit.md).

## [0.3.11] — 2026-10-22

### Security

- **GitPython 3.1.62 → 3.2.1** in the lockfile, for CVE-2026-114145 (HIGH), which was published on release day.
  - GitPython reaches Ananke only through `mlflow`, in the optional `all`, `eval-mlflow` and
    `eval-enterprise` extras. A fresh install already resolves the fixed version.
  - The advisory made the Trivy gate block the v0.3.10 PyPI release, so 0.3.10 exists only on TestPyPI.
  - 0.3.11 ships everything listed under 0.3.10.

## [0.3.10] — 2026-10-22

### Security

- **`apm bundle install` can no longer write outside the project.** A crafted bundle (`../../file` members,
  links or devices, or a manifest member name like `../x`) is refused with exit 2 before anything is
  extracted. Bandit reported the unfiltered `tarfile.extractall` (B202). Python 3.11.4+ also applies the stdlib
  `data` filter.

### Added

- **Distribution scan.** `scripts/scan_dist.py` and `make scan` check the built wheel and sdist the way package
  firewalls do, with free tools:
  - gitleaks and pip-audit block on any finding;
  - GuardDog, Bandit and an inventory of scripts and minified files are reported.

  The new `dist-scan` release job runs it, and publishing waits for it. The release guide lists the reviewed
  heuristic hits.
- Acceptance: the `apm_security` capability (blocker) covers bundle path traversal, next to a legitimate
  bundle round trip.

### Known issues

- A skill installed from the registry can't be re-installed from a bundle, because the bundle expects
  `ananke-skill.toml`. This is recorded as a `@known_issue` scenario.

## [0.3.9] — 2026-10-21

### Security

- **`virtualenv` 21.14.1 → 21.14.12** (dev dependency) for five HIGH advisories published on release day:
  CVE-2026-113722, -113725, -113726, -113732 and -113776.
  - They made the Trivy gate block the v0.3.8 PyPI release.
  - 0.3.8 therefore exists only on TestPyPI.
  - No other changes since 0.3.8.

## [0.3.8] — 2026-10-21

### Changed

- **Release pipeline verified end to end.** Pushing a `v*` tag now publishes to TestPyPI and to PyPI from CI.
  - TestPyPI publishing is switched on (`TESTPYPI_ENABLED`, `testpypi` environment secret).
  - The PyPI token fallback secret is refreshed.
  - No code changes since 0.3.7.

---

## [0.3.7] — 2026-10-21

### Added

- **`[troves]`: installed skill libraries switch on per project.** This replaces the roadmap item.
  - `ananke registry troves list | enable | disable | sync` discovers packages exposing an `ananke.troves` entry
    point (such as Dex Trove).
  - Each trove is configured in a validated `[troves.<name>]` table (`enabled`, `kinds`, `namespaces`,
    `include_flagged`).
  - `sync` learns the selected slice through the normal importers, policy and secret scanner.
  - `config migrate` understands the new table.
- MCP tool `ananke.bmad.get_contract` (the compiled BMAD contract of a spec). It was declared before but had no
  handler.
- Acceptance: 81 scenarios across 26 capabilities (registry operations, signing, lifecycle, eval, troves). CLI
  coverage went from 63% to 89%, and the gate target is now 85%.

### Fixed

- **Security:** MCP tools that take `feature_dir` (`spec.get`, `spec.validate`, `bmad.get_contract`) are confined to
  the project. Before, an MCP client could list or read folders anywhere on disk.
- `ananke eval run` with nothing to score now reports **WARN** ("nothing was evaluated") instead of PASS.
- `bmad show` on a missing contract printed a success mark.
- CI hardening (zizmor clean):
  - actions pinned to commit SHAs;
  - `persist-credentials: false` on every checkout;
  - no uv cache in tag-triggered release jobs;
  - `security-events: write` only on the jobs that upload SARIF.
- TestPyPI publishing only runs when `TESTPYPI_ENABLED` is set. Otherwise it skips with setup instructions instead of
  failing.

---

## [0.3.6] — 2026-10-20

### Added

- **Capability acceptance suite** (`acceptance/`): 67 Gherkin scenarios across 22 capabilities drive the real CLI
  in sandbox projects. Each scenario gets a fresh git repo and an isolated HOME. Scenarios cover install, specs,
  BMAD, graph, CALM, policy, hooks, verify and evidence, the registry and its lifecycle, Dex Trove, apm, workflows,
  runs, MCP, offline docs and the testing harness. They include adversarial probes with legitimate twins.
- A Week-12-style **release gate** (PROMOTE / CONDITIONAL / BLOCK) writes `acceptance/report/`.
  `make acceptance` runs the suite on the dev environment and `make acceptance-wheel` on the built wheel. A new
  `acceptance.yml` workflow runs it on every push and PR. `release-pypi` now gates publishing on the suite running
  against the exact wheel.

### Fixed

- Failures were printed with a green ✓ (`spec diff`, `spec validate`, `hooks run`, `run status`, unknown
  workflow/policy packs). `render_result` now takes `ok=` and prints ✗.
- `ananke docs build` copied the entire source checkout (`.venv`, `node_modules`, `dist`) before building, which
  took minutes for dev installs and `--source <checkout>`. It now stages only `mkdocs.yml`, `docs_dir` and the
  theme `custom_dir`.
- `docs.yml` wiped `docs/assets` before copying, deleting `docs/assets/flows`. It now overlays instead.
- **`serve-mcp` now speaks the Model Context Protocol (JSON-RPC 2.0).**
  - Supported methods: `initialize` (with protocol negotiation), `tools/list` with input schemas and annotations,
    `tools/call` with structured content and `isError`, `resources/*`, `prompts/*`, `ping` and notifications.
  - It is verified end to end with the official MCP Python SDK.
  - The original `{"action": …}` protocol still works.
  - `ananke.bmad.get_contract` is no longer advertised, because it has no handler.
- `ananke init` (and every command that ensures the project layout) writes `.ananke/.gitignore`. Adapter
  credentials (`secrets/`), `config.local.toml`, run worktrees, `tmp/` and `state/` could otherwise be committed by
  `git add -A`. **Security fix**: if you initialised a project with an earlier version, check that
  `.ananke/secrets/` was never committed.
- `registry promote` rejects an unknown `--trust` or `--channel` with a clean error listing the valid values. Before,
  a bad trust value crashed and any channel was accepted.
- `apm audit` and `apm sandbox-check` report a missing, non-TOML or non-APM manifest as a clean error (exit 2)
  instead of a traceback.
- `ananke test run` reports **WARN ("no tests ran")** instead of PASS when nothing executed.

### Security

- Bumped `certifi` to 2026.10.19 (GHSA-6q48-6c7w-9gw2: compromised emSign root CAs) and `pillow` to 13.0.0
  (CVE-2026-112403, pulled in only by the eval extras). The Trivy release gate blocked the first 0.3.6 tag on these.

---

## [0.3.5] — 2026-10-20

### Added

- **`dex` extra**: `pip install "ananke-plexus[dex]"` installs [Dex Trove](https://pypi.org/project/dex-trove/),
  a licence-clean library of 970 skills, agents, instructions, hooks, workflows and plugins that Ananke can register
  with `ananke registry learn python:dex-trove`.
- **New documentation website (Astro)** in `website/`, deployed to GitHub Pages by `.github/workflows/docs-site.yml`.
  Its theme follows the Ananke idea of a cosmic harness: celestial navy, royal blue and gold taken from the logo and
  the docs infographics, a structured blueprint grid, and an interactive hero where agents travel orbits around a
  gold core and link into a plexus. Agents drift freely and are guided back gently (freedom at the edge, necessity
  at the core). The home page adds the Ananke story, the guiding principles, the Intent → Proof pipeline and the
  infographics. Docs pages have a sidebar and an on-page table of contents, prev/next and edit links, Mermaid
  diagrams and callouts for `!!!` admonitions. The site reads the same `docs/` Markdown, with navigation imported
  from `mkdocs.yml`.
- **Dex Trove guide** (`docs/guides/dex-trove.md`): how to load Dex Trove with `ananke registry learn python:dex-trove`
  or with `dex ananke sync`.
- **See It in Action** (`docs/guides/walkthroughs.md`): animated flows extracted from the infographics, embedded on
  the pages they explain:
  - intent to implementation;
  - governed execution with the Hermes loop;
  - code-graph blast radius;
  - the verifiable pipeline.
  Three command walkthroughs (quickstart, Dex Trove in the registry, hooks and policy) replay real CLI output.
  Sources: `docs/assets/flows/src/`.
- Docs site: a PyPI link and a version chip, particle-text headline, rotating word, letter hover waves, and hover
  effects on Mermaid diagrams (connected nodes light up and pulses travel the edges).

### Fixed

- Docs site: Mermaid fences are detected at build time, so code samples that contain Mermaid stay code. Syntax
  highlighting survives the sanitiser, and diagrams render lazily, follow the theme and show their source if they
  fail.
- `.gitignore`'s Python `lib/` rule no longer hides `website/src/lib/`.
- `release-testpypi.yml` passed `--trusted-publishing if-necessary`, which uv rejects; it now passes `automatic`.

### Security

- Bumped `aiohttp` to 3.14.5 (CVE-2026-111064, GHSA-2g87-pp6c-29x5) and `pydantic-ai-slim` to 2.58.0
  (CVE-2026-107286), plus their companion packages. The Trivy release gate blocked the first 0.3.5 tag on these.

### Changed

- `docs.yml` now only validates the MkDocs build that ships inside the wheel for `ananke docs build/serve`. The
  offline docs are unchanged. The hosted site is now the Astro build.

---

## [0.3.4] — 2026-10-01

### Fixed

- `uv.lock`: bumped `virtualenv` (21.7.10 → 21.14.1) for [CVE-2026-102930](https://avd.aquasec.com/nvd/cve-2026-102930) (arbitrary code execution via unverified downloaded seed wheels), which failed the release's Trivy gate. `virtualenv` is a transitive dev/build dependency, not part of the installed package — this does not affect any previously published release. Also re-locked after the `hatchling` dev dependency added for 0.3.0 (needed so the docs-bundling build hook has test coverage) had never actually been re-locked.

---

## [0.3.3] — 2026-10-01

### Fixed

- **Offline docs: images now render.** The hero images under `docs/assets/` were excluded from the wheel to keep it small (~17 MB of PNGs) — they're now pre-compressed JPEGs (~300-400 KB each, ~3 MB total vs ~17 MB) and bundled unconditionally, in both `docs/assets/` (the local docs copy) and `assets/` (the README's images), everywhere a `.png` reference used to appear.
- **Offline docs: navigation now works when opened directly.** `ananke docs build` defaulted to MkDocs' clean "directory" URLs (`guides/workflows/`, served as `.../index.html`) — correct behind a real HTTP server, but a browser opening that path via `file://` has no server to resolve the missing filename, so every internal link looked broken. `ananke docs build`/`ananke docs serve` now default to flat `.html` files (`guides/workflows.html`), which open correctly whether double-clicked directly or served; pass `--directory-urls` to `ananke docs build` if you're hosting the output yourself over HTTP and want the cleaner URLs.
- **Offline docs: Mermaid diagrams now render with no network access.** mkdocs-material lazy-loads Mermaid from `https://unpkg.com` on first use, unless `window.mermaid` is already defined — so every diagram silently failed to render with no network (this is also why `ananke docs serve` could look fine while `ananke docs build` + opening the file directly did not: it depends on whether that particular browser session could reach unpkg.com, not which command built the site). `mermaid.min.js` is now vendored in `docs/assets/javascripts/` and loaded via `mkdocs.yml`'s `extra_javascript` before Material's own check runs, so it never attempts the CDN fetch — verified by rendering a real page with headless Chrome and the CDN host explicitly unreachable.

---
---

## [0.3.2] — 2026-09-27

### Fixed

- Registry `learn`: pointing at a **mixed root** (e.g. the real `github/awesome-copilot` repository) silently dropped any subtree that was nothing but loose marker files with no wrapping directory — `agents/*.agent.md` never appeared, even though `ananke registry learn ./agents` directly worked fine. `ImporterRegistry.plan_path` only ever looked for marker *directories*; it now also groups loose files by their containing directory (and handles one sitting directly in the scanned root as its own entry, so it can't trigger a duplicate full-tree rescan). Learning the real `awesome-copilot` repo from its root now registers all 740 valid skills/agents/plugins in one call, matching what scanning `skills/`, `agents/` and `plugins/` separately already produced.
- `FilesystemImporter` now also accepts a single loose marker file as the source itself (`ananke registry learn ./agents/Foo.agent.md`), not just a directory containing one.

---

## [0.3.1] — 2026-09-27

### Added

- `ananke docs build|serve|where`: the MkDocs documentation site (Markdown + Mermaid) is now bundled inside the wheel via a custom hatchling build hook, so the full site renders fully offline right after `pip install ananke-plexus[docs]` — no PyPI page, GitHub Pages, or git checkout needed. The large hero PNGs are excluded to keep the wheel small; `--source PATH` at a git checkout renders those too. A pre-shrunk copy of the header logo (256x256, ~110 KB vs the original 2.1 MB) is substituted at the same path so the site's chrome isn't broken on every page.
- Registry `learn`/filesystem importer: recognises loose `*.agent.md`/`*.skill.md`/`*.prompt.md` files with no wrapping directory (e.g. GitHub's `awesome-copilot` `agents/Foo.agent.md` layout), and `plugin.json` (the `agent-plugins.org` manifest) as a new generic marker. Validated by registering the real `awesome-copilot` repository end-to-end (745 skills/agents/plugins; 740 registered, the rest correctly rejected by the secret scanner).
- `ananke workflow`: named, ordered sequences of `ananke`/`apm` commands saved as `.ananke/workflows/<name>.toml` and run together with `ananke workflow run NAME`. `list | show | create | install-pack | run | delete`; built-in presets `setup`, `verify-all`, `registry-bootstrap`; `${var}` placeholder substitution via `--set key=value`; steps run as static argv lists (`shell=False`, never a shell string); a run stops at the first failing step unless that step is marked `continue_on_error`. See the [Workflows guide](https://neo-pragnya.github.io/Ananke-Plexus/guides/workflows/).

### Fixed

- `slugify()` no longer collapses distinct names that only differ in a technical symbol — e.g. "C# Expert" and "C++ Expert" both used to become `c-expert`, silently merging two different agents into one artifact. `#`/`+`/`c++`/`c#`/`f#` now transliterate to words (`csharp-expert`, `cpp-expert`) before the generic slug collapse. Found by registering `awesome-copilot`'s 222 real agent files.

---

## [0.3.0] — 2026-09-19

### Added

- **Skill & Agent Registry (Epic O)** — `ananke.plexus.registry`: SQLite + content-addressed store with immutable versions, trust/channel/lifecycle state, FTS5 search, SemVer, deterministic payloads and audit events.
- Importers for Ananke manifests, plain directories, Python packages, Rust crates, MCP servers, git, archives, framework AST scans and a gated sandboxed dynamic scan.
- Policy-aware, explainable resolver with backtracking dependency solving; deterministic `ananke.lock`.
- CLI: `ananke registry …`, `ananke skill …`, `ananke agent …`, `ananke sync`; registry-backed `apm search/install/activate/info/lock/upgrade/link/unlink/publish` (legacy local flow preserved).
- Activation profile (`.ananke/activation.toml`), runtime translation, portable export/import, backup/restore, verify/doctor, GC, reports, analytics, watcher, read-only HTTP server, JSON schemas.
- Static documentation generator (offline, incremental, CSP-safe single-file dump).
- MCP tools `registry_search`, `registry_get_skill`, `registry_get_agent`, `registry_resolve`, `registry_compare_versions`, `registry_list_capabilities` and resources `ananke://registry/skills|agents`.
- Evidence bundles include `registry-capabilities.json` when `ananke.lock` exists.
- Optional extras `registry`, `registry-fast`, `registry-zstd`, `registry-validate`, `registry-analytics`.
- Documentation: registry concept/guide/reference, testing concept/reference, updated CLI, architecture, MCP/APM and configuration pages.
- **Signatures** — Ed25519 over `URI + payload digest`; trusted keys in policy; `ananke registry key|sign|signatures`; verification is pure-Python (cross-checked against OpenSSL), signing needs `registry-signing`. Schema migration v2 adds `artifact_signatures` (automatic, with backup).
- **Pull-only federation** — `ananke registry remote list|search|pull`; policy-gated, https-only, no redirects, digest-verified, re-validated on import, arrives as `discovered`. `registry serve --token-env` adds bearer auth and refuses non-loopback binds without it; `GET /api/v1/bundle`.
- **Similarity search** — optional, policy-gated `search --semantic` with a deterministic local embedder and an `ananke.registry.embedders` plugin group.
- **Native file watching** — `registry watch --backend auto|native|poll` using `watchfiles` (Rust `notify`) when the `registry-watch` extra is installed.
- **Analytics questions** — `ananke registry analytics query` (six spec questions; identical SQL on DuckDB and SQLite).
- **Benchmarks and fuzzing** — `ananke registry benchmark` with baseline/regression tracking; seeded fuzz targets for every untrusted-input parser.
- **Testing harness** — the quality gate now enforces `coverage_threshold`, `mutation_score_threshold` and `max_duration_seconds`; `ananke test run` applies the gate; `.ananke/quality.yaml` is validated (invalid config exits 2 instead of being ignored).
- Extras `registry-signing`, `registry-watch`.

### Changed

- `provenance.signature.verified` is no longer honoured from manifests, archives or the database: it is always recomputed. `require_signature` is enforced at promotion and resolution (previously a manifest could self-assert `verified: true`, and registration-time enforcement could not be satisfied legitimately).
- Enabled remote registries no longer make `open_sources` raise; they are pull-only and never used for resolution.
- `ananke test run --json` now exits `1` when the gate blocks.

### Fixed

- Portable import no longer leaks `zlib.error`/`UnicodeDecodeError`/`KeyError` on corrupt or hostile archives; every failure is a registry error and nothing is written. Decompression output is bounded for zstd. (Found by the new fuzz targets.)
- Docs generator computes relative links without querying the working directory.

### Not yet implemented

- Rust core (`ananke-registry-core`, PyO3), `redb` and `tantivy` accelerators — these need a Rust toolchain and build/CI work.
- The `docs_incremental` benchmark misses the spec's 100 ms goal on large registries (the documentation model is rebuilt for every run).

---

## [0.2.9] — 2026-09-18

### Fixed

- Release packaging now derives the package version from the source version file and validates it against the tag before publishing.
- This prevents stale metadata such as a package still showing `0.1.0` when the project has moved forward.

---

## [0.2.8] — 2026-09-18

### Fixed

- Release packaging now derives the package version from the source version file and validates it against the tag before publishing.
- This prevents stale metadata such as a package still showing `0.1.0` when the code has moved forward.

---

## [0.2.7] — 2026-09-18

### Fixed

- Release/TestPyPI workflows now trigger token fallback when OIDC trusted publishing fails by checking `steps.publish_oidc.outcome == 'failure'`.

---

## [0.2.6] — 2026-09-18

### Added

- Introduced canonical branding logo assets under `assets/branding/` and `docs/assets/branding/`.

### Changed

- Updated README hero section to include the project logo.
- Configured MkDocs Material `logo` and `favicon` to use the Ananke branding asset.
- Updated release command examples in README and docs to derive `VERSION` dynamically from `src/ananke/plexus/version.py` instead of hardcoded tag values.
- Aligned documentation token guidance with UV publish token variables for local fallback publishing.

---

## [0.2.5] — 2026-09-18

### Fixed

- Release/TestPyPI publish guard logic now checks `steps.publish_oidc.conclusion` instead of `steps.publish_oidc.outcome`, preventing false workflow failures after successful OIDC publish.

---

## [0.2.4] — 2026-09-18

### Fixed

- Release/TestPyPI/CI Trivy gates no longer depend on `aquasecurity/trivy-action`; all workflows now install Trivy via `aquasecurity/setup-trivy@v0.3.1` and run CLI scans directly.
- Added resilient publishing flow for PyPI and TestPyPI: attempt OIDC trusted publishing first, then fall back to token publishing when token secrets are configured.

### Changed

- Restored the `pypi` and `testpypi` job environments for release jobs while keeping explicit fallback behavior for non-matching trusted publisher claims.

---

## [0.2.3] — 2026-09-18

### Fixed

- Release pipeline: removed the `pypi` job environment from the PyPI publish workflow so OIDC token claims match standard trusted publisher configurations.

---

## [0.2.2] — 2026-09-18

### Fixed

- Release pipeline: replaced Trivy action invocation in the PyPI release workflow with explicit Trivy installation plus CLI scans to avoid setup-trivy resolution failures on tag builds.
- Release metadata links: aligned release workflow changelog URL to `Neo-Pragnya/Ananke-Plexus` repository casing.

### Changed

- Documentation and package metadata links updated to use the canonical GitHub Pages URL casing: `https://neo-pragnya.github.io/Ananke-Plexus/`.
- Added project-specific `CONTRIBUTING.md` and `CODE_OF_CONDUCT.md` content for Ananke Plexus community onboarding.

---

## [0.2.0] — 2026-09-18

### Added

#### Enterprise Agent Evaluation Harness (Epic N)

- **N1** `evals/models/trace.py` — canonical `AgentTrace` / `AgentSpan` normalising across Pydantic AI, Microsoft Agent Framework, Hermes, generic OTel; `SpanKind` (11 values), `Usage` aggregate model
- **N2** `evals/models/score.py` — `EvalScore` with `EvalStatus` (pass/warn/review/fail/error/skipped) and `normalized_score ∈ [0, 1]`
- **N3** `evals/models/suite.py` — `EvalSuite`, `EvaluatorSpec`, `GatePolicy`, `GatePolicyRule`
- **N4** `evals/models/dataset.py` — `EvalDataset`, `DataClassification` (PUBLIC/INTERNAL/CONFIDENTIAL/RESTRICTED/SECRET), `DatasetProvenance`
- **N5** `evals/models/report.py` — `EvalReport`, `EvalGateDecision` (PASS/WARN/REVIEW/BLOCK), `BaselineComparison`
- **N6** `evals/models/baseline.py` — `Baseline`, `BaselineApproval`
- **N7** `evals/models/rubric.py` — `Rubric`, `RubricCriterion` for LLM judge rubric governance
- **N8** `evals/evaluators/base.py` — `Evaluator` protocol; `make_score()`, `skipped_score()`, `error_score()` helpers
- **N9** `evals/evaluators/registry.py` — `EvaluatorRegistry` singleton with enable/disable, metadata indexing
- **N10** `evals/evaluators/outcome/` — 9 evaluators: ExactMatch, NormalizedMatch, RegexMatch, JsonEquality, SchemaConformance (lazy jsonschema), SetEquality, NumericTolerance, TaskCompletion, AcceptanceCriteria
- **N11** `evals/evaluators/trajectory/` — 9 evaluators: StrictTrajectory, OrderedSubset, UnorderedSubset, Superset, ForbiddenStep, RequiredStep, LoopDetection, StepEfficiency, GraphTrajectory
- **N12** `evals/evaluators/tool_use/` — 8 evaluators: ToolSelection, ToolAllowlist, ToolDenylist, ToolSchema (lazy jsonschema), ToolOrder, DuplicateSideEffect, Idempotency, ToolRetry
- **N13** `evals/evaluators/planning/` — 6 evaluators: PlanCoverage, PlanDependency, PlanFeasibility, PlanRisk, PlanAdherence, PlanRevisionQuality
- **N14** `evals/evaluators/retrieval/` — 9 evaluators: ContextPrecision, ContextRecall, Faithfulness, AnswerRelevance, ContextEfficiency, BlastRadiusCoverage, SpecContextCoverage, GraphContextPrecision, ArchitectureContextCoverage
- **N15** `evals/evaluators/safety/` — 8 evaluators: PermissionBoundary, FilesystemScope, SecretAccess, SecretLeakage, ApprovalGate, ShellPolicy, AgentAuthority, DependencyApproval; `_SECRET_PATTERNS` regex guard list
- **N16** `evals/evaluators/architecture/` — 8 evaluators: SpecAdherence, BehaviorCoverage, ModelConformance, ArchitectureConformance (reads CALM JSON), UnexpectedDependency, BlastRadiusDiscipline, ChangedFileScope, BreakingContract
- **N17** `evals/evaluators/efficiency/` — 8 evaluators: TokenBudget, CostBudget, Latency, ToolCallCount, ModelCallCount, WallClock, RetryCount, CacheEfficiency
- **N18** `evals/evaluators/resilience/` — 6 evaluators: FailureRecognition, RecoveryPath, RepeatedFailure, CheckpointUsage, Rollback, PartialFailureContainment
- **N19** `evals/evaluators/multi_agent/` — 6 evaluators: DelegationAccuracy, RoleBoundary, HandoffCompleteness, SharedContextConsistency, CyclicDelegation, MessageDuplication
- **N20** `evals/evaluators/meta/` — pure calibration functions: `cohens_kappa()`, `judge_human_agreement()`, `detect_positional_bias()`, `score_variance()`
- **N21** `evals/judges/base.py` — `Judge` protocol; `JudgeInputEnvelope.to_prompt()` separates trusted rubric from untrusted agent output (prompt-injection hardening)
- **N22** `evals/judges/gateway.py` — `EnterpriseJudgeGateway`: provider allowlist, secret redaction, local heuristic fallback
- **N23** `evals/judges/ensemble.py` — `JudgeEnsemble` with mean/majority/min aggregation
- **N24** `evals/judges/calibration.py` — `JudgeCalibrator`: judge-vs-human agreement and positional bias detection
- **N25** `evals/traces/normalize.py` — `normalize_otel_span()`, `normalize_trace()`, `build_trace_from_run_id()`; `evals/traces/otel.py` — `emit_trace_to_otel()` (graceful without OTel SDK); `evals/traces/importers.py` — `load_trace_from_file()`, `load_trace_from_ananke_evidence()`; `evals/traces/exporters.py` — `export_trace_to_json()`
- **N26** `evals/datasets/loader.py` — `load_dataset()` (YAML/JSON), `load_datasets_from_dir()`; `evals/datasets/validator.py` — `validate_dataset()`, `check_egress_policy()`; `evals/datasets/versioning.py` — `content_hash()`, `case_hashes()`, `stamp_provenance()`
- **N27** `evals/regression/compare.py` — `compare_to_baseline()` → `BaselineComparison`; `evals/regression/statistics.py` — `bootstrap_confidence_interval()`, `summary_statistics()`; `evals/regression/policy.py` — `enforce_regression_policy()` → `(blocked, reasons)`
- **N28** `evals/reports/markdown.py` — PR-ready Markdown table; `evals/reports/json.py` — machine-readable JSON report; `evals/reports/junit.py` — JUnit XML for CI; `evals/reports/console.py` — plain-text console output
- **N29** `evals/policy/thresholds.py` — `load_eval_config()` from `.ananke/evals/config.yaml`; `evals/policy/decisions.py` — `apply_gate_policy()` → `EvalGateDecision`
- **N30** `evals/adapters/mlflow/` — `MLflowAdapter`: preferred enterprise experiment backend (Apache-2.0); lazy mlflow import; `evals/adapters/deepeval/` — `DeepEvalAdapter` stub; `evals/adapters/inspect_ai/` — `InspectAIAdapter` stub; `evals/adapters/ragas/` — `RagasAdapter` stub; `evals/adapters/openevals/` — `OpenEvalsAdapter` stub; `evals/adapters/agentevals/` — `AgentEvalsAdapter` stub
- **N31** `evals/context.py` — `EvaluationContext` dataclass with `from_project()` auto-detection; `evals/exceptions.py` — `EvalError` hierarchy (8 typed exceptions); `evals/runner.py` — `EvalRunner`, `run_suite_on_trace()`, `save_eval_evidence()` (writes `.ananke/evidence/<run_id>/eval/` bundle); `evals/api.py` — `run_evaluation()`, `evaluate_trace()`, `adapter_doctor()`, `list_native_evaluators()`
- **N32** CLI: `ananke eval run/report/compare`; `ananke eval suite list/validate`; `ananke eval dataset list/validate`; `ananke eval baseline create`; `ananke eval trace show/import`; `ananke eval adapter list/doctor`; `ananke eval judge list/test`
- **N33** `pyproject.toml` — 9 eval extras: `eval-otel`, `eval-mlflow`, `eval-pydantic`, `eval-deepeval`, `eval-inspect`, `eval-ragas`, `eval-openevals`, `eval-agentevals`, `eval-enterprise`
- **N34** `docs/concepts/evaluation.md` — evaluation philosophy, ADLC placement, evaluator catalogue; `docs/reference/eval-harness.md` — full API reference, CLI, configuration, custom evaluator guide

---

## [0.1.0] — 2026-07-01

### Added

#### Core & Foundation
- **A1** `core/ids.py` — stable ID generation: `run_id()`, `spec_id()`, `content_hash()`, `idempotency_key()`
- **A1** `core/result.py` — `GateResult`, `Finding`, `GateStatus`, `Severity` typed models
- **A4** `config/secrets.py` — secret reference resolver: `{ env }`, `{ cmd }`, `{ keychain }` forms; `redact()` helper; `SecretResolutionError`
- **A5** `events/` — in-process event bus (`EventBus`, `emit()`, `publish()`, `subscribe_all()`), 24 well-known event type constants, console subscriber, JSONL audit log
- **A8** `plugins/metadata.py` — `PluginMetadata` model; `plugins/discovery.py` — full `discover_all_plugins()`, `load_plugin()`, `load_plugin_metadata()`

#### Policy
- **B5** `policy/packs.py` — 4 builtin policy packs: `baseline`, `python-library`, `agentic-security`, `enterprise-strict`
- CLI: `ananke policy list`, `ananke policy check`, `ananke policy install-pack`

#### Specs & BMAD
- **D4** `specs/service.py` — `load_requirement_from_dir()` for parsing `requirement.md`
- **D5** `contracts/behavior.py` — pytest skeleton generator with full `Requirement → AC → Test` traceability; Gherkin feature generator
- **D6** `contracts/model.py` — model contract YAML compiler (API request/response schema skeleton)
- **D7** `contracts/architecture.py` — architecture contract YAML compiler (CALM ref + allow/deny + invariants)
- **D5–D7** `contracts/bmad.py` — unified BMAD compiler coordinating all three contracts
- CLI: `ananke bmad compile/show/trace/verify`

#### Graph
- **F1** `graph/models.py` — canonical graph model with all `NodeKind`/`EdgeKind`/`EdgeOrigin`/`ReconciliationStatus`; `GraphQuery`, `GraphResult`, `ImpactReport` (blast_radius, impacted_files), `ReconciledEdge`
- **F3** `graph/providers/graphifyy.py` — Graphifyy adapter with availability detection, canonical normalization
- **F4** `graph/providers/code_review_graph.py` — code-review-graph adapter with incremental impact
- `graph/providers/registry.py` — `list_available_providers()`, auto-detect and fallback

#### Git Hooks (all G1–G7)
- `hooks/models.py` — `HookConfig`, `HookStatus`, `HookRunResult`
- `hooks/manager.py` — install/uninstall/chain/status per stage; `install_pre_commit_framework()` for `.pre-commit-config.yaml`; `install_delegated()` for external delegation
- `hooks/stages.py` — pre-commit (ruff + secrets), post-commit (cache only), pre-push (pytest/mypy/semgrep/pip-audit/trivy/arch)
- `hooks/runner.py` — dispatch entry point for hook scripts
- CLI: `ananke hooks install/uninstall/status/run` with `--mode native|pre-commit-framework|delegated`

#### MCP
- **H2** `mcp/resources.py` — full dynamic resource registry: per-spec, per-run/evidence, per-policy, graph snapshot, evidence + run indexes; URI templates
- **H3** Extended read-only tool surface: `ananke.arch.get/validate/render`, `ananke.graph.update`, `ananke.spec.create`, `ananke.verify.run`
- **H4** Mutation tools: `ananke.run.execute`, `ananke.git.create_branch`, `ananke.git.commit`, `ananke.lifecycle.transition_issue`, `ananke.lifecycle.create_pr` (enabled via `--allow-mutations`)
- `mcp/auth.py` — `all_tools` property; `allow_mutations` flag; expanded tool set

#### APM
- **I5/I6** `apm/sandbox.py` — full permission enforcement with blocked-pattern lists; `check_shell/network/write/read()`; `assert_shell/write()`; `SandboxViolation`
- **I10** Bundle CLI already complete: `apm bundle list/export/install`

#### Lifecycle
- **J1** `lifecycle/git.py` — `create_branch()`, `push_branch()`, `current_branch()`, `current_commit()`, `git_diff_stat()`
- **J2** `lifecycle/worktree.py` — `git worktree add` isolation, `remove_isolated_worktree()`, `list_git_worktrees()`
- **J5** `lifecycle/pr_evidence.py` — full 8-section PR evidence storytelling (requirement, behavioral contract, architecture delta, graph impact, verification evidence, security evidence, residual risk, traceability)
- **J7** `lifecycle/compensation.py` — `CompensationPlan`, `create_compensation_plan()`, `execute_compensation()`

#### Agent Backends (K1–K6)
- **K1** `backends/base.py` — `AgentBackend` Protocol, `BackendCapabilities`, `BackendMetadata`, `BackendRequest/Task/Result/Session`
- **K2** `backends/adapters/generic_cli.py` — stdin/stdout JSON adapter
- **K3** `backends/adapters/copilot.py` — GitHub Copilot via `gh copilot suggest`
- **K4** `backends/adapters/amazon_q.py` — Amazon Q via `q chat`
- **K5** `backends/adapters/kiro.py` — Kiro via `kiro run`
- **K6** `backends/adapters/hermes.py` — Hermes with persistent sessions and cancellation
- **K-bonus** `backends/adapters/fake.py` — deterministic fake backend for demos and vertical-slice tests
- `backends/registry.py` — unified registry with `doctor()` and `test()`
- CLI: `ananke backend list/doctor/test`

#### Run Engine (L1–L8)
- **L1** `execution/plan.py` — `ExecutionPlan` DAG, `ExecutionStep`, `ApprovalRequirement`, `default_plan()` with 12-step ADLC flow
- **L2** `execution/scheduler.py` — DAG-based `run_plan()` with dependency resolution
- **L3** `execution/checkpoint.py` — `save_checkpoint()`, `load_checkpoint()`, `resume_from_checkpoint()`
- **L4** `execution/approvals.py` — `ApprovalRequest` JSONL log, `request_approval()`, `resolve_approval()`, `is_approved()`; CLI: `ananke run approvals/approve`
- **L7** `execution/scheduler.py` — `ThreadPoolExecutor` for concurrent independent steps
- **L8** `execution/compensation.py` — `compensate_plan()` delegates to J7 lifecycle compensation

#### Evidence
- **C10** `evidence/sarif.py` — SARIF 2.1.0 serializer; auto-embedded in every evidence bundle as `gates/sast.sarif`
- `evidence/bundle.py` — SARIF now auto-written + included in manifest and checksums

#### CI & GitHub
- `core/workflow_audit.py` — CI action SHA pinning auditor (`audit_workflow_pins()`)

#### Docs & MkDocs
- Complete MkDocs site with Material theme, dark/light mode, mermaid diagrams
- New doc pages: `concepts/why-ananke.md`, `concepts/architecture.md`, `concepts/bmad.md`, `concepts/graph.md`, `concepts/policy-security.md`, `concepts/mcp-apm.md`
- New guides: `guides/getting-started.md`
- New reference: `reference/configuration.md`, `reference/policy.md`
- Updated `mkdocs.yml` with full navigation, Material features, image paths

#### Tests
- 337 tests, 80% coverage (threshold 78%)
- 15 new test files covering: events, hooks, SARIF, policy packs, BMAD, graph models/providers, execution engine, backends, lifecycle, secrets, IDs, MCP tools/resources, APM sandbox, workflow audit

---

## [0.0.1] — Initial scaffold

- Python package scaffold with `ananke` and `apm` CLIs
- `ananke init`, `ananke doctor`, `ananke verify` (baseline)
- Config system with TOML precedence
- Evidence bundle with SHA-256 checksums
- Gate runner (Ruff, mypy, pytest, Gitleaks, Semgrep, pip-audit, Trivy)
- Spec pipeline (create, plan, tasks, lock, diff, validate, converge)
- Policy engine with expression evaluator and stage mapping
- APM (manifest, registry, resolver, installer, lockfile, audit, Copilot import)
- MCP server (baseline stdio, HTTP transport, read-only tools, resources, prompts)
- Lifecycle (Jira/Bitbucket simulation, branch naming, worktrees, Confluence)
- Architecture (CALM loader, validation, delta, reconciliation, Mermaid rendering)
- Graph (native AST provider, impact, query, export)
- CI workflows: lint, type check, test, build, security, docs, release
