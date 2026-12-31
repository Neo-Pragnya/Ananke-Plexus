---
title: Saving tokens
description: Spend far fewer tokens understanding a repository. A small map and symbol lookups from Ananke's own graph, always current with your edits, and used by default in Claude Code, Codex, Copilot, Kiro, Cursor and Amazon Q.
---

# Saving tokens

Reading a repository costs an AI assistant tokens, and most of that is avoidable because most questions need a small part of it.
Ananke answers those questions from its own graph of your code, with nothing else to install.

```bash
ananke context enable                       # this project now uses all of this by default
ananke context map                          # a small picture of the repository
ananke context outline src/shop/orders.py   # what's in a file, without reading it
ananke context symbol place_order           # one function with its source
ananke context callers place_order          # what calls it
```

## What it saves

Measured on Ananke itself, about 790,000 tokens of source, counted with `tiktoken`:

| Question | Command | Reading instead | With the command |
| --- | --- | ---: | ---: |
| Where do I start? | `ananke context map` | 790,000 | 1,162 |
| What's in this big file? | `ananke context outline` | 8,480 | 462 |
| The same, with signatures | `ananke context outline --signatures` | 8,480 | 1,150 |
| A short function from a big file | `ananke context symbol` | 8,480 | 115 |
| The longest function in it | `ananke context symbol` | 8,480 | 1,625 |
| What's in a small file? | `ananke context outline` | 980 | 61 |
| Who calls this? | `ananke context callers` | 167 by `grep` | 191 |

Your numbers will differ, so measure your own repository with `ananke context benchmark`.

## Using it

### Start with the map

```bash
ananke context map
```

You get the languages, components, routes, tables, largest files and most complex functions, usually in under 2,000 tokens.
`--budget` sets roughly how many it may use, and a map that had to cut something says how much:

```bash
ananke context map --budget 500
```

### Look inside a file before reading it

```console
$ ananke context outline src/ananke/plexus/execution/scheduler.py --signatures
src/ananke/plexus/execution/scheduler.py (about 1077 tokens to read)
24-25 function def _noop_handler(step: ExecutionStep, repository_root: Path) -> dict[str, object]
28-31 function def _no_executor(step: ExecutionStep, repository_root: Path) -> dict[str, object]
34-82 function def run_plan(repository_root: Path, plan: ExecutionPlan, *, handlers: dict[...
85-116 function def _execute_step(step: ExecutionStep, repository_root: Path, handlers: dict[...
```

Each line starts with line numbers, so if you do need the code you can read just those lines. Leave off `--signatures` for
names only, which is cheaper. A file with nothing to list, such as Markdown, tells you to read it directly and what that costs.

### Get one function

```console
$ ananke context symbol context_map
src/ananke/plexus/app.py:679-686 method AppFacade.context_map
    def context_map(self, *, budget: int = 1500, refresh: bool = False) -> dict[str, Any]:
        """A small picture of the repository, rebuilt only when its sources change."""
        ...
```

A method can be named with its class, as in `Cart.total`. If several things share a name you get up to three, and `--path` picks one:

```bash
ananke context symbol total --path src/shop/cart.py
ananke context symbol Cart.total
```

### See what calls it

```console
$ ananke context callers run_plan
5 resolved, from the code graph:
src/ananke/plexus/workflow_run.py:206 execute (calls)
tests/unit/test_assembly.py:250 test_compiled_plan_runs_on_the_existing_scheduler (calls)
...
7 other mentions of run_plan, not resolved (text only):
CHANGELOG.md:707
docs/reference/three-repository-audit.md:96
```

The two groups are kept apart on purpose. The first is what the graph worked out. The second is every other place the word
appears, so a call made through a variable or from documentation isn't lost, and you can judge it for yourself.

### Strings, lists, tables, settings and tests

Many questions an agent answers with a text search aren't about a symbol at all: which code raises a given error
reason, which names a list holds and which ones it lacks, which code writes a SQL table, where an environment
variable is read, which tests reach a function. Since 0.4.0 the graph answers those too, from facts it keeps for
every Python file:

| Question | Command |
| --- | --- |
| Which code raises, compares, passes or registers this string? | `ananke context literal TEXT [--exact\|--prefix] [--path P]` |
| Where is this upper-case constant, what does it hold, who uses it, and which strings of the same shape does it lack? | `ananke context constant NAME [--candidates]` |
| Which names, options and values on this documentation page are no longer in the code? | `ananke context doc PAGE`, `--since REV` after a change |
| What stands in this module-level table, whole or one row of it? | `ananke context constant NAME --full`, `--key K` |
| Which code reads and writes this SQL table? | `ananke context table NAME [--verb UPDATE] [--column C]` |
| Which code reads this setting or environment variable? | `ananke context config KEY` |
| Which tests reach this symbol or file? | `ananke context tests NAME\|FILE [--depth 2]` |
| Where does this attribute get its value, and what is its default? | `ananke context attribute NAME [--class C]` |
| Which handler catches this exception, and what does it do with it? | `ananke context handlers EXC [--broad]` |
| Which calls pass this keyword (or this value)? | `ananke context callers NAME --with KW[=VALUE]` |

Each command exits 1 when it finds nothing, ends with what the answer cost against reading the files, and also
takes words instead of a name. On the synthetic project in
[`examples/graph-first`](https://github.com/Neo-Pragnya/Ananke-Plexus/tree/main/examples/graph-first) (`run`
prints each command and a non-zero exit status):

<!-- example: graph-first/questions.sh -->
```sh
# The questions agents answer by text search, answered from the graph, and the eval gate on the fixture's questions.
. ./lib.sh
make_repo
cd repo
run ananke context literal out_of_stock
run ananke context literal stock. --prefix
run ananke context constant PERISHABLE_KINDS --candidates
run ananke context table pantry_items
run ananke context config LARDER_DB_URL
run ananke context tests reserve_item
run ananke context tests larder/pricing.py
run ananke context literal no_such_reason
run ananke context ask "what happens when stock runs low" --seed larder/events.py --budget 400
# Recall on the fixture's 49 questions, per class, with a gate (the full JSON also lists every question).
ananke context eval ../eval.json --by-class --gate 0.9 --gate-class list=0.9 > ../eval-result.json
echo "eval exit status: $?"
python -c 'import json; d = json.load(open("../eval-result.json")); print("recall", d["recall"], "tokens", d["tokens"], "reading instead", d["baseline_tokens"]); [print(" ", k, v["cases"], v["recall"]) for k, v in sorted(d["by_class"].items())]'
```

<!-- console: graph-first -->
````console
$ sh questions.sh
+ ananke context literal out_of_stock
literal "out_of_stock" (contains): 2 symbols
larder/store.py:38 Store.reserve_item  raises
tests/test_store.py:19 test_reserving_more_than_stock_is_refused  compares  (test)
searched: Python strings and docstrings, tests included; other files line by line
(~76 tokens; reading the files would be ~693)
+ ananke context literal stock. --prefix
literal "stock." (prefix): 1 symbol
larder/events.py:27 emit_low_stock  dict:type "stock.low"
searched: Python strings and docstrings, tests included; other files line by line
(~56 tokens; reading the files would be ~223)
+ ananke context constant PERISHABLE_KINDS --candidates
larder/kinds.py:3 PERISHABLE_KINDS = list of 4: dairy, produce, bakery, seafood
used by 3:
larder/commands.py:16 purge_expired
larder/kinds.py:11 is_perishable
tests/test_kinds_scan.py:12 test_every_compared_kind_is_listed  (test)
3 other mentions of PERISHABLE_KINDS, text only:
larder/commands.py:3
larder/kinds.py:1
tests/test_kinds_scan.py:6
3 strings of the same shape in larder not in PERISHABLE_KINDS:
larder/events.py:13 "scanner" on_event  match
larder/events.py:15 "manual" on_event  match
larder/events.py:27 "open" emit_low_stock  dict:status
(~151 tokens; reading the files would be ~765)
+ ananke context table pantry_items
table pantry_items: 2 writing, 1 reading
larder/store.py:31 Store.record_move  writes  UPDATE pantry_items SET quantity = quantity + ? WHERE id = ?
larder/store.py:17 Store.load_item  reads  SELECT id, name, kind, quantity FROM pantry_items WHERE id = ? (through FIND_ITEM)
tests/test_store.py:12 make_store  writes  INSERT INTO pantry_items VALUES (1, 'milk', 'dairy', 3)  (test)
(~108 tokens; reading the files would be ~693)
+ ananke context config LARDER_DB_URL
config LARDER_DB_URL: read by 1
larder/settings.py:10 database_url  reads
(~31 tokens; reading the files would be ~228)
+ ananke context tests reserve_item
tests reaching reserve_item (depth 2): 1
tests/test_store.py:18 test_reserving_more_than_stock_is_refused  by name
(~41 tokens; reading the files would be ~193)
+ ananke context tests larder/pricing.py
tests reaching file larder/pricing.py (depth 2): 3
tests/test_pricing.py:5 test_markdown_halves_price_on_last_day  calls
tests/test_pricing.py:9 test_dry_goods_are_never_marked_down  calls
tests/test_pricing.py:13 test_order_total_sums_lines  calls
(~75 tokens; reading the files would be ~85)
+ ananke context literal no_such_reason
literal "no_such_reason" (contains): 0 symbols
no code raises, compares, passes or registers "no_such_reason"
searched: Python strings and docstrings, tests included; other files line by line; strings joined, wrapped or built at run time in the 0 files holding its words
comments and documents are not indexed; to search them (allowed): grep -rn -F 'no_such_reason' --include='*.md' .
(~109 tokens; no file to read instead)
[exit 1]
+ ananke context ask 'what happens when stock runs low' --seed larder/events.py --budget 400
# what happens when stock runs low

- function emit_low_stock (larder/events.py:25) matched name: low stock, doc: run, facts: low stock
- function test_low_stock_event_is_open (tests/test_events.py:8) matched name: low stock
- function alert_webhook (larder/settings.py:13) matched doc: low stock
- function run_command (larder/registry.py:18) matched name: run
- function dispatch (larder/handlers.py:29) matched doc: run

## larder/events.py:25-27
```
def emit_low_stock(item_id: int, quantity: int) -> dict:
    """The event published when an item runs low."""
    return {"type": "stock.low", "item_id": item_id, "quantity": quantity, "status": "open"}
```

## larder/settings.py:13-15
```
def alert_webhook() -> str | None:
    """Where low-stock alerts are posted, if anywhere."""
    return os.getenv("LARDER_ALERT_WEBHOOK")
```

## tests/test_events.py:8-9
```
def test_low_stock_event_is_open():
    assert emit_low_stock(1, 2)["status"] == "open"
```

108 of 400 tokens; 8 candidates, 0 left out for the budget.

eval exit status: 0
recall 1.0 tokens 8762 reading instead 78944
  config 6 1.0
  doc 6 1.0
  dynamic 6 1.0
  list 6 1.0
  sql 6 1.0
  string 7 1.0
  task 6 1.0
  tests 6 1.0
````

On real questions mined from what agents searched for, measured during the 0.4.0 build on private repositories
used for measurement: string facts through `literal` found the expected code in the first three rows for 1.00 of
20 questions (0.15 before), lists through `constant` 0.91 of 15 (0.00 before), settings through `config` 1.00 of 7,
tests through `tests` 0.60 of 20, SQL tables through `table` 0.885 of 32 (1.00 of 8 on Ananke's own repository).
`table` lists writers and readers alternately and can't show only one kind, which is where its losses are. The
facts are for Python only, not JavaScript, TypeScript, Rust or notebooks; a string built at run time (an f-string)
isn't a fact, though text mentions still show it.

### From a script or an assistant's tools

Add `--json` for structured output. If your assistant prefers MCP tools, `ananke.context.map`, `outline`, `symbol` and `callers` give
the same answers and are read-only, and so do `ananke.context.literal`, `constant`, `table`, `config`, `tests`, `ask`, `miss` and
`usage`. Plain commands cost nothing until they're used, whereas each tool's description is sent with every chat, so use commands where you can.

## It stays current by itself

You don't run an update step, and no background process watches your files.

Every question first works out the state of your sources: the current commit, plus a hash of every changed or new file that Git
sees. If that matches the saved graph, the answer takes about half a second. If it doesn't, the graph is rebuilt, which took
about two and a half seconds on Ananke, and then answered.

| You did this | The next question sees it |
| --- | --- |
| Edited a file and didn't commit | Yes |
| Added a file, even in a new folder | Yes |
| Deleted a file | Yes |
| Switched branch or pulled | Yes |
| Changed a file Git ignores | No, ignored files aren't part of the graph |

Because the check runs when you ask, an answer can't be out of date, and nothing runs while you aren't asking.

Since 0.4.0 the parsed files are shared by every worktree of a repository, in the repository's own git folder and
keyed by each file's content. A rebuild parses only the files that changed, and a new worktree or branch starts
from what the others already parsed. On Ananke, a one-line edit followed by `outline` went from 2.8–2.9 s to
0.77–0.79 s, and the first `outline` in a new worktree from 3.2–4.1 s to 0.8–1.2 s (measured during the build at a
machine load of 22–26). The [Code graph](code-graph.md#shared-across-worktrees) guide shows it, and
`ananke context cache status|prune|clear` manages it.

## Use it by default

```bash
ananke context enable --local --dry-run   # see what would change
ananke context enable --local             # just for you
ananke context enable                     # for everyone who works on this project
```

`enable` adds a short note where each assistant looks for project instructions, telling it to use these commands before reading files. It works out which assistants you use, and you can name them with `--client`:

```bash
ananke context enable --client kiro --client copilot
ananke context enable --client all
```

| Assistant | `--client` | Where the note goes | With `--local` |
| --- | --- | --- | --- |
| Claude Code | `claude-code` | `CLAUDE.md` | `CLAUDE.local.md`, which Claude Code also reads |
| OpenAI Codex | `codex` | `AGENTS.md` | `AGENTS.md`, unless Git tracks it |
| GitHub Copilot | `copilot` | `.github/copilot-instructions.md` | The same file, unless Git tracks it |
| Kiro | `kiro` | `.kiro/steering/ananke-context.md` | The same file |
| Cursor | `cursor` | `.cursor/rules/ananke-context.mdc` | The same file |
| Amazon Q | `amazon-q` | `.amazonq/rules/ananke-context.md` | The same file |

Many other tools read `AGENTS.md`, so `--client codex` often covers them too.

### Sharing it, or keeping it to yourself

Without `--local`, these are ordinary project files: they show up in `git status`, and once committed, everyone who works on the repository gets them. That suits a team that has agreed to use this, but it needs Ananke installed for everyone.

With `--local`, nothing reaches a commit. Each file is listed in `.git/info/exclude`, which works like `.gitignore` but never leaves your checkout. If Git already tracks a file, such as a team's `AGENTS.md`, it's left alone, and the result names it under `skipped`.

Running `enable` again changes nothing, and `ananke context status` shows who's enabled. To undo either kind:

```bash
ananke context disable
```

That removes only what was added, and leaves your own text, hooks and exclude lines as they were.

### What it costs

| What | Tokens | When |
| --- | ---: | --- |
| The note | about 80 | Every chat |
| Each lookup | 60 to 1,600 | Only when used |
| The map | about 1,200 here | Only when used |
| The map with `--session-map` | about 1,200 here | Every Claude Code chat, needed or not |
| Serena connected, for comparison | about 1,100 | Every chat, used or not |

So the cheapest setup is the default: the note, with the map run only when it helps. One avoided read of a large file pays for about 100 chats' worth of the note. `--session-map` is worth adding only if nearly every chat starts by exploring.

The note is an instruction, so an assistant usually follows it but isn't forced to. Nothing stops it reading a file, which is sometimes the right thing to do.

### Making it the rule, not advice

```bash
ananke context enable --enforce --dry-run   # hooks, tool server, git claim checks and stronger instructions
ananke context enable --enforce
```

With `--hooks` (or `--enforce`), a small hook, `ananke-guard`, runs before each read, search and edit in the
assistants that offer hooks. It refuses a whole read of a source file over 200 lines until the file's outline was
fetched in that session, a text search for a name the graph knows, a line range inside one definition it knows, and a
text diff of over 200 changed lines of Python, and says which command to run instead. Other line ranges and a search
for plain text are allowed, and `ananke context miss "..." --target X`
unlocks anything the graph couldn't answer, recording the question so the graph can learn it.
`ananke context usage` shows what share of reading went through the graph. The whole way of working, for one agent
or many, is in [Parallel agents](parallel-agents.md#3-make-graph-first-reading-mandatory).

### The skill for your assistant

The `repo-context` skill teaches an assistant the same routing, for every repository and not just the ones you've enabled. It's in
[Dex Trove](https://github.com/Neo-Pragnya/Dex-Trove):

```bash
dex install neo-pragnya/repo-context --target claude
dex install neo-pragnya/repo-context --target copilot
```

Use `enable` for a project you want set up for everyone who works on it, and the skill for your own habits across all of them.

## Notebooks

A folder of notebooks works too. A file a notebook writes with `%%writefile` counts as a file at that path, even before anyone runs the notebook, so you can look inside it:

```bash
ananke context outline Week-1/app/service.py
ananke context symbol load_orders
```

## It all runs offline

The map, `outline`, `symbol`, `callers`, `enable` and `disable` make no network connection, and a test checks that. They need no account, key or licence, and your code stays on your machine until an assistant sends what it reads to its own provider.

## How it compares with Serena

[Serena](https://github.com/oraios/serena) is a very good tool, built on language servers, and the comparison is worth being straight about.
Same machine, same repository, same questions:

| Question | Serena | Ananke | |
| --- | ---: | ---: | --- |
| Names in a big file | 277 | 462 | Serena, though Ananke's include line numbers |
| The longest function in a big file | 4,427 | 1,625 | Ananke |
| A small file | 1,191 | 403 | Ananke; reading it costs 980 |
| Who calls this? | 1,730 | 130 | Ananke; `grep` costs 167 |

Serena returns more around each answer, which is why it costs more. On a small file its overhead costs more than the file.
Connecting it also costs about 1,100 tokens per chat in its default mode, or about 8,000 with `--agent-interface tools`. Ananke's commands cost nothing until used.

Here's what each does:

| | Ananke | Serena |
| --- | --- | --- |
| Outline a file, find a symbol | Yes | Yes |
| Find what calls a symbol | Yes, inferred from names and imports, plus text matches | Yes, following types |
| Stay current with edits | Yes | Yes |
| Whole-repository map, routes, tables, components | Yes | No |
| Works with no language server or download | Yes | No |
| Languages | Python, JavaScript, TypeScript, Rust | Many, through language servers |
| Rename a symbol across a project | No | Yes |
| Edit by symbol: replace a body, insert before or after | No | Yes |
| Compiler diagnostics | No | Yes |
| Memory across chats | No, use your notes or `CLAUDE.md` | Yes |
| Licence | Apache-2.0 | GPL-3.0-or-later |

So Ananke is the better default for reading and saves more on most questions. If you work in another language, need references
that follow types through a large refactor, or want symbol-level editing, Serena does things Ananke doesn't. Those gaps are on the
[roadmap](https://github.com/Neo-Pragnya/Ananke-Plexus/blob/main/ROADMAP.md).

### Adding Serena if you want it

Ananke never imports or bundles Serena, because of its licence. It's a separate program that you connect to your assistant yourself.
`ananke context status` prints this, pinned to a version we tested, with its dashboard and its usage ping off:

```bash
claude mcp add --scope user serena --env SERENA_USAGE_REPORTING=false -- \
  uvx --python 3.12 --from serena-agent==2.1.0 serena start-mcp-server \
  --context claude-code --project-from-cwd --enable-web-dashboard false --open-web-dashboard false
```

Each repository then needs a project file, or lookups quietly find nothing:

```bash
uvx --python 3.12 --from serena-agent==2.1.0 serena project create . --language python
```

Your code stays on your machine either way. Left on, Serena's ping sends its version, your operating system and its settings, but
no code, to its authors. Its language servers may be downloaded the first time.

## Other tools for other jobs

Both are optional.

**[repomix](https://github.com/AndersonBY/python-repomix): many files at once.** For when you need to read a lot of source together.
It's an optional extra, `pip install "ananke-plexus[context]"`:

```bash
ananke context pack --include 'src/**/*.py'
```

`--include` is required. On a whole repository, documentation can dominate and compression saved as little as 5%, while on source alone
it saved 68%: 288,740 tokens down to 92,766. repomix's secret check can leave out files, which once silently cost us `app.py`, so the
result now says what was dropped. repomix has no way to stay current on its own: you pack when you ask.

**[Graphify](https://github.com/Graphify-Labs/graphify): structure across repositories.** For how things hang together across a large
repository or several. It needs `graphify update` to stay current, and `ananke context status` tells you when it's behind.
Put `**/*.min.js` and similar in `.graphifyignore`. Don't read `graph.json` directly, because it can be hundreds of thousands of tokens.
Read `GRAPH_REPORT.md`, or use `graphify query` and `graphify explain`.

## Your assistant's chat

Most of the cost of a long chat is the chat itself, because everything said so far is sent with each turn. Start a new chat for a new
task, and let the map and your notes carry what matters across.

## Ask a question, get just the code

```bash
ananke context ask "where is the gold discount applied"
ananke context ask "how is a learning candidate promoted" --budget 1500 --json
ananke context eval tests/fixtures/retrieval-questions.json     # recall and tokens against reading every match
```

`ask` plans from the question's words to symbols: names first (`orderTotal` and `order_total` both count as *order*
and *total*, and *promoted* matches `promote`), then docstrings and paths. Test code ranks lower unless the question
is about tests. It returns the best symbols' source, then what calls them and what they call, until the budget is
spent; overlapping passages are merged, and what didn't fit is counted. Each candidate says which words it matched.
The answer is kept for this snapshot of the repository, uncommitted edits included, so asking again costs nothing
until the code changes.

`eval` measures it. On Ananke's own repository, the six questions in `tests/fixtures/retrieval-questions.json` found
the expected symbol in the top three for five, using 5,353 tokens in all, against 3.45 million for reading every
Python file that contains one of the question's words: 99.8% fewer. (Measured before 0.4.0.)

Since 0.4.0, `ask` ranks every symbol with a weighted lexical score (BM25) over its name, docstring, path, its own
lines (whole code names and quoted strings included) and its facts; module-level constants are candidates too. For
a question in plain words, or with `--seed FILE|SYMBOL` (repeat it), the best candidates and the seeds then rank
the code around them through the graph (a personalized PageRank over calls, imports and inheritance), so code the
task starts from pulls in what it calls. `ananke context map --rank [--seed ...]` orders files and symbols the same
way. On the private repositories used for measurement, `ask` found the expected symbol in the top three for 0.56–0.77
of each repository's mined questions (0.12–0.31 before); on a held-out set of hand-written task questions about
Ananke, 0.90 (0.45 before).

`eval` gained a gate for CI: `--by-class` adds recall per `"class"` of question, and `--gate 0.9` or `--gate-class
list=0.9` exit 1 when recall falls below it. The repository's synthetic question set,
`tests/fixtures/graph_first/eval.json`, covers every class; the example above runs it.

## References and edits by symbol

An assistant that knows a symbol's name doesn't need to read whole files to change it:

```bash
ananke context refs RankingEngine.rank_symbols                 # where it's used
ananke context replace Cart.total --with new_total.py          # a dry run: prints the diff
ananke context replace Cart.total --with new_total.py --write  # applies it
ananke context insert --with count.py --after Cart.total --write
ananke context rename Cart.total grand_total --write
```

`refs` resolves references by type with [Jedi](https://github.com/davidhalter/jedi) (MIT) when the `typed` extra
is installed (`pip install 'ananke-plexus[typed]'`); without it, references come from the graph's call edges and are
labelled inferred. The difference matters: on a real repository the graph missed
`self.ranking_engine.rank_symbols(...)`, a call through an attribute, which Jedi resolved.

Every edit is a dry run until `--write`, and before writing: each changed file must still parse, a replacement must
define the name it replaces, and a file that changed since it was read is refused. A rename changes name tokens only,
never text in strings or comments. Without Jedi, a rename that leaves uses of the name the graph couldn't resolve is
refused, rather than half-applied; the dry run lists them.

Only Python is edited. Serena isn't used: its application is GPL-3.0-or-later from v2.0.0.
